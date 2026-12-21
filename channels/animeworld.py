# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per animeworld
# thanks to fatshotty
# ----------------------------------------------------------

from core import httptools, support, config, jsontools
import re
import time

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
    def itemlistHook(itemlist):
        # il sito non ha titoli doppiati di tipo Music: in ITA la voce darebbe un elenco vuoto
        if 'dub=1' in (item.args or ''):
            itemlist = [i for i in itemlist if not (i.name == 'type' and i.value == '5')]
        return itemlist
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

        def fullItemlistHook(itemlist):
            # i siti scrivono la nuova stagione con un numero ("Hell's Paradise 2", "Mob Psycho 100 II"): se TMDB
            # non trova la serie con il titolo intero, riprova senza il numero. Gira dopo TMDB
            from core import tmdb
            romani = ['II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X']
            for it in itemlist:
                # le voci del sito sono 'undefined': conta la scheda TMDB, se c'e
                if it.contentType != 'tvshow' and it.infoLabels.get('mediatype') != 'tvshow':
                    continue
                nome = it.fulltitle or it.contentSerieName    # il nome cercato puo essere gia tagliato al trattino
                numero = support.match(nome, patron=r'^(.+?)\s+(\d{1,2}|[IVX]+)$').match
                if not numero or not (numero[1] in romani or numero[1].isdigit() and 2 <= int(numero[1]) <= 20):
                    continue
                # gia trovata: vale solo se la scheda contiene il titolo del sito. Senza risultati TMDB taglia il
                # titolo al trattino ("Shangri-La Frontier 3" diventa "Shangri") e trova un'altra serie
                if it.infoLabels.get('tmdb_id'):
                    nomi = ' '.join([it.infoLabels.get('title') or '', it.infoLabels.get('originaltitle') or '']).lower()
                    if numero[0].lower() in nomi:
                        continue
                    # scheda sbagliata: via, meglio nessuna
                    it.infoLabels = {'mediatype': 'tvshow', 'tvshowtitle': nome, 'title': nome}
                prova = it.clone(contentSerieName=numero[0])
                tmdb.set_infoLabels_item(prova, True)
                if prova.infoLabels.get('tmdb_id'):
                    it.infoLabels = prova.infoLabels
                    it.thumbnail, it.fanart = prova.thumbnail, prova.fanart
            from channels import tmdb_anime
            tmdb_anime.schede_film(itemlist, lambda it: _id_sito(get_data(it)), get_data)
            # ancora senza scheda (special, titoli con sottotitolo): la pagina dell'anime ha gli id AniList e
            # MyAnimeList, la tabella Anime-ids dice a quale scheda TMDB corrispondono. Una pagina in piu, solo per
            # questi titoli
            mancanti = [it for it in itemlist if it.contentType in ['tvshow', 'movie'] and it.url
                        and not it.infoLabels.get('tmdb_id')]
            if mancanti:
                from channels import tmdb_anime
                from concurrent import futures
                def da_tabella(it):
                    # gli id AniList e MyAnimeList di una pagina non cambiano: si leggono una volta sola. Una
                    # pagina senza id si rilegge dopo FILM_RIPROVA (il sito puo aggiungerli)
                    noto = tmdb_anime._noti().get('ids:' + it.url)
                    if isinstance(noto, list):
                        anilist, mal = noto
                    elif isinstance(noto, float) and time.time() - noto < tmdb_anime.FILM_RIPROVA:
                        return
                    else:
                        try:
                            pagina = get_data(it)
                        except Exception:
                            return
                        if not pagina:
                            return
                        anilist = support.match(pagina, patron=r'anilist\.co/anime/(\d+)').match
                        mal = support.match(pagina, patron=r'myanimelist\.net/anime/(\d+)').match
                        tmdb_anime._ricorda('ids:' + it.url, [anilist, mal] if anilist or mal else time.time())
                    if tmdb_anime.speciale(anilist, mal):
                        tmdb_anime.scheda_speciale(it, mal)
                        return
                    trovato = tmdb_anime.da_id(anilist, mal) if anilist or mal else None
                    # un film registrato tra gli speciali di una serie resta un film: l'id lo da id_film al play
                    if not trovato or (it.contentType == 'movie' and trovato[0] != 'movie'):
                        return
                    prova = it.clone(contentType=trovato[0])
                    prova.infoLabels['tmdb_id'] = trovato[1]
                    tmdb.set_infoLabels_item(prova, True)
                    if prova.infoLabels.get('tmdb_id'):
                        it.infoLabels = prova.infoLabels
                        it.thumbnail, it.fanart = prova.thumbnail, prova.fanart
                tmdb_anime._tabella()
                with futures.ThreadPoolExecutor(max_workers=5) as gruppo:
                    list(gruppo.map(da_tabella, mancanti))
                tmdb_anime.trame(itemlist, get_data)
            return itemlist

    patronNext=r'<a href="([^"]+)" class="[^"]+" id="go-next'
    def itemHook(item):
        if item.contentType == 'undefined':
            # sul sito solo film e special hanno l'etichetta (Movie, Special), le serie TV nessuna; senza
            # DUB l'etichetta finisce in l. Con il tipo giusto TMDB cerca solo tra i film o solo tra le serie
            item.contentType = 'movie' if 'movie' in [str(item.l).lower(), str(item.cat).strip().lower()] else 'tvshow'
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

    from channels import tmdb_anime
    videoteca = item.senza_titoli or tmdb_anime.dalla_videoteca(item)

    def fullItemlistHook(itemlist):
        # titoli e numeri di TMDB, dagli id AniList e MyAnimeList della pagina
        if not videoteca and not _rinumerato(item):
            _numera(item, [e for e in itemlist if e.action == 'findvideos'], data)
        return itemlist
    action='findvideos'    
    return locals()


