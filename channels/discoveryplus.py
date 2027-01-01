# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per Discovery (Nove, Real Time, DMAX, Giallo, HGTV, Food Network, Discovery, Discovery Turbo, K2, Frisbee)
# Solo dirette e contenuti gratuiti dei siti ufficiali
# ------------------------------------------------------------

import base64, re, struct, sys, threading, time, uuid

from core import httptools, jsontools, scrapertools, support
from platformcode import config, logger

if sys.version_info[0] >= 3:
    from concurrent import futures
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from socketserver import ThreadingMixIn
    from urllib.parse import quote, unquote
else:
    from concurrent_py2 import futures
    from BaseHTTPServer import BaseHTTPRequestHandler, HTTPServer
    from SocketServer import ThreadingMixIn
    from urllib import quote, unquote

typo = support.typo
host = support.config.get_channel_url()
api = 'https://public.aurora.enhanced.live'
images = 'https://d2v9mhsiek5lbq.cloudfront.net/'
dplus = 'https://default.any-any.prd.api.discoveryplus.com'

# nome per l'ordine delle dirette, titolo, sito nell'API, id della diretta, pagina dei programmi
# K2 e Frisbee non hanno un sito: si usa la diretta di Mediaset e, se non risponde, quelle di Discovery
sites = [('NOVE', 'Nove', 'nove', '3', 'programmi-nove'),
         ('Real Time', 'Real Time', 'realtime', '2', 'programmi-real-time'),
         ('Food Network', 'Food Network', 'foodnetwork', '6', 'programmi-food-network'),
         ('Giallo', 'Giallo', 'giallo', '27', 'programmi'),
         ('DMAX', 'DMAX', 'dmaxit', '4', 'programmi-dmax'),
         ('K2', 'K2', '', '24', ''),
         ('Frisbee', 'Frisbee', '', '26', ''),
         ('HGTV', 'HGTV', 'hgtvit', '13', 'programmi-hgtv'),
         ('Discovery', 'Discovery', 'discoverychannelit', '12', 'programmi'),
         ('Motor Trend', 'Discovery Turbo', 'motortrend', '11', 'programmi')]

# dirette su Mediaset, senza DRM
mediaset = 'https://live02-seg.msf.cdn.mediaset.net/live/ch-{0}/{0}-clr.isml/index.m3u8'
mediaset_lives = {'K2': '2k', 'Frisbee': 'fk'}


@support.menu
def mainlist(item):
    top = [('Dirette {bold}', ['', 'live']),
           ('Programmi {bullet bold tv}', ['', 'programs'])]

    search = ''

    return locals()


def get_json(path, site, extra=''):
    url = '{}/site/{}/?include=default&filter[environment]={}&v=2{}'.format(api, path, site, extra)
    return download(url)


def download(url, **args):
    # le pagine dei programmi con molti video possono metterci diversi secondi
    data = getattr(httptools.downloadpage(url, timeout=30, **args), 'json', None)
    return data if isinstance(data, dict) else {}


def search(item, text):
    logger.debug(text)
    # si cerca nei titoli degli elenchi: la ricerca del sito non dice quali programmi sono gratuiti
    words = scrapertools.slugify(text).split('-')
    try:
        return [it for it in all_shows(item) if all(w in scrapertools.slugify(it.fulltitle) for w in words)]
    except:
        for line in sys.exc_info():
            logger.error('%s' % line)
        return []


def live(item):
    logger.debug()
    itemlist = [item.clone(title=typo(title, 'bold'), fulltitle=name, name=title, channelid=channel, action='findvideos', forcethumb=True, no_return=True)
                for name, title, site, channel, page in sites]

    return support.thumb(itemlist, live=True)


def programs(item):
    logger.debug()
    itemlist = [item.clone(title=typo('Tutti', 'bold'), site='', action='peliculas')]
    itemlist += [item.clone(title=typo(s[1], 'bold'), site=s[2], action='peliculas') for s in sites if s[4]]
    return support.thumb(itemlist)


