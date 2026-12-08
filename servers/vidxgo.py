# -*- coding: utf-8 -*-

import base64, json, re, sys, threading, time, traceback, uuid
import urllib.parse

from core import httptools
from platformcode import logger


HOST = 'https://v.vidxgo.co'

UA_CHROME = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
             '(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36')

PLAY_HEADERS = {
    'User-Agent':      UA_CHROME,
    'Referer':         HOST + '/',
    'Origin':          'https://v.vidxgo.co',
    'Sec-Fetch-Dest':  'empty',
    'Sec-Fetch-Mode':  'cors',
    'Sec-Fetch-Site':  'cross-site',
}

REFRESH_GRACE = 60
RELAY_CONNECT_TIMEOUT = 10
# Kodi rinuncia a una richiesta dopo 20 s: verso il CDN si resta sempre sotto, cosi' nessuna richiesta
# tiene occupato il player fino al suo timeout (playlist e sonde brevi, segmenti piu' lunghi)
TIMEOUT_PLAYLIST = (5, 8)
TIMEOUT_SEGMENTI = (10, 20)
# la pagina del player a volte impiega oltre 10 s a rispondere
TIMEOUT_PAGINA = 20
CACHE_PLAYLIST = 20  # secondi: una playlist piu' recente si serve senza rete
HB_INTERVALLO = 50
# prima dell'apertura del video possono esserci la scelta "Riproduci vidxgo" e la proposta di ripresa:
# il proxy aspetta la prima richiesta di Kodi senza fretta (un nuovo avvio lo chiude comunque)
ATTESA_AVVIO = 300
ATTIVO = 10  # secondi dall'ultima richiesta in cui il proxy si considera in uso senza chiedere a Kodi
POLL = 1

_PROXY = {'server': None, 'port': 0, 'base': '', 'imdb': '', 'fresh_query': '',
          'dur': 0, 't0': 0.0, 'last_hb': 0.0, 'expire_ms': 0,
          'hb_type': 'movie', 'last_req': 0.0, 'richieste': 0, 'embed_url': ''}
_HB = {'sid': ''}
_CACHE = {}  # path della playlist -> (istante, content-type, corpo riscritto)
_STOP = {'thread': None}  # invio dello stop al sito ancora in corso
_REFRESH_LOCK = threading.Lock()
_SESSION = [None]


def _sessione():
    if _SESSION[0] is None:
        import requests
        s = requests.Session()
        s.headers.update(PLAY_HEADERS)
        s.headers['Accept-Encoding'] = 'identity'
        _SESSION[0] = s
    return _SESSION[0]


def _scadenza_vicina():
    exp = _PROXY.get('expire_ms') or 0
    if not exp or not _PROXY.get('embed_url'):
        return False
    if time.time() - _PROXY['t0'] < REFRESH_GRACE:
        return False
    rimasto = (exp / 1000.0 if exp > 10**12 else exp) - time.time()
    return rimasto <= 45


def _refresh_token():
    if not _PROXY.get('embed_url') or not _REFRESH_LOCK.acquire(blocking=False):
        return False
    try:
        url_e, exp_e, _ = extract_embed(_PROXY['embed_url'])
        q = urllib.parse.urlparse(url_e).query if url_e else ''
        if not q:
            return False
        _PROXY['fresh_query'] = q
        if exp_e:
            _PROXY['expire_ms'] = exp_e
        logger.info('vidxgo token rinnovato')
        return True
    except Exception:
        logger.error('vidxgo rinnovo token fallito: ' + traceback.format_exc()[-300:])
        return False
    finally:
        _REFRESH_LOCK.release()


def _dati_heartbeat(pos, playing=1):
    return {"sid": _HB['sid'], "v": 2, "imdb": _PROXY['imdb'],
            "type": _PROXY['hb_type'], "pos": int(pos),
            "dur": int(_PROXY.get('dur') or 0),
            "playing": playing, "ref": HOST + "/", "dm": "PC Linux"}


def _send_heartbeat(pos, payload=None, timeout=RELAY_CONNECT_TIMEOUT + 1):
    payload = payload or _dati_heartbeat(pos)
    try:
        r = httptools.downloadpage(HOST + '/hb', post=json.dumps(payload),
                                   headers={'Referer': HOST + '/', 'Origin': HOST,
                                            'Content-Type': 'application/json', 'Accept': '*/*'},
                                   timeout=timeout, alfa_s=True)
        return r.code
    except Exception:
        logger.error('vidxgo heartbeat fallito: ' + traceback.format_exc()[-200:])
        return None


