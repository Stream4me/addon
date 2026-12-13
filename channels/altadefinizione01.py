# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per altadefinizione01
# ------------------------------------------------------------
# Liste e ricerca dall'API del sito (/api/titoli, /api/ricerca); Al cinema,
# I piu visti e Lista film A/Z con support.scrape dalle pagine HTML. Video: vidxgo (id IMDb) e vixsrc (id TMDB)
# letti dalla pagina del titolo, per le serie anche stagioni ed episodi.

import datetime
import json
import re

from core import httptools, support
from core.item import Item
from platformcode import config, logger

host = support.config.get_channel_url().rstrip('/')
headers = [['Referer', host + '/']]

PER_PAGINA = 48
PRIMO_ANNO = 1950

# ordinamenti di Esplora, come nel menu del sito, con l'icona del tema di S4Me
ESPLORA = [('Ultimi aggiunti', 'sort=recenti', 'news'),
           ('Più visti', 'sort=popolari', 'popular'),
           ('Più votati', 'sort=voto', 'top_rated'),
           ('Ultime uscite', 'sort=uscita', 'news')]

# icone delle voci del menu che support.thumb non riconosce dal titolo
ICONE_MENU = {'sezioni': 'popular', 'esplora': 'all'}

_RE_TMDB = re.compile(r'/(\d+)-[^/]*$')
_RE_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)
_RE_VDX = re.compile(r'"(?:src|embedUrl)":"(https://v\.vidxgo\.co/[A-Za-z0-9]+)"')
_RE_VIX_FILM = re.compile(r'"film":"(https://vixsrc\.to/movie/[^"?]+)')
_RE_VIX_TV = re.compile(r'"base":"(https://vixsrc\.to/tv/[^"/?]+)"')
# player principale del sito ("vgl:<id>"): stagioni ed episodi sono solo nel menu del player vidxgo
_RE_VGL = re.compile(r'"src":"vgl:(\d+)"')
# da dicembre 2026 la pagina non ha piu' "vgl:<id>": lo stesso numero e' nel meta "mid"
_RE_MID = re.compile(r'<meta name="mid" content="(\d+)"')
_RE_VGL_STAGIONE = re.compile(r'class="ep-season-tab[^"]*"\s+data-season="(\d+)"')
_RE_VGL_EPISODIO = re.compile(r'class="ep-item[^"]*"\s+href="/([A-Za-z0-9]+)/(\d+)/(\d+)">(.*?)</a>', re.S)


@support.menu
def menu(item):
    # stesse voci del menu del sito, sotto Film e Serie TV
    film = ['/film',
            ('Al cinema', ['/cinema', 'peliculas', 'pagina', 'movie']),
            ('I più visti', ['/i-piu-visti', 'sezioni', '', 'movie']),
            ('Lista film A/Z', ['', 'lettere', '', 'movie']),
            ('Esplora', ['', 'esplora', 'movie', 'movie']),
            ('Generi', ['', 'genres', '', 'movie']),
            ('Anni', ['', 'years', '', 'movie'])]
    tvshow = ['/serie-tv',
              ('Esplora', ['', 'esplora', 'tv', 'tvshow'])]
    search = ''
    return locals()


def mainlist(item):
    itemlist = menu(item)
    for it in itemlist:
        if it.action in ICONE_MENU:
            it.thumbnail = support.thumb(ICONE_MENU[it.action])
    return itemlist


# ------------------------------ liste ------------------------------

def peliculas(item):
    # item.args: "quale:val" (tipo:movie, tipo:tv, genre:azione, jahr:2024, discover:sort=voto&t=tv)
    # oppure "pagina" / "pagina:N" per le pagine HTML (Al cinema, Lista A/Z, sezione N di I piu visti)
    logger.debug()
    fonte = item.args or ('tipo:tv' if item.contentType == 'tvshow' else 'tipo:movie')
    if fonte.split(':', 1)[0] == 'pagina':
        return griglia(item)
    quale, val = fonte.split(':', 1)
    pagina = item.page or 1
    if quale == 'discover':
        richiesta = 'quale=discover&' + val
    else:
        richiesta = 'quale=%s&val=%s' % (quale, val)
    dati = api('/api/titoli?%s&per=%d&page=%d' % (richiesta, PER_PAGINA, pagina))
    itemlist = [makeItem(item, t.get('href'), t.get('title'), t.get('serie'), t.get('anno'), t.get('poster'),
                         t.get('trama'))
                for t in dati.get('items') or [] if t.get('href') and t.get('title')]
    support.tmdb.set_infoLabels_itemlist(itemlist, seekTmdb=True)
    support.check_trakt(itemlist)
    senza_durata()
    if dati.get('ancora') and not item.newest:
        itemlist.append(item.clone(title=support.typo(config.get_localized_string(30992), 'color std bold'),
                                   action='peliculas', args=fonte, page=pagina + 1, thumbnail=support.thumb()))
    return itemlist