def all_shows(item):
    itemlist = []
    with futures.ThreadPoolExecutor() as executor:
        for found in executor.map(lambda s: peliculas(item.clone(site=s[2])), [s for s in sites if s[4]]):
            itemlist += found
    itemlist.sort(key=lambda it: it.fulltitle)
    # lo stesso programma su piu' canali puo' avere puntate diverse: si indica il canale
    names = dict((s[2], s[1]) for s in sites)
    titles = [it.fulltitle for it in itemlist]
    for it in itemlist:
        if titles.count(it.fulltitle) > 1:
            it.title += typo(names[it.site], '_ [] color std')
    return itemlist


def peliculas(item):
    logger.debug()
    if not item.site:
        return all_shows(item)
    site = [s for s in sites if s[2] == item.site][0]
    data = get_json('page/' + site[4], site[2])
    itemlist = shows(item, site, [it for block in data.get('blocks', []) for it in block.get('items') or []])
    itemlist.sort(key=lambda it: it.fulltitle)
    return itemlist


def shows(item, site, data):
    # sonicOverrideEnabled: programmi con video gratuiti sul sito. Gli altri sono solo su discovery+
    itemlist = []
    for it in data:
        if it.get('type') != 'showpage' or not (it.get('attributes') or {}).get('sonicOverrideEnabled'):
            continue
        thumbs = dict((m['role'], image(m['media'].get('imageServiceKey'))) for m in it.get('metaMedia') or [])
        itemlist.append(item.clone(title=typo(it['title'], 'bold'),
                                   fulltitle=it['title'],
                                   show=it['title'],
                                   contentSerieName=it['title'],
                                   contentType='tvshow',
                                   plot=it.get('subtitle') or it.get('metaDescription') or '',
                                   site=site[2],
                                   program=it['slug'],
                                   parent=site[4],
                                   thumbnail=thumbs.get('preview') or thumbs.get('default') or item.thumbnail,
                                   fanart=thumbs.get('default') or item.fanart,
                                   disable_videolibrary=True,
                                   action='seasons'))
    return itemlist


def seasons(item):
    logger.debug()
    episodes, clips = videos(item)
    numbers = sorted(set(it['seasonNumber'] or 0 for it in episodes))
    itemlist = [item.clone(title=typo('Stagione {}'.format(n) if n else 'Puntate', 'bold'), season=n, contentSeason=n, contentType='season', action='episodios')
                for n in numbers]
    if clips:
        itemlist.append(item.clone(title=typo('Clip', 'bold'), clips=True, contentType='season', action='episodios'))
    if len(itemlist) == 1:
        return episodios(itemlist[0])
    if not itemlist:
        itemlist = [item.clone(title='Nessun contenuto gratuito disponibile', action='', thumbnail=support.thumb('info'))]
    return itemlist


def episodios(item):
    logger.debug()
    itemlist = []
    episodes, clips = videos(item)

    for it in clips if item.clips else [e for e in episodes if (e['seasonNumber'] or 0) == item.season]:
        number = 0 if item.clips else it.get('episodeNumber') or 0
        title = '{}x{:02d} - {}'.format(item.season, number, it['title']) if item.season and number else it['title']
        video = item.clone(title=typo(title, 'bold'),
                           contentType='episode',
                           plot=it.get('description') or '',
                           thumbnail=poster(it) or item.thumbnail,
                           videoid=it['id'],
                           action='findvideos')
        video.infoLabels['title'] = it['title']
        video.infoLabels['duration'] = int((it.get('videoDuration') or 0) / 1000)
        if item.season and number:
            video.contentSeason = item.season
            video.contentEpisodeNumber = number
        itemlist.append(video)

    if not item.clips:
        itemlist.sort(key=lambda it: it.contentEpisodeNumber or 0)
    return itemlist


