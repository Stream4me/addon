# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per Rai Play
# ------------------------------------------------------------

from core.item import Item
import datetime, time, xbmc
import requests, sys

from core import jsontools, scrapertools, support, httptools
from platformcode import logger

if sys.version_info[0] >= 3:
    from concurrent import futures
    from urllib.parse import urlencode, urlparse
else:
    from concurrent_py2 import futures
    from urllib import urlencode
    from urlparse import urlparse

host = support.config.get_channel_url()

@support.menu
def mainlist(item):
    top =  [('Dirette {bold}', ['/dirette', 'live', '/palinsesto/onAir.json']),
            ('Replay {bold}', ['/guidatv', 'replayMenu', '/guidatv.json'])]

    menu = [('Film {bold}', ['/film', 'menu', '/tipologia/film/index.json']),
            ('Serie italiane {bold}', ['/serieitaliane', 'menu', '/tipologia/serieitaliane/index.json']),
            ('Serie Internazionali {bold}', ['/serieinternazionali', 'menu', '/tipologia/serieinternazionali/index.json']),
            ('Programmi TV{bold}', ['/programmi', 'menu', '/tipologia/programmi/index.json']),
            ('Documentari {bold}', ['/documentari', 'menu', '/tipologia/documentari/index.json']),
            ('Bambini {bold}', ['/bambini', 'menu', '/tipologia/bambini/index.json']),
            ('Teen {bold}', ['/teen', 'menu', '/tipologia/teen/index.json']),
            ('Musica e Teatro {bold}', ['/musica-e-teatro', 'menu', '/tipologia/musica-e-teatro/index.json']),
            ('Teche Rai {bold storia}', ['/techerai', 'menu', '/tipologia/techerai/index.json']),
            ('Learning {bold}', ['/scuola-e-learning', 'menu', '/tipologia/scuola-e-learning/index.json']),
            ('Rai Italy{bold tv}', ['/raiitaly', 'menu', '/tipologia/raiitaly/index.json'])
           ]

    search = ''

    return locals()


def menu(item):
    logger.debug()

    itemlist = []
    item.disable_videolibrary = True
    action = 'peliculas'

    if item.data:
        for it in item.data:
            url = getUrl(it['path_id'])
            action = 'genres'
            itemlist.append(item.clone(title=support.typo(it['name'], 'bold'), url=url.replace('.json','.html'), genre_url=url, data='', action=action))
        support.thumb(itemlist, genre=True)
    else:
        items = item.data if item.data else getJson(host + item.args)['contents']
        for it in items:
            if 'RaiPlay Slider Block' in it['type'] or 'RaiPlay Slider Generi Block' in it['type']:
                thumb = item.thumbnail
                if 'RaiPlay Slider Generi Block' in it['type']:
                    action = 'menu'
                    thumb = support.thumb('genres')
                itemlist.append(item.clone(title=support.typo(it['name'], 'bold'), data=it.get('contents', item.data), thumbnail=thumb, action=action))
    return itemlist


def genres(item):
    itemlist = []
    items = getJson(getUrl(item.genre_url))['contents']
    for title, it in items.items():
        if it: itemlist.append(item.clone(title=support.typo(title, 'bold'), data=it, action='peliculas', thumbnail=support.thumb('az')))
    return itemlist


def search(item, text):
    logger.debug(text)

    url = host + "/atomatic/raiplay-search-service/api/v1/msearch"

    payload = {
        "templateIn": "6470a982e4e0301afe1f81f1",
        "templateOut": "6516ac5d40da6c377b151642",
        "params": {
            "param": text,
            "from": 0,
            "sort": "relevance",
            "size": 40,
            "additionalSize": 24,
            "onlyVideoQuery": False,
            "onlyProgramsQuery": False
        }
    }

    headers = {
        "User-Agent": httptools.get_user_agent(),
        "Referer": host + "/",
        "Content-Type": "application/json"
    }

    try:
        res = requests.post(url, json=payload, headers=headers).json()
        item.data = res.get("agg", {}).get("titoli", {}).get("cards", [])
        return addinfo(item.data, item)

    except Exception as e:
        support.logger.error("Errore ricerca RaiPlay: %s" % e)
        return []


