# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per AnimeSaturn
# ------------------------------------------------------------

import base64
import json
import re
from urllib.parse import urlparse, parse_qs, quote

from core import support
from platformcode import logger

host = support.config.get_channel_url()
__channel__ = 'animesaturn'
headers = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}


def get_data(url, extra_headers=None, referer=None):
    h = dict(headers)
    if extra_headers:
        h.update(extra_headers)
    if referer:
        h['Referer'] = referer
    return support.match(url, headers=h, follow_redirects=True).data


def _abs(url):
    if not url:
        return url
    if url.startswith('http'):
        return url
    return host + ('' if url.startswith('/') else '/') + url


def _to_player_path(href):
    return re.sub(r'^(?:https?://[^/]+)?/episode/', '/anime/', href)


def _is_saturn_embed(link):
    if not link:
        return False
    try:
        path = urlparse(link).path
        return bool(re.search(r'/embed/\d+', path))
    except Exception:
        return False


def _decode_embed_payload(payload, key):
    if not payload:
        return ''
    k = key or 'as'
    raw = base64.b64decode(payload)
    out = bytearray(len(raw))
    for i, b in enumerate(raw):
        out[i] = b ^ ord(k[i % len(k)])
    return out.decode('iso-8859-1', errors='replace')


def _read_embed_params(embed_url, referer):
    parsed = urlparse(embed_url)
    m = re.search(r'/embed/(\d+)', parsed.path)
    fallback_id = m.group(1) if m else ''
    qs = parse_qs(parsed.query)
    fallback_token = (qs.get('token') or [''])[0]
    fallback_expires = (qs.get('expires') or [''])[0]

    try:
        html = get_data(embed_url, referer=referer)
        m = re.search(
            r'window\.__E\s*=\s*\{\s*i\s*:\s*(\d+)\s*,\s*k\s*:\s*"([^"]+)"\s*,\s*e\s*:\s*(\d+)',
            html)
        if m:
            return m.group(1), m.group(2), m.group(3)
    except Exception as e:
        logger.error(f"[animesaturn] embed fetch error: {e}")

    if not fallback_id or not fallback_token:
        raise Exception('Saturn embed: parametri non leggibili')
    return fallback_id, fallback_token, fallback_expires


def _resolve_saturn_embed(embed_url):
    embed_url = (embed_url or '').strip()
    if not embed_url:
        raise Exception('Saturn embed: link mancante')
    if not _is_saturn_embed(embed_url):
        raise Exception(f'Saturn embed: link non interno ({embed_url[:80]})')

    embed_id, token, expires = _read_embed_params(embed_url, host + '/')

    parsed = urlparse(embed_url)
    origin = f'{parsed.scheme}://{parsed.netloc}'

    playlist_url = (
        f'{origin}/embed/{quote(embed_id, safe="")}/playlist'
        f'?token={quote(token, safe="")}&expires={quote(expires, safe="")}'
    )

    body = get_data(
        playlist_url,
        extra_headers={
            'Accept': 'application/json, text/plain, */*',
            'X-Requested-With': 'XMLHttpRequest',
        },
        referer=embed_url,
    )

    try:
        payload = json.loads(body).get('d', '')
    except Exception:
        payload = ''

    source = _decode_embed_payload(payload, token)
    if not source:
        raise Exception('Saturn embed: sorgente video vuota')
    if source.startswith('youtube/'):
        raise Exception('Saturn embed: sorgente YouTube, non riproducibile')
    return source


def _parse_watch_page_data(html):
    m = re.search(r'x-data="watchPage\((\{.*?\})\)"', html, re.DOTALL)
    if not m:
        return None
    raw = m.group(1).replace('&quot;', '"').replace('\\/', '/').replace('\\u0026', '&')
    try:
        return json.loads(raw)
    except Exception:
        return None


@support.menu
def mainlist(item):
    menu = [
        ('Anime',          ['/az-list',                  'peliculas', 'az']),
        ('ITA',            ['/filter?languages=it',      'peliculas', 'filter']),
        ('SUB-ITA',        ['/filter?languages=jp',      'peliculas', 'filter']),
        ('Più Votati',     ['/filter?sort=best_rated',   'peliculas', 'filter']),
        ('In Corso',       ['/ongoing',                  'peliculas', 'ongoing']),
        ('Ultimi Episodi', ['/newest',                   'peliculas', 'updated']),
    ]
    search = ''
    return locals()


def search(item, texto):
    support.info(texto)
    item.url = host + '/filter?key=' + texto
    item.contentType = 'tvshow'
    try:
        return peliculas(item)
    except Exception:
        import sys
        for line in sys.exc_info():
            support.logger.error("%s" % line)
        return []


