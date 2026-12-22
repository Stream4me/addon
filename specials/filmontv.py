# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale film in tv
# ------------------------------------------------------------
import re
import sys
import time
import hashlib
import difflib
import datetime
import threading

try:
    import urllib.parse as urllib
except ImportError:
    import urllib

from core import httptools, scrapertools, support, tmdb, filetools
from core.item import Item
from platformcode import config, platformtools, logger

try:
    from concurrent import futures
except ImportError:
    from concurrent_py2 import futures

from specials.globalsearch import set_workers

host = "https://www.superguidatv.it"

RE_CARD_SPLIT   = re.compile(r'(?=<div class="sgtv-group sgtv-flex sgtv-flex-col sgtv-rounded-md sgtv-border sgtv-border-neutral-300 sgtv-bg-stone-100 sgtv-shadow-item")')
RE_HR_SPLIT     = re.compile(r'<hr class="sgtv-ml-2[^"]*"[^>]*>')
RE_CHANNEL      = re.compile(r'<img[^>]*?\salt="([^"]*)"[^>]*?\ssrc="([^"]*channels/\d+/logo[^"]*)"')
RE_NOW_TIME     = re.compile(r'<p class="sgtv-text-lg sgtv-font-bold">([^<]+)</p>')
RE_NOW_TITLE    = re.compile(r'<p class="sgtv-max-w-full sgtv-truncate sgtv-text-lg[^"]*">([^<]+)</p>')
RE_NOW_TYPE     = re.compile(r'<p class="sgtv-max-w-full sgtv-truncate sgtv-border-l-8[^"]*">([^<]+)</p>')
RE_FILM_ORARIO  = re.compile(r'<p class="sgtv-max-w-full sgtv-truncate sgtv-leading-6">([^<]+)</p>')
RE_FILM_TITLE   = re.compile(r'<a href="/dettaglio-film/[^"]+"[^>]*class="[^"]*sgtv-block[^"]*"[^>]*>\s*([^<]+)\s*</a>')
RE_FILM_GENRE   = re.compile(r'<p class="sgtv-row-span-1 sgtv-truncate">([^<]+)</p>')
RE_FILM_ANNO    = re.compile(r'<p class="sgtv-h-1/2 sgtv-break-words sgtv-leading-10">([^<]+)</p>')
RE_YEAR         = re.compile(r'(\d{4})')
RE_DETAIL_LINK  = re.compile(r'<a href="(/dettaglio-film/[^"]+)"')
RE_DETAIL_YEAR  = re.compile(r'<p class="sgtv-truncate">(?:[A-Z]{2}(?:,\s*[A-Z]{2})*)?\s*(\d{4})</p>')
RE_DETAIL_REGIA = re.compile(r'<p class="sgtv-truncate">Regia:\s*([^<]+)</p>')
RE_WHITESPACE   = re.compile(r'\s{2,}')
RE_TIPO_DURATA  = re.compile(r'\s*\(da\s*\d+\'?\)')

try:
    _HTML_STRIP = str.maketrans('', '', '\n\t\r')
    def clean_html(html):
        if not html:
            return ""
        return RE_WHITESPACE.sub(" ", html.translate(_HTML_STRIP))
except AttributeError:
    def clean_html(html):
        if not html:
            return ""
        return RE_WHITESPACE.sub(" ", html.replace("\n", "").replace("\t", "").replace("\r", ""))

_MAX_CACHE_SIZE = 150
_CACHE_DURATION = 21600
_TMDB_BLACKLIST = frozenset(['Notizie', 'Sport', 'Rubrica', 'Musica'])
_years_lock     = threading.Lock()
_cache_lock     = threading.Lock()