@support.scrape
def griglia(item):
    # pagine HTML: schede <a class="cv">, le serie hanno "N stagioni" sotto il titolo
    actLike = 'peliculas'
    data = httptools.downloadpage(item.url, headers=headers).data or ''
    data = data.split('<main', 1)[-1].split('</main>', 1)[0]
    sezione = item.args.split(':', 1)[1] if ':' in item.args else ''
    if sezione.isdigit():
        # I piu visti: una sezione per ogni titolo <h2>
        parti = re.split(r'<h2[^>]*>', data)[1:]
        data = parti[int(sezione)] if int(sezione) < len(parti) else ''
    patron = r'<a class="cv" href="(?P<url>[^"]+)" title="(?P<title>[^"]+)"[^>]*>\s*<div class="cv-art">(?:<img src="(?P<thumb>[^"]+)")?' \
             r'.*?<div class="cv-m">(?:(?P<year>\d{4})|[^<]*?(?P<type>stagion))?[^<]*<'
    typeContentDict = {'tvshow': ['stagion']}
    typeActionDict = {'episodios': ['stagion']}
    patronNext = r'<a href="([^"]+)"[^>]*>(?:Successivo|altri titoli)</a>'
    senza_durata()
    return locals()


def search(item, text):
    logger.debug(text)
    try:
        dati = api('/api/ricerca?q=' + support.urlencode({'q': text}).split('=', 1)[1])
        tipo = {'movie': 'movie', 'tvshow': 'tv'}.get(item.contentType)
        itemlist = [makeItem(item, r.get('url'), r.get('titolo'), r.get('tipo') == 'tv', r.get('anno'),
                             (r.get('poster') or '').replace('/w92/', '/w342/'))
                    for r in dati.get('righe') or []
                    if r.get('url') and r.get('titolo') and (not tipo or r.get('tipo') == tipo)]
        support.tmdb.set_infoLabels_itemlist(itemlist, seekTmdb=True)
        support.check_trakt(itemlist)
        senza_durata()
        return itemlist
    except Exception:
        import sys
        for line in sys.exc_info():
            logger.error('%s' % line)
        return []


def newest(categoria):
    logger.debug(categoria)
    item = Item(channel='altadefinizione01', newest=True,
                contentType='movie' if categoria == 'peliculas' else 'tvshow')
    try:
        return peliculas(item)
    except Exception:
        import sys
        for line in sys.exc_info():
            logger.error('%s' % line)
        return []


def genres(item):
    # l'elenco dei generi e' nel menu della home
    data = httptools.downloadpage(host + '/', headers=headers).data or ''
    trovati = []
    for slug, nome in re.findall(r'href="/genere/([a-z0-9-]+)"[^>]*>([^<]+)<', data):
        if 'vedi tutti' in nome.lower():
            continue  # "Vedi tutti" delle sezioni della home
        if (slug, nome) not in trovati:
            trovati.append((slug, nome))
    itemlist = [item.clone(title=support.typo(support.cleantitle(nome), 'bold'), action='peliculas',
                           args='genre:' + slug, page=1)
                for slug, nome in sorted(trovati, key=lambda g: g[1])]
    return support.thumb(itemlist, genre=True)


def years(item):
    return [item.clone(title=support.typo(str(anno), 'bold'), action='peliculas', args='jahr:%d' % anno, page=1)
            for anno in range(datetime.date.today().year, PRIMO_ANNO - 1, -1)]