def peliculas(item):
    logger.debug()
    return addinfo(item.data, item)


def episodios(item):
    logger.debug()
    itemlist = []

    if item.data:
        items = item.data
    elif item.season_url:
        items = getJson(item.season_url)['items']
    elif item.video_url:
        page = getJson(item.video_url)
        if 'blocks' not in page:
            return collection(item, page.get('contents') or [])
        items = page['blocks']

    if 'sets' in items[0]:
        if len(items) > 1:
            itemlist = epMenu(item.clone(data=items))
        else:
            if len(items[0]['sets']) > 1:
                itemlist = epMenu(item.clone(data=items[0]['sets']))
            else:
                items = getJson(getUrl(items[0]['sets'][0]['path_id']))['items']

    if not itemlist:
        itemlist = addinfo(items, item)
    # itemlist.sort(key=lambda it: (it.season, it.episode))
    return itemlist


def collection(item, blocks):
    # raccolta fatta di fasce di titoli, come i menu, invece che di stagioni
    blocks = [it for it in blocks if it.get('contents')]
    if len(blocks) == 1:
        return addinfo(blocks[0]['contents'], item)
    return [item.clone(title=support.typo(it['name'], 'bold'), data=it['contents'], action='peliculas') for it in blocks]


def epMenu(item):
    video_url = ''
    itemlist = []
    for it in item.data:
        if 'sets' in it:
            itemlist.append(item.clone(title=support.typo(it['name'], 'bold'), data=[it]))
        else:
            itemlist.append(item.clone(title=support.typo(it['name'], 'bold'), season_url=getUrl(it['path_id']), data=''))
    # itemlist.sort(key=lambda it: it.title)
    return itemlist


def live(item):
    logger.debug()
    itemlist = []
    item.forcethumb = True
    items = getJson(getUrl(item.args))['on_air']
    for it in items:
        title = it['channel']
        url = '{}/dirette/{}'.format(host, title.lower().replace(' ',''))
        fanart = getUrl(it['currentItem']['image'])
        current = it['currentItem']
        next = it['nextItem']
        plot = '[B]{}[/B]\n{}\n\nA Seguire: [B]{}[/B]\n{}'.format(current['name'], current['description'], next['name'], next['description'])
        itemlist.append(item.clone(title=title, fulltitle=title, fanart=fanart, plot=plot, url=url, video_url=url + '.json', action='findvideos'))
    itemlist.sort(key=lambda it: support.channels_order.get(it.fulltitle, 999))
    support.thumb(itemlist, live=True)
    return itemlist


def replayMenu(item):
    logger.debug()

    # create day and month list
    days = []
    months = []
    try:
        days.append(xbmc.getLocalizedString(17))
        for day in range(11, 17): days.append(xbmc.getLocalizedString(day))
        for month in range(21, 33): months.append(xbmc.getLocalizedString(month))
    except:  # per i test, xbmc.getLocalizedString non è supportato
        days.append('dummy')
        for day in range(11, 17): days.append('dummy')
        for month in range(21, 33): months.append('dummy')

    # make menu
    itemlist = []
    today = datetime.date.today()
    for d in range(7):
        day = today - datetime.timedelta(days=d)
        dayName = days[int(day.strftime("%w"))]
        dayNumber = day.strftime("%d")
        monthName = months[int(day.strftime("%m"))-1]
        title = '{} {} {}'.format(dayName, dayNumber, monthName)
        itemlist.append(item.clone(title = support.typo(title, 'bold'),
                                   action='replayChannels',
                                   date=day.strftime("%d-%m-%Y")))
    return itemlist


def replayChannels(item):
    logger.debug()
    itemlist = []
    items = getJson(getUrl(item.args))['channels']

    for it in items:
        if 'RaiPlay' in it['name']: continue
        url = '{}?channel={}&date={}'.format(item.url, it['absolute_path'], item.date)
        channel_url = '{}/palinsesto/app/{}/{}.json'.format(host, it['absolute_path'], item.date)
        itemlist.append(item.clone(title=support.typo(it['label'], 'bold'),
                                   fulltitle=it['label'],
                                   url=url,
                                   channel_url=channel_url,
                                   action='replay'))
    itemlist.sort(key=lambda it: support.channels_order.get(it.fulltitle, 999))
    support.thumb(itemlist, live=True)
    return itemlist


