# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per Sky Video
# ------------------------------------------------------------

import re, sys
from core import support, httptools
from platformcode import logger

if sys.version_info[0] >= 3:
    from urllib.parse import urlencode
else:
    from urllib import urlencode

host = 'https://video.sky.it'
api_url = 'https://video.sky.it/api/v1'
per_page = 20
max_pages = 5

@support.menu
def mainlist(item):
    top =  [('Dirette {bold}', ['', 'live'])]

    search = ''
    return locals()

def search(item, text):
    # con l'apostrofo il sito risponde con un errore
    item.text = re.sub('[\'"]+', ' ', text).strip()
    item.page = 0
    try:
        return peliculas(item)
    except Exception:
        import traceback
        logger.error(traceback.format_exc())
        return []

def live(item):
    itemlist = [item.clone(title=support.typo('TV8', 'bold'), fulltitle='TV8', url= api_url + '/getLivestream?id=7', action='findvideos', forcethumb = True, no_return=True),
                item.clone(title=support.typo('Cielo', 'bold'), fulltitle='Cielo', url= api_url + '/getLivestream?id=2', action='findvideos', forcethumb = True, no_return=True),
		item.clone(title=support.typo('Sky TG24', 'bold'), fulltitle='Sky TG24', url= api_url + '/getLivestream?id=1', action='findvideos', forcethumb = True, no_return=True)]

    return support.thumb(itemlist, live=True)

def peliculas(item):
    itemlist = []
    page = int(item.page or 0)
    altre = True

    # lo sport viene escluso: si leggono piu pagine del sito finche l'elenco non ha abbastanza video
    for _ in range(max_pages):
        # secure=0: esclude i video protetti (quasi tutti di Sky Sport), che non partirebbero
        params = {'text': item.text, 'secure': 0, 'page': page, 'count': per_page, 'total': 1, 'ordby': 'm', 'sort': 'd'}
        json = httptools.downloadpage(api_url + '/getVideoDataSearch?' + urlencode(params)).json
        page += 1

        for video in json.get('assets') or []:
            # solo i video visibili senza abbonamento
            if video.get('access_type'): continue
            if 'sport' in (video.get('channel'), video.get('subchannel')): continue
            thumb = video.get('video_still') or video.get('thumb')
            itemlist.append(item.clone(title=support.typo(video['title'], 'bold'), fulltitle=video['title'], show=video['title'],
                                       url=api_url + '/getVideoData?id=%s' % video['asset_id'], action='findvideos',
                                       thumbnail=thumb, fanart=thumb, plot=video.get('short_desc', ''), no_return=True))

        altre = page * per_page < int(json.get('total') or 0)
        if not altre or len(itemlist) >= per_page: break

    if altre and itemlist:
        support.nextPage(itemlist, item.clone(page=page), function_or_level='peliculas')
    return itemlist

def findvideos(item):
    json = httptools.downloadpage(item.url).json

    item = item.clone(server='directo', url=json.get('streaming_url') or json['hls_url'], action='play', manifest='hls')
    return support.server(item, itemlist=[item], Download=False, Videolibrary=False)
