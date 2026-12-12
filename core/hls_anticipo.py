# -*- coding: utf-8 -*-
# Proxy locale per flussi HLS da server lenti: scarica in anticipo e in parallelo i pezzi successivi.
#
# Alcuni server (ad esempio quelli di VixSrc) rispondono lentamente a ogni singola richiesta: ogni pezzo da
# 4 secondi di video arriva in 3-5 secondi e il player, che li chiede uno alla volta, si ferma di continuo.
# Chiedendone diversi insieme il server ne consegna molti di piu' nello stesso tempo. Il proxy riscrive le
# playlist perche' Kodi chieda tutto a lui, e mentre Kodi guarda un pezzo prepara i successivi.

import re
import select
import socket
import threading
import time
import traceback
import urllib.parse

from platformcode import logger

AVANTI = 10                 # pezzi preparati oltre quello richiesto, per ciascuna playlist (video, audio)
PARALLELI = 6               # scaricamenti contemporanei verso il server
TIMEOUT = (10, 30)          # connessione, lettura
ATTESA_AVVIO = 300          # secondi concessi a Kodi per la prima richiesta (scelta del server, ripresa)
INATTIVO = 30               # secondi senza richieste dopo i quali un video mai partito si considera abbandonato
PAUSA = 600                 # lo stesso per un video partito: in pausa il player non chiede nulla
CONGEDO = 60                # secondi al massimo, dopo lo stop, in cui si risponde ancora a Kodi con un rifiuto
SILENZIO = 5                # dopo lo stop la porta si chiude quando Kodi non chiede nulla da questi secondi
CACHE_PLAYLIST = 20         # secondi: una playlist piu' recente si serve senza rete

_STATO = {'server': None}