def videos(item):
    # puntate intere e clip gratuite della pagina del programma
    data = get_json('page/' + item.program, item.site, '&parent_slug=' + item.parent)
    episodes, clips = [], []
    for block in data.get('blocks', []):
        if block.get('type') not in ['sonicShowBlock', 'sonicPlaylistBlock']:
            continue
        for it in block.get('items') or []:
            if it.get('type') != 'video' or (it.get('package') or {}).get('type') != 'free':
                continue
            group = episodes if block['type'] == 'sonicShowBlock' else clips
            if group is clips and not same_show(item.fulltitle, (it.get('show') or {}).get('title') or ''):
                continue  # la pagina propone anche clip di altri programmi
            if it['id'] not in [v['id'] for v in group]:
                group.append(it)
    return episodes, clips


def same_show(program, show):
    program, show = [' '.join(scrapertools.slugify(t).split('-')) for t in (program, show)]
    return bool(show) and (program in show or show in program)


def image(key):
    if not key:
        return ''
    data = {'bucket': 'loma-media-it', 'key': key, 'edits': {'resize': {'fit': 'cover', 'width': 800}}}
    return images + base64.b64encode(jsontools.dump(data).encode('utf-8')).decode('utf-8').replace('\n', '')


def poster(it):
    return quote((it.get('poster') or {}).get('src') or '', safe=':/?=&%')


def findvideos(item):
    logger.debug()
    url = get_stream(item)
    if not url:
        return [] if item.videoid else live_dplus(item)
    video = item.clone(server='directo', url=url, manifest='hls')
    return support.server(item, itemlist=[video], Download=False, Videolibrary=False)


def get_stream(item):
    # indirizzo del video senza DRM, vuoto se non c'e' o se la diretta non risponde
    if not item.videoid and item.name in mediaset_lives:
        url = mediaset.format(mediaset_lives[item.name])
        if httptools.downloadpage(url, timeout=10).code == 200:
            return url

    token = download('{}/token?realm=it'.format(api)).get('data', {}).get('attributes', {}).get('token', '')
    content = 'video' if item.videoid else 'channel'
    post = {content + 'Id': item.videoid or item.channelid,
            'deviceInfo': {'adBlocker': False, 'drmSupported': False, 'hdrCapabilities': ['SDR'], 'hwDecodingCapabilities': [],
                           'soundCapabilities': ['STEREO'], 'screen': {'width': 1920, 'height': 1080}, 'player': {'width': 1920, 'height': 1080}},
            'wisteriaProperties': {'platform': 'desktop', 'product': 'dplus_emea', 'siteId': 'dplus_it', 'sessionId': uuid.uuid4().hex,
                                   'device': {'type': 'desktop', 'browser': {'name': 'chrome', 'version': support.config.get_setting('chrome_ua_version')}},
                                   'streamProvider': {'suspendBeaconing': 0, 'hlsVersion': 6, 'pingConfig': 1}}}
    data = download('{}/playback/v3/{}PlaybackInfo'.format(api, content), post=jsontools.dump(post),
                    headers=[['Authorization', 'Bearer ' + token], ['Content-Type', 'application/json']])

    for stream in data.get('data', {}).get('attributes', {}).get('streaming', []):
        if stream.get('type') == 'hls' and not stream.get('protection', {}).get('drmEnabled'):
            if item.videoid or httptools.downloadpage(stream['url'], timeout=10).code == 200:
                return stream['url']
    logger.info('video non disponibile: {}'.format(data.get('errors') or item.fulltitle))
    return ''