def _custode(srv):
    """Un solo thread: heartbeat, rinnovo token e chiusura del proxy a fine riproduzione.
    Attesa con time.sleep e nessuna altra API di Kodi oltre a isPlaying: il thread non deve tenere
    occupato l'interprete mentre Kodi sonda l'URL appena chiuso."""
    player = None
    try:
        import xbmc
        player = xbmc.Player()
    except Exception:
        pass
    inizio = time.time()
    while _PROXY['server'] is srv:
        time.sleep(POLL)
        if _PROXY['server'] is not srv:
            break
        if not _PROXY['richieste']:
            # Kodi non ha ancora chiesto nulla (puo' metterci diversi secondi ad aprire il file):
            # nessuna chiamata a Kodi, anche all'apertura sonda l'URL. Si rinuncia dopo ATTESA_AVVIO.
            if time.time() - inizio > ATTESA_AVVIO:
                break
            continue
        if time.time() - _PROXY['last_req'] < ATTIVO:
            # Kodi sta chiedendo segmenti: e' in riproduzione, non serve chiederglielo. Dopo lo stop Kodi
            # sonda l'URL appena chiuso: una chiamata a Kodi in quel momento tiene occupato l'interprete,
            # il proxy non risponde e Kodi resta fermo 20 s per sonda.
            in_play = True
        else:
            try:
                in_play = bool(player.isPlaying()) if player is not None else False
            except Exception:
                in_play = False
        if not in_play:
            # riproduzione finita: si chiude al primo giro
            break
        now = time.time()
        if now - _PROXY['last_hb'] >= HB_INTERVALLO:
            _PROXY['last_hb'] = now
            _send_heartbeat(now - _PROXY['t0'])
        if _scadenza_vicina():
            _refresh_token()
    _chiudi(srv)
    logger.info('vidxgo proxy chiuso')


def _chiudi(srv):
    """Stato ripulito subito; shutdown e server_close in un thread a parte, cosi' chi chiama
    (il custode, oppure S4Me dentro serverWindow) non resta fermo ad aspettarli."""
    srv._stopping = True
    stop = None
    if _PROXY['server'] is srv:
        # a fine riproduzione il player del sito invia playing=0: si fa lo stesso
        if _PROXY['richieste'] and _HB['sid']:
            stop = _dati_heartbeat(time.time() - _PROXY['t0'], playing=0)
        _PROXY['server'] = None
        _PROXY['port'] = 0
        _CACHE.clear()

    def giu():
        if stop:
            codice = _send_heartbeat(0, payload=stop, timeout=5)
            logger.info('vidxgo stop inviato al sito (%s)' % codice)
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass

    t = threading.Thread(target=giu, daemon=True)
    if stop:
        _STOP['thread'] = t
    t.start()


_HOOK = {'fatto': False}


def _installa_aggancio():
    """Dopo lo stop il proxy locale non serve piu: lo si chiude prima di riaprire la finestra dei
    server. Il ciclo del 'segna come visto' chiede a Kodi isPlaying senza pause: con una pausa in
    Python puro (time.sleep) l'interprete resta libero e il proxy risponde alla sonda di fine
    riproduzione. Non si toccano i file di S4Me."""
    if _HOOK['fatto']:
        return
    try:
        from platformcode import platformtools
        originale_finestra = platformtools.serverWindow
        originale_in_riproduzione = platformtools.is_playing

        def serverWindow(item, *a, **k):
            if getattr(item, 'server', '') == 'vidxgo':
                _stop_proxy()
            # lo stop passa da httptools, che scrive la cache DNS nel db di S4Me: la finestra
            # chiude il db, e farlo mentre l'altro thread ci scrive da' errore e la finestra non si apre
            t = _STOP['thread']
            if t is not None and t.is_alive():
                t.join(6)
            return originale_finestra(item, *a, **k)

        def is_playing():
            # con Python 3.8 il nome del thread non contiene la funzione: si guarda chi chiama
            try:
                chiamante = sys._getframe(1).f_code.co_name
            except Exception:
                chiamante = ''
            if chiamante == 'mark_as_watched_subThread' and _PROXY['server'] is not None:
                time.sleep(0.5)
            return originale_in_riproduzione()

        platformtools.serverWindow = serverWindow
        platformtools.is_playing = is_playing
        _HOOK['fatto'] = True
    except Exception:
        logger.error('vidxgo: aggancio non attivato: ' + traceback.format_exc()[-200:])


def _stop_proxy():
    srv = _PROXY['server']
    if srv is not None:
        _chiudi(srv)


