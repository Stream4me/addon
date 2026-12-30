# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per The Pirate Bay
# ------------------------------------------------------------
# Il sito si legge dalla sua API, che risponde in JSON: niente support.scrape, l'elenco si costruisce qui.
# Limiti dell'API: 100 risultati per ricerca, senza altre pagine. Le pagine ci sono solo per "user:nome" e "category:n"
# Per Film e Serie TV si chiedono i 100 di ogni categoria e le pagine si fanno qui

import re
import sys
from datetime import datetime

if sys.version_info[0] >= 3:
    from concurrent import futures
else:
    from concurrent_py2 import futures

from core import httptools, jsontools, support, tmdb
from platformcode import config, logger

host = 'https://apibay.org'

FILM = ['201', '202', '207', '209', '210', '211']
SERIE = ['205', '208', '212']
ALTRI_VIDEO = ['299']
# le categorie del sito per qualita: film, serie
QUALITA = {'4k': (['211'], ['212']), 'hd': (['207'], ['208']), 'dvd': (['202'], [])}
PER_PAGINA = 50

# l'API da' solo l'hash: senza tracker il client torrent non trova da chi scaricare e il link magnet scade
TRACKER = ['udp://tracker.opentrackr.org:1337/announce', 'udp://open.demonii.com:1337/announce', 'udp://open.stealth.si:80/announce',
           'udp://tracker.torrent.eu.org:451/announce', 'udp://exodus.desync.com:6969/announce', 'udp://tracker.qu.ax:6969/announce',
           'udp://explodie.org:6969/announce', 'udp://tracker.dler.org:6969/announce']

# "ita" vale ovunque nel nome, "italian" solo dopo l'inizio dei dati tecnici: The Italian Job non e' in italiano
_ITA = re.compile(r'(?<![a-z])ita(?![a-z])', re.I)
_ITALIAN = re.compile(r'(?<![a-z])italian[oa]?(?![a-z)])', re.I)
_ITALIAN_FINE = re.compile(r'[\s._-]italian[oa]?[\s._\[(-]*$', re.I)
_SUB = re.compile(r'(?<![a-z])(?:soft|hard)?sub(?:s|bed|titles?|titoli|titolato)?(?=[^a-z]|ita|$)', re.I)
_AUDIO_ITA = re.compile(r'audio[\s._:-]*ita', re.I)

_ANNO = re.compile(r'(?<=.)[\s._(\[-]+((?:19|20)\d\d)(?![\dpix])(?!\W*remaster)', re.I)
_TECNICI = re.compile(r'(?<=.)(?:[\s._(-]+(?:\d{3,4}[pi]|4k|(?:bd|br|dvd|web|hd|uhd|hdtv)-?(?:rip|mux|dl)|blu-?ray|remux|dvd\d?|webrip|web|hdtv|'
                      r'[xh][\s.]?26[45]|hevc|xvid|divx|ita|multi|sub)(?![a-z])|\s*\[)', re.I)
_EPISODIO = [re.compile(r'(?<![a-z0-9])s(\d{1,3})(?:[\s._-]?ep?\.?\s?(\d{1,3})([\s._]*(?:-[\s._]*e?|e)\d{1,3}(?![\dpi]))?)?(?:v\d)?(?![a-z0-9])', re.I),
             re.compile(r'(?<![a-z0-9])(\d{1,2})x(?!26[45])(\d{2,3})(-\d{1,3}(?![\dpi]))?(?![a-z0-9])', re.I),
             re.compile(r'(?<![a-z0-9])(?:season|stagione)[\s._]*(\d{1,2})()()(?!\d)', re.I),
             re.compile(r'(?<=[\s._])(\d{1,2})[a\xaa\xb0]?[\s._]+stagione()()(?=[\s._]+complet)', re.I)]