def live_dplus(item):
    # diretta di discovery+ per chi non ha un accesso, con la licenza Widevine del sito
    windows = config.get_system_platform() == 'windows'
    site = 'https://www.discoveryplus.com'
    agent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36'
    common = [['User-Agent', agent], ['Accept', '*/*'], ['Accept-Language', 'it-IT,it;q=0.9,en;q=0.8'], ['Referer', site + '/'], ['Origin', site],
              ['Sec-Fetch-Dest', 'empty'], ['Sec-Fetch-Mode', 'cors'], ['Sec-Fetch-Site', 'same-site'],
              ['x-disco-params', 'realm=bolt,bid=dplus,features=ar']]
    client = common + [['x-disco-client', 'WEB:17:dotcom-dplus:22.1.0'],
                       ['x-device-info', 'dotcom-dplus/22.1.0 ({}; {}/{})'.format('desktop/desktop; Windows/10' if windows else 'Samsung/SM-S928B; Android/17',
                                                                                  uuid.uuid4(), uuid.uuid4())],
                       ['x-wbd-device-consent', 'gpc=0'], ['x-wbd-preferred-language', 'it-IT,en-US'], ['x-wbd-time-zone', 'Europe/Rome']]
    token = download(dplus + '/v2_token?realm=bolt', headers=client).get('data', {}).get('attributes', {}).get('token', '')
    if not token:
        return []
    client = common + [['Authorization', 'Bearer ' + token], ['x-disco-client', 'WEB:UNKNOWN:dplus_us:2.46.0'],
                       ['x-device-info', 'dplus_us/2.46.0 (desktop/desktop; Windows/10; {})'.format(uuid.uuid4().hex)]]
    key = lambda name: name.lower().replace(' ', '')
    channel = [c for c in download(dplus + '/cms/routes/home?include=default&decorators=playbackAllowed', headers=client).get('included', [])
               if c['type'] == 'distributionChannel' and key(c['attributes'].get('name', '')) == key(item.name or item.fulltitle)]
    if not channel:
        return []

    post = {'appBundle': 'com.wbd.stream', 'applicationSessionId': str(uuid.uuid4()), 'playbackSessionId': str(uuid.uuid4()),
            'consumptionType': 'streaming', 'editId': channel[0]['relationships']['edit']['data']['id'], 'firstPlay': False, 'gdpr': False,
            'userPreferences': {'uiLanguage': 'it'},
            'capabilities': {'manifests': {'formats': {'dash': {}}},
                             'codecs': {'audio': {'decoders': [{'codec': 'aac', 'profiles': ['lc', 'he', 'hev2', 'xhe']}]},
                                        'video': {'decoders': [{'codec': 'h264', 'maxLevel': '4.2', 'profiles': ['baseline', 'main', 'high'],
                                                                'levelConstraints': {'framerate': {'max': 60, 'min': 0}, 'height': {'max': 1080, 'min': 48},
                                                                                     'width': {'max': 1920, 'min': 48}}}],
                                                  'hdrFormats': []}},
                             'contentProtection': {'contentDecryptionModules': [{'drmKeySystem': 'widevine', 'maxSecurityLevel': 'L3'}]},
                             'devicePlatform': {'memory': {'allocatedMemory': 0, 'freeAvailableMemory': 1000000000},
                                                'network': {'capabilities': {'protocols': {'http': {'byteRangeRequests': True}}},
                                                            'lastKnownStatus': {'networkTransportType': 'unknown'}},
                                                'videoSink': {'capabilities': {'colorGamuts': ['standard'], 'hdrFormats': []},
                                                              'lastKnownStatus': {'height': 1080, 'width': 1920}}}},
            'deviceInfo': {'browser': {'name': 'chrome', 'version': '122.0.0.0'}, 'deviceId': '', 'deviceType': 'desktop',
                           'player': {'mediaEngine': {'name': 'html5', 'version': '1'}, 'playerView': {'height': 1080, 'width': 1920},
                                      'sdk': {'name': 'player-sdk-js', 'version': '0.0.0'}}}}
    data = download(dplus + '/playback-orchestrator/any/playback-orchestrator/v1/playbackInfo', post=jsontools.dump(post),
                    headers=client + [['Content-Type', 'application/json']])
    url = data.get('manifest', {}).get('url')
    if not url:
        logger.info('diretta non disponibile: ' + item.fulltitle)
        return []

    if windows:
        # Kodi su Windows non e' un player verificato: il server rifiuta la licenza se si chiedono anche le chiavi dell'alta qualita'
        url = local_manifest(url)

    # referer corto: con l'indirizzo lungo del manifest il server risponde 431
    video = item.clone(server='directo', url=url, manifest='mpd', referer=site + '/')
    license = data.get('drm', {}).get('schemes', {}).get('widevine', {}).get('licenseUrl')
    if license:
        video.drm = 'com.widevine.alpha'
        video.license = license + '|Content-Type=application/octet-stream&Origin={0}&Referer={0}/&User-Agent={1}|R{{SSM}}|'.format(site, agent)
    return support.server(video, itemlist=[video], Download=False, Videolibrary=False)