class _Flusso(object):
    """Tutto quello che serve a un video: playlist, pezzi, cache e scaricamenti in corso."""

    def __init__(self, headers):
        import requests
        from requests.adapters import HTTPAdapter
        self.sessione = requests.Session()
        self.sessione.headers.update(headers)
        adattatore = HTTPAdapter(pool_connections=4, pool_maxsize=PARALLELI + 4)
        self.sessione.mount('https://', adattatore)
        self.sessione.mount('http://', adattatore)
        self.lock = threading.Lock()
        self.playlist = []           # indice -> url originale
        self.chiavi = []             # indice -> url originale
        self.pezzi = {}              # id playlist -> lista url dei pezzi
        self.cache = {}              # (id, n) -> bytes
        self.in_corso = {}           # (id, n) -> threading.Event
        self.posizione = {}          # id -> ultimo pezzo chiesto da Kodi
        self.coda = []               # (id, n) da scaricare in anticipo
        self.segnale = threading.Condition(self.lock)
        self.chiuso = False
        self.ultima = 0.0
        self.richieste = 0
        self.pronti = 0              # pezzi serviti gia' scaricati
        self.attesi = 0              # pezzi per cui Kodi ha dovuto aspettare
        self.lavoratori = []
        self.playlist_pronte = {}    # indice -> (istante, playlist riscritta)
        for _ in range(PARALLELI):
            t = threading.Thread(target=self._lavora, daemon=True)
            t.start()
            self.lavoratori.append(t)

    # ------------------------------------------------------------------ rete
    def scarica(self, url):
        ultimo = None
        for _ in range(2):
            try:
                r = self.sessione.get(url, timeout=TIMEOUT)
                if r.status_code == 200:
                    return r.content
                ultimo = 'HTTP %d' % r.status_code
                if r.status_code in (403, 404, 410):
                    break
            except Exception as e:
                ultimo = str(e)[:120]
            if self.chiuso:
                break
        raise IOError(ultimo or 'errore')

    # ------------------------------------------------------- scarico anticipato
    def _nella_finestra(self, chiave):
        pid, n = chiave
        pos = self.posizione.get(pid)
        return pos is not None and pos <= n <= pos + AVANTI

    def _lavora(self):
        while True:
            with self.lock:
                while not self.chiuso and not self.coda:
                    self.segnale.wait(5)
                if self.chiuso:
                    return
                chiave = self.coda.pop(0)
                if chiave in self.cache or chiave in self.in_corso or not self._nella_finestra(chiave):
                    continue
                evento = self.in_corso[chiave] = threading.Event()
                url = self.pezzi[chiave[0]][chiave[1]]
            dati = None
            try:
                dati = self.scarica(url)
            except Exception as e:
                logger.debug('hls_anticipo: pezzo %s non scaricato: %s' % (chiave, e))
            with self.lock:
                if dati is not None and not self.chiuso:
                    self.cache[chiave] = dati
                self.in_corso.pop(chiave, None)
            evento.set()

    def _prenota(self, pid, n):
        """Chiamata con il lock: sposta la finestra e mette in coda i pezzi successivi."""
        self.posizione[pid] = n
        totale = len(self.pezzi.get(pid, ()))
        for chiave in list(self.cache):
            if chiave[0] == pid and not (n - 1 <= chiave[1] <= n + AVANTI):
                del self.cache[chiave]
        self.coda = [c for c in self.coda if self._nella_finestra(c)]
        for i in range(n + 1, min(n + AVANTI + 1, totale)):
            c = (pid, i)
            if c not in self.cache and c not in self.in_corso and c not in self.coda:
                self.coda.append(c)
        self.segnale.notify_all()

    def pezzo(self, pid, n):
        """Il pezzo n della playlist pid: dalla cache, aspettando lo scaricamento in corso, o subito."""
        chiave = (pid, n)
        with self.lock:
            url = self.pezzi[pid][n]
            self._prenota(pid, n)
            dati = self.cache.get(chiave)
            evento = self.in_corso.get(chiave)
            if dati is None and evento is None:
                # non ancora partito (inizio o salto nel video): lo scarica questa richiesta, subito
                evento = self.in_corso[chiave] = threading.Event()
                proprio = True
            else:
                proprio = False
        if dati is not None:
            self.pronti += 1
            return dati
        self.attesi += 1
        if proprio:
            try:
                dati = self.scarica(url)
            finally:
                with self.lock:
                    if dati is not None:
                        self.cache[chiave] = dati
                    self.in_corso.pop(chiave, None)
                evento.set()
            return dati
        evento.wait(TIMEOUT[0] + TIMEOUT[1] + 5)
        with self.lock:
            dati = self.cache.get(chiave)
        return dati if dati is not None else self.scarica(url)

    def chiudi(self):
        with self.lock:
            self.chiuso = True
            self.coda = []
            self.cache.clear()
            self.segnale.notify_all()
        try:
            self.sessione.close()
        except Exception:
            pass

    # ------------------------------------------------------------- playlist
    def riscrivi(self, testo, url_playlist):
        """Ogni indirizzo della playlist diventa una richiesta al proxy."""
        righe = []
        pezzi = []
        pid = None
        for riga in testo.splitlines():
            s = riga.strip()
            if not s:
                continue
            if s.startswith('#'):
                if 'URI="' in s:
                    def sostituisci(m):
                        assoluto = urllib.parse.urljoin(url_playlist, m.group(2))
                        if s.startswith('#EXT-X-KEY'):
                            return m.group(1) + '/k/%d' % self._registra(self.chiavi, assoluto) + m.group(3)
                        return m.group(1) + '/p/%d.m3u8' % self._registra(self.playlist, assoluto) + m.group(3)
                    s = re.sub(r'(URI=")([^"]+)(")', sostituisci, s)
                righe.append(s)
                continue
            assoluto = urllib.parse.urljoin(url_playlist, s)
            if righe and righe[-1].startswith('#EXT-X-STREAM-INF'):
                righe.append('/p/%d.m3u8' % self._registra(self.playlist, assoluto))
            else:
                if pid is None:
                    pid = self._registra(self.playlist, url_playlist)
                righe.append('/s/%d/%d.ts' % (pid, len(pezzi)))
                pezzi.append(assoluto)
        if pid is not None:
            with self.lock:
                self.pezzi[pid] = pezzi
        return ('\n'.join(righe) + '\n').encode('utf-8')

    def _registra(self, elenco, url):
        with self.lock:
            if url not in elenco:
                elenco.append(url)
            return elenco.index(url)