def _id_sito(pagina):
    return (support.match(pagina, patron=r'anilist\.co/anime/(\d+)').match,
            support.match(pagina, patron=r'myanimelist\.net/anime/(\d+)').match)


def _numera(item, elementi, pagina, ultimo=None):
    from channels import tmdb_anime
    anilist, mal = _id_sito(pagina)
    tmdb_anime.numera([(e, e.number) for e in elementi], anilist, mal, ultimo)


def _rinumerato(item):
    # l'utente ha rinumerato la serie: il titolo ha gia il suo 1x01 davanti
    from platformcode import autorenumber
    serie = autorenumber.load(item).get((item.fulltitle or '').strip(), {})
    return bool(serie.get('episodes'))


def _tutti_episodi(item):
    # il nome find_episodes dice a support.scrape di dare l'elenco intero, senza pagine ne voci aggiunte
    def find_episodes():
        return episodios(item)
    return find_episodes()


def episodio_successivo(item):
    # chiamata da platformcode/next_episode.py: ogni episodio ha il suo indirizzo, si prende quello dopo nell'elenco
    from channels import tmdb_anime
    base = item.url.rsplit('/', 1)[0]
    serie = item.clone(url=base, action='episodios', contentType='tvshow', page=0, senza_titoli=True,
                       fulltitle=item.show or item.contentSerieName)
    # senza i dati dell'episodio in corso: con la stagione gia scritta support.scrape non legge l'elenco
    for chiave in ('season', 'episode', 'number'):
        serie.__dict__.pop(chiave, None)
    for chiave in ('season', 'episode', 'title', 'mediatype'):
        serie.infoLabels.pop(chiave, None)
    elenco = [e for e in _tutti_episodi(serie) if e.action == 'findvideos']
    indirizzi = [e.url.rstrip('/').rsplit('/', 1)[-1] for e in elenco]
    corrente = item.url.rstrip('/').rsplit('/', 1)[-1]
    if corrente not in indirizzi or indirizzi.index(corrente) + 1 >= len(elenco):
        return None
    prossimo = elenco[indirizzi.index(corrente) + 1]
    _numera(serie, [prossimo], get_data(serie), tmdb_anime.ultimo_numero(elenco))
    return tmdb_anime.successivo(item, prossimo)


def findvideos(item):
    import time
    import re
    support.info(item)
    itemlist = []
    urls = []
    resp = support.match(get_data(item), headers=headers, patron=r'data-name="(\d+)">([^<]+)<')
    data = resp.data

    from channels import tmdb_anime
    from platformcode import next_episode
    videoteca = tmdb_anime.dalla_videoteca(item)
    if not videoteca:
        if not item.number: item.number = support.match(item.title, patron=r'(\d+) -').match
        if item.contentType == 'movie':
            tmdb_anime.id_film(item, *_id_sito(data))
        elif item.contentType == 'episode' and not item.immagine_episodio and not item.auto_next:
            # aperto da "Ultimi Episodi": il numero non e ancora quello di TMDB
            item.number = item.number or str(item.episode or '')
            _numera(item, [item], data)

    for ID, name in resp.matches:
        if not item.number: item.number = support.match(item.title, patron=r'(\d+) -').match
        match = support.match(data, patronBlock=r'data-name="' + ID + r'"[^>]+>(.*?)(?:<div class="(?:server|download)|link)', patron=r'data-id="([^"]+)" data-episode-num="' + (item.number if item.number else '1') + '"' + r'.*?href="([^"]+)"').match
        if match:
            epID, epurl = match
            dataJson = support.match(host + '/api/episode/serverPlayerAnimeWorld?id=' + epID, headers=headers).data
            match_mp4 = re.search(r'<source\s+src="([^"]+\.mp4)"', dataJson)
            if match_mp4:
                mp4_url = match_mp4.group(1)
                # va sull'episodio: support.server copia da li la lingua delle voci
                item.contentLanguage = tmdb_anime.lingua_file(mp4_url) or item.contentLanguage
                title = support.match(mp4_url, patron=r'http[s]?://(?:www.)?([^.]+)', string=True).match
                itemlist.append(item.clone(action="play", title=title, url=mp4_url, server='directo',
                                           extraInfo=tmdb_anime.lingua_file(mp4_url)))
            else:
                # server esterni (Music: YouTube): l'indirizzo vero lo da l'api del sito
                esterno = support.match(host + '/api/episode/info?id=' + epID + '&alt=0', headers=headers,
                                        patron=r'"grabber"\s*:\s*"([^"]+)"').match
                urls.append(esterno.replace('\\/', '/') if esterno.startswith('http') else epurl)
    if not videoteca:
        tmdb_anime.numeri_sito(item)
        next_episode.registra(item)  # per la finestra dell'episodio successivo
    return support.server(item, urls, itemlist)