# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per StreamingCommunity
# ------------------------------------------------------------

import json, re, sys
PY3 = False
if sys.version_info[0] >= 3: PY3 = True

if PY3: import urllib.parse as urllib_parse
else: import urlparse as urllib_parse

from core import support, channeltools, httptools, jsontools
from platformcode import logger, config

if sys.version_info[0] >= 3:
    from concurrent import futures
else:
    from concurrent_py2 import futures

host = support.config.get_channel_url()


@support.menu
def mainlist(item):
    film=['/it/movies',
          ('Aggiunti di recente',['/it/movies','peliculas',1]),
          ('Top 10 film di oggi',['/it/movies','peliculas',2])]
    tvshow=['/it/tv-shows',
            ('Aggiunti di recente', ['/it/tv-shows', 'peliculas', 1]),
            ('Top 10 serie TV di oggi', ['/it/tv-shows', 'peliculas', 2])]
    generi = [('Generi', ['','genres'])]
    menu = [
        ('Archivio', ['/it/archive', 'peliculas', -1]),
        ('Archivio Film {submenu}', ['/it/archive?type=movie', 'peliculas', -1]),
        ('Archivio Serie TV {submenu}', ['/it/archive?type=tv', 'peliculas', -1]),
        ('Archivio per data aggiornamento {submenu}', ['/it/archive?sort=last_air_date', 'peliculas', -1]),
        ('Archivio per data aggiunta {submenu}', ['/it/archive?sort=created_at', 'peliculas', -1]),
        ('Archivio per valutazione {submenu}', ['/it/archive?sort=score', 'peliculas', -1]),
        ('Archivio per numero visioni {submenu}', ['/it/archive?sort=views', 'peliculas', -1]),
        ('Archivio per nome {submenu}', ['/it/archive?sort=name', 'peliculas', -1])
    ]
    search=''
    return locals()


def get_data(url):
    return jsontools.load(
        support.scrapertools.decodeHtmlentities(support.match(url, patron='data-page="([^"]+)', debug=False).match))


def genres(item):
    itemlist = []
    data_page = get_data(item.url)
    args = data_page['props']['genres']

    for arg in args:
        itemlist.append(item.clone(title=support.typo(arg['name'], 'bold'), url=host+'/it/archive?genre[]='+str(arg['id']), action='peliculas', genre=True))
    support.thumb(itemlist, genre=True)
    return itemlist


def search(item, text):
    logger.debug('search', text)
    item.search = True
    item.url = host + '/it/search?q=' + text

    try:
        return peliculas(item)
    except:
        import sys
        for line in sys.exc_info():
            logger.error(line)
        return []


def newest(category):
    logger.debug(category)
    itemlist = []
    item = support.Item()
    item.args = 1
    item.newest = True
    if category == 'peliculas':
        item.contentType = 'movie'
        item.url = host + '/it/movies'
    else:
        item.contentType = 'tvshow'
        item.url = host + '/it/tv-shows'

    try:
        itemlist = peliculas(item)

        if itemlist[-1].action == 'peliculas':
            itemlist.pop()
    except:
        import sys
        for line in sys.exc_info():
            logger.error(line)
        return []

    return itemlist