_STAGIONI = re.compile(r'[\s._]*-[\s._]*s?(?:\d{1,2}-)*(\d{1,2})(?![\dpi])', re.I)
_EPISODI = re.compile(r'(?<![a-z0-9])(?:ep|episodi|episodio|stagioni|seasons)[\s._]*\d', re.I)
# [Gruppo] Titolo - 06 [1080p], [Gruppo] Titolo 1071 FHD: numerazione dei fansub
_FANSUB = re.compile(r'^\s*\[[^\]]+\].*?[\w)!?][\s_]*([\s_]-[\s_]*\d{2,4}(?:\s*[~-]\s*\d{2,4})?|[\s_]\d{2,3}\s*[~-]\s*\d{2,4}|[\s_](?!(?:19|20)\d\d)\d{3,4})(?:v\d)?(?:[\s_]*\+[^\[(]*)?(?=(?:[\s_]+f?hd)?[\s_]*(?:[\[(]|$))', re.I)
_EPISODIO_SOLO = re.compile(r'(?<![a-z0-9])ep(?:isodi[oi])?[\s._]*(\d{1,4}(?:\s*[~-]\s*\d{1,4})?)(?!\d)', re.I)
_STAGIONE_INGLESE = re.compile(r'[\s._-]+(\d)(?:st|nd|rd|th)[\s._]season$', re.I)
_PIU_STAGIONI = re.compile(r'(?<![a-z0-9])(?:stagioni|seasons)[\s._]*(\d{1,2})[\s._]*-[\s._]*(?:\d{1,2}-)*(\d{1,2})(?!\d)', re.I)
# Titolo Serie Completa + OAV - Tutti i Torrent: da qui in poi non e' piu il titolo
_COMPLETA = re.compile(r'(?<=[\w)!?\]])[\s._(\[+-]+(?:(?:mini)?serie[\s._]+completa|stagion[ei][\s._]+complet[ae]|complete[\s._]+(?:mini[\s._-]?)?(?:series?|seasons?)|'
                       r'complete[\s._]+\d{1,3}[\s._]*-[\s._]*\d{2,4}|tutti[\s._]+i[\s._]+torrent|all[\s._]+torrent)(?![a-z\d])', re.I)
_PRIMA_PARTE = re.compile(r'\s+-\s+|-(?=[A-Z][a-z\']+\s)|\s+(?:vol\s*)?\d{2,3}$')
_RACCOLTA_FILM = re.compile(r'(?<![a-z])(?:film|movies?|saga)(?![a-z])', re.I)
_PIU_FILM = re.compile(r'\+[\s._]*(?:movies?|films?)(?![a-z])', re.I)
# siti che mettono il loro indirizzo davanti al nome
_SITO = re.compile(r'^\s*(?:\[\s*)?www[.\s][\w-]+[.\s][a-z]{2,10}(?:\s*\])?[\s_]*-+[\s_]*(?=\S)', re.I)

# parole che non fanno parte del titolo, quando restano in fondo (spesso le mettono prima dell'anno)
_CODA = re.compile(r'[\s._(\[-]+(?:proper|repack|imax|hq|sd|limited|internal|3d|hdr(?:10)?|dual[\s._]audio|bd\d{0,2}|hd(?:rip|cam|ts)?|cam|ts|italian[oa]?|eng|english|esp|spa|fix|completa?|complete|stagion[ei]|\+[\s._]*(?:oad|ova|oav|special)s?)[\s)\]]*$', re.I)
_QUALITA = [(r'(?:bd|uhd)?[\s._-]?remux', 'Remux'), (r'web-?dl', 'WEB-DL'), (r'web-?(?:rip|mux)|dl-?mux', 'WEBRip'), (r'blu-?ray|b[dr]-?(?:rip|mux)|bd\d{0,2}', 'BluRay'), (r'dvd-?rip|dvd\d?|\dxdvd\d?', 'DVDRip'),
            (r'hdtv(?:rip|mux)?', 'HDTV'), (r'(?:hd)?cam(?:rip)?|hc|hd-?ts|telesync', 'CAM'), (r'web', 'WEB')]
_QUALITA = [(re.compile(r'(?<![a-z0-9])(?:%s)(?![a-z0-9])' % p, re.I), n) for p, n in _QUALITA]
_RISOLUZIONE = re.compile(r'(?<!\d)(2160|1080|720|576|480)[pi](?![a-z0-9])|(?<![a-z0-9])(4k)(?![a-z0-9])', re.I)
_HDR = re.compile(r'(?<![a-z0-9])(?:hdr(?:10)?(?:\+|plus)?|dv|dolby[\s._]?vision)(?![a-z0-9])', re.I)


