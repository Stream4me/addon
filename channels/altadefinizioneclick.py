# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per Altadefinizione Click
# ------------------------------------------------------------

from core import support
from platformcode import config, logger
import re, html, json, traceback, urllib.parse, time

host = support.config.get_channel_url()
if host and host.endswith('/'):
    host = host[:-1]

EP_CACHE = {}


@support.menu
def mainlist(item):
    logger.debug(item)
    film = ['/film/',
            ('Generi', ['/film/', 'genres', 'genres'])]
    tvshow = ['/serie-tv/',
              ('Generi', ['/serie-tv/', 'genres', 'genres'])]
    search = ''
    return locals()


def search(item, texto):
    logger.debug("search: " + texto)
    item.args = 'search'
    f = item.contentType if item.contentType in ['movie', 'tvshow'] else 'all'
    item.url = host + "/archivio?search=" + urllib.parse.quote(texto) + "&f=" + f + "&page=1"
    try:
        return peliculas_genere(item)
    except Exception:
        logger.error("search failed: " + traceback.format_exc())
        return []


def newest(categoria):
    logger.debug(categoria)
    if categoria != 'peliculas':
        return []
    try:
        return peliculas(support.Item(contentType='movie', url=host + '/film/'))
    except Exception:
        logger.error("newest failed: " + traceback.format_exc())
        return []