def _riscrivi_m3u8(text, req_path, query):
    base_dir = req_path.rsplit('/', 1)[0] + '/'
    totale = 0.0

    def locale(u):
        if u.startswith('//'):
            u = 'https:' + u
        if u.startswith('http://') or u.startswith('https://'):
            p = urllib.parse.urlparse(u)
            u = p.path + (('?' + p.query) if p.query else '')
        elif not u.startswith('/'):
            u = urllib.parse.urljoin(base_dir, u)
        if query and '?' not in u:
            u += '?' + query
        return u

    out = []
    for riga in text.splitlines():
        s = riga.strip()
        if not s:
            continue
        if s.startswith('#'):
            if s.startswith('#EXTINF:'):
                try:
                    totale += float(s.split(':')[1].split(',')[0])
                except Exception:
                    pass
            s = re.sub(r'(URI=")([^"]+)(")', lambda m: m.group(1) + locale(m.group(2)) + m.group(3), s)
        else:
            s = locale(s)
        out.append(s)
    if totale:
        _PROXY['dur'] = totale
    return '\n'.join(out) + '\n'


def _start_proxy():
    _stop_proxy()
    import http.server, socketserver

    class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

        def handle_error(self, request, client_address):
            pass

    class _Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = 20

        def _scarica(self, url, headers, rt):
            r = _sessione().get(url, headers=headers, timeout=rt, stream=True)
            if r.status_code in (403, 429) and _PROXY.get('embed_url') and \
                    time.time() - _PROXY['t0'] > REFRESH_GRACE:
                r.close()
                if _refresh_token():
                    url = _PROXY['base'] + self.path.partition('?')[0] + '?' + _PROXY['fresh_query']
                    r = _sessione().get(url, headers=headers, timeout=rt, stream=True)
            return r

        def _invia_playlist(self, codice, ct, corpo, con_corpo):
            self.send_response(codice)
            self.send_header('Content-Type', ct or 'application/vnd.apple.mpegurl')
            self.send_header('Content-Length', str(len(corpo)))
            self.end_headers()
            if con_corpo:
                self.wfile.write(corpo)

        def _relay(self, con_corpo):
            _PROXY['last_req'] = time.time()
            _PROXY['richieste'] += 1
            path = self.path.partition('?')[0]
            playlist = path.lower().endswith('.m3u8')
            if playlist:
                # HEAD e Range (le sonde di Kodi, anche a fine riproduzione) dalla cache senza rete;
                # GET dalla cache se la playlist e' recente
                c = _CACHE.get(path)
                if c and (not con_corpo or self.headers.get('Range') or time.time() - c[0] < CACHE_PLAYLIST):
                    try:
                        self._invia_playlist(200, c[1], c[2], con_corpo)
                    except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                        pass
                    return
            url = _PROXY['base'] + path
            if _PROXY['fresh_query']:
                url += '?' + _PROXY['fresh_query']
            h = {'Range': self.headers['Range']} if self.headers.get('Range') and not playlist else {}
            try:
                r = self._scarica(url, h, TIMEOUT_PLAYLIST if playlist else TIMEOUT_SEGMENTI)
            except Exception as e:
                logger.error('vidxgo relay: %s' % str(e)[:150])
                try:
                    self.send_error(502)
                except Exception:
                    pass
                return
            try:
                ct = r.headers.get('Content-Type') or ''
                if 'mpegurl' in ct.lower() or playlist:
                    corpo = _riscrivi_m3u8(r.content.decode('utf-8', 'replace'), path,
                                           _PROXY['fresh_query']).encode('utf-8')
                    if r.status_code == 200:
                        _CACHE[path] = (time.time(), ct, corpo)
                    self._invia_playlist(r.status_code, ct, corpo, con_corpo)
                    return
                self.send_response(r.status_code)
                if ct:
                    self.send_header('Content-Type', ct)
                if r.headers.get('Content-Length'):
                    self.send_header('Content-Length', r.headers['Content-Length'])
                else:
                    self.send_header('Connection', 'close')
                    self.close_connection = True
                if 'Content-Range' in r.headers:
                    self.send_header('Content-Range', r.headers['Content-Range'])
                self.send_header('Accept-Ranges', 'bytes')
                self.end_headers()
                if con_corpo:
                    for chunk in r.iter_content(chunk_size=256 * 1024):
                        if chunk:
                            self.wfile.write(chunk)
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                pass
            finally:
                r.close()

        def do_GET(self):
            self._relay(True)

        def do_HEAD(self):
            self._relay(False)

        def log_message(self, *a):
            pass

    try:
        srv = _Srv(('127.0.0.1', 0), _Handler)
    except Exception:
        logger.error('vidxgo: impossibile aprire il proxy locale')
        return 0
    _PROXY['port'] = srv.server_address[1]
    _PROXY['server'] = srv
    _PROXY['richieste'] = 0
    _PROXY['last_req'] = time.time()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=_custode, args=(srv,), daemon=True).start()
    logger.info('vidxgo proxy su 127.0.0.1:%d' % _PROXY['port'])
    return _PROXY['port']