@support.menu
def mainlist(item):
    film = ['', ('Aggiunti di recente', ['', 'peliculas', 'recenti']),
            ('4K', ['', 'peliculas', '4k']),
            ('HD', ['', 'peliculas', 'hd']),
            ('DVD', ['', 'peliculas', 'dvd'])]
    tvshow = ['', ('Aggiunti di recente', ['', 'peliculas', 'recenti']),
              ('4K', ['', 'peliculas', '4k']),
              ('HD', ['', 'peliculas', 'hd'])]
    search = ''
    return locals()


def search(item, text):
    logger.info('text=' + text)
    item.args = 'search'
    item.search = text
    try:
        return peliculas(item)
    except:
        for line in sys.exc_info():
            logger.error(line)
        return []


def peliculas(item):
    page = item.page or 0
    solo_ita = config.get_setting('soloIta', channel=item.channel, default=True) and not item.tutte_le_lingue
    utente = item.args == 'search' and item.search.strip().lower().startswith('user:')
    categorie = FILM if item.contentType == 'movie' else SERIE if item.contentType == 'tvshow' else FILM + SERIE + ALTRI_VIDEO
    if str(item.args) in QUALITA: categorie = QUALITA[item.args][0 if item.contentType == 'movie' else 1]
    pagine = False       # ricerca con le pagine dell'API
    locali = False       # pagine fatte qui

    if utente:
        # tutto quello che ha caricato un utente, in ogni lingua
        solo_ita = False
        pagine = item.search.strip()
        torrents = _cerca('%s:%s' % (pagine, page))
    elif item.args == 'search':
        # "ita" non trova i nomi che hanno solo "italian"
        torrents = _cerca(item.search + ' ita', categorie) + _cerca(item.search + ' italian', categorie) if solo_ita else _cerca(item.search, categorie)
    elif solo_ita:
        locali = True
        torrents = _per_categoria(categorie, lambda c: _cerca('ita', [c]))
    elif item.args == 'recenti':
        pagine = 'category:' + ('207' if item.contentType == 'movie' else '208')
        torrents = _cerca('%s:%s' % (pagine, page))
    else:
        locali = True
        torrents = _per_categoria(categorie, lambda c: _api('/precompiled/data_top100_%s.json' % c))

    visti = set()
    scelti = []
    for torrent in torrents:
        if torrent['info_hash'] in visti or str(torrent['category']) not in categorie:
            continue
        visti.add(torrent['info_hash'])
        lang = _lingua(torrent['name'])
        if solo_ita and not lang:
            continue
        scelti.append((torrent, lang))

    if item.args == 'recenti':
        scelti.sort(key=lambda t: int(t[0].get('added') or 0), reverse=True)
    else:
        # prima quelli con l'audio italiano, poi i sottotitolati se si cerca solo in italiano
        scelti.sort(key=lambda t: (solo_ita and t[1] != 'ITA', -int(t[0].get('seeders') or 0)))

    altri = False
    if locali:
        altri = len(scelti) > (page + 1) * PER_PAGINA
        scelti = scelti[page * PER_PAGINA:(page + 1) * PER_PAGINA]

    itemlist = [_elemento(item, torrent, lang) for torrent, lang in scelti]
    _tmdb(itemlist)

    for it in itemlist:
        _locandina(it)
        # il nome completo del torrent resta leggibile nella trama
        it.plot = it.nome_torrent + ('\n\n' + it.plot if it.plot else '')

    if altri or (pagine and _cerca('%s:%s' % (pagine, page + 1))):
        support.nextPage(itemlist, item, function_or_level='peliculas').page = page + 1

    if not itemlist and solo_ita and item.args == 'search' and not support.stackCheck(['get_channel_results']):
        itemlist.append(item.clone(title=support.typo(config.get_localized_string(60432) % ('ITA', ''), 'bold'), action='peliculas', tutte_le_lingue=True))

    return itemlist