def newest(categoria):
    support.info()
    item = support.Item()
    try:
        if categoria == 'anime':
            item.url = host + '/newest'
            item.args = 'updated'
            return peliculas(item)
    except Exception:
        import sys
        for line in sys.exc_info():
            support.logger.error("%s" % line)
        return []
    return []


@support.scrape
def peliculas(item):
    anime = True
    action = 'check'
    deflang = 'Sub-ITA'        # il sito scrive (ITA) solo sui doppiati
    data = item.data if item.data else get_data(item.url)

    patron = r'<a href="(?P<url>/anime/[^"]+)" class="ac group">\s*'
    patron += r'<div class="ac__poster">\s*'
    patron += r'<img src="(?P<thumb>[^"]+)"\s+alt="[^"]*"'
    patron += r'.*?</div>\s*<div class="ac__caption">\s*'
    patron += r'<h3 class="ac__title">(?P<title>[^<]+?)\s*(?:\((?P<lang>ITA)\))?\s*</h3>\s*'
    patron += r'<p class="ac__sub">(?P<sub>[^<]+)</p>'

    next_page = support.match(data, patron=r'href="(?P<url>[^"]+)"[^>]*rel="next"').match

    def itemHook(it):
        # il sito non scrive piu "movie" nell'elenco ("26 Agosto 2016 &middot; 1 ep"): anche le voci da un solo episodio
        # possono essere film. schede_film le conferma solo con gli id del sito o con un film TMDB uscito negli
        # stessi giorni, quindi un OAV da un episodio resta com'e
        sub = str(it.sub).lower()
        it.film = 'movie' in sub or bool(re.search(r'(?<!\d)1\s*ep\b', sub))
        return it

    def fullItemlistHook(itemlist):
        from channels import tmdb_anime
        tmdb_anime.schede_film(itemlist, lambda it: _id_sito(get_data(it.url)), lambda it: get_data(it.url))
        return itemlist

    def itemlistHook(itemlist):
        if next_page:
            support.nextPage(itemlist, item, function_or_level='peliculas', next_page=_abs(next_page))
        return itemlist
    return locals()


@support.scrape
def episodios(item):
    if item.contentType != 'movie':
        anime = True
    data = item.data if item.data else get_data(item.url)
    patron = (r'<a href="(?P<url>/episode/[^"]+)" class="ep-tile"'
              r'[^>]*title="Episodio (?P<episode>\d+)"')

    from channels import tmdb_anime
    videoteca = item.senza_titoli or tmdb_anime.dalla_videoteca(item)

    def itemHook(it):
        it.number = _numero(it.url)
        it.elenco_anime = True
        return it

    def fullItemlistHook(itemlist):
        # titoli e numeri di TMDB, dagli id AniList e MyAnimeList della pagina
        if not videoteca and item.contentType != 'movie' and not _rinumerato(item):
            _numera(item, [e for e in itemlist if e.action == 'findvideos'], data)
        return itemlist
    return locals()


def _numero(url):
    m = re.search(r'/ep-(\d+)/?$', url or '')
    return m.group(1) if m else ''


def _pagina_anime(url):
    return _abs(re.sub(r'/ep-\d+/?$', '', _to_player_path(url)))


def _id_sito(pagina):
    return (support.match(pagina, patron=r'anilist\.co/anime/(\d+)').match,
            support.match(pagina, patron=r'myanimelist\.net/anime/(\d+)').match)


def _numera(item, elementi, pagina, ultimo=None):
    from channels import tmdb_anime
    anilist, mal = _id_sito(pagina)
    tmdb_anime.numera([(e, e.number) for e in elementi], anilist, mal, ultimo)


def _rinumerato(item):
    # l'utente ha rinumerato la serie a mano: restano i suoi numeri
    from platformcode import autorenumber
    return bool(autorenumber.load(item).get((item.fulltitle or '').strip(), {}).get('episodes'))


def episodio_successivo(item):
    # chiamata da platformcode/next_episode.py: ogni episodio ha il suo indirizzo, si prende quello dopo nell'elenco
    from channels import tmdb_anime
    pagina = get_data(_pagina_anime(item.url))
    serie = tmdb_anime.serie_da(item, _pagina_anime(item.url))
    serie.data = pagina
    elenco = tmdb_anime.tutti_episodi(episodios, serie)
    numeri = [e.number for e in elenco]
    corrente = _numero(item.url)
    if corrente not in numeri or numeri.index(corrente) + 1 >= len(elenco):
        return None
    prossimo = elenco[numeri.index(corrente) + 1]
    _numera(serie, [prossimo], pagina, tmdb_anime.ultimo_numero(elenco))
    successivo = tmdb_anime.successivo(item, prossimo)
    successivo.__dict__.pop('data', None)
    return successivo


