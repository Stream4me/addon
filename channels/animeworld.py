# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per animeworld
# thanks to fatshotty
# ----------------------------------------------------------

from core import httptools, support, config, jsontools
import re

host = support.config.get_channel_url()
__channel__ = 'animeworld'
cookie = support.config.get_setting('cookie', __channel__)
headers = [['Cookie', cookie]]


def get_cookie(data):
    global cookie, headers
    cookie = support.match(data, patron=r'document.cookie="([^\s]+)').match
    support.config.set_setting('cookie', cookie, __channel__)
    headers = [['Cookie', cookie]]


def get_data(item):
    url = httptools.downloadpage(item.url, headers=headers, follow_redirects=True, only_headers=True).url
    data = support.match(url, headers=headers, follow_redirects=True).data
    if 'SecurityAW' in data:
        get_cookie(data)
        data = get_data(item)
    return data


def order():
    return str(support.config.get_setting("order", __channel__))


@support.menu
def mainlist(item):
    anime=['/filter?sort=',
           ('ITA',['/filter?dub=1&sort=', 'menu', 'dub=1']),
           ('SUB-ITA',['/filter?dub=0&sort=', 'menu', 'dub=0']),
           ('In Corso', ['/ongoing', 'peliculas','noorder']),
           ('Ultimi Episodi', ['/updated', 'peliculas', 'updated']),
           ('Nuove Aggiunte',['/newest', 'peliculas','noorder' ]),
           ('Generi',['/?d=1','genres',])]
    search = ''     # una ricerca sola per film e serie: con quella di "anime" la ricerca globale dei film salta il canale
    return locals()


@support.scrape
def genres(item):
    action = 'peliculas'
    data = get_data(item)

    patronBlock = r'dropdown[^>]*>\s*Generi\s*<span.[^>]+>(?P<block>.*?)</ul>'
    patronMenu = r'<input.*?name="(?P<name>[^"]+)" value="(?P<value>[^"]+)"\s*>[^>]+>(?P<title>[^<]+)</label>'

    def itemHook(item):
        item.url = host + '/filter?' + item.name + '=' + item.value + '&sort='
        return item
    return locals()


@support.scrape
def menu(item):
    action = 'submenu'
    data = get_data(item)
    patronMenu=r'<button[^>]+>\s*(?P<title>[A-Za-z0-9]+)\s*<span.[^>]+>(?P<other>.*?)</ul>'
    def itemlistHook(itemlist):
        itemlist.insert(0, item.clone(title=support.typo('Tutti','bold'), action='peliculas'))
        itemlist.append(item.clone(title=support.typo('Cerca...','bold'), action='search', search=True, thumbnail=support.thumb('search.png')))
        return itemlist
    return locals()


@support.scrape
def submenu(item):
    action = 'peliculas'
    data = item.other
    patronMenu = r'<input.*?name="(?P<name>[^"]+)" value="(?P<value>[^"]+)"\s*>[^>]+>(?P<title>[^<]+)<\/label>'
    def itemHook(item):
        item.url = '{}/filter?{}={}&{}{}'.format(host, item.name, item.value, item.args, ('&sort=' if item.name != 'sort' else ''))
        return item
    return locals()


def newest(categoria):
    support.info(categoria)
    item = support.Item()
    lang = config.get_setting('lang', channel=item.channel)
    try:
        if categoria == "anime":
            item.url = host
            item.args = "updated"
            return peliculas(item)
    except:
        import sys
        for line in sys.exc_info():
            support.logger.error("{0}".format(line))
        return []


def search(item, text):
    support.info(text)
    if item.search:
        item.url = '{}/filter?{}&keyword={}&sort='.format(host, item.args, text)
    else:
        lang = ['?', '?dub=1&', '?dub=0&'][config.get_setting('lang', channel=item.channel)]
        item.url = '{}/filter{}&keyword={}&sort='.format(host, lang, text)
    try:
        return peliculas(item)
    except:
        import sys
        for line in sys.exc_info():
            support.logger.error("%s" % line)
        return []