def _tmdb(itemlist):
    tmdb.set_infoLabels_itemlist(itemlist, seekTmdb=True)
    # il codice IMDb del torrent a volte non c'e' su TMDB: si riprova con il titolo
    senza = [it for it in itemlist if it.infoLabels.get('imdb_id') and not it.infoLabels.get('tmdb_id')]
    for it in senza: del it.infoLabels['imdb_id']
    if senza: tmdb.set_infoLabels_itemlist(senza, seekTmdb=True)
    _riprova(itemlist)


def _locandina(it):
    # tra i torrent un episodio si mostra con la locandina della serie, non con la foto della scena
    if it.contentType == 'episode' and it.infoLabels.get('thumbnail'): it.thumbnail = it.infoLabels['thumbnail']
    # platformtools passa poster_path a Kodi come 'path': per episodi e stagioni sarebbe l'immagine al posto del torrent
    if it.infoLabels.get('poster_path'): del it.infoLabels['poster_path']


def _riprova(itemlist):
    # Titolo italiano - Titolo originale, Titolo vol 03: chi non si trova si cerca con la prima parte.
    # Un film vale solo se l'anno e' quello
    prove = []
    for it in itemlist:
        parti = _PRIMA_PARTE.split(it.fulltitle, maxsplit=1)
        if it.infoLabels.get('tmdb_id') or len(parti) < 2 or len(parti[0]) < 4: continue
        film = it.contentType == 'movie'
        anno = str(it.infoLabels.get('year') or '')
        if film and not anno: continue
        prova = it.clone(fulltitle=parti[0])
        if film: prova.contentTitle = parti[0]
        else: prova.contentSerieName = parti[0]
        prove.append((it, prova, anno if film else ''))
    if prove: tmdb.set_infoLabels_itemlist([p[1] for p in prove], seekTmdb=True)
    for it, prova, anno in prove:
        if prova.infoLabels.get('tmdb_id') and (not anno or str(prova.infoLabels.get('year')) == anno):
            it.infoLabels = prova.infoLabels
            it.thumbnail = prova.thumbnail
            it.fanart = prova.fanart


def _per_categoria(categorie, funzione):
    with futures.ThreadPoolExecutor(max_workers=3) as executor:
        return [t for elenco in executor.map(funzione, categorie) for t in elenco]


def _cerca(testo, categorie=None):
    params = {'q': testo}
    if categorie: params['cat'] = ','.join(categorie)
    return _api('/q.php?' + support.urlencode(params))


def _api(percorso):
    torrents = jsontools.load(httptools.downloadpage(host + percorso).data)
    if not isinstance(torrents, list):
        logger.error('risposta non valida: ' + percorso)
        return []
    # senza risultati l'API risponde con una voce finta con id 0
    return [t for t in torrents if str(t.get('id')) != '0' and t.get('name') and t.get('info_hash')]


def _lingua(nome):
    tecnici = [m.start() for m in (_ANNO.search(nome), _TECNICI.search(nome)) if m] + [m.start() for m in (p.search(nome) for p in _EPISODIO) if m]
    inizio = min(tecnici) if tecnici else len(nome)
    senza_anno = tecnici and not _ANNO.search(nome)      # Ghost.Italian.DvdRip

    def italiano(da, a):
        return _ITA.search(nome[da:a]) or _ITALIAN.search(nome[max(da, inizio):a]) or (senza_anno and _ITALIAN_FINE.search(nome[da:min(a, inizio)]))

    sub = _SUB.search(nome, inizio)
    fine = sub.start() if sub else len(nome)
    if italiano(0, fine) or _AUDIO_ITA.search(nome):
        return 'ITA'
    return 'Sub-ITA' if sub and (italiano(fine, len(nome)) or re.match(r'\w*?ita(?![a-z])', nome[fine:], re.I)) else ''