_MAIN_MENU_ITEMS = [
    ("film1", "Film in TV",                "/film-in-tv/",                         "now_on_tv"),
    ("film3", "Sky Intrattenimento",        "/film-in-tv/oggi/sky-intrattenimento/","now_on_tv"),
    ("film4", "Sky Cinema",                "/film-in-tv/oggi/sky-cinema/",          "now_on_tv"),
    ("film6", "Sky Doc e Lifestyle",        "/film-in-tv/oggi/sky-doc-e-lifestyle/","now_on_tv"),
    ("film7", "Sky Bambini",               "/film-in-tv/oggi/sky-bambini/",         "now_on_tv"),
    ("now1",  "Adesso in onda",            "/ora-in-onda/",                         "now_on_misc"),
    ("now3",  "Sky Intrattenimento (ora)", "/ora-in-onda/sky-intrattenimento/",      "now_on_misc"),
    ("now4",  "Sky Cinema (ora)",          "/ora-in-onda/sky-cinema/",              "now_on_misc"),
    ("now5",  "Sky Doc e Lifestyle (ora)", "/ora-in-onda/sky-doc-e-lifestyle/",     "now_on_misc"),
    ("now6",  "Sky Bambini (ora)",         "/ora-in-onda/sky-bambini/",             "now_on_misc"),
    ("now7",  "RSI (ora)",                 "/ora-in-onda/rsi/",                     "now_on_misc"),
]

_FILM_SECTIONS_DATABASE = [
    ("/film-in-tv/oggi/sky-intrattenimento/", "Sky Intrattenimento"),
    ("/film-in-tv/oggi/sky-cinema/",          "Sky Cinema"),
    ("/film-in-tv/oggi/sky-doc-e-lifestyle/", "Sky Doc e Lifestyle"),
    ("/film-in-tv/oggi/sky-bambini/",         "Sky Bambini"),
]


def _decode(text):
    return scrapertools.decodeHtmlentities(text).strip()


def get_higher_res_logo(logo_url):
    if not logo_url:
        return ""
    return logo_url.replace("&amp;", "&").replace("?width=120", "?width=480")


# documentari e telegiornali non si riproducono per id: non sono film ne serie che i player diretti possano avere
_NON_RIPRODUCIBILI = ('documentar', 'notizie', 'telegiornal', 'informazione')
_RE_TG = re.compile(r'(?i)^\s*(?:sky\s*)?(?:tg|rainews)|^\s*news\b|\b(?:tg\s?\d*|telegiornale)\b')


def _riproducibile(item):
    testo = ' '.join([item.infoLabels.get('genre') or '', getattr(item, 'event_type', '') or '']).lower()
    if any(parola in testo for parola in _NON_RIPRODUCIBILI):
        return False
    return not _RE_TG.search(item.search_text or item.fulltitle or '')


class FilmCache:
    def __init__(self):
        self._cache  = None
        self._expiry = None
        self._hash   = None

    def _next_expiry(self):
        now    = datetime.datetime.now()
        expiry = now.replace(hour=3, minute=0, second=0, microsecond=0)
        if now >= expiry:
            expiry += datetime.timedelta(days=1)
        return expiry.timestamp()

    def get(self, current_hash=None):
        with _cache_lock:
            if self._cache is None or self._expiry is None or time.time() >= self._expiry:
                return None
            if current_hash is not None and current_hash != self._hash:
                return None
            return self._cache

    def set(self, value, current_hash=None):
        with _cache_lock:
            self._cache  = value
            self._expiry = self._next_expiry()
            self._hash   = current_hash


_film_cache       = FilmCache()
_persistent_years = {}


def mainlist(item):
    itemlist = [
        Item(title=support.typo('Canali live', 'bold'), channel=item.channel, action='live',
             thumbnail=support.thumb('tvshow_on_the_air')),
    ]
    for key, default, path, action in _MAIN_MENU_ITEMS:
        itemlist.append(Item(
            channel=item.channel,
            title=config.get_setting(key, channel="filmontv") or default,
            action=action,
            url=host + path,
            thumbnail=item.thumbnail
        ))
    itemlist.append(Item(
        channel=item.channel, title="Personalizza Oggi in TV",
        action="server_config", config="filmontv",
        folder=False, thumbnail=item.thumbnail
    ))
    return itemlist


def server_config(item):
    return platformtools.show_channel_settings(
        channelpath=filetools.join(config.get_runtime_path(), "specials", item.config)
    )


def normalize_title_for_tmdb(title):
    return RE_WHITESPACE.sub(' ', scrapertools.decodeHtmlentities(title).strip())


def get_year_from_detail_page(detail_url):
    return get_detail_page(detail_url)[0]