_XOR_BLOCK_RE = re.compile(r"var\s+\w+\s*=\s*'([^']*)'\s*,\s*d\s*=\s*atob\(\s*'([^']*)'", re.S)
_SCRIPT_RE = re.compile(r'<script[^>]*>(.*?)</script>', re.S | re.I)
_K_RE = re.compile(r"var\s+k\s*=\s*['\"]([^'\"]+)['\"]")
_ATOB_RE = re.compile(r"atob\(\s*['\"]([^'\"]+)['\"]\s*\)")


def _xor_decode(key, b64):
    try:
        decoded = base64.b64decode(b64)
    except Exception:
        return None
    kb = key.encode('utf-8')
    if not kb:
        return None
    return bytes(b ^ kb[i % len(kb)] for i, b in enumerate(decoded)).decode('utf-8', 'ignore')


def _decode_xor_blocks(page):
    out = []
    seen = set()

    def add(text):
        if text is not None and text not in seen:
            seen.add(text)
            out.append(text)

    for sm in _SCRIPT_RE.finditer(page):
        body = sm.group(1)
        if '(function' not in body:
            continue
        mk = _K_RE.search(body)
        md = _ATOB_RE.search(body)
        if mk and md:
            add(_xor_decode(mk.group(1), md.group(1)))
    for m in _XOR_BLOCK_RE.finditer(page):
        add(_xor_decode(m.group(1), m.group(2)))
    return out


def _leggi_pagina(url, referer, timeout=10, senza_cf=False):
    headers = {
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'it-IT,it;q=0.9,en;q=0.8',
        'Referer': referer,
        'Sec-Fetch-Dest': 'iframe', 'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'same-origin', 'Upgrade-Insecure-Requests': '1',
    }
    if urllib.parse.urlparse(referer).netloc != urllib.parse.urlparse(url).netloc:
        headers['Sec-Fetch-Site'] = 'cross-site'
    extra = {'_s4me_retry': True} if senza_cf else {}  # nel controllo niente risoluzione CF: risposta rapida
    return httptools.downloadpage(url, headers=headers, timeout=timeout, alfa_s=True, **extra)


def extract_embed(embed_url, referer=None, timeout=10, senza_cf=False):
    """Legge la pagina del player. Restituisce (url m3u8, scadenza, codice http)."""
    resp = _leggi_pagina(embed_url, referer or HOST + '/', timeout, senza_cf)
    codice = resp.code
    if codice != 200:
        # con un errore di connessione la risposta non ha gli header: non deve dare un secondo errore
        intestazioni = getattr(resp, 'headers', None) or {}
        # con un errore di rete httptools mette il traceback al posto del codice: conta la fine
        testo = str(codice)
        testo = testo[:60] if len(testo) < 60 else testo.strip().splitlines()[-1][-200:]
        logger.error('vidxgo: pagina del player %s (cf-mitigated=%s)'
                     % (testo, intestazioni.get('cf-mitigated')))
        return None, 0, codice
    for blob in _decode_xor_blocks(resp.data or ''):
        sm = re.search(r'currentSrc\s*=\s*["\'](https?:[^"\']+?\.m3u8[^"\']*)["\']',
                       blob, re.S | re.I)
        if not sm:
            sm = re.search(r'(https?://[^\s"\'<>]+?\.m3u8[^\s"\'<>]*)', blob)
        if sm:
            me = re.search(r'let\s+currentExpire\s*=\s*(\d+)', blob)
            return sm.group(1).replace('\\', ''), (int(me.group(1)) if me else 0), codice
    logger.error('vidxgo: m3u8 non trovato nella pagina del player')
    return None, 0, codice


def get_embed_page(page_url, referer=None):
    try:
        resp = _leggi_pagina(page_url, referer or (HOST + '/'), 10)
        if resp.code == 200:
            return resp.data or ''
        logger.error('vidxgo get_embed_page: risposta %s' % str(resp.code)[:60])
    except Exception:
        logger.error('vidxgo get_embed_page: ' + traceback.format_exc())
    return ''


SEASONS_MAX = 20