def _id_imdb(data):
    # l'elenco del sito ha anche l'id IMDb di ogni titolo: con quello la scheda TMDB e' quella giusta pure per i
    # titoli con lo stesso nome e lo stesso anno (Bordertown 2016: una serie crime e una animata)
    testo = ''
    for m in re.finditer(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', data or '', re.S):
        try:
            testo += json.loads('"' + m.group(1) + '"')
        except Exception:
            continue
    ids = dict(re.findall(r'"id":(\d+),"legacyId":[^{}]*?"imdbId":"(tt\d+)"', testo))

    def itemHook(it):
        m = re.search(r'/(\d+)-[^/]*$', it.url)
        if m and ids.get(m.group(1)):
            it.infoLabels['imdb_id'] = ids[m.group(1)]
        return it
    return itemHook


def _tipi(data):
    # nell'indirizzo le serie hanno 'serie-tv', i film il genere
    generi = set(re.findall(r'href="/([^"/]+)/[^"]+-streaming\.html"', data or ''))
    return {'tvshow': ['serie-tv'], 'movie': [g.lower() for g in generi if g != 'serie-tv']}


def _riprova(itemlist):
    # se TMDB non conosce l'id IMDb si cerca con il titolo, come prima
    if support.stackCheck(['add_tvshow', 'get_newest']):
        return itemlist
    senza = [it for it in itemlist if it.infoLabels.get('imdb_id') and not it.infoLabels.get('tmdb_id')]
    for it in senza:
        del it.infoLabels['imdb_id']
    if senza:
        support.tmdb.set_infoLabels_itemlist(senza, seekTmdb=True)
    return itemlist


def genres(item):
    logger.debug("genres called with item.url: %s", item.url)
    itemlist = []

    if '/film/' in item.url:
        tipo = 'film'
    elif '/serie-tv/' in item.url:
        tipo = 'serie-tv'
    else:
        tipo = 'film'

    data = support.httptools.downloadpage(host, cloudscraper=True).data
    if not data:
        return itemlist

    mb = re.search(r'<div class="dropdown-menu[^"]*">(?P<block>.*?)</div>', data, re.S)
    if mb:
        block = mb.group('block')
        patron = r'<a href="/([^"]+)"[^>]*>(?P<title>[^<]+)</a>'
        for url, title in re.findall(patron, block):
            it = item.clone()
            it.cat_id = url.strip('/')
            it.type = tipo
            it.action = 'peliculas_genere'
            it.is_folder = True
            it.title = title.strip()
            itemlist.append(it)
        return itemlist

    logger.error("genres: dropdown-menu non trovato, uso parse generico")
    patron = r'<a href="/([^"]+)"[^>]*>(?P<title>[^<]+)</a>'
    blacklist = ['', 'serie-tv', 'film', 'home', 'contatti', 'login', 'register',
                 'archivio', 'recensioni', 'random', 'cinema', 'prossimamente']
    for url, title in re.findall(patron, data):
        if url in blacklist:
            continue
        it = item.clone()
        it.cat_id = url.strip('/')
        it.type = tipo
        it.action = 'peliculas_genere'
        it.is_folder = True
        it.title = title.strip()
        itemlist.append(it)
    return itemlist


@support.scrape
def peliculas(item):
    logger.debug(item)

    if item.args == 'search':
        url = item.url
    elif '/serie-tv/' in item.url or (hasattr(item, 'contentType') and item.contentType == 'tvshow'):
        url = host + '/serie-tv/'
    else:
        url = host + '/film/'

    data = support.httptools.downloadpage(url, cloudscraper=True).data

    if 'class="mlnew"' in data:
        patron = (r'<tr class="mlnew"[^>]*>\s*<td>\d+</td>\s*<td[^>]*>\s*'
                  r'<a href="(?P<url>/(?P<type>[^"/]+)/[^"]+-streaming\.html)"[^>]*>\s*'
                  r'<img[^>]+src="(?P<thumb>[^"]+)"'
                  r'[\s\S]*?<h2[^>]*>\s*<a href="[^"]+"[^>]*>(?P<title>[^<]+)</a>'
                  r'[\s\S]*?<td class="text-center d-none d-lg-table-cell">(?P<year>\d{4})</td>'
                  r'[\s\S]*?<span class="badge[^"]*">(?P<rating>[0-9.]+)</span>')
    else:
        patron = (r'<a href="(?P<url>/(?P<type>[^"/]+)/[^"]+-streaming\.html)"[^>]*'
                  r'data-title="(?P<title>[^"]+)"[^>]*data-year="(?P<year>\d+)"[^>]*'
                  r'data-imdb="(?P<rating>[^"]+)"[^>]*>\s*<img[^>]+src="(?P<thumb>[^"]+)"')

    action = 'findvideos'
    typeActionDict = {'episodios': ['serie-tv']}
    typeContentDict = _tipi(data)
    itemHook = _id_imdb(data)
    fullItemlistHook = _riprova
    pagination = 12
    debug = False

    return locals()


@support.scrape
def peliculas_genere(item):
    logger.debug("peliculas_genere: %s", item)

    cat = getattr(item, 'cat_id', '').strip('/')
    tipo = getattr(item, 'type', '')

    for t in ('film', 'serie-tv'):
        if cat.endswith('/' + t):
            cat = cat[:-(len(t) + 1)]
            tipo = t
            break

    if cat and ('/' + cat) not in item.url:
        candidates = []
        if tipo in ('film', 'serie-tv'):
            candidates.append(host + '/' + cat + '/' + tipo)
        candidates.append(host + '/' + cat + '/')
    else:
        candidates = [item.url]

    data = ''
    url = candidates[-1]
    for u in candidates:
        data = support.httptools.downloadpage(u, cloudscraper=True).data or ''
        if 'class="mlnew"' in data or 'data-title=' in data:
            url = u
            break
    logger.info("peliculas_genere uso: " + url)

    if 'class="mlnew"' in data:
        patronBlock = r'<tr class="mlnew"[^>]*>(?P<block>[\s\S]*?)</tr>'
        patron = (r'<a href="(?P<url>/(?P<type>[^"/]+)/[^"]+-streaming\.html)"[^>]*>\s*'
                  r'<img[^>]+src="(?P<thumb>[^"]+)"'
                  r'[\s\S]*?<h2[^>]*>\s*<a[^>]*>(?P<title>[^<]+)</a>'
                  r'(?:[\s\S]*?<td class="text-center d-none d-lg-table-cell">(?P<year>\d{4})</td>)?'
                  r'(?:[\s\S]*?<span class="badge[^"]*">(?P<rating>[0-9.]+)</span>)?')
    elif 'data-title=' in data:
        patronBlock = ''
        patron = (r'<a href="(?P<url>/(?P<type>[^"/]+)/[^"]+-streaming\.html)"[^>]*'
                  r'data-title="(?P<title>[^"]+)"[^>]*data-year="(?P<year>\d+)"[^>]*'
                  r'data-imdb="(?P<rating>[^"]+)"[^>]*>\s*<img[^>]+src="(?P<thumb>[^"]+)"')
    else:
        patronBlock = ''
        patron = ''
        logger.error("peliculas_genere: layout non riconosciuto su " + url)

    actLike = 'peliculas'
    action = 'findvideos'
    typeActionDict = {'episodios': ['serie-tv']}
    typeContentDict = _tipi(data)
    itemHook = _id_imdb(data)
    fullItemlistHook = _riprova

    PAGE_SIZE = 12

    def itemlistHook(itemlist):
        # il sito ignora il tipo chiesto nella ricerca e manda sempre film e serie insieme
        if item.args == 'search' and item.contentType in ['movie', 'tvshow']:
            itemlist = [it for it in itemlist if it.contentType == item.contentType]
        pag = int(getattr(item, 'page', 0) or 1)
        start = (pag - 1) * PAGE_SIZE
        paged = itemlist[start:start + PAGE_SIZE]
        if start + PAGE_SIZE < len(itemlist):
            support.nextPage(paged, item, function_or_level='peliculas_genere').page = pag + 1
        return paged

    return locals()


def _estrai_next_json(data):
    token = None
    seasons = []

    if not data:
        return token, seasons

    for m in re.finditer(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', data, re.S):
        raw = m.group(1)
        try:
            chunk = json.loads('"' + raw + '"')
        except Exception:
            continue

        if token is None:
            mt = re.search(r'"token":"(\d+)"', chunk)
            if mt:
                token = mt.group(1)

        if not seasons:
            ms = re.search(r'"seasons":(\[.*?\])\s*,\s*"turnstileSiteKey"',
                           chunk, re.S)
            if ms:
                try:
                    seasons = json.loads(ms.group(1))
                except Exception:
                    seasons = []

        if token and seasons:
            break

    return token, seasons


def _next_pairs_and_meta(seasons):
    pairs = []
    meta = {}
    for st in seasons or []:
        s = st.get('number')
        if not s:
            continue
        for ep in st.get('episodes', []) or []:
            e = ep.get('number')
            if not e:
                continue
            key = (int(s), int(e))
            pairs.append(key)
            meta[key] = {
                'title': (ep.get('title') or '').strip(),
                'plot':  (ep.get('plot') or '').strip(),
                'still': (ep.get('still') or '').strip(),
            }
    pairs.sort()
    return pairs, meta


@support.scrape
def episodios(item):
    cached = EP_CACHE.get(item.url)
    if cached:
        token = cached['token']
        tuples = cached['pairs']
        TITLES = cached['titles']
        META = cached.get('meta', {})
    else:
        data = support.httptools.downloadpage(item.url, cloudscraper=True).data or ''

        token, seasons = _estrai_next_json(data)
        pairs, meta = _next_pairs_and_meta(seasons)

        if not (token and pairs):
            logger.error('episodios: Next.js senza token/seasons su ' + item.url)
            return []

        logger.info('episodios: NEXT.JS -> token=%s, %d episodi, %d stagioni'
                    % (token, len(pairs), len({s for s, _ in pairs})))

        tuples = pairs
        META = meta
        TITLES = {}
        for (s, e), m in meta.items():
            if m.get('title'):
                TITLES[(s, e)] = m['title']

        EP_CACHE[item.url] = {'token': token, 'pairs': tuples,
                              'titles': TITLES, 'meta': META}

    data = ''.join('<a href="https://v.vidxgo.co/%s/%d/%d" data-s="%d" data-e="%d"></a>'
                   % (token, s, e, s, e) for s, e in tuples)

    patron = (r'<a href="(?P<url>https://v\.vidxgo\.co/[^"]+)"'
              r'[^>]*data-s="(?P<season>\d+)"[^>]*data-e="(?P<episode>\d+)"')
    # Gli episodi aprono findvideos, come negli altri canali: i link li crea la
    # funzione findvideos (anche per l'URL sintetico v.vidxgo.co/<token>/<s>/<e>).
    # Gli item degli episodi non devono avere 'server': la ricerca globale lo
    # prende per un elenco di link e mette in riproduzione il primo episodio.
    action = 'findvideos'

    def itemHook(it):
        it.is_folder = False

        m = re.search(r'v\.vidxgo\.co/\d+/(\d+)/(\d+)', it.url or '')
        if m:
            s, e = int(m.group(1)), int(m.group(2))
        else:
            s = int(getattr(it, 'contentSeason', None) or getattr(it, 'season', 0) or 0)
            e = int(getattr(it, 'contentEpisode', None) or getattr(it, 'episode', 0) or 0)

        t = TITLES.get((s, e))
        if t:
            it.title = (it.title + ' - ' + t) if it.title else t

        meta = META.get((s, e), {})
        plot = (meta.get('plot') or '').strip()
        if plot:
            it.plot = plot
            try:
                info = dict(getattr(it, 'info', {}) or {})
                info['plot'] = plot
                it.info = info
            except Exception:
                pass
        still = (meta.get('still') or '').strip()
        if still:
            it.thumbnail = still

        return it

    return locals()


def _con_vixsrc(item, it, stagione='', episodio=''):
    # secondo server come negli altri canali: vidxgo a volte non ha il video o ne ha uno sbagliato
    links = [it]
    tmdb_id = item.infoLabels.get('tmdb_id')
    if tmdb_id:
        if stagione and episodio:
            url = 'https://vixsrc.to/tv/%s/%s/%s' % (tmdb_id, stagione, episodio)
        else:
            url = 'https://vixsrc.to/movie/%s' % tmdb_id
        links.append(it.clone(url=url, server='vixsrc', title='[COLOR lime]vixsrc[/COLOR]'))
    return support.server(item, itemlist=links)


def findvideos(item):
    logger.info("=== findvideos: " + item.url)

    m = re.match(r'^https?://[^/]+/(\d+)(?:/(\d+)/(\d+))?/?$', item.url)
    if m:
        token = m.group(1)
        s, e = m.group(2), m.group(3)
        if s and e:
            embed_url = 'https://v.vidxgo.co/%s/%s/%s' % (token, s, e)
        else:
            embed_url = 'https://v.vidxgo.co/%s' % token

        logger.info("findvideos: URL sintetica libreria rilevata -> %s" % embed_url)

        it = item.clone(action='play', url=embed_url, server='vidxgo')
        it.title = '[COLOR lime]vidxgo[/COLOR]'
        it.contentTitle = getattr(item, 'contentTitle', '') or \
                          getattr(item, 'fulltitle', '') or item.title
        return _con_vixsrc(item, it, s, e)

    page = ''
    for attempt in (1, 2, 3):
        try:
            page = support.httptools.downloadpage(item.url, cloudscraper=True).data or ''
        except Exception:
            logger.error("findvideos fetch attempt %d failed: %s"
                         % (attempt, traceback.format_exc()[-300:]))
            page = ''
        if page:
            break
        time.sleep(1)

    if not page:
        logger.error("detail page not loaded (3 tentativi)")
        return []

    embed_url = None
    fallback_url = None
    for m in re.finditer(r'<iframe[^>]+src=["\']([^"\']+)["\']', page, re.I):
        src = html.unescape(m.group(1)).strip()
        if src.startswith('//'):
            src = 'https:' + src
        if 'vidxgo' not in src:
            continue
        if 'trailer' in src.lower():
            if fallback_url is None:
                fallback_url = src
            continue
        embed_url = src
        break
    if not embed_url:
        m = re.search(r'["\'](https?://[^"\']*vidxgo[^"\']+)["\']', page)
        embed_url = html.unescape(m.group(1)) if m else fallback_url

    logger.info("embed_url = " + str(embed_url))
    if not embed_url:
        logger.error("nessun embed vidxgo su " + item.url)
        return []

    it = item.clone(action='play', url=embed_url, server='vidxgo')
    it.title = '[COLOR lime]vidxgo[/COLOR]'
    it.contentTitle = getattr(item, 'contentTitle', '') or getattr(item, 'fulltitle', '') or item.title
    return _con_vixsrc(item, it)