def get_detail_page(detail_url):
    # anno e regista dalla scheda del film: (anno, regista), stringhe vuote se mancano
    now = time.time()

    with _years_lock:
        if _persistent_years:
            for url in [u for u, d in list(_persistent_years.items()) if now >= d['expiry']]:
                _persistent_years.pop(url, None)
        if detail_url in _persistent_years:
            return _persistent_years[detail_url]['year'], _persistent_years[detail_url].get('regia', '')

    try:
        full_url = host + detail_url if detail_url.startswith('/') else detail_url
        data     = httptools.downloadpage(full_url, alfa_s=True).data
        match    = RE_DETAIL_YEAR.search(data)
        if not match:
            return "", ""
        year  = match.group(1)
        regia = RE_DETAIL_REGIA.search(data)
        regia = _decode(regia.group(1)).strip() if regia else ""

        with _years_lock:
            if len(_persistent_years) >= _MAX_CACHE_SIZE:
                for url in sorted(_persistent_years, key=lambda k: _persistent_years[k]['expiry'])[:_MAX_CACHE_SIZE // 5]:
                    _persistent_years.pop(url, None)
            _persistent_years[detail_url] = {'year': year, 'regia': regia, 'expiry': now + _CACHE_DURATION}

        return year, regia
    except Exception:
        return "", ""


def _search_item(title, clean_text, content_type, thumbnail="", year="", genre="", plot="", event_type="", infoLabels=None):
    # item di ricerca come prima del click configurabile: ricerca globale nuova oppure vecchia
    use_new_search = config.get_setting('new_search')
    is_movie       = content_type == 'movie'
    mode           = 'movie' if is_movie else 'tvshow'
    infoLabels     = infoLabels or {'year': year, 'genre': genre, 'title': clean_text, 'plot': plot}

    if use_new_search:
        new_item = Item(channel='globalsearch', action='Search', text=clean_text, title=title,
                        thumbnail=thumbnail, fanart=thumbnail, mode=mode, type=mode,
                        contentType=content_type, infoLabels=infoLabels, folder=False)
        if is_movie:
            new_item.contentTitle = clean_text
        else:
            new_item.contentSerieName = clean_text
    else:
        new_item = Item(channel='search', action="new_search",
                        extra=urllib.quote_plus(clean_text) + '{}' + mode,
                        title=title, fulltitle=clean_text, mode='all', search_text=clean_text,
                        url="", thumbnail=thumbnail, contentTitle=clean_text, contentYear=year,
                        contentType=content_type, infoLabels=infoLabels, folder=True)
    return new_item


def create_search_item(title, search_text, content_type, thumbnail="", year="", genre="", plot="", event_type="",
                       regia=""):
    # al click si passa da 'click', che in base all'impostazione "Al click sul contenuto" riproduce, chiede o cerca
    clean_text = normalize_title_for_tmdb(search_text).replace("+", " ").strip()
    is_movie   = content_type == 'movie'

    infoLabels = {'year': year, 'genre': genre, 'title': clean_text, 'plot': plot}
    if not is_movie:
        infoLabels['tvshowtitle'] = clean_text

    new_item = Item(channel='filmontv', action='click', title=title, fulltitle=clean_text,
                    thumbnail=thumbnail, fanart=thumbnail, contentType=content_type,
                    infoLabels=infoLabels, search_text=clean_text, folder=False)
    if is_movie:
        new_item.contentTitle = clean_text
    else:
        new_item.contentSerieName = clean_text
    new_item.event_type = event_type
    new_item.anno_guida = str(year or '')  # TMDB poi scrive il suo anno in infoLabels: quello della guida si tiene a parte
    new_item.regia_guida = regia or ''
    return new_item


_PAROLE_VUOTE = {'il', 'lo', 'la', 'i', 'gli', 'le', 'un', 'uno', 'una', 'e', 'ed', 'di', 'del', 'dello', 'della', 'dei',
                 'degli', 'delle', 'da', 'in', 'con', 'su', 'per', 'a', 'al', 'alla', 'nel', 'nella', 'the', 'of', 'and',
                 'a', 'an', 'parte', 'part', 'film', 'ii', 'iii', 'iv'}


def _parole(titolo):
    # parole che contano per confrontare due titoli: senza articoli, preposizioni e numeri romani
    return set(re.findall(r'\w+', titolo.lower())) - _PAROLE_VUOTE


def _titolo_simile(item):
    # TMDB, se non trova il titolo, ripiega sul risultato piu simile anche se sbagliato: prima di riprodurre per id
    # si controlla che il titolo trovato somigli a quello della guida tv. Il titolo italiano della guida spesso differisce
    # da quello di TMDB (articoli, numeri romani, sottotitoli): se anche l'anno coincide basta che la maggior parte delle
    # parole sia in comune, o anche una sola se importante. Senza anno o con anno diverso vale solo la somiglianza stretta
    cercato = (item.search_text or '').lower().strip()
    if not cercato:
        support.info('filmontv: titolo della guida vuoto, ricerca globale')
        return False
    anno_tmdb = str(item.infoLabels.get('year') or '')
    stesso_anno = bool(item.anno_guida) and item.anno_guida == anno_tmdb
    if _anni_lontani(item.anno_guida, anno_tmdb) and not _stesso_titolo(item) and \
            (_anni_lontani(item.anno_guida, anno_tmdb, 3) or not _stessa_regia(item)):
        # titolo diverso e anno lontano: e' un altro film (Fantaghiro' 5 del 1996 al posto di Fantaghiro' del 1991,
        # stesso regista ma 5 anni dopo). Il regista uguale vale solo fino a 3 anni, come in _scegli
        support.info('filmontv: "%s" (%s) e "%s" (%s): titolo e anno diversi, ricerca globale' % (
            cercato, item.anno_guida, item.infoLabels.get('title'), anno_tmdb))
        return False
    for chiave in ('title', 'originaltitle'):
        trovato = (item.infoLabels.get(chiave) or '').lower().strip()
        if not trovato:
            continue
        if cercato in trovato or trovato in cercato or difflib.SequenceMatcher(None, cercato, trovato).ratio() >= 0.9:
            return True
        parole_a, parole_b = _parole(cercato), _parole(trovato)
        comuni = len(parole_a & parole_b)
        if stesso_anno and comuni >= 2 and comuni / max(len(parole_a), len(parole_b), 1) >= 0.6:
            return True
        # titolo italiano e titolo TMDB anche molto diversi (come "Lupin e il mago dei computers" e "Lupin III: Bye Bye
        # Liberty - Scoppia la crisi!"): TMDB ha trovato il film cercando il titolo della guida con quell'anno, quindi con
        # lo stesso anno e almeno una parola importante in comune ci si fida
        if stesso_anno and any(len(parola) >= 4 for parola in parole_a & parole_b):
            return True
    support.info('filmontv: "%s" non somiglia al titolo TMDB "%s" (anno guida %s, TMDB %s), ricerca globale' % (
        cercato, item.infoLabels.get('title'), item.anno_guida, anno_tmdb))
    return False


def _norm(titolo):
    # titolo per i confronti: minuscolo, senza punteggiatura ne spazi doppi
    titolo = scrapertools.decodeHtmlentities(titolo or '').lower()
    return ' '.join(re.findall(r'\w+', titolo, re.UNICODE))


def _anni_lontani(anno_a, anno_b, scarto=1):
    try:
        return abs(int(anno_a) - int(anno_b)) > scarto
    except (TypeError, ValueError):
        return False


def _stesso_titolo(item):
    cercato = _norm(item.search_text)
    return bool(cercato) and cercato in (_norm(item.infoLabels.get('title')), _norm(item.infoLabels.get('originaltitle')),
                                         _norm(item.infoLabels.get('tvshowtitle')))


def _registi_tmdb(tipo, tmdb_id):
    # registi del film (o autori della serie) su TMDB, per gli abbinamenti incerti
    if tipo == 'tv':
        dati = tmdb.Tmdb.get_json('%s/tv/%s?api_key=%s' % (tmdb.host, tmdb_id, tmdb.api)) or {}
        return set(_norm(p.get('name')) for p in dati.get('created_by') or [])
    dati = tmdb.Tmdb.get_json('%s/movie/%s/credits?api_key=%s' % (tmdb.host, tmdb_id, tmdb.api)) or {}
    return set(_norm(p.get('name')) for p in dati.get('crew') or [] if p.get('job') == 'Director')


def _stessa_regia(item):
    regia = _norm(item.regia_guida)
    trovati = set(_norm(r) for r in (item.infoLabels.get('director') or '').split(','))
    return bool(regia) and regia in trovati


def _scegli(item, tipo):
    # tra i risultati TMDB senza anno: stesso titolo della guida e anno al massimo a 1 di distanza, oppure fino a 3
    # anni se coincide anche il regista (l'anno della guida e' spesso quello dell'uscita italiana)
    cercato = _norm(item.search_text)
    regia = _norm(item.regia_guida)
    url = '%s/search/%s?api_key=%s&query=%s&language=%s&include_adult=false' % (
        tmdb.host, tipo, tmdb.api, urllib.quote_plus(item.search_text), tmdb.def_lang)
    for r in ((tmdb.Tmdb.get_json(url) or {}).get('results') or [])[:10]:
        titoli = (_norm(r.get('title') or r.get('name')), _norm(r.get('original_title') or r.get('original_name')))
        if cercato not in titoli:
            continue
        anno = (r.get('release_date') or r.get('first_air_date') or '')[:4]
        if not item.anno_guida or not _anni_lontani(item.anno_guida, anno):
            return r
        if regia and not _anni_lontani(item.anno_guida, anno, 3) and regia in _registi_tmdb(tipo, r['id']):
            return r
    return None


def _correggi(item):
    # TMDB, se con l'anno della guida non trova il titolo, ripiega sul piu simile anche se e' un altro film (The Son
    # del 2022 cercato con l'anno italiano 2023): si ricerca senza anno e si tiene solo un titolo uguale con l'anno
    # vicino. Sempre nello stesso tipo della guida: un film che su TMDB e' diventato una serie (Fantaghiro') nei
    # canali resta un film, cercato come serie non si troverebbe
    if not item.search_text or (item.infoLabels.get('tmdb_id') and _stesso_titolo(item)
                                and not _anni_lontani(item.anno_guida, item.infoLabels.get('year'))):
        return
    tipo = 'movie' if item.contentType == 'movie' else 'tv'
    trovato = _scegli(item, tipo)
    if trovato:
        support.info('filmontv: "%s" (%s) abbinato a TMDB %s %s' % (item.search_text, item.anno_guida, tipo, trovato['id']))
        tipo_guida = item.infoLabels.get('genre'), item.infoLabels.get('plot')
        item.infoLabels = {'tmdb_id': str(trovato['id'])}
        if tipo == 'tv':
            item.infoLabels['tvshowtitle'] = item.search_text
        tmdb.set_infoLabels_item(item, True)
        if not item.infoLabels.get('genre') and tipo_guida[0]:
            item.infoLabels['genre'] = tipo_guida[0]


def _tmdb_lista(itemlist):
    tmdb.set_infoLabels_itemlist(itemlist, seekTmdb=True)
    with futures.ThreadPoolExecutor(max_workers=set_workers()) as executor:
        for futuro in [executor.submit(_correggi, it) for it in itemlist]:
            try:
                futuro.result()
            except Exception:
                logger.error('filmontv: controllo TMDB non riuscito')
    for it in itemlist:
        it.infoLabels.pop('duration', None)  # niente durata negli elenchi: accanto agli orari la si scambierebbe per un orario


def _cerca(item):
    # stessa ricerca che partiva prima al click
    import xbmc
    ricerca = _search_item(item.title, item.search_text, item.contentType, thumbnail=item.thumbnail,
                           infoLabels=item.infoLabels)
    comando = 'RunPlugin' if config.get_setting('new_search') else 'Container.Update'
    xbmc.executebuiltin('%s(%s?%s)' % (comando, sys.argv[0], ricerca.tourl()))


def _riproduci(item):
    # prova prima i player diretti per id (VixSrc e Vidxgo) tramite il canale TMDb, per tutti i titoli con un riscontro
    # TMDB affidabile tranne documentari e telegiornali. Un film parte subito. Di una serie in onda non si sa quale
    # episodio sia: si apre la scheda della serie nel canale TMDb (stagioni ed episodi), che riproduce con gli stessi
    # player. Restituisce False solo se non si puo, e allora si cerca negli altri canali
    if not item.infoLabels.get('tmdb_id'):
        support.info('filmontv: nessun id TMDB per "%s", ricerca globale' % item.search_text)
        return False
    if not _titolo_simile(item):
        return False
    if not _riproducibile(item):
        support.info('filmontv: "%s" escluso (documentario o telegiornale, genere "%s"), ricerca globale' % (
            item.search_text, item.infoLabels.get('genre')))
        return False
    if not filetools.exists(filetools.join(config.get_runtime_path(), 'channels', 'tmdb.py')):
        return False
    import xbmc
    if item.contentType != 'movie':
        nome = item.contentSerieName or item.fulltitle
        serie = Item(channel='tmdb', action='seasons', contentType='tvshow', title=nome, fulltitle=nome,
                     contentSerieName=nome, show=nome, infoLabels=item.infoLabels, thumbnail=item.thumbnail,
                     fanart=item.fanart, folder=True)
        xbmc.executebuiltin('Container.Update(%s?%s)' % (sys.argv[0], serie.tourl()))
        return True
    play = Item(channel='tmdb', action='findvideos', contentType='movie', title=item.fulltitle,
                fulltitle=item.fulltitle, contentTitle=item.contentTitle, infoLabels=item.infoLabels,
                thumbnail=item.thumbnail, fanart=item.fanart,
                salta_scelta=True, cerca_se_vuoto=True,
                disableAutoplay=item.disableAutoplay)  # dal menu contestuale "Seleziona il server" l'elenco va mostrato
    # stesso percorso del click su un titolo del canale TMDb: findvideos del launcher chiede i server a tmdb e mostra la
    # finestra (o autoplay), nello stesso processo, senza rilanciare il plugin con RunPlugin
    from platformcode import launcher
    launcher.findvideos(play)
    return True


def click(item):
    # impostazione "Al click sul contenuto", nell'ordine delle voci del json: 0 automatico, 1 ricerca globale,
    # 2 riproduci subito, 3 scelta utente. Qui sotto si lavora con i valori interni: 0 riproduci subito, 1 scelta
    # utente, 2 ricerca globale, 3 automatico
    # Restituisce None (non una lista) per non far comparire la notifica "Nessun elemento da visualizzare"
    valore = config.get_setting('al_click', channel='filmontv')
    try:
        scelta = {0: 3, 1: 2, 2: 0, 3: 1}.get(int(valore or 0), 3)
    except (TypeError, ValueError):
        scelta = 3
    support.info('filmontv: click su "%s", impostazione al_click=%s (valore interno %s), autoplay=%s' % (
        item.search_text, valore, scelta, config.get_setting('autoplay')))
    if scelta == 3:
        # predefinito "Automatico": con l'autoplay attivo si riproduce subito, altrimenti si lascia scegliere
        scelta = 0 if config.get_setting('autoplay') else 1
    if scelta == 1:
        voce = platformtools.dialog_select('Cosa vuoi fare?', ['Riproduci subito', 'Cerca negli altri canali'])
        if voce < 0:
            return None
        scelta = 2 if voce == 1 else 0
    if scelta == 0 and _riproduci(item):
        return None
    _cerca(item)
    return None


def _split_cards(data):
    return [p for p in RE_CARD_SPLIT.split(data) if 'sgtv-shadow-item' in p]


def _parse_film_card(card):
    title_match = RE_FILM_TITLE.search(card)
    if not title_match:
        return None

    channel_match  = RE_CHANNEL.search(card)
    orario_matches = RE_FILM_ORARIO.findall(card)
    genre_matches  = RE_FILM_GENRE.findall(card)
    anno_match     = RE_FILM_ANNO.search(card)

    anno_paese   = _decode(anno_match.group(1)) if anno_match else ""
    regia        = [_decode(g)[6:].strip() for g in genre_matches if _decode(g).startswith('Regia:')]
    year_match   = RE_YEAR.search(anno_paese)
    channel_logo = channel_match.group(2) if channel_match else ""

    return {
        'title':     _decode(title_match.group(1)),
        'channel':   _decode(channel_match.group(1)) if channel_match else "",
        'orario':    _decode(orario_matches[0]) if orario_matches else "",
        'genre':     _decode(genre_matches[1] if len(genre_matches) >= 2 else genre_matches[0]) if genre_matches else "",
        'thumbnail': get_higher_res_logo(channel_logo),
        'year':      year_match.group(1) if year_match else "",
        'regia':     regia[0] if regia else ""
    }


def _parse_now_card(card):
    channel_match = RE_CHANNEL.search(card)
    first_block   = RE_HR_SPLIT.split(card, maxsplit=1)[0]
    time_match    = RE_NOW_TIME.search(first_block)
    title_match   = RE_NOW_TITLE.search(first_block)
    type_match    = RE_NOW_TYPE.search(first_block)

    if not (time_match and title_match and type_match):
        return None

    return {
        'channel':   _decode(channel_match.group(1)) if channel_match else "",
        'time':      time_match.group(1).strip(),
        'title':     _decode(title_match.group(1)),
        'type':      _decode(type_match.group(1)),
        'thumbnail': get_higher_res_logo(channel_match.group(2) if channel_match else ""),
        'card':      card
    }


def _parse_cards_into_dict(cards):
    result = {}
    for card in cards:
        try:
            parsed = _parse_film_card(card)
            if parsed:
                result[parsed['title'].lower()] = {
                    'year': parsed['year'], 'genre': parsed['genre'], 'thumbnail': parsed['thumbnail'],
                    'regia': parsed['regia']
                }
        except Exception:
            continue
    return result


def get_films_database():
    first_url = "%s/film-in-tv/" % host

    try:
        first_data = clean_html(httptools.downloadpage(first_url, alfa_s=True).data)
    except Exception as e:
        logger.error("[FILMONTV] Errore fetch prima pagina: %s" % e)
        return _film_cache.get() or {}

    raw          = first_data if isinstance(first_data, bytes) else first_data.encode('utf-8', errors='replace')
    current_hash = hashlib.md5(raw).hexdigest()
    cached       = _film_cache.get(current_hash=current_hash)
    if cached is not None:
        return cached

    films_dict = {}

    with futures.ThreadPoolExecutor(max_workers=set_workers()) as executor:
        future_to_section = {
            executor.submit(httptools.downloadpage, host + path, alfa_s=True): name
            for path, name in _FILM_SECTIONS_DATABASE
        }
        for future in futures.as_completed(future_to_section):
            section_name = future_to_section[future]
            try:
                films_dict.update(_parse_cards_into_dict(_split_cards(clean_html(future.result().data))))
            except Exception as e:
                logger.error("[FILMONTV] Errore sezione %s: %s" % (section_name, e))

    films_dict.update(_parse_cards_into_dict(_split_cards(first_data)))

    if not films_dict:
        return _film_cache.get() or {}

    _film_cache.set(films_dict, current_hash=current_hash)
    return films_dict


def _should_skip_tmdb(title_l, channel_l, genre):
    return (
        any(black in genre for black in _TMDB_BLACKLIST) or
        "porta a porta" in title_l or
        ("qvc" in channel_l and "replica" in title_l) or
        ("donnatv" in channel_l and "l'argonauta" in title_l) or
        ("rai 1" in channel_l and "l'eredità" in title_l) or
        ("focus" in channel_l and "dall'alba al tramonto" in title_l)
    )


def _build_search_item(d, year, regia=""):
    item = create_search_item(
        title=d['formatted_title'],
        search_text=d['scrapedtitle'],
        content_type=d['content_type'],
        thumbnail=d['full_thumbnail'],
        year=year,
        genre=d['genre'],
        event_type=d['scrapedtype'],
        regia=regia
    )
    item.fanart = d['full_thumbnail']
    return item


def _apply_tmdb_plot(items_for_tmdb):
    _tmdb_lista(items_for_tmdb)
    for it in items_for_tmdb:
        if not (hasattr(it, 'event_type') and it.event_type):
            continue
        tipo         = "[COLOR gray][B]Tipo:[/B][/COLOR] %s" % it.event_type
        current_plot = it.infoLabels.get('plot', '').strip()
        if not current_plot:
            it.infoLabels['plot'] = tipo
        elif tipo not in current_plot:
            it.infoLabels['plot'] = "%s\n\n%s" % (tipo, current_plot)


def now_on_misc(item):
    itemlist       = []
    items_for_tmdb = []
    missing_years  = []

    films_db = get_films_database()
    cards    = _split_cards(clean_html(httptools.downloadpage(item.url).data))

    if not cards:
        return itemlist

    for card in cards:
        try:
            parsed = _parse_now_card(card)
            if not parsed:
                continue

            channel        = parsed['channel']
            scrapedtime    = parsed['time']
            title          = parsed['title']
            scrapedtype    = parsed['type']
            full_thumbnail = parsed['thumbnail']
            genre          = RE_TIPO_DURATA.sub('', scrapedtype).strip()
            formatted      = "[B]%s[/B] - %s - %s" % (title, channel, scrapedtime)

            title_l   = title.lower()
            channel_l = channel.lower()
            if _should_skip_tmdb(title_l, channel_l, genre):
                itemlist.append(Item(
                    channel=item.channel, title=formatted,
                    thumbnail=full_thumbnail, fanart=full_thumbnail, folder=False,
                    infoLabels={'title': title, 'plot': "[COLOR gray][B]Tipo:[/B][/COLOR] %s" % scrapedtype}
                ))
                continue

            content_type = 'movie' if genre == 'Film' else 'tvshow'
            year         = ""
            regia        = ""

            if content_type == 'movie':
                db_entry = films_db.get(title_l)
                if db_entry:
                    year           = db_entry.get('year', "")
                    regia          = db_entry.get('regia', "")
                    genre          = db_entry.get('genre') or genre
                    full_thumbnail = db_entry.get('thumbnail') or full_thumbnail
                else:
                    detail_match = RE_DETAIL_LINK.search(card)
                    if detail_match:
                        idx = len(itemlist)
                        itemlist.append(None)
                        missing_years.append({
                            'detail_url': detail_match.group(1),
                            'idx': idx,
                            'data': {
                                'scrapedtitle':    title,
                                'scrapedtype':     scrapedtype,
                                'full_thumbnail':  full_thumbnail,
                                'genre':           genre,
                                'content_type':    content_type,
                                'formatted_title': formatted
                            }
                        })
                        continue

            search_item = _build_search_item(
                {'scrapedtitle': title, 'scrapedtype': scrapedtype, 'full_thumbnail': full_thumbnail,
                 'genre': genre, 'content_type': content_type, 'formatted_title': formatted},
                year, regia
            )
            itemlist.append(search_item)
            items_for_tmdb.append(search_item)

        except Exception:
            continue

    if missing_years:
        with futures.ThreadPoolExecutor(max_workers=set_workers()) as executor:
            future_to_missing = {
                executor.submit(get_detail_page, m['detail_url']): m
                for m in missing_years
            }
            for future in futures.as_completed(future_to_missing):
                m = future_to_missing[future]
                try:
                    year, regia = future.result()
                except Exception:
                    year, regia = "", ""
                search_item = _build_search_item(m['data'], year, regia)
                itemlist[m['idx']] = search_item
                items_for_tmdb.append(search_item)

        itemlist = [it for it in itemlist if it is not None]

    if items_for_tmdb:
        _apply_tmdb_plot(items_for_tmdb)

    return itemlist


def now_on_tv(item):
    itemlist = []
    cards    = _split_cards(clean_html(httptools.downloadpage(item.url).data))

    for card in cards:
        try:
            parsed = _parse_film_card(card)
            if not parsed:
                continue
            itemlist.append(create_search_item(
                title="[B]%s[/B] - %s - %s" % (parsed['title'], parsed['channel'], parsed['orario']),
                search_text=parsed['title'],
                content_type='movie',
                thumbnail=parsed['thumbnail'],
                year=parsed['year'],
                genre=parsed['genre'],
                regia=parsed['regia']
            ))
        except Exception:
            continue

    if itemlist:
        _tmdb_lista(itemlist)
    return itemlist


def Search(item):
    from specials import globalsearch
    return globalsearch.Search(item)


def new_search(item):
    from specials import search as search_module
    return search_module.new_search(item)


def live(item):
    import channelselector

    channels      = channelselector.filterchannels('live')
    channels_dict = {}

    with futures.ThreadPoolExecutor(max_workers=set_workers()) as executor:
        for future in futures.as_completed({executor.submit(load_live, ch.channel): ch for ch in channels}):
            result = future.result()
            if result:
                channels_dict[result[0]] = result[1]

    channel_list = ['raiplay', 'mediasetplay', 'la7', 'discoveryplus']
    for ch in channels:
        if ch.channel not in channel_list:
            channel_list.append(ch.channel)

    itemlist = []
    for ch in channel_list:
        itemlist += channels_dict.get(ch, [])

    itemlist.sort(key=lambda it: support.channels_order.get(it.fulltitle, 1000))
    return itemlist


def load_live(channel_name):
    try:
        channel  = __import__('channels.%s' % channel_name, None, None, ['channels.%s' % channel_name])
        itemlist = channel.live(channel.mainlist(Item())[0])
    except Exception:
        itemlist = []
    return channel_name, itemlist