def episodes_api(token):
    info = {'mode': 'tv', 'episodes': [], 'details': []}
    try:
        hdrs = {'Referer': HOST + '/', 'Accept': 'application/json, text/plain, */*'}
        for sn in range(1, SEASONS_MAX + 1):
            url = '%s/seasons.php?imdb=%s&season=%d' % (HOST, token, sn)
            r = httptools.downloadpage(url, headers=hdrs, timeout=10, alfa_s=True)
            if r.code != 200:
                break
            try:
                data = json.loads(r.data)
            except Exception:
                break
            if data.get('ok') != 1:
                break
            got = 0
            for ep in data.get('episodes') or []:
                try:
                    en = int(ep.get('number'))
                except Exception:
                    continue
                info['episodes'].append((sn, en))
                info['details'].append({'s': sn, 'e': en,
                                        'name': ep.get('name') or '',
                                        'overview': ep.get('overview') or '',
                                        'still': ep.get('still') or ''})
                got += 1
            if not got:
                break
        if not info['episodes']:
            return None
        info['episodes'] = sorted(set(info['episodes']))
        return info
    except Exception:
        logger.error('vidxgo episodes_api: ' + traceback.format_exc())
        return None


MSG_CDN = 'Attualmente non disponibile su Vidxgo.'
_EMBED_CACHE = {}


def _leggi_embed(page_url, controllo=False):
    """Una sola lettura della pagina per test_video_exists e get_video_url.
    Con controllo=True (test_video_exists) niente risoluzione CF: se il sito non risponde si sa subito.
    In cache solo l'esito sicuro (trovato, oppure 404 e 410): un errore di connessione non resta nascosto."""
    c = _EMBED_CACHE.get(page_url)
    if c and time.time() - c[0] < 60:
        return c[1]
    t = _STOP['thread']
    if t is not None and t.is_alive():
        # lo stop della riproduzione precedente arriva al sito prima della nuova lettura della pagina
        t.join(6)
    try:
        esito = extract_embed(page_url, timeout=TIMEOUT_PAGINA, senza_cf=controllo)
    except Exception:
        logger.error('vidxgo: lettura del player: ' + traceback.format_exc()[-200:])
        return (None, 0, None)
    if esito[0] or esito[2] in (404, 410):
        _EMBED_CACHE[page_url] = (time.time(), esito)
    return esito


def _server_video_raggiungibile(stream_url):
    """La pagina indica un solo server video per titolo, e a volte e' un server spento o non
    raggiungibile: Kodi resterebbe ad aspettare a vuoto. Conta solo l'errore di connessione."""
    try:
        r = _sessione().get(stream_url, timeout=TIMEOUT_PLAYLIST, stream=True)
        r.close()
        return True
    except Exception as e:
        import requests
        if isinstance(e, requests.exceptions.ConnectionError):
            logger.error('vidxgo: server video %s non raggiungibile'
                         % urllib.parse.urlparse(stream_url).netloc)
            return False
        return True


def test_video_exists(page_url):
    try:
        if urllib.parse.urlparse(page_url).path.strip('/'):
            url, _, codice = _leggi_embed(page_url, controllo=True)
            if not url:
                if codice in (404, 410):
                    return False, 'Contenuto non disponibile su vidxgo'
                return False, MSG_CDN
            if not _server_video_raggiungibile(url):
                return False, MSG_CDN
    except Exception:
        logger.error('vidxgo test_video_exists: ' + traceback.format_exc()[-150:])
    return True, ''


def get_video_url(page_url, premium=False, user='', password='', video_password=''):
    logger.info('vidxgo.get_video_url: %s' % page_url)
    try:
        _installa_aggancio()
        _stop_proxy()
        parti = urllib.parse.urlparse(page_url).path.strip('/').split('/')
        stream_url, scadenza, _ = _leggi_embed(page_url)
        if not parti[0] or not stream_url:
            logger.error('vidxgo: nessun URL trovato')
            return []
        u = urllib.parse.urlparse(stream_url)
        _PROXY.update(imdb=parti[0], dur=0, embed_url=page_url, expire_ms=scadenza,
                      fresh_query=u.query, base=u.scheme + '://' + u.netloc,
                      hb_type='series' if len(parti) >= 3 and parti[1].isdigit() and parti[2].isdigit() else 'movie',
                      t0=time.time(), last_hb=time.time())
        _HB['sid'] = str(uuid.uuid4())
        port = _start_proxy()
        if not port:
            return []
        return [['vidxgo', 'http://127.0.0.1:%d%s' % (port, u.path)]]
    except Exception:
        logger.error('vidxgo: ' + traceback.format_exc())
        return []