def sezioni(item):
    # I piu visti: tendenze di oggi, della settimana, del mese, i piu amati di sempre
    data = httptools.downloadpage(item.url, headers=headers).data or ''
    data = data.split('<main', 1)[-1].split('</main>', 1)[0]
    itemlist = []
    for n, nome in enumerate(re.findall(r'<h2[^>]*>(.*?)</h2>', data, re.S)):
        nome = support.cleantitle(re.sub(r'<[^>]+>', '', nome))
        itemlist.append(item.clone(title=support.typo(nome, 'bold'), action='peliculas', args='pagina:%d' % n,
                                   thumbnail=support.thumb('top_rated' if 'amati' in nome.lower() else 'popular')))
    return itemlist


def lettere(item):
    # Lista film A/Z: una voce per ogni lettera del catalogo del sito
    data = httptools.downloadpage(host + '/catalogo/a', headers=headers).data or ''
    itemlist = []
    for url, nome in re.findall(r'href="(/catalogo/[^"?]+)"[^>]*>([^<]+)<', data):
        if not any(it.url == host + url for it in itemlist):
            itemlist.append(item.clone(title=support.typo(nome.strip(), 'bold'), action='peliculas', url=host + url,
                                       args='pagina', thumbnail=support.thumb('az')))
    return itemlist


def esplora(item):
    # ordinamenti di Esplora; item.args e' il filtro del sito: movie (solo film) o tv (solo serie TV)
    tipo = 'tv' if item.args == 'tv' else 'movie'
    return [item.clone(title=support.typo(nome, 'bold'), action='peliculas', args='discover:%s&t=%s' % (filtro, tipo),
                       contentType='tvshow' if tipo == 'tv' else 'movie', page=1, thumbnail=support.thumb(icona))
            for nome, filtro, icona in ESPLORA]


# ------------------------------ serie ------------------------------

def episodios(item):
    logger.debug()
    testo = pagina_titolo(item.url)
    vdx = _RE_VDX.search(testo)
    vix = _RE_VIX_TV.search(testo)
    titolo = item.contentSerieName or item.fulltitle
    itemlist = []
    vdx = vdx.group(1) if vdx else ''
    elenco = [(s, e, None) for s, episodi in stagioni(testo) for e in episodi]
    if not elenco and vdx:
        # elenco da AltadefinizioneX: nessuna richiesta a vidxgo, che dopo poche aperture smette di dare i video
        from core import elenco_adx
        elenco = elenco_adx.episodi(titolo, vdx.rstrip('/').rsplit('/', 1)[-1])
    if not elenco:
        # niente elenco di VixSrc: episodi dal menu del player vidxgo del sito
        vgl = _RE_VGL.search(testo) or _RE_MID.search(testo)
        if vgl:
            elenco, base = episodi_vgl(vgl.group(1))
            vdx = vdx or base
    for stagione, episodio, dati in elenco:
        ep = item.clone(action='findvideos',
                        contentType='episode',
                        title=support.typo('%dx%02d' % (stagione, episodio), 'bold'),
                        contentSerieName=titolo,
                        contentSeason=stagione,
                        contentEpisodeNumber=episodio,
                        season=stagione,
                        episode=episodio,
                        vdx=vdx,
                        vix=vix.group(1) if vix else '')
        if dati:
            if dati.get('nome'):
                ep.title = support.typo('%dx%02d - %s' % (stagione, episodio, dati['nome']), 'bold')
            if dati.get('trama'):
                ep.infoLabels['plot'] = dati['trama']
            if dati.get('immagine'):
                ep.thumbnail = dati['immagine']
        itemlist.append(ep)
    if not itemlist:
        logger.error('altadefinizione01: stagioni non trovate in ' + item.url)
    elif not item.solo_elenco and not support.stackCheck(['add_tvshow', 'get_newest']):
        # il sito non ha i nomi degli episodi: si chiedono sempre a TMDB (nome, trama, immagine)
        support.tmdb.set_infoLabels_itemlist(itemlist, seekTmdb=True)
        for ep in itemlist:
            # TMDB mette l'immagine dell'episodio in poster_path, che platformtools passa a Kodi come 'path':
            # Kodi aprirebbe l'immagine invece dell'episodio. L'immagine resta come copertina
            if ep.infoLabels.get('poster_path'):
                ep.thumbnail = ep.thumbnail or ep.infoLabels['poster_path']
                del ep.infoLabels['poster_path']
            nome = ep.infoLabels.get('title')
            if nome and nome != titolo:
                ep.title = support.typo('%dx%02d - %s' % (ep.contentSeason, ep.contentEpisodeNumber, nome), 'bold')
    support.check_trakt(itemlist)
    senza_durata()
    support.videolibrary(itemlist, item)
    return itemlist


