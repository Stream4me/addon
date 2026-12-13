# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per guardaserie (guardaseriex)
# ------------------------------------------------------------
# Sito di sole serie TV. Liste e ricerca dall'API del sito (/api/titoli,
# /api/ricerca); Popolari con support.scrape dalla pagina HTML. Episodi dai link
# /guarda/<serie>/<stagione>-<episodio> della pagina della serie. Video: vidxgo
# (player della pagina) e vixsrc (id TMDB).

import json
import re

from core import httptools, support
from core.item import Item
from platformcode import config, logger

host = support.config.get_channel_url().rstrip('/')
headers = [['Referer', host + '/']]

PER_PAGINA = 48

# ordinamenti di Esplora, come nel menu del sito, con l'icona del tema di S4Me
ESPLORA = [('Ultimi aggiunti', 'sort=recenti', 'news'),
           ('Più visti', 'sort=popolari', 'popular'),
           ('Più votati', 'sort=voto', 'top_rated'),
           ('Ultime uscite', 'sort=uscita', 'news')]

# icone delle voci del menu che support.thumb non riconosce dal titolo
ICONE_MENU = {'esplora': 'all'}

_RE_TMDB = re.compile(r'/(\d+)-[^/]*$')
_RE_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)
_RE_VDX = re.compile(r'"(?:src|embedUrl|player)":"(https://v\.vidxgo\.co/[A-Za-z0-9]+)"')
_RE_EPISODIO = re.compile(r'href="/guarda/[^"/]+/(\d+)-(\d+)"')
# la pagina elenca solo gli episodi della prima stagione: le altre il sito le chiede a /api/episodi
_RE_MEDIA = re.compile(r'"mediaId":(\d+)')
_RE_NUM_STAGIONE = re.compile(r'"season_number":(\d+)')


@support.menu
def menu(item):
    # stesse voci del menu del sito, sotto Serie TV (la voce Film del sito porta a un altro sito)
    tvshow = ['/serie-tv',
              ('Popolari', ['/popolari', 'sezioni', '', 'tvshow']),
              ('Esplora', ['', 'esplora', 'tv', 'tvshow']),
              ('Generi', ['', 'genres', '', 'tvshow'])]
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
    # oppure "pagina:N" per la sezione N della pagina HTML Popolari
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
        # Popolari: una sezione per ogni titolo <h2>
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
        tipo = 'tv'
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
    item = Item(channel='guardaseriecam', newest=True, contentType='tvshow')
    try:
        return peliculas(item)
    except Exception:
        import sys
        for line in sys.exc_info():
            logger.error('%s' % line)
        return []


def genres(item):
    # l'elenco dei generi e' nel menu della home (link a /esplora?g=<genere>)
    data = httptools.downloadpage(host + '/', headers=headers).data or ''
    trovati = []
    for slug, nome in re.findall(r'href="/esplora\?g=([a-z0-9-]+)"[^>]*>([^<]+)<', data):
        if (slug, nome) not in trovati:
            trovati.append((slug, nome))
    itemlist = [item.clone(title=support.typo(support.cleantitle(nome), 'bold'), action='peliculas',
                           args='genre:' + slug, page=1)
                for slug, nome in sorted(trovati, key=lambda g: g[1])]
    return support.thumb(itemlist, genre=True)


def sezioni(item):
    # Popolari: tendenze di oggi, della settimana, del mese, i piu amati di sempre
    data = httptools.downloadpage(item.url, headers=headers).data or ''
    data = data.split('<main', 1)[-1].split('</main>', 1)[0]
    itemlist = []
    for n, nome in enumerate(re.findall(r'<h2[^>]*>(.*?)</h2>', data, re.S)):
        nome = support.cleantitle(re.sub(r'<[^>]+>', '', nome))
        itemlist.append(item.clone(title=support.typo(nome, 'bold'), action='peliculas', args='pagina:%d' % n,
                                   thumbnail=support.thumb('top_rated' if 'amati' in nome.lower() else 'popular')))
    return itemlist