def _titolo(nome):
    # titolo, anno, stagione ed episodio dal nome del torrent. guessit su 100 nomi e' troppo lento per i dispositivi piccoli
    fansub = _FANSUB.match(re.sub(r'\.(?:avi|mkv|mp4|iso|ts)$', '', nome, flags=re.I))
    nome = re.sub(r'^\s*\[[^\]]*\]\s*(?=\S)', '', re.sub(r'\.(?:avi|mkv|mp4|iso|ts)$', '', nome, flags=re.I))
    tagli = [m.start() for m in (_TECNICI.search(nome), _EPISODI.search(nome)) if m]
    if fansub: tagli.append(nome.find(fansub.group(1)))
    stagione = episodio = 0
    numero = ''         # come si mostra: 1x02, 1x02-05, Stagione 1, Stagione 1-3
    trovati = sorted((m for m in (p.search(nome) for p in _EPISODIO) if m), key=lambda m: m.start())
    if trovati:
        m = trovati[0]
        tagli.append(m.start())
        stagione = int(m.group(1))
        altre = _STAGIONI.match(nome, m.end()) if not m.group(2) and not fansub else None
        if m.group(3):
            # piu episodi insieme: vale come stagione
            numero = '%dx%02d-%s' % (stagione, int(m.group(2)), re.search(r'\d+$', m.group(3)).group(0).zfill(2))
        elif m.group(2):
            episodio = int(m.group(2))
            numero = '%dx%02d' % (stagione, episodio)
        elif altre:
            # piu stagioni insieme: vale come serie
            numero = '%s %d-%d' % (config.get_localized_string(30140), stagione, int(altre.group(1)))
            stagione = 0
        else:
            numero = config.get_localized_string(60027) % stagione

    # numerazione senza stagione: One Piece - 1121. Con la stagione: Titolo S2 - 05
    solo = fansub.group(1) if fansub else ''
    if not solo and not numero and _EPISODIO_SOLO.search(nome): solo = _EPISODIO_SOLO.search(nome).group(1)
    solo = re.sub(r'\s*[~-]\s*', '-', solo.strip(' -_'))
    if solo and stagione and not episodio and '-' not in solo:
        episodio = int(solo)
        numero = '%dx%02d' % (stagione, episodio)
    elif solo and not numero:
        numero = solo

    completa = _COMPLETA.search(nome)
    if completa: tagli.append(completa.start())
    # Serie + Movies e' una serie, Saga completa Film no
    completa = completa and not _RACCOLTA_FILM.search(_PIU_FILM.sub('', nome))
    piu_stagioni = _PIU_STAGIONI.search(nome)
    if piu_stagioni and not numero:
        numero = '%s %d-%d' % (config.get_localized_string(30140), int(piu_stagioni.group(1)), int(piu_stagioni.group(2)))
    elif completa and not numero and not _EPISODI.search(nome):
        numero = 'Serie completa'

    anno = ''
    limite = min([t for t in tagli if t > 0] or [len(nome)])
    anni = [m for m in _ANNO.finditer(nome) if int(m.group(1)) <= datetime.now().year + 1]
    # (1999-2023): vale il primo
    anni = [m for m in anni if not (m.group(0).startswith('-') and re.search(r'(?:19|20)\d\d$', nome[:m.start()]))]
    # con piu numeri (Wonder Woman 1984 2020) l'anno e' l'ultimo prima dei dati tecnici
    prima = [m for m in anni if m.start() <= limite]
    # nelle serie l'anno dopo la stagione e' quello della stagione, TMDB vuole quello della serie
    if prima or (anni and not trovati):
        m = prima[-1] if prima else anni[0]
        dopo = [a for a in anni if 0 < a.start() - m.end() <= 12]
        if dopo and not trovati and nome[m.end():m.end() + 1] not in (')', ']'):
            m = dopo[0]     # Wonder Woman 1984 ITA 2020: un tag tra il titolo e l'anno
            tagli = [t for t in tagli if t > prima[-1].start()] if prima else tagli
        anno = m.group(1)
        tagli.append(m.start())

    taglio = min([t for t in tagli if t > 0] or [len(nome)])
    titolo = re.sub(r'\s+', ' ', re.sub(r'[._]', ' ', nome[:taglio])).strip(' -[(,')
    while _CODA.search(titolo) and _CODA.sub('', titolo).strip():
        titolo = _CODA.sub('', titolo).strip(' -[(,')
    if titolo.count('(') != titolo.count(')'):
        titolo = titolo.strip('()') if titolo.count('(') < titolo.count(')') else titolo + ')'
    if fansub: titolo = re.sub(r'\s*\(TV\)$', '', titolo)
    inglese = _STAGIONE_INGLESE.search(titolo)
    if inglese and not stagione:
        titolo = titolo[:inglese.start()]
        stagione = int(inglese.group(1))
        episodio = int(solo) if solo.isdigit() else 0
        numero = '%dx%s' % (stagione, solo) if solo else config.get_localized_string(60027) % stagione
    return titolo or nome, anno, stagione, episodio, numero, bool(trovati or fansub or stagione or completa or piu_stagioni or _EPISODI.search(nome))