@support.scrape
def peliculas(item):
    data = get_data(item)
    anime = True
    if item.args not in ['noorder', 'updated'] and not item.url[-1].isdigit(): item.url += order()
    data = get_data(item)

    if item.args == 'updated':
        item.contentType='episode'
        patron=r'<div class="inner">\s*<a href="(?P<url>[^"]+)" class[^>]+>\s*<img.*?src="(?P<thumb>[^"]+)" alt?="(?P<title>[^\("]+)(?:\((?P<lang>[^\)]+)\))?"[^>]+>[^>]+>\s*(?:<div class="[^"]+">(?P<type>[^<]+)</div>)?(?:[^>]+>){2,4}\s*<div class="ep">[^\d]+(?P<episode>\d+)[^<]*</div>'
        action='findvideos'
    else:
        patron= r'<div class="inner">\s*<a href="(?P<url>[^"]+)" class[^>]+>\s*<img.*?src="(?P<thumb>[^"]+)" alt?="(?P<title>[^\("]+)(?:\((?P<year>\d+)\) )?(?:\((?P<lang>[^\)]+)\))?(?P<title2>[^"]+)?[^>]+>[^>]+>(?:\s*<div class="(?P<l>[^"]+)">[^>]+>)?\s*(?:<div class="[^"]+">(?P<cat>[^<]+)</div>)?'
        item.contentType='undefined'
        action='check'

    patronNext=r'<a href="([^"]+)" class="[^"]+" id="go-next'
    def itemHook(item):
        if item.contentType == 'undefined':
            # sul sito solo film e special hanno l'etichetta (Movie, Special), le serie TV nessuna; senza
            # DUB l'etichetta finisce in l. Con il tipo giusto TMDB cerca solo tra i film o solo tra le serie
            item.contentType = 'movie' if 'movie' in [str(item.l).lower(), str(item.cat).strip().lower()] else 'tvshow'
            if item.contentType == 'movie':
                from channels import tmdb_anime
                tmdb_anime.ripresa(item)        # punto di visione del film anche nell'elenco
        elif item.action == 'findvideos':
            from channels import tmdb_anime
            tmdb_anime.ripresa(item)            # "Ultimi Episodi": l'id TMDB si sa solo aprendo l'episodio
        if not item.contentLanguage:
            if 'dub=1' in item.url or item.l == 'dub':
                item.contentLanguage = 'ITA'
                item.title += support.typo(item.contentLanguage,'_ [] color std')
            else:
                item.contentLanguage = 'Sub-ITA'
                item.title += support.typo(item.contentLanguage,'_ [] color std')
        return item
    return locals()

def check(item):
    item.data = httptools.downloadpage(item.url).data
    if support.match(item.data, patron='Episodi.*?<dd>1</dd>.*?Stato:.*?Finito</').match == '':
        item.contentType = 'tvshow'
        return episodios(item)
    else:
        return findvideos(item)


@support.scrape
def episodios(item):
    data = get_data(item)
    anime = True
    pagination = 50
    patronBlock= r'<div class="server\s*active\s*"(?P<block>.*?)(?:<div class="server|<link)'
    patron = r'<li[^>]*>\s*<a.*?href="(?P<url>[^"]+)"[^>]*>(?P<episode>[^-<]+)(?:-(?P<episode2>[^<]+))?'
    def itemHook(item):
        item.number = support.re.sub(r'\[[^\]]+\]', '', item.title)
        item.title += support.typo(item.fulltitle,'-- bold')
        return item
    def fullItemlistHook(itemlist):
        return collega(itemlist, item, data)
    action='findvideos'    
    return locals()


def collega(itemlist, item, pagina):
    # numeri di TMDB per Trakt, i titoli restano quelli del sito
    from channels import tmdb_anime
    if itemlist and not tmdb_anime.dalla_videoteca():
        numeri = [int(n) for n in support.match(pagina, patron=r'data-episode-num="(\d+)').matches]
        tmdb_anime.collega(itemlist, item, tmdb_anime.scheda_pagina(item, pagina, max(numeri or [0])))
    return itemlist


def episodio_successivo(item):
    # chiamata da platformcode/next_episode.py
    from channels import tmdb_anime
    return tmdb_anime.successivo(item, episodios, item.url.rsplit('/', 1)[0])


def findvideos(item):
    import time
    import re
    support.info(item)
    itemlist = []
    urls = []
    resp = support.match(get_data(item), headers=headers, patron=r'data-name="(\d+)">([^<]+)<')
    data = resp.data

    from channels import tmdb_anime
    if not item.global_search and not tmdb_anime.dalla_videoteca():
        if not item.number and item.episode:
            # aperto da "Ultimi Episodi": si usa la pagina gia letta per avere i numeri di TMDB
            item.number = str(item.episode)
            collega([item], item, data)
        elif not item.number:
            tmdb_anime.film_pagina(item, data)      # film e video singoli: check li apre senza elenco
        tmdb_anime.registra(item)

    for ID, name in resp.matches:
        if not item.number: item.number = support.match(item.title, patron=r'(\d+) -').match
        match = support.match(data, patronBlock=r'data-name="' + ID + r'"[^>]+>(.*?)(?:<div class="(?:server|download)|link)', patron=r'data-id="([^"]+)" data-episode-num="' + (item.number if item.number else '1') + '"' + r'.*?href="([^"]+)"').match
        if match:
            epID, epurl = match
            dataJson = support.match(host + '/api/episode/serverPlayerAnimeWorld?id=' + epID, headers=headers).data
            match_mp4 = re.search(r'<source\s+src="([^"]+\.mp4)"', dataJson)
            if match_mp4:
                mp4_url = match_mp4.group(1)
                title = support.match(mp4_url, patron=r'http[s]?://(?:www.)?([^.]+)', string=True).match
                itemlist.append(item.clone(action="play", title=title, url=mp4_url, server='directo'))
            else:
                urls.append(epurl)
    return support.server(item, urls, itemlist)