def replay(item):
    logger.debug()

    def itInfo(it):
        # nel palinsesto alcuni programmi (es. alcune edizioni del TG) hanno has_video ma nessuna scheda:
        # il loro video su RaiPlay non esiste (404), quindi si saltano invece di far fallire tutto l'elenco
        info_url = (it.get('program') or {}).get('info_url', '')
        if not it.get('path_id') or not info_url:
            return None
        info = {}
        try:
            info = requests.get(getUrl(info_url)).json()
        except Exception as e:
            # scheda momentaneamente non disponibile: restano immagine e trama del palinsesto
            logger.debug('Informazioni non disponibili per', it.get('name'), e)
        image = getUrl((info.get('images') or {}).get('landscape') or it.get('image') or '')
        return item.clone(title = '{} - {}'.format(it['hour'], it['name']),
                         thumbnail = image,
                         fanart = image,
                         plot = info.get('description') or it.get('description') or '',
                         url = getUrl(it['weblink']),
                         video_url = getUrl(it['path_id']),
                         resume_id = 'raiplay:' + getUrl(it['path_id']),
                         action = 'findvideos',
                         forcethumb = True)


    itemlist = []
    items = getJson(item.channel_url).get('events', {})
    now = datetime.datetime.now()
    h = int('{}{:02d}'.format(now.hour, now.minute))
    today = now.strftime('%d-%m-%Y')
    with futures.ThreadPoolExecutor() as executor:
        itlist = [executor.submit(itInfo, it) for it in items if it['has_video'] and (int(it['hour'].replace(':','')) <= h or item.date != today)]
        itemlist = results(itlist)
    if not itemlist:
        return [Item(title='Non ci sono Replay per questo Canale')]
    itemlist.sort(key=lambda it: it.title)
    return itemlist


def findvideos(item):
    logger.debug()

    res = getJson(item.video_url)

    if 'first_item_path' in res:
        res = getJson(getUrl(res['first_item_path']))

    url, lic = support.match(res['video']['content_url'] + '&output=56', patron=r'content"><!\[CDATA\[([^\]]+)(?:.*?"WIDEVINE","licenceUrl":"([^"]+))?').match
    
    if lic:
        item.drm = 'com.widevine.alpha'
        if "anycast.nagra.com" in lic:
                posAuth = lic.find("?Authorization")
                license_headers = {
                    "Accept":"application/octet-stream",
                    "Content-Type":"application/octet-stream",
                    'Nv-Authorizations': lic[posAuth + 15:]  ,                    
                    'User-Agent': httptools.get_user_agent()
                }
                lic = lic[:posAuth]
                item.license = lic + '|' + urlencode(license_headers) + '|R{SSM}|'
        else:
            item.license = lic + '||R{SSM}|'

    item = item.clone(server='directo', url=url, manifest='mpd' if item.drm else 'hls' , no_return=True) # , manifest='hls')

    return support.server(item, itemlist=[item], Download=False, Videolibrary=False)


def results(itlist):
    # risultati dei thread: un elemento che va in errore si salta, gli altri restano
    itemlist = []
    for res in futures.as_completed(itlist):
        try:
            it = res.result()
        except Exception as e:
            logger.error('Elemento di RaiPlay saltato:', e)
            continue
        if it:
            itemlist.append(it)
    return itemlist


def getJson(url, session=requests, waits=(1, 2)):
    # le schede poco viste danno errore 559 alla prima richiesta e spesso sono pronte dopo qualche secondo: si riprova.
    # se RaiPlay continua a non rispondere S4Me mostra l'avviso di sito non disponibile
    for wait in waits + (0,):
        res = session.get(url, timeout=20)
        if res.status_code < 500:
            return res.json()
        logger.debug('RaiPlay: errore', res.status_code, 'per', url)
        time.sleep(wait)
    raise logger.WebErrorException(urlparse(url)[1], 'raiplay')