class AttesaRichieste(object):
    """Da unire al gestore di un server locale. Kodi tiene aperti i collegamenti anche dopo lo stop: l'attesa della
    richiesta successiva guarda ogni secondo se il server e' stato chiuso, altrimenti il thread resterebbe fermo
    fino al timeout e Kodi non riuscirebbe a chiudersi. Su Windows chiudere il socket da fuori non lo sveglia.
    I collegamenti aperti restano segnati nel server, cosi' chiudi_porta puo' interromperli."""
    def setup(self):
        super(AttesaRichieste, self).setup()
        self.server.__dict__.setdefault('collegamenti', set()).add(self.connection)

    def finish(self):
        self.server.collegamenti.discard(self.connection)
        super(AttesaRichieste, self).finish()

    def handle_one_request(self):
        fine = time.time() + self.timeout
        while not select.select([self.connection], [], [], 1)[0]:
            if getattr(self.server, 'finito', False) or time.time() > fine:
                self.close_connection = True
                return
        if getattr(self.server, 'finito', False):
            self.close_connection = True
            self.server.ultima = time.time()
            if self.connection.recv(65536):
                self.connection.sendall(b'HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            return
        super(AttesaRichieste, self).handle_one_request()


def _apri(flusso):
    import http.server
    import socketserver

    class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

        def handle_error(self, request, client_address):
            pass

    class _Gestore(AttesaRichieste, http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = 60

        def _rispondi(self, codice, tipo, corpo, con_corpo):
            self.send_response(codice)
            self.send_header('Content-Type', tipo)
            self.send_header('Content-Length', str(len(corpo)))
            self.end_headers()
            if con_corpo:
                self.wfile.write(corpo)

        def _gestisci(self, con_corpo):
            flusso.ultima = time.time()
            flusso.richieste += 1
            parti = self.path.partition('?')[0].strip('/').split('/')
            try:
                if parti[0] == 's' and len(parti) == 3:
                    corpo = flusso.pezzo(int(parti[1]), int(parti[2].split('.')[0]))
                    tipo = 'video/mp2t'
                elif parti[0] == 'p' and len(parti) == 2:
                    indice = int(parti[1].split('.')[0])
                    tipo = 'application/vnd.apple.mpegurl'
                    pronta = flusso.playlist_pronte.get(indice)
                    if pronta and (not con_corpo or time.time() - pronta[0] < CACHE_PLAYLIST):
                        # le verifiche di Kodi (anche dopo lo stop) senza rete
                        corpo = pronta[1]
                    else:
                        url = flusso.playlist[indice]
                        corpo = flusso.riscrivi(flusso.scarica(url).decode('utf-8', 'replace'), url)
                        flusso.playlist_pronte[indice] = (time.time(), corpo)
                elif parti[0] == 'k' and len(parti) == 2:
                    corpo = flusso.scarica(flusso.chiavi[int(parti[1])])
                    tipo = 'application/octet-stream'
                else:
                    self.send_error(404)
                    return
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                return
            except Exception as e:
                logger.error('hls_anticipo: %s -> %s' % (self.path, str(e)[:150]))
                try:
                    self.send_error(502)
                except Exception:
                    pass
                return
            try:
                self._rispondi(200, tipo, corpo, con_corpo)
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                pass

        def do_GET(self):
            self._gestisci(True)

        def do_HEAD(self):
            self._gestisci(False)

        def log_message(self, *a):
            pass

    return _Srv(('127.0.0.1', 0), _Gestore)


def _custode(srv, flusso):
    """Chiude il proxy appena il video finisce. Lo dicono gli avvisi di Kodi: chiedere al player mentre Kodi sta
    chiudendo il video terrebbe fermi tutti gli script Python."""
    import xbmc

    class Avvisi(xbmc.Player):
        partito = finito = False

        def onPlayBackStarted(self):
            self.partito = True

        def onPlayBackStopped(self):
            # prima della partenza e' l'avviso del video precedente
            self.finito = self.partito

        onPlayBackEnded = onPlayBackError = onPlayBackStopped

    avvisi = Avvisi()       # gli avvisi arrivano al thread che lo crea, durante xbmc.sleep
    monitor = xbmc.Monitor()
    inizio = time.time()
    while _STATO['server'] is srv and not monitor.abortRequested():
        xbmc.sleep(200)
        if avvisi.finito:
            break
        if not flusso.richieste:
            if time.time() - inizio > ATTESA_AVVIO:
                break
        elif time.time() - flusso.ultima > (PAUSA if avvisi.partito else INATTIVO):
            try:
                if not avvisi.isPlaying():
                    break
            except Exception:
                break
            flusso.ultima = time.time()
    ferma(srv)


def ferma(srv=None):
    srv = srv or _STATO['server']
    if srv is None:
        return
    flusso = getattr(srv, 'flusso', None)
    if _STATO['server'] is srv:
        _STATO['server'] = None
    if flusso is not None and not flusso.chiuso:
        flusso.chiudi()
        logger.info('hls_anticipo: proxy chiuso (pezzi pronti %d, con attesa %d)' % (flusso.pronti, flusso.attesi))
    chiudi_porta(srv)


def chiudi_porta(srv):
    """Dopo lo stop Kodi puo' avere ancora richieste aperte e ne fa di nuove: controlla l'indirizzo del video, e se lo
    stop arriva dopo un salto riprova il pezzo fino a 6 volte. Ogni attesa senza risposta dura 20-30 secondi, e anche
    una porta gia' chiusa fa aspettare. Quindi si interrompono i collegamenti aperti e per un po' si risponde
    subito 404 a tutto; poi la porta si chiude davvero, presto: finche' e' aperta Kodi non riesce a uscire."""
    srv.ultima = time.time()
    srv.finito = True
    for collegamento in list(getattr(srv, 'collegamenti', ())):
        try:
            collegamento.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass

    def saluta():
        try:
            import xbmc
            monitor = xbmc.Monitor()
            fine = time.time() + CONGEDO
            while time.time() < min(fine, srv.ultima + SILENZIO) and not monitor.abortRequested():
                time.sleep(0.5)
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass
    threading.Thread(target=saluta, daemon=True).start()


def servi(srv):
    """serve_forever che termina in silenzio."""
    try:
        srv.serve_forever()
    except Exception:
        pass


_AGGANCIO = {'fatto': False}


def _installa_aggancio():
    """Come per vidxgo: prima di riaprire la finestra dei server il proxy si chiude.
    (La pausa del ciclo del 'segna come visto' e' in platformcode/xbmc_videolibrary.py.)"""
    if _AGGANCIO['fatto']:
        return
    try:
        from platformcode import platformtools
        originale_finestra = platformtools.serverWindow

        def serverWindow(item, *a, **k):
            ferma()
            return originale_finestra(item, *a, **k)

        platformtools.serverWindow = serverWindow
        _AGGANCIO['fatto'] = True
    except Exception:
        logger.error('hls_anticipo: aggancio non attivato: ' + traceback.format_exc()[-200:])


def avvia(url_master, headers):
    """Apre il proxy per la playlist url_master e restituisce l'indirizzo locale da dare a Kodi,
    oppure None se non si riesce (in quel caso si usa l'indirizzo originale)."""
    _installa_aggancio()
    ferma()
    try:
        flusso = _Flusso(headers)
        flusso._registra(flusso.playlist, url_master)
        srv = _apri(flusso)
        srv.flusso = flusso
    except Exception:
        logger.error('hls_anticipo: proxy non avviato: ' + traceback.format_exc()[-300:])
        return None
    _STATO['server'] = srv
    threading.Thread(target=servi, args=(srv,), daemon=True).start()
    threading.Thread(target=_custode, args=(srv, flusso), daemon=True).start()
    porta = srv.server_address[1]
    logger.info('hls_anticipo: proxy su 127.0.0.1:%d' % porta)
    return 'http://127.0.0.1:%d/p/0.m3u8' % porta