def stagioni(testo):
    # [[1, [1, 2, ...]], [2, [...]]] dall'oggetto "alt" del player
    inizio = testo.find('"stagioni":')
    if inizio < 0:
        return []
    try:
        return json.JSONDecoder().raw_decode(testo[inizio + len('"stagioni":'):])[0] or []
    except Exception:
        return []


def _inizio_player(url):
    # Il server vidxgo manda la pagina del player molto lentamente (Dragon Ball: 340 KB in 24 s), ma l'elenco
    # degli episodi sta nella prima parte e dopo ci sono solo script: si legge a pezzi fino alla fine dell'elenco
    try:
        from lib import requests
        from core import resolverdns
        # stessa connessione di httptools (DNS e cifrari di S4Me): con quella di requests vidxgo risponde 403
        sessione = requests.session()
        sessione.mount('https://', resolverdns.CipherSuiteAdapter(domain=support.urlparse.urlparse(url).netloc,
                                                                  override_dns=config.get_setting('resolver_dns'),
                                                                  ssl_ciphers=resolverdns.CIPHERS))
        intestazioni = dict(httptools.default_headers)
        intestazioni.update({'Referer': host + '/', 'Accept-Encoding': 'identity',
                             'Sec-Fetch-Dest': 'iframe', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'cross-site',
                             'Upgrade-Insecure-Requests': '1'})
        testo = ''
        with sessione.get(url, headers=intestazioni, stream=True, timeout=20) as r:
            if r.status_code != 200:
                logger.info('altadefinizione01: player vidxgo, risposta %d' % r.status_code)
                return ''
            for pezzo in r.iter_content(16384):
                testo += pezzo.decode('utf-8', 'replace')
                ultimo = testo.rfind('class="ep-item')
                if ultimo > 0 and '<script' in testo[ultimo:]:
                    break
        return testo
    except Exception as e:
        logger.info('altadefinizione01: lettura a pezzi del player non riuscita: %s' % e)
        return ''


def episodi_vgl(media_id):
    # Il player vidxgo elenca le stagioni e gli episodi della stagione aperta: si apre la stagione 1,
    # poi le altre in parallelo. Ritorna ([(stagione, episodio, dati)], indirizzo vidxgo della serie)
    from concurrent.futures import ThreadPoolExecutor
    from servers import vidxgo

    def player(stagione):
        url = api('/api/player?m=%s&s=%d&e=1' % (media_id, stagione)).get('url')
        if not url:
            return ''
        if not re.search(r'/\d+/\d+/?$', url):
            # l'API ora risponde con il player della serie senza stagione: si apre la stagione chiesta
            url = url.rstrip('/') + '/%d/1' % stagione
        pagina = _inizio_player(url)
        if pagina:
            return pagina
        # stesse intestazioni del player aperto nella pagina del sito (iframe), come fa il server vidxgo
        risposta = vidxgo._leggi_pagina(url, host + '/', timeout=30)
        if risposta.code != 200:
            logger.info('altadefinizione01: player vidxgo stagione %d, risposta %s' % (stagione, str(risposta.code)[-80:]))
        return risposta.data or ''

    prima = player(1)
    numeri = sorted(set(int(n) for n in _RE_VGL_STAGIONE.findall(prima))) or [1]
    pagine = {1: prima}
    altre = [n for n in numeri if n != 1]
    if altre:
        with ThreadPoolExecutor(max_workers=min(8, len(altre))) as pool:
            for n, pagina in zip(altre, pool.map(player, altre)):
                pagine[n] = pagina
    elenco, base, visti = [], '', set()
    for n in numeri:
        for codice, stagione, episodio, blocco in _RE_VGL_EPISODIO.findall(pagine.get(n) or ''):
            chiave = (int(stagione), int(episodio))
            if chiave in visti:
                continue
            visti.add(chiave)
            base = base or 'https://v.vidxgo.co/' + codice
            nome = re.search(r'class="ep-name">(.*?)</div>', blocco, re.S)
            trama = re.search(r'class="ep-plot">(.*?)</div>', blocco, re.S)
            immagine = re.search(r'class="ep-thumb" src="([^"]+)"', blocco)
            elenco.append(chiave + ({'nome': support.scrapertools.unescape(nome.group(1).strip()) if nome else '',
                                     'trama': support.scrapertools.unescape(trama.group(1).strip()) if trama else '',
                                     'immagine': immagine.group(1) if immagine else ''},))
    if not elenco:
        logger.error('altadefinizione01: nessun episodio nel player vidxgo (media %s)' % media_id)
    return sorted(elenco, key=lambda x: (x[0], x[1])), base