# ---- dirette in qualita' SD (solo Windows) ----

max_height = 576
widevine = uuid.UUID('edef8ba9-79d6-4ace-a3c8-27dcd51d21ed').bytes
server = {'current': None, 'last': 0}


class ManifestServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class ManifestHandler(BaseHTTPRequestHandler):
    # da' a Kodi il manifest con il solo audio e il video SD. Video e licenza vanno direttamente al sito
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/dash+xml')
        self.end_headers()

    def do_GET(self):
        server['last'] = time.time()
        url = unquote(self.path.split('?u=', 1)[-1])
        response = httptools.downloadpage(url, timeout=10) if url.startswith('https://') else None
        if not response or response.code != 200:
            logger.error('manifest non disponibile: {}'.format(response.code if response else url[:80]))
            return self.send_error(502)
        body = sd_manifest(response.data, url).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/dash+xml')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def local_manifest(url):
    close_server(server['current'])
    srv = server['current'] = ManifestServer(('127.0.0.1', 0), ManifestHandler)
    server['last'] = time.time()
    for target, args in ((srv.serve_forever, ()), (watch_server, (srv,))):
        thread = threading.Thread(target=target, args=args)
        thread.daemon = True
        thread.start()
    return 'http://127.0.0.1:{}/manifest.mpd?u={}'.format(srv.server_address[1], quote(url, safe=''))


def watch_server(srv):
    # Kodi richiede il manifest ogni pochi secondi: se smette, o se si chiude, il server non serve piu'
    import xbmc
    monitor = xbmc.Monitor()
    player = xbmc.Player()
    while server['current'] is srv and not monitor.waitForAbort(1):
        if not player.isPlaying() and time.time() - server['last'] > 30:
            break
    close_server(srv)


def close_server(srv):
    if srv and server['current'] is srv:
        server['current'] = None
        srv.shutdown()
        srv.server_close()


def sd_manifest(data, url):
    keys = set()
    for block in re.findall(r'<AdaptationSet.*?</AdaptationSet>', data, re.S):
        heights = [int(h) for h in re.findall(r'\bheight="(\d+)"', block)]
        if 'contentType="image"' in block or (heights and max(heights) > max_height):
            data = data.replace(block, '')
        else:
            keys.update(uuid.UUID(key).bytes for key in re.findall(r'default_KID="([^"]+)"', block))

    def pssh(match):
        box = base64.b64decode(match.group(2))
        if box[12:28] != widevine:
            return match.group(0)
        content = b''.join(b'\x12\x10' + key for key in sorted(keys))
        box = box[4:28] + struct.pack('>I', len(content)) + content
        return match.group(1) + base64.b64encode(struct.pack('>I', len(box) + 4) + box).decode('utf-8') + match.group(3)

    data = re.sub(r'(pssh[^>]*>)\s*([A-Za-z0-9+/=]+)\s*(<)', pssh, data)
    # gli indirizzi dei segmenti sono relativi al manifest originale
    base = '<BaseURL>{}/</BaseURL>'.format(url.split('?')[0].rsplit('/', 1)[0])
    return re.sub(r'<MPD[^>]*>', lambda m: m.group(0) + base, data, count=1)
