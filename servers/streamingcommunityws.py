# -*- coding: utf-8 -*-
import sys
PY3 = False
if sys.version_info[0] >= 3: PY3 = True

from six.moves import urllib

import ast
import re
import select
import socket
import threading
import time
import xbmc

from core import httptools, support, filetools
from platformcode import logger, config

vttsupport = False if int(xbmc.getInfoLabel('System.BuildVersion').split('.')[0]) < 20 else True

DEFAULT_SCWS_URL = 'https://vixcloud.cc'


def _get_embed_url(page_url):
    """Estrae l'URL embed dal data-page (AnimeUnity) o restituisce None."""
    import json, html, re
    try:
        data = httptools.downloadpage(page_url).data or ''
        match = re.search(r'data-page="([^"]+)"', data)
        if not match:
            logger.info('StreamingCommunityWS: data-page non trovato in {} (len={})'.format(page_url, len(data)))
            return None
        page_json = json.loads(html.unescape(match.group(1)))
    except Exception as e:
        logger.info('StreamingCommunityWS: errore lettura {}: {}'.format(page_url, e))
        return None

    props = page_json.get('props') or {}
    scws_url = (props.get('scws_url') or DEFAULT_SCWS_URL).rstrip('/')

    embed_url = props.get('embedUrl')
    if embed_url:
        if embed_url.startswith('//'):
            embed_url = 'https:' + embed_url
        elif embed_url.startswith('/'):
            embed_url = scws_url + embed_url
        return embed_url

    video = props.get('video') or {}
    scws_id = video.get('scws_id')
    if scws_id:
        return '{}/embed/{}?canPlayFHD=1&skin=animeunity2'.format(scws_url, scws_id)

    logger.info('StreamingCommunityWS: embedUrl/video.scws_id assenti, props keys: {}'.format(list(props.keys())))
    return None


def test_video_exists(page_url):
    global iframeParams
    global urlParams

    server_url = _get_embed_url(page_url)

    if not server_url:
        server_url = support.scrapertools.decodeHtmlentities(
            support.match(page_url, patron=['<iframe [^>]+src="([^"]+)', 'embed_url="([^"]+)']).match)

    if not server_url:
        logger.info('StreamingCommunityWS: embed non trovato per {}'.format(page_url))
        return 'StreamingCommunity', 'Prossimamente'

    embed_headers = {'Referer': page_url}
    iframeParams = support.match(
        server_url, headers=embed_headers,
        patron=r'''window\.masterPlaylist\s+=\s+{[^{]+({[^}]+}),\s+url:\s+'([^']+).*?canPlayFHD\s=\s(true|false)''',
        debug=False).match

    if not iframeParams or len(iframeParams) < 2:
        logger.info('StreamingCommunityWS: masterPlaylist non trovata in {}'.format(server_url))
        return 'StreamingCommunity', 'Prossimamente'

    urlParams = urllib.parse.parse_qs(urllib.parse.urlsplit(server_url).query)
    return True, ""


def get_video_url(page_url, premium=False, user="", password="", video_password=""):
    video_urls = list()

    params, url, canPlayFHD = iframeParams
    split_url = urllib.parse.urlsplit(url)
    url_params = urllib.parse.parse_qsl(split_url.query)
    logger.debug(url_params)
    masterPlaylistParams = ast.literal_eval(params)
    if canPlayFHD == 'true':
        masterPlaylistParams['h'] = 1
    if 'b' in urlParams:
        masterPlaylistParams['b'] = 1

    masterPlaylistParams.update(url_params)
    url = '{}://{}{}?{}'.format(
        split_url.scheme, split_url.netloc, split_url.path,
        urllib.parse.urlencode(masterPlaylistParams))

    # se il proxy non parte si usa l'indirizzo diretto
    url = _avvia_proxy(url) or url

    video_urls = [['hls [{}]'.format('FullHD' if canPlayFHD == 'true' else 'HD'), url]]

    return video_urls


# ------------------------------------------------------------------------------------------------ proxy locale
# Ogni video sta su una sola macchina del sito e alcune perdono pacchetti: un pezzo resta appeso 20-40 secondi e
# Kodi, che chiede i pezzi uno alla volta, si ferma. Il proxy riscrive le playlist perche' Kodi chieda tutto a lui,
# prepara in anticipo i pezzi successivi e chiede di nuovo quelli che non ricevono piu' dati.