def peliculas(item):
    logger.debug()
    if item.mainThumb: item.thumbnail = item.mainThumb
    global host
    itemlist = []
    items = []
    recordlist = []
    page = item.page if item.page else 0
    data_page = get_data(item.url)

    if item.records:
        records = item.records
    elif item.genre or item.search or (item.args and item.args == -1):
        records = data_page['props']['titles']
    else:
        if not item.args:
            item.args = 0
        records = data_page['props']['sliders'][item.args]['titles']

    if records and type(records[0]) == list:
        js = []
        for record in records:
            js += record
    else:
        js = records

    for i, it in enumerate(js):
        if i < 20:
            items.append(it)
        else:
            recordlist.append(it)

    with futures.ThreadPoolExecutor() as executor:
        itlist = [executor.submit(makeItem, i, it, item) for i, it in enumerate(items)]
        for res in futures.as_completed(itlist):
            if res.result():
                itemlist.append(res.result())

    itemlist.sort(key=lambda item: item.n)
    if not item.newest:
        item.mainThumb = item.thumbnail
        if recordlist:
            itemlist.append(item.clone(action='peliculas',title=support.typo(support.config.get_localized_string(30992), 'color std bold'), thumbnail=support.thumb(), page=page, records=recordlist))
        elif len(itemlist) >= 20:
            itemlist.append(item.clone(action='peliculas',title=support.typo(support.config.get_localized_string(30992), 'color std bold'), thumbnail=support.thumb(), records=[], page=page + 1))

    # SVUOTA year per le serie TV: il release_date del sito non è un filtro affidabile per TMDB
    # (serie omonime: l'anno serve solo a riconoscerle, vedi _serie_omonima)
    for x in itemlist:
        if getattr(x, 'contentType', None) == 'tvshow':
            x.infoLabels['year'] = ''

    support.tmdb.set_infoLabels_itemlist(itemlist, seekTmdb=True)
    for x in itemlist:
        if x.serie_omonima:
            x.infoLabels['duration'] = ''  # la scheda letta per id ha anche la durata, le altre serie no
    support.check_trakt(itemlist)
    return itemlist


def _serie_omonima(title, data):
    # serie con lo stesso nome (One Piece anime e live action): id TMDB di quella con nome e anno identici a quelli del
    # sito; se sono più di una decide la data completa. Si guardano i risultati della ricerca per nome che tmdb fa
    # comunque (restano in cache), senza altre richieste. L'anno non si usa come filtro: per alcune serie il sito ha
    # quello italiano (Supernatural 2007 invece di 2005). Restituisce '' se la ricerca normale va già bene
    risultati = support.tmdb.Tmdb(searched_text=title, search_type='tv').results or []
    nome = title.lower().strip()
    trovate = [r for r in risultati if (r.get('first_air_date') or '')[:4] == data[:4]
               and nome in [(r.get(k) or '').lower().strip() for k in ('name', 'original_name')]]
    if len(trovate) > 1:
        trovate = [r for r in trovate if r['first_air_date'] == data[:10]]
    if len(trovate) != 1 or trovate[0]['id'] == risultati[0]['id']:
        return ''
    return str(trovate[0]['id'])


def makeItem(n, it, item):
    logger.debug(it)
    title = it['name']
    lang = 'Sub-ITA' if it.get('sub_ita', 0) == 1 else 'ITA'
    itm = item.clone(title=support.typo(title,'bold') + support.typo(lang,'_ [] color std bold'))
    itm.contentType = it['type'].replace('tv', 'tvshow')
    itm.language = lang

    year_str = (it.get('release_date') or
                next((tr['value'] for tr in it.get('translations', [])
                      if tr.get('key') == 'release_date' and tr.get('value')), None))

    if year_str:
        try:
            if itm.contentType == 'movie':
                itm.year = int(str(year_str)[:4])
            else:
                # per serie TV il year del sito NON va usato come filtro TMDB
                itm.infoLabels['year'] = ''
                if config.get_setting('tmdb_active'):
                    tmdb_id = _serie_omonima(title, str(year_str))
                    if tmdb_id:
                        itm.infoLabels['tmdb_id'] = tmdb_id
                        itm.serie_omonima = True
        except:
            logger.error('streamingcommunity: anno non usato per %s' % title)

    if itm.contentType == 'movie':
        itm.fulltitle = itm.show = itm.contentTitle = title
        itm.action = 'findvideos'
        itm.url = host + '/it/watch/%s' % it['id']
    else:
        itm.contentTitle = ''
        itm.fulltitle = itm.show = itm.contentSerieName = title
        itm.action = 'episodios'
        itm.season_count = it['seasons_count']
        itm.url = host + '/it/titles/%s-%s' % (it['id'], it['slug'])
    itm.n = n
    return itm