def esplora(item):
    # ordinamenti di Esplora (solo serie TV)
    return [item.clone(title=support.typo(nome, 'bold'), action='peliculas', args='discover:%s&t=tv' % filtro,
                       contentType='tvshow', page=1, thumbnail=support.thumb(icona))
            for nome, filtro, icona in ESPLORA]


# ------------------------------ serie ------------------------------

def episodios(item):
    logger.debug()
    testo = pagina_titolo(item.url)
    vdx = _RE_VDX.search(testo)
    titolo = item.contentSerieName or item.fulltitle
    itemlist = []
    elenco = episodi_api(testo)
    if not elenco:
        elenco = [(s, e, None) for s, e in sorted(set((int(s), int(e)) for s, e in _RE_EPISODIO.findall(testo)))]
    for stagione, episodio, dati in elenco:
        ep = item.clone(action='findvideos',
                        contentType='episode',
                        title=support.typo('%dx%02d' % (stagione, episodio), 'bold'),
                        contentSerieName=titolo,
                        contentSeason=stagione,
                        contentEpisodeNumber=episodio,
                        season=stagione,
                        episode=episodio,
                        vdx=vdx.group(1) if vdx else '')
        if dati:
            if dati.get('name'):
                ep.title = support.typo('%dx%02d - %s' % (stagione, episodio, dati['name']), 'bold')
            if dati.get('overview'):
                ep.infoLabels['plot'] = dati['overview']
            if dati.get('foto'):
                ep.thumbnail = dati['foto']
        itemlist.append(ep)
    if not itemlist:
        logger.error('guardaseriecam: episodi non trovati in ' + item.url)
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


def episodi_api(testo):
    # [(stagione, episodio, dati)] di tutte le stagioni da /api/episodi?m=<mediaId>&s=<stagione>, come fa il
    # menu delle stagioni del sito. Solo gli episodi disponibili (stream_available)
    media = _RE_MEDIA.search(testo)
    inizio = testo.find('"stagioni":[{')
    if not media or inizio < 0:
        return []
    numeri = sorted(set(int(n) for n in _RE_NUM_STAGIONE.findall(testo[inizio:inizio + 20000])))
    if not numeri:
        return []
    from concurrent.futures import ThreadPoolExecutor

    def stagione(numero):
        return api('/api/episodi?m=%s&s=%d' % (media.group(1), numero)).get('episodi') or []

    elenco = []
    with ThreadPoolExecutor(max_workers=min(8, len(numeri))) as pool:
        for episodi in pool.map(stagione, numeri):
            for e in episodi:
                if e.get('stream_available') == 0:
                    continue
                try:
                    elenco.append((int(e['season_number']), int(e['episode_number']), e))
                except (KeyError, TypeError, ValueError):
                    pass
    return sorted(elenco, key=lambda x: (x[0], x[1]))


# ------------------------------ video ------------------------------

def findvideos(item):
    logger.debug()
    # UpNext: avvio senza finestre se la richiesta arriva da UpNext, e segnale per l'episodio successivo
    from platformcode import upnext
    upnext.da_upnext(item)
    upnext.avvia(item)
    vdx = item.vdx
    if not vdx and item.url:
        trovato = _RE_VDX.search(pagina_titolo(item.url))
        vdx = trovato.group(1) if trovato else ''
    # la pagina non ha vixsrc: si usa l'id TMDB della serie
    vix = 'https://vixsrc.to/tv/%s' % item.infoLabels['tmdb_id'] if item.infoLabels.get('tmdb_id') else ''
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
        logger.error('guardaseriecam: risposta non valida da ' + percorso)
        return {}


def pagina_titolo(url):
    # pagina del titolo piu' il testo dei dati Next.js (i pezzi passati a self.__next_f.push)
    data = httptools.downloadpage(url, headers=headers).data or ''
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
        logger.error('guardaseriecam: metodo di ordinamento non impostato')


def ridisegno(item):
    # chiamata dal launcher quando ridisegna una lista salvata dopo una visione
    if item.action in ('peliculas', 'search', 'episodios'):
        senza_durata()