def getUrl(url):
    logger.debug()

    if url.startswith("/raiplay/"): url = url.replace("/raiplay/", host +'/')
    elif url.startswith("//"): url = "https:" + url
    elif url.startswith("/"): url = host + url

    url = url.replace(".html?json", ".json").replace("/?json",".json").replace("?json",".json").replace(" ", "%20")
    logger.debug('URL', url)
    return url


def addinfo(items, item):
    def itInfo(n, key, item):
        logger.debug()
        item.forcethumb = True
        episode = 0
        season = 0
        
        if key.get('type','') == 'RaiPlay Link Item':
            return ''
        
        # "lancio": programma o raccolta in evidenza, senza nome e senza dire se e' una serie
        lancio = 'Lancio' in key.get('type', '') and key.get('sub_type') in ('RaiPlay Programma Item', 'RaiPlay Raccolta Item')
        if key.get('titolo', '') or lancio:
            # risultato della ricerca: la scheda ha gia trama e immagini, info_url non serve
            try:
                info = getJson(getUrl(key['path_id']), session, (1,))['program_info']
                key = info
                info['description'] = info.get('vanity') or info.get('description', '')
            except Exception as e:
                # il titolo resta, con i dati dell'elenco
                logger.debug('Scheda non disponibile:', key.get('path_id'), e)
                info = {'images': key.get('immagini') or {'landscape': key.get('image', '')}}
                key = {'name': key.get('titolo') or key.get('toptitle', ''), 'weblink': key.get('url') or key.get('weblink', ''),
                       'path_id': key['path_id'], 'layout': 'multi'}
        else:
            # programmi e raccolte hanno gia trama e immagini nell'elenco: info_url serve per gli episodi (numeri di stagione
            # ed episodio) e quando manca qualcosa. Se non risponde restano i dati dell'elenco
            info = dict(key, description=key.get('vanity') or key.get('description', ''))
            if 'info_url' in key and not (key.get('layout') and key.get('images') and key.get('vanity')):
                res = requests.get(getUrl(key['info_url']))
                if res.status_code == 200:
                    info = res.json()

        details = info.get('details') or []
        for detail in details:
            if detail['key'] == 'season':
                s = scrapertools.find_single_match(detail['value'], r'(\d+)')
                if s: season = int(s)
            if detail['key'] == 'episode':
                e = scrapertools.find_single_match(detail['value'], r'(\d+)')
                if e: episode = int(e)

        images = info.get('images') or {}
        fanart = images.get('landscape', '')
        thumb = images.get('portrait_logo', '')
        if not thumb: thumb = fanart
        title = key.get('name') or key.get('title') or key.get('toptitle', '')
        if key.get('episode_title'):
            title = key.get('episode_title')
            if episode:
                title = '{:02d}. {}'.format(episode, title)
                if season:
                    title = '{}x{}'.format(season, title)

        it = item.clone(title=support.typo(title, 'bold'),
                        data='',
                        fulltitle=title,
                        show=title,
                        thumbnail= getUrl(thumb),
                        fanart=getUrl(fanart),
                        url=getUrl(key.get('weblink', '')),
                        video_url=getUrl(key['path_id']),
                        season=season,
                        episode=episode,
                        plot=info.get('description', ''),
                        order=n)

        if 'Genere' not in key.get('sub_type', '') and ('layout' not in key or key['layout'] == 'single'):
            it.action = 'findvideos'
            it.contentTitle = it.fulltitle
            if '/dirette/' not in it.video_url:                  # punto di visione e spunta senza TMDB, non per le dirette
                it.resume_id = 'raiplay:' + it.video_url
        else:
            it.action = 'episodios'
            it.contentSerieName = it.fulltitle
        return it

    itemlist = []
    session = requests.Session()
    with futures.ThreadPoolExecutor() as executor:
        itlist = [executor.submit(itInfo, n, it, item) for n, it in enumerate(items)]
        itemlist = results(itlist)
    itemlist.sort(key=lambda it: it.order)
    return itemlist