def episodios(item):
    logger.debug()
    itemlist = []

    data_page = get_data(item.url)    
    seasons = data_page['props']['title']['seasons']

    for se in seasons:
        data_page = get_data(item.url + '/season-' + str(se['number']))
        episodes = data_page['props']['loadedSeason']['episodes']

        for ep in episodes:
            itemlist.append(
                item.clone(title=support.typo(str(se['number']) + 'x' + str(ep['number']).zfill(2) + ' - ' + support.cleantitle(ep['name']), 'bold'),
                           episode=ep['number'],
                           season=se['number'],
                           contentSeason=se['number'],
                           contentEpisodeNumber=ep['number'],
                           thumbnail=ep['images'][0].get('original_url', item.thumbnail) if ep['images'] else item.thumbnail,
                           contentThumbnail=item.thumbnail,
                           fanart=item.fanart,
                           contentFanart=item.fanart,
                           plot=ep['plot'],
                           action='findvideos',
                           contentType='episode',
                           contentSerieName=item.fulltitle,
                           url_serie=item.url,
                           url='{}/it/iframe/{}?episode_id={}'.format(host, se['title_id'], ep['id'])))

    if config.get_setting('episode_info') and not support.stackCheck(['add_tvshow', 'get_newest']):
        support.tmdb.set_infoLabels_itemlist(itemlist, seekTmdb=True)
    support.check_trakt(itemlist)
    support.videolibrary(itemlist, item)
    return itemlist


def episodio_successivo(item):
    # chiamata da platformcode/next_episode.py quando parte un episodio aperto dal canale: si legge solo la sua stagione,
    # e la seguente se era l'ultimo
    from platformcode import next_episode
    if not item.url_serie:
        return None
    stagione, numero = next_episode.numeri(item)
    props = get_data('%s/season-%s' % (item.url_serie, stagione))['props']
    dopo = [ep for ep in props['loadedSeason']['episodes'] if int(ep['number']) > numero]
    if not dopo:
        stagioni = sorted(int(se['number']) for se in props['title']['seasons'] if int(se['number']) > stagione)
        if not stagioni or not stagione:
            return None
        stagione = stagioni[0]
        dopo = get_data('%s/season-%s' % (item.url_serie, stagione))['props']['loadedSeason']['episodes']
    if not dopo:
        return None
    ep = min(dopo, key=lambda e: int(e['number']))
    numero = int(ep['number'])
    immagini = ep.get('images') or []
    prossimo = item.clone(title=support.typo('%dx%02d - %s' % (stagione, numero, support.cleantitle(ep.get('name') or '')), 'bold'),
                          season=stagione, episode=numero, contentSeason=stagione, contentEpisodeNumber=numero,
                          thumbnail=immagini[0].get('original_url', '') if immagini else '')
    successivo = next_episode._prepara(item, prossimo)
    successivo.url = '{}/it/iframe/{}?episode_id={}'.format(host, props['title']['id'], ep['id'])
    return successivo


def findvideos(item):
    from platformcode import next_episode
    next_episode.registra(item)  # per la finestra dell'episodio successivo
    support.callAds('https://thaudray.com/5/3523301', host)

    itemlist = [item.clone(title=channeltools.get_channel_parameters(item.channel)['title'],
                           url=item.url.replace('/watch/', '/iframe/'), server='streamingcommunityws')]
    # Vixsrc come server: l'indirizzo con l'ID TMDb passa dal riconoscimento dei server (servers/vixsrc.json)
    tmdb_id = item.infoLabels.get('tmdb_id') or item.infoLabels.get('tmdb_id_show')
    data = ''
    if tmdb_id:
        if item.contentType == 'movie':
            data = 'https://vixsrc.to/movie/%s' % tmdb_id
        elif item.season and item.episode:
            data = 'https://vixsrc.to/tv/%s/%s/%s' % (tmdb_id, item.season, item.episode)
    return support.server(item, data=data, itemlist=itemlist, referer=False)