# ------------------------------ video ------------------------------

def findvideos(item):
    logger.debug()
    # UpNext: avvio senza finestre se la richiesta arriva da UpNext, e segnale per l'episodio successivo
    from platformcode import upnext
    upnext.da_upnext(item)
    upnext.avvia(item)
    vdx = item.vdx
    vix = item.vix
    if not (vdx or vix) and item.url:
        testo = pagina_titolo(item.url)
        trovato = _RE_VDX.search(testo)
        vdx = trovato.group(1) if trovato else ''
        trovato = _RE_VIX_TV.search(testo) if item.contentType == 'episode' else _RE_VIX_FILM.search(testo)
        vix = trovato.group(1) if trovato else ''
    if not vix and item.infoLabels.get('tmdb_id'):
        vix = 'https://vixsrc.to/%s/%s' % ('tv' if item.contentType == 'episode' else 'movie',
                                           item.infoLabels['tmdb_id'])
    if not vdx and item.infoLabels.get('imdb_id'):
        vdx = 'https://v.vidxgo.co/' + item.infoLabels['imdb_id'].replace('tt', '')
    url = []
    if item.contentType == 'episode':
        parte = '/%s/%s' % (item.contentSeason, item.contentEpisodeNumber)
        if vdx:
            url.append(vdx + parte)
        if vix:
            url.append(vix + parte)
    else:
        url = [u for u in (vdx, vix) if u]
    return support.server(item, data=' ' + ' '.join(url) + ' ')


# ------------------------------ supporto ------------------------------

def api(percorso):
    try:
        return json.loads(httptools.downloadpage(host + percorso, headers=headers).data or '{}')
    except Exception:
        logger.error('altadefinizione01: risposta non valida da ' + percorso)
        return {}


def pagina_titolo(url):
    # pagina del titolo piu' il testo dei dati Next.js (i pezzi passati a self.__next_f.push).
    # Il player (vidxgo, stagioni ed episodi) sta nella pagina "<titolo>/watch": si legge anche quella
    data = httptools.downloadpage(url, headers=headers).data or ''
    guarda = url.rstrip('/') + '/watch'
    if '"src":"vgl:' not in data and 'href="%s"' % guarda.replace(host, '') in data:
        data += httptools.downloadpage(guarda, headers=headers).data or ''
    testo = []
    for pezzo in _RE_CHUNK.findall(data):
        try:
            testo.append(json.loads('"' + pezzo + '"'))
        except Exception:
            pass
    return data + ''.join(testo)


def makeItem(item, url, titolo, serie, anno='', poster='', trama=''):
    titolo = support.cleantitle(titolo)
    info = {}
    tmdb_id = _RE_TMDB.search(url or '')
    if tmdb_id:
        info['tmdb_id'] = tmdb_id.group(1)
    if anno:
        info['year'] = str(anno)
    if trama:
        info['plot'] = trama
    it = Item(channel=item.channel,
              url=host + url if url.startswith('/') else url,
              title=support.typo(titolo, 'bold'),
              fulltitle=titolo,
              show=titolo,
              thumbnail=poster,
              infoLabels=info)
    if serie:
        it.action = 'episodios'
        it.contentType = 'tvshow'
        it.contentSerieName = titolo
    else:
        it.action = 'findvideos'
        it.contentType = 'movie'
        it.contentTitle = titolo
    return it


def senza_durata():
    # come nel canale tmdb: senza un metodo di ordinamento Kodi mostra la durata a destra di ogni riga (maschera %D).
    # Si indica un ordinamento 'non ordinato' con la seconda etichetta vuota
    try:
        import sys
        import xbmcplugin
        xbmcplugin.addSortMethod(int(sys.argv[1]), xbmcplugin.SORT_METHOD_UNSORTED, '%L', ' ')
    except Exception:
        logger.error('altadefinizione01: metodo di ordinamento non impostato')


def ridisegno(item):
    # chiamata dal launcher quando ridisegna una lista salvata dopo una visione
    if item.action in ('peliculas', 'search', 'episodios'):
        senza_durata()