def _qualita(nome):
    fonte = [n for p, n in _QUALITA if p.search(nome)][:1]
    m = _RISOLUZIONE.search(nome)
    if m: fonte.append(m.group(1) + 'p' if m.group(1) else '2160p')
    if _HDR.search(nome): fonte.append('HDR')
    return ' '.join(fonte)


def _elemento(item, torrent, lang):
    nome = _SITO.sub('', support.cleantitle(_accenti(torrent['name'])))
    titolo, anno, stagione, episodio, numero, serie = _titolo(nome)
    titolo, edizioni = support.sceneTitleEdition(titolo, {'title': titolo})
    qualita = _qualita(nome)
    seeds = int(torrent.get('seeders') or 0)
    size = _dimensione(int(torrent.get('size') or 0))

    # stesso formato di support.scrape con sceneTitle. Una raccolta senza stagione resta col nome intero: dice quali episodi ha
    if numero: title = titolo + ' - ' + numero
    elif serie: title = nome
    else: title = titolo + (' (%s)' % anno if anno else '')
    title = support.typo(title, 'bold')
    # lo stato del torrent subito dopo il titolo, cosi il colore si vede senza scorrere la riga
    title += _seeds(seeds)
    if edizioni: title += support.typo(', '.join(edizioni), '_ [] color std')
    if lang: title += support.typo(lang, '_ [] color std')
    if qualita: title += support.typo(qualita, '_ [] color std')
    title += support.typo(size, '_ [] color std')

    it = item.clone(title=title,
                    url='magnet:?xt=urn:btih:%s&%s' % (torrent['info_hash'], support.urlencode([('dn', torrent['name'])] + [('tr', t) for t in TRACKER])),
                    action='findvideos',
                    fulltitle=titolo,
                    show=titolo,
                    contentLanguage=lang,
                    quality=qualita,
                    nome_torrent=nome,
                    seeders=seeds,
                    size=size,
                    added=int(torrent.get('added') or 0),
                    infoLabels={'year': anno})

    if serie or str(torrent['category']) in SERIE:
        it.contentType = 'episode' if episodio else 'season' if stagione else 'tvshow'
        it.contentSerieName = re.sub(r'(?<=\w)\s*\([^)]{4,}\)$', '', titolo)      # Sorelle (Sisters)
        if stagione: it.contentSeason = stagione
        elif episodio: it.contentSeason = 0       # speciali: S00E13
        if episodio: it.contentEpisodeNumber = episodio
    else:
        it.contentType = 'movie'
        # per TMDB senza la parentesi finale: La voglia matta (The Crazy Urge)
        it.contentTitle = re.sub(r'(?<=\w)\s*\([^)]*\)$', '', titolo)
        if torrent.get('imdb'): it.infoLabels['imdb_id'] = torrent['imdb']
    return it


def _accenti(nome):
    # nomi caricati con la codifica sbagliata: Lam\xc3\xb9 al posto di Lam\xf9
    if sys.version_info[0] >= 3 and u'\xc3' in nome:
        try: return nome.encode('cp1252').decode('utf-8')
        except UnicodeError: pass
    return nome


def _seeds(seeds):
    colore = 'limegreen' if seeds >= 100 else 'yellow' if seeds >= 50 else 'orange' if seeds >= 10 else 'red'
    return ' [COLOR %s][%s SEEDS][/COLOR]' % (colore, seeds)


def _dimensione(size):
    size = float(size)
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024: return '%.1f %s' % (size, unit)
        size /= 1024
    return '%.1f TB' % size


def findvideos(item):
    return support.server(item, item.url)