def check(item):
    data = get_data(item.url) if not item.data else item.data
    tipo = support.match(
        data,
        patron=r'<a href="/filter\?types=\d+"[^>]*>.*?'
               r'<span class="font-medium text-brand[^"]*">([^<]+)</span>').match
    neps = support.match(
        data,
        patron=r'<span class="text-ink-dim text-xs uppercase tracking-wider">'
               r'Episodi</span>\s*<span class="font-medium">(\d+)</span>').match
    item.data = data
    if tipo in ('Movie', 'Special') or (neps and int(neps) == 1):
        if item.infoLabels.get('mediatype') == 'tvshow':
            # la scheda era stata cercata tra le serie: quegli id non sono del film
            for chiave in ('tmdb_id', 'imdb_id', 'tvdb_id'):
                item.infoLabels.pop(chiave, None)
        for chiave in ('season', 'episode', 'tvshowtitle'):
            item.infoLabels.pop(chiave, None)
        item.contentType = 'movie'
        item.contentTitle = item.fulltitle
        # film in un solo video: si va subito ai server, senza l'elenco con la sola voce "1"
        if len(_video(data)) == 1:
            return findvideos(item)
    else:
        item.contentType = 'tvshow'
    return episodios(item)


def _video(pagina):
    return support.match(pagina, patron=r'<a href="(/episode/[^"]+)"\s+class="ep-tile"').matches


def findvideos(item):
    support.info()
    itemlist = []

    from channels import tmdb_anime
    from platformcode import next_episode
    if not tmdb_anime.dalla_videoteca(item):
        item.number = _numero(item.url)
        if item.contentType == 'movie':
            tmdb_anime.id_film(item, *_id_sito(get_data(_pagina_anime(item.url))))
        else:
            if item.number and not item.elenco_anime and not item.auto_next:
                _numera(item, [item], get_data(_pagina_anime(item.url)))
            tmdb_anime.numeri_sito(item)
            next_episode.registra(item)  # per la finestra dell'episodio successivo

    indirizzo = item.url
    pagina = item.__dict__.pop('data', '')    # la pagina non deve finire negli indirizzi delle voci
    if item.contentType == 'movie' and '/episode/' not in indirizzo:
        # aperto dalla scheda: l'indirizzo resta quello della scheda (serve alla videoteca), il video e nella pagina
        video = _video(pagina or get_data(indirizzo))
        if video:
            indirizzo = video[0]
    html = get_data(_abs(_to_player_path(indirizzo)))

    data = _parse_watch_page_data(html)
    if not data:
        logger.error('[animesaturn] watchPage data non trovato')
        return itemlist

    servers = data.get('servers') or []
    for s in servers:
        link = s.get('link', '')
        if not _is_saturn_embed(link):
            continue
        name = s.get('name') or 'AnimeSaturn'
        server_id = s.get('slug') or str(s.get('id', ''))
        itemlist.append(item.clone(
            action='play',
            title=name,
            serverName=name,
            url=link,
            server='directo',
            server_id=server_id))

    if not itemlist:
        initial = data.get('initialVideoUrl', '')
        if _is_saturn_embed(initial):
            itemlist.append(item.clone(
                action='play',
                title='AnimeSaturn',
                serverName='AnimeSaturn',
                url=initial,
                server='directo',
                server_id='serverstock'))

    # la scritta si vede solo nella finestra dei server (con uno solo parte subito). Il file vero si conosce solo
    # aprendo il player: basta il primo, la puntata e la stessa per tutti
    if len(itemlist) > 1:
        try:
            lingua = tmdb_anime.lingua_file(_resolve_saturn_embed(itemlist[0].url))
        except Exception as e:
            logger.error('[animesaturn] lingua non letta: {}'.format(e))
            lingua = ''
        if lingua:
            item.contentLanguage = lingua    # support.server copia la lingua dall'item
            for voce in itemlist:
                voce.extraInfo = voce.contentLanguage = lingua

    # CheckLinks escluso: il link vero si ricava solo in play(). referer=None e non False: con False platformtools
    # scrive quel valore negli header comuni e tutte le richieste successive falliscono
    return support.server(item, itemlist=itemlist, CheckLinks=False, referer=None)


def play(item):
    support.info()
    if _is_saturn_embed(item.url):
        try:
            item.url = _resolve_saturn_embed(item.url)
        except Exception as e:
            logger.error(f'[animesaturn] resolve error: {e}')
            return []
    return [item]