AVANTI = 25                  # pezzi preparati oltre quello in visione, per ciascuna playlist (video, audio)
INDIETRO = 10                # pezzi gia' visti da tenere, per i salti all'indietro
PARALLELI = 8                # pezzi scaricati insieme
RIPETI = 4                   # secondi senza ricevere dati dopo i quali un pezzo si chiede di nuovo
COPIE = 3                    # richieste dello stesso pezzo aperte insieme, al massimo
TENTATIVI = 8                # richieste dello stesso pezzo in tutto
MEMORIA = 48 * 1024 * 1024   # byte di video pronti, al massimo, per ciascuna playlist
CACHE_PLAYLIST = 20          # secondi: una playlist piu' recente si serve senza rete
ATTESA_AVVIO = 300           # secondi concessi a Kodi per la prima richiesta (ripresa, scelta del server)
INATTIVO = 30                # secondi senza richieste dopo i quali un video mai partito si considera abbandonato
PAUSA = 600                  # lo stesso per un video partito: in pausa Kodi non chiede nulla
CONGEDO = 60                 # secondi al massimo, dopo lo stop, in cui si risponde ancora a Kodi con un rifiuto
SILENZIO = 5                 # dopo lo stop la porta si chiude quando Kodi non chiede nulla da questi secondi

_proxy = {'server': None, 'finestra': None, 'ultimo': None}


class _Flusso(object):
    """Quello che serve a un video: playlist, pezzi pronti e scaricamenti in corso."""

    def __init__(self, url):
        import requests
        from requests.adapters import HTTPAdapter
        self.sessione = requests.Session()
        self.sessione.headers['User-Agent'] = httptools.get_user_agent()
        self.sessione.mount('https://', HTTPAdapter(pool_connections=4, pool_maxsize=PARALLELI * COPIE + 4))
        self.lock = threading.Lock()
        self.segnale = threading.Condition(self.lock)
        self.playlist = [url]        # /p/<indice>.m3u8
        self.chiavi = []             # /k/<indice>
        self.pezzi = {}              # indice della playlist -> indirizzi dei pezzi
        self.playlist_pronte = {}    # indice -> (istante, playlist riscritta)
        self.cache = {}              # (playlist, pezzo) -> dati
        self.in_corso = {}           # (playlist, pezzo) -> Event
        self.coda = []
        self.posizione = {}          # playlist -> ultimo pezzo chiesto da Kodi
        self.uso = {}                # playlist -> istante dell'ultima richiesta di Kodi
        self.ultima = time.time()
        self.richieste = self.pronti = self.attesi = self.ripetuti = 0
        self.chiuso = False
        self.video_chiuso = False    # Kodi ha finito di chiudere il video
        for _ in range(PARALLELI):
            _thread(self._lavora)

    # ------------------------------------------------------------------ rete
    def scarica(self, url, serve=None):
        """Tiene la prima richiesta che finisce. Si ripete solo se non arrivano piu' dati: con una linea lenta ma
        buona le richieste doppie farebbero solo danno. serve: dice se il pezzo serve ancora dopo un salto."""
        esito = {'dati': None, 'errore': None, 'aperte': 0, 'ultimo': time.time()}
        cambio = threading.Condition()

        def abbandona():
            return self.chiuso or esito['dati'] is not None or (serve is not None and not serve())

        def richiesta():
            dati, errore = None, None
            try:
                r = self.sessione.get(url, timeout=(6, 10), stream=True)
                try:
                    if r.status_code != 200:
                        raise IOError('HTTP %d' % r.status_code)
                    parti = []
                    for parte in r.iter_content(32768):
                        parti.append(parte)
                        esito['ultimo'] = time.time()
                        if abbandona():
                            raise IOError('non serve piu')
                    dati = b''.join(parti)
                    attesi = r.headers.get('Content-Length')
                    if attesi and not r.headers.get('Content-Encoding') and len(dati) != int(attesi):
                        raise IOError('pezzo incompleto')
                finally:
                    r.close()
            except Exception as e:
                errore = str(e)[:120] or 'errore'
            with cambio:
                esito['aperte'] -= 1
                if errore:
                    esito['errore'] = errore
                elif esito['dati'] is None:
                    esito['dati'] = dati
                cambio.notify_all()

        fatte = 0
        limite = time.time() + 60
        with cambio:
            while not abbandona() and time.time() < limite:
                if esito['errore'] in ('HTTP 403', 'HTTP 404', 'HTTP 410') or (fatte >= TENTATIVI and not esito['aperte']):
                    break
                if esito['aperte'] < COPIE and fatte < TENTATIVI:
                    fatte += 1
                    esito['aperte'] += 1
                    _thread(richiesta)
                esito['ultimo'] = time.time()
                aperte = esito['aperte']
                while not abbandona() and esito['aperte'] >= aperte and time.time() < limite \
                        and time.time() - esito['ultimo'] < RIPETI:
                    cambio.wait(0.5)
                if not abbandona() and esito['aperte'] < aperte:
                    cambio.wait(0.3)     # richiesta fallita: breve pausa prima della prossima
        self.ripetuti += max(0, fatte - 1)
        if esito['dati'] is None:
            raise IOError(esito['errore'] or 'nessuna risposta')
        return esito['dati']

    # ------------------------------------------------------- scarico anticipato
    def _serve(self, chiave):
        posizione = self.posizione.get(chiave[0])
        return posizione is not None and posizione <= chiave[1] <= posizione + AVANTI

    def _lavora(self):
        while True:
            with self.lock:
                while not self.coda and not self.chiuso:
                    self.segnale.wait(5)
                if self.chiuso:
                    return
                # prima i pezzi piu' vicini a quello in visione, video e audio insieme
                self.coda.sort(key=lambda c: c[1] - self.posizione.get(c[0], 0))
                chiave = self.coda.pop(0)
                if chiave in self.cache or chiave in self.in_corso or not self._serve(chiave):
                    continue
                evento = self.in_corso[chiave] = threading.Event()
                url = self.pezzi[chiave[0]][chiave[1]]
            dati = None
            try:
                dati = self.scarica(url, lambda c=chiave: self._serve(c))
            except Exception as e:
                logger.debug('StreamingCommunityWS: pezzo {} non scaricato: {}'.format(chiave, e))
            self._consegna(chiave, dati, evento)

    def _consegna(self, chiave, dati, evento):
        with self.lock:
            if dati is not None and not self.chiuso:
                self.cache[chiave] = dati
            self.in_corso.pop(chiave, None)
        evento.set()

    def _prenota(self, pid, n):
        """Kodi ha chiesto il pezzo n: toglie quelli che non servono piu' e mette in coda i successivi."""
        prima = self.posizione.get(pid)
        self.uso[pid] = time.time()
        self._prepara(pid, n, n + 1)
        if prima is not None and not prima <= n <= prima + 1:
            # salto: Kodi chiede l'audio solo dopo aver ricevuto il video, qui si preparano insieme
            altre = [p for p in self.uso if p != pid and abs(len(self.pezzi[p]) - len(self.pezzi[pid])) < 2]
            if altre:
                altra = max(altre, key=self.uso.get)
                if self.posizione[altra] != n:
                    self._prepara(altra, n, n)
        self.segnale.notify_all()

    def _prepara(self, pid, n, primo):
        """Porta la playlist al pezzo n e mette in coda quelli da primo in poi."""
        self.posizione[pid] = n
        avanti, indietro = AVANTI, INDIETRO
        pesi = [len(d) for c, d in self.cache.items() if c[0] == pid]
        if pesi:
            # video ad alta qualita: meno pezzi pronti, per non riempire la memoria dei dispositivi piccoli
            posto = MEMORIA * len(pesi) // max(1, sum(pesi))
            indietro = max(1, min(indietro, posto // 4))
            avanti = min(avanti, max(6, posto - indietro))
        for chiave in list(self.cache):
            if chiave[0] == pid and not n - indietro <= chiave[1] <= n + AVANTI:
                del self.cache[chiave]
        self.coda = [c for c in self.coda if self._serve(c)]
        for i in range(primo, min(n + avanti + 1, len(self.pezzi[pid]))):
            c = (pid, i)
            if c not in self.cache and c not in self.in_corso and c not in self.coda:
                self.coda.append(c)

    def pezzo(self, pid, n):
        chiave = (pid, n)
        with self.lock:
            url = self.pezzi[pid][n]
            self._prenota(pid, n)
            dati = self.cache.get(chiave)
            evento = self.in_corso.get(chiave)
            mio = dati is None and evento is None
            if mio:
                # inizio o salto nel video: lo scarica questa richiesta, subito
                evento = self.in_corso[chiave] = threading.Event()
        if dati is not None:
            self.pronti += 1
            return dati
        self.attesi += 1
        if mio:
            try:
                dati = self.scarica(url)
            finally:
                self._consegna(chiave, dati, evento)
            return dati
        evento.wait(60)
        with self.lock:
            dati = self.cache.get(chiave)
        return dati if dati is not None else self.scarica(url)

    # ------------------------------------------------------------- playlist
    def leggi_playlist(self, indice, solo_verifica):
        pronta = self.playlist_pronte.get(indice)
        if pronta and (solo_verifica or time.time() - pronta[0] < CACHE_PLAYLIST):
            return pronta[1]
        url = self.playlist[indice]
        testo = self._riscrivi(self.scarica(url).decode('utf-8', 'replace'), url, indice)
        self.playlist_pronte[indice] = (time.time(), testo)
        return testo

    def _riscrivi(self, testo, url, indice):
        """Ogni indirizzo della playlist diventa una richiesta al proxy."""
        righe, pezzi = [], []
        for riga in testo.splitlines():
            riga = riga.strip()
            if not riga:
                continue
            if riga.startswith('#EXT-X-MEDIA') and 'TYPE=SUBTITLES' in riga:
                # i sottotitoli (WebVTT) non passano dal proxy, che li spaccerebbe per segmenti .ts
                riga = re.sub(r'URI="([^"]+)"', lambda m: 'URI="%s"' % urllib.parse.urljoin(url, m.group(1)), riga)
            elif riga.startswith('#'):
                elenco, modello = (self.chiavi, '/k/%d') if riga.startswith('#EXT-X-KEY') else (self.playlist, '/p/%d.m3u8')
                riga = re.sub(r'URI="([^"]+)"', lambda m: 'URI="%s"' % (
                    modello % self._registra(elenco, urllib.parse.urljoin(url, m.group(1)))), riga)
            elif righe and righe[-1].startswith('#EXT-X-STREAM-INF'):
                riga = '/p/%d.m3u8' % self._registra(self.playlist, urllib.parse.urljoin(url, riga))
            else:
                pezzi.append(urllib.parse.urljoin(url, riga))
                riga = '/s/%d/%d.ts' % (indice, len(pezzi) - 1)
            righe.append(riga)
        if pezzi:
            with self.lock:
                self.pezzi[indice] = pezzi
        return ('\n'.join(righe) + '\n').encode('utf-8')

    def _registra(self, elenco, url):
        with self.lock:
            if url not in elenco:
                elenco.append(url)
            return elenco.index(url)

    def chiudi(self):
        with self.lock:
            self.chiuso = True
            self.coda = []
            self.cache.clear()
            self.segnale.notify_all()
        self.sessione.close()


def _thread(funzione, *args):
    t = threading.Thread(target=funzione, args=args)
    t.daemon = True
    t.start()


def _apri_server(flusso):
    from six.moves import BaseHTTPServer, socketserver

    class Server(socketserver.ThreadingMixIn, BaseHTTPServer.HTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            pass

    class Gestore(BaseHTTPServer.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = 60

        def setup(self):
            BaseHTTPServer.BaseHTTPRequestHandler.setup(self)
            self.server.collegamenti.add(self.connection)

        def finish(self):
            self.server.collegamenti.discard(self.connection)
            BaseHTTPServer.BaseHTTPRequestHandler.finish(self)

        def handle_one_request(self):
            # Kodi tiene aperti i collegamenti anche dopo lo stop: si guarda ogni secondo se il proxy e' stato chiuso,
            # altrimenti questo thread resterebbe in attesa e Kodi non riuscirebbe a chiudersi
            fine = time.time() + self.timeout
            while not select.select([self.connection], [], [], 1)[0]:
                if flusso.chiuso or time.time() > fine:
                    self.close_connection = True
                    return
            if flusso.chiuso:
                self.close_connection = True
                flusso.ultima = time.time()
                if self.connection.recv(65536):
                    self.connection.sendall(b'HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                return
            BaseHTTPServer.BaseHTTPRequestHandler.handle_one_request(self)

        def do_GET(self):
            flusso.ultima = time.time()
            flusso.richieste += 1
            parti = re.findall(r'\w+', self.path)
            try:
                if parti[0] == 's':
                    tipo, corpo = 'video/mp2t', flusso.pezzo(int(parti[1]), int(parti[2]))
                elif parti[0] == 'p':
                    tipo = 'application/vnd.apple.mpegurl'
                    corpo = flusso.leggi_playlist(int(parti[1]), self.command == 'HEAD')
                else:
                    tipo, corpo = 'application/octet-stream', flusso.scarica(flusso.chiavi[int(parti[1])])
            except Exception as e:
                if not flusso.chiuso:
                    logger.error('StreamingCommunityWS: proxy, {} -> {}'.format(self.path, e))
                return self.send_error(502)
            self.send_response(200)
            self.send_header('Content-Type', tipo)
            self.send_header('Content-Length', str(len(corpo)))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(corpo)

        do_HEAD = do_GET

        def log_message(self, *args):
            pass

    server = Server(('127.0.0.1', 0), Gestore)
    server.collegamenti = set()     # quelli aperti, da interrompere alla chiusura
    return server


def _servi(server):
    try:
        server.serve_forever()
    except Exception:
        pass


def _custode(server, flusso):
    """Chiude il proxy appena il video finisce."""
    class Avvisi(xbmc.Player):
        partito = finito = False

        def onPlayBackStarted(self):
            self.partito = True

        def onPlayBackStopped(self):
            # prima della partenza e' l'avviso del video precedente
            self.finito = self.partito

        onPlayBackEnded = onPlayBackError = onPlayBackStopped

    class Chiusura(xbmc.Monitor):
        def onNotification(self, sender, method, data):
            if method == 'Player.OnStop' and avvisi.partito:
                flusso.video_chiuso = True

    avvisi = Avvisi()       # gli avvisi di Kodi arrivano al thread che lo crea, durante xbmc.sleep
    monitor = Chiusura()
    inizio = time.time()
    while _proxy['server'] is server and not monitor.abortRequested():
        xbmc.sleep(200)
        if avvisi.finito:
            break
        if not flusso.richieste:
            if time.time() - inizio > ATTESA_AVVIO:
                break
        elif time.time() - flusso.ultima > (PAUSA if avvisi.partito else INATTIVO):
            # il player si interroga di rado: mentre Kodi chiude un video terrebbe fermi tutti gli script Python
            if not avvisi.isPlaying():
                break
            flusso.ultima = time.time()
    _ferma_proxy(server)
    limite = time.time() + 30
    while avvisi.partito and not flusso.video_chiuso and time.time() < limite and not monitor.abortRequested():
        xbmc.sleep(100)
    flusso.video_chiuso = True


def _ferma_proxy(server=None):
    server = server or _proxy['server']
    if server is None:
        return
    if _proxy['server'] is server:
        _proxy['server'] = None
    flusso = server.flusso
    if flusso.chiuso:
        return
    flusso.chiudi()
    flusso.ultima = time.time()
    # dopo lo stop Kodi puo' avere ancora richieste aperte e ne fa di nuove (dopo un salto riprova il pezzo 6 volte):
    # ogni attesa senza risposta dura 20-30 secondi, e anche una porta gia' chiusa fa aspettare. Si interrompono i
    # collegamenti aperti e per un po' si risponde subito 404 a tutto, poi la porta si chiude,
    # presto: finche' e' aperta Kodi non riesce a uscire
    for collegamento in list(server.collegamenti):
        try:
            collegamento.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
    _thread(_congeda, server)
    logger.info('StreamingCommunityWS: proxy chiuso (pezzi pronti {}, con attesa {}, richieste ripetute {})'.format(
        flusso.pronti, flusso.attesi, flusso.ripetuti))


def _congeda(server):
    monitor = xbmc.Monitor()
    fine = time.time() + CONGEDO
    while time.time() < min(fine, server.flusso.ultima + SILENZIO) and not monitor.abortRequested():
        time.sleep(0.5)
    server.shutdown()
    server.server_close()


def _per_un_download():
    """I download usano l'indirizzo diretto, e non devono chiudere il proxy del video in visione."""
    frame = sys._getframe()
    while frame:
        if frame.f_globals.get('__name__') == 'specials.downloads':
            return True
        frame = frame.f_back
    return False


def _aggancia_finestra():
    """La finestra dei server si riapre dopo lo stop solo quando Kodi ha finito di chiudere il video: aperta prima
    aspetta Kodi tenendo fermo tutto il Python, mentre Kodi aspetta il proxy, e resta tutto bloccato."""
    if _proxy['finestra']:
        return
    from platformcode import platformtools
    _proxy['finestra'] = platformtools.serverWindow

    def serverWindow(*args, **kwargs):
        _ferma_proxy()
        flusso = _proxy['ultimo']
        while flusso and flusso.richieste and not flusso.video_chiuso:
            xbmc.sleep(100)     # al massimo 30 secondi, vedi _custode
        _proxy['ultimo'] = None
        return _proxy['finestra'](*args, **kwargs)

    platformtools.serverWindow = serverWindow


def _avvia_proxy(url):
    """Ritorna l'indirizzo locale da dare a Kodi, oppure None."""
    if not PY3 or _per_un_download():
        return None
    try:
        _ferma_proxy()
        _aggancia_finestra()
        flusso = _Flusso(url)
        server = _apri_server(flusso)
        server.flusso = flusso
        _proxy['server'] = server
        _proxy['ultimo'] = flusso
        _thread(_servi, server)
        _thread(_custode, server, flusso)
        logger.info('StreamingCommunityWS: proxy sulla porta {}'.format(server.server_address[1]))
        return 'http://127.0.0.1:{}/p/0.m3u8'.format(server.server_address[1])
    except Exception as e:
        logger.error('StreamingCommunityWS: proxy non avviato - {}'.format(e))
        return None
