# -*- coding: utf-8 -*-

import base64, json, re, select, socket, threading, time, traceback, uuid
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
          'hb_type': 'movie', 'last_req': 0.0, 'richieste': 0, 'embed_url': '', 'codice': '', 'fisso': False,
          'rinnovo': 0.0}
_HB = {'sid': '', 'ck': '', 'ck_at': 0.0}
_PAGINA = {}  # indirizzo del player -> codice della pagina (PAGE_PS), serve a chiedere il token
_CACHE = {}  # path della playlist -> (istante, content-type, corpo riscritto)
_STOP = {'thread': None}  # invio dello stop al sito ancora in corso
_REFRESH_LOCK = threading.Lock()
_SESSION = [None]

# Scaricamento anticipato: mentre Kodi guarda un pezzo del video se ne preparano i successivi, alcuni alla volta.
# Il server da' circa 250 KB al secondo a ogni collegamento, 1 MB in tutto: un pezzo da 6 secondi di video ne impiega
# 9 ad arrivare. Durante la visione va bene cosi'. All'avvio e dopo un salto, quando Kodi e' fermo ad aspettare, i
# primi pezzi si scaricano invece uno per volta in piu' parti insieme e gli altri lasciano libera la linea. Solo quei
# pezzi: troppe richieste mettono in difficolta' il server, che smette di rispondere.
ANTICIPO = 6           # pezzi preparati oltre quello chiesto da Kodi, per ciascuna playlist
INDIETRO = 3           # pezzi gia' visti tenuti pronti, per tornare indietro subito
PARALLELI = 4          # scaricamenti anticipati contemporanei
PARTI = 4              # parti di un pezzo urgente scaricate insieme
URGENTI = 4            # pezzi urgenti dopo un salto: a Kodi ne servono 3 o 4 per ripartire
DA_SOLO = 3.5          # secondi in cui un pezzo urgente ha per se' tutta la velocita' del server
RIPETI = 4             # secondi senza dati dopo i quali si apre una seconda richiesta: a volte la prima resta appesa
ATTESA_PEZZO = 16      # secondi di attesa di un pezzo in arrivo (Kodi rinuncia dopo 20)
_SEQ = {}              # path del pezzo -> (path della playlist, posizione)
_ORDINE = {}           # path della playlist -> path dei pezzi in ordine
_ANT_LOCK = threading.Lock()
_ANT_SEGNALE = threading.Condition(_ANT_LOCK)
_ANT = {'cache': {}, 'in_corso': {}, 'coda': [], 'pos': {}, 'salto': {}, 'ultimo': {}, 'aspettati': {}, 'peso': 0, 'pronti': 0, 'attesi': 0}


def _sessione():
    if _SESSION[0] is None:
        import requests
        s = requests.Session()
        s.headers.update(PLAY_HEADERS)
        s.headers['Accept-Encoding'] = 'identity'
        s.mount('https://', requests.adapters.HTTPAdapter(pool_maxsize=PARALLELI * PARTI + 4))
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
        if not _ruota_token():
            return False
        logger.info('vidxgo token rinnovato')
        return True
    except Exception:
        logger.error('vidxgo rinnovo token fallito: ' + traceback.format_exc()[-300:])
        return False
    finally:
        _REFRESH_LOCK.release()


def _dati_heartbeat(pos, playing=1):
    return {"sid": _HB['sid'], "v": 2, "ps": _PAGINA.get(_PROXY.get('embed_url'), ''), "imdb": _PROXY['imdb'],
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
        _salva_ck(r)
        return r.code
    except Exception:
        logger.error('vidxgo heartbeat fallito: ' + traceback.format_exc()[-200:])
        return None


def _custode(srv):
    """Un solo thread: heartbeat, rinnovo token e chiusura del proxy a fine riproduzione.
    Attesa con time.sleep e nessuna altra API di Kodi oltre a isPlaying e abortRequested: il thread non deve tenere
    occupato l'interprete mentre Kodi sonda l'URL appena chiuso."""
    player = monitor = None
    try:
        import xbmc
        player = xbmc.Player()
        monitor = xbmc.Monitor()
    except Exception:
        pass
    inizio = time.time()
    while _PROXY['server'] is srv:
        time.sleep(POLL)
        if _PROXY['server'] is not srv or (monitor and monitor.abortRequested()):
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
        _azzera_anticipo()
    # da qui in poi rifiuto immediato a ogni richiesta, e poco dopo la porta si chiude (vedi core/hls_anticipo)
    from core.hls_anticipo import chiudi_porta
    chiudi_porta(srv)

    def giu():
        if stop:
            codice = _send_heartbeat(0, payload=stop, timeout=5)
            logger.info('vidxgo stop inviato al sito (%s)' % codice)

    if stop:
        _STOP['thread'] = threading.Thread(target=giu, daemon=True)
        _STOP['thread'].start()


_HOOK = {'fatto': False}


def _installa_aggancio():
    """Dopo lo stop il proxy locale non serve piu: lo si chiude prima di riaprire la finestra dei
    server. (La pausa del ciclo del 'segna come visto' ora e' in platformcode/xbmc_videolibrary.py.)"""
    if _HOOK['fatto']:
        return
    try:
        from platformcode import platformtools
        originale_finestra = platformtools.serverWindow

        def serverWindow(item, *a, **k):
            if getattr(item, 'server', '') == 'vidxgo':
                _stop_proxy()
            # lo stop passa da httptools, che scrive la cache DNS nel db di S4Me: la finestra
            # chiude il db, e farlo mentre l'altro thread ci scrive da' errore e la finestra non si apre
            t = _STOP['thread']
            if t is not None and t.is_alive():
                t.join(6)
            return originale_finestra(item, *a, **k)

        platformtools.serverWindow = serverWindow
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
    pezzi = []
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
            percorso = s.partition('?')[0]
            if not percorso.lower().endswith('.m3u8'):
                pezzi.append(percorso)
        out.append(s)
    if totale:
        _PROXY['dur'] = totale
    if pezzi:
        with _ANT_LOCK:
            _ORDINE[req_path] = pezzi
            for i, percorso in enumerate(pezzi):
                _SEQ[percorso] = (req_path, i)
    return '\n'.join(out) + '\n'


def _nella_finestra(percorso, indietro=0):
    pl, i = _SEQ.get(percorso, (None, -1))
    pos = _ANT['pos'].get(pl)
    return pos is not None and pos - indietro <= i <= pos + ANTICIPO


def _urgente(percorso):
    pl, i = _SEQ.get(percorso, (None, -1))
    salto = _ANT['salto'].get(pl)
    return salto is not None and salto <= i < salto + URGENTI


def _distanza(percorso):
    pl, i = _SEQ.get(percorso, (None, 0))
    return i - _ANT['pos'].get(pl, 0)


def _remoto(percorso):
    """Indirizzo sul server video di un percorso del proxy. Con i link a codice conta solo il nome del file:
    il codice cambia a ogni rinnovo, i percorsi dati a Kodi restano gli stessi."""
    if _PROXY['codice']:
        return '%s/%s/%s' % (_PROXY['base'], _PROXY['codice'], percorso.rsplit('/', 1)[-1])
    return _PROXY['base'] + percorso + (('?' + _PROXY['fresh_query']) if _PROXY['fresh_query'] else '')


def _da_rinnovare(stato):
    # un token scaduto viene rifiutato, un codice scaduto puo' non esistere piu' (404, 410). Se pero' il codice e'
    # appena stato rinnovato manca proprio il file: inutile chiederne un altro
    return stato in (403, 429) or (bool(_PROXY['codice']) and stato in (404, 410)
                                   and time.time() - _PROXY['rinnovo'] > REFRESH_GRACE)


class _NonServe(Exception):
    pass


class _Arrivo(threading.Event):
    """Un pezzo in arrivo: si puo' gia' mandare a Kodi quello che c'e', senza aspettare la fine."""
    def __init__(self, diviso):
        super(_Arrivo, self).__init__()
        self.diviso = diviso
        self.rifare = False     # da chiedere di nuovo, in piu' parti
        self.inizio = time.time()
        self.peso = 0
        self.lato = 0
        self.tipo = 'video/mp2t'
        self.parti = [bytearray() for _ in range(PARTI)]

    def aggiungi(self, i, da, dati):
        # due richieste uguali possono riempire la stessa parte: conta la piu' avanti
        parte = self.parti[i]
        if da <= len(parte) < da + len(dati):
            parte += dati[len(parte) - da:]

    def leggi(self, da):
        i = min(da // self.lato, PARTI - 1)
        inizio = da - i * self.lato
        return bytes(self.parti[i][inizio:inizio + 65536])


def _leggi_parte(r, serve, arrivata):
    """Il contenuto di una risposta, abbandonata appena il pezzo non serve piu' (salto nel video, stop)."""
    try:
        parti = []
        letti = 0
        for parte in r.iter_content(32768):
            arrivata(letti, parte)
            letti += len(parte)
            parti.append(parte)
            if not serve():
                raise _NonServe()
        dati = b''.join(parti)
        attesi = r.headers.get('Content-Length')
        if attesi and len(dati) != int(attesi):
            raise IOError('parte incompleta')
        return dati
    finally:
        r.close()


def _prendi(percorso, intervallo, serve, arrivo, i):
    """Una richiesta al server: (codice, contenuto, tipo, peso del pezzo intero). Se per un po' non arriva niente
    se ne apre una seconda uguale e vale la prima che finisce."""
    esito = {'risposta': None, 'errore': None, 'aperte': 0, 'ultimo': time.time()}
    cambio = threading.Condition()

    def ancora():
        esito['ultimo'] = time.time()
        return esito['risposta'] is None and serve()

    def richiesta():
        risposta, errore = None, None
        try:
            r = _sessione().get(_remoto(percorso), headers={'Range': intervallo},
                                timeout=TIMEOUT_SEGMENTI, stream=True)
            if r.status_code in (200, 206):
                peso = (r.headers.get('Content-Range') or '').rpartition('/')[2]
                peso = int(peso) if peso.isdigit() else 0
                tipo = r.headers.get('Content-Type') or 'video/mp2t'
                if r.status_code == 206 and peso:
                    arrivo.tipo, arrivo.peso = tipo, peso
                    arrivata = lambda da, dati: arrivo.aggiungi(i, da, dati)
                else:
                    arrivata = lambda da, dati: None
                risposta = (r.status_code, _leggi_parte(r, ancora, arrivata), tipo, peso)
            else:
                r.close()
                risposta = (r.status_code, b'', '', 0)
        except Exception as e:
            errore = e
        with cambio:
            esito['aperte'] -= 1
            if errore is not None:
                esito['errore'] = errore
            elif esito['risposta'] is None:
                esito['risposta'] = risposta
            cambio.notify_all()

    fatte = 0
    with cambio:
        while esito['risposta'] is None and serve():
            if fatte < 2 and (not esito['aperte'] or time.time() - esito['ultimo'] > RIPETI):
                fatte += 1
                esito['aperte'] += 1
                esito['ultimo'] = time.time()
                threading.Thread(target=richiesta, daemon=True).start()
            elif not esito['aperte']:
                break
            cambio.wait(0.2)
    if esito['risposta'] is not None:
        return esito['risposta']
    if not serve():
        raise _NonServe()
    raise esito['errore'] or IOError('nessuna risposta')


def _scarica_pezzo(percorso, serve, arrivo):
    """Il pezzo intero e il suo tipo, chiesto al server in una volta o in PARTI richieste contemporanee."""
    if arrivo.diviso:
        lato = arrivo.lato = (_ANT['peso'] or 2400 * 1024) // PARTI + 1
        intervalli = ['bytes=%d-%s' % (lato * i, lato * (i + 1) - 1 if i < PARTI - 1 else '') for i in range(PARTI)]
    else:
        arrivo.lato = 1 << 40
        intervalli = ['bytes=0-']

    def insieme():
        esiti = [None] * len(intervalli)

        def una(i):
            try:
                esiti[i] = _prendi(percorso, intervalli[i], serve, arrivo, i)
            except Exception as e:
                esiti[i] = e
        fili = [threading.Thread(target=una, args=(i,), daemon=True) for i in range(1, len(intervalli))]
        for f in fili:
            f.start()
        una(0)
        for f in fili:
            f.join()
        for e in esiti:
            if isinstance(e, Exception):
                raise e
        return esiti

    esiti = insieme()
    if _da_rinnovare(esiti[0][0]) and _PROXY.get('embed_url') and time.time() - _PROXY['t0'] > REFRESH_GRACE \
            and _refresh_token():
        esiti = insieme()
    for codice, dati, tipo, peso in esiti:
        if codice == 200:
            _ANT['peso'] = len(dati)
            return dati, tipo
    codice, dati, tipo, peso = esiti[0]
    if codice != 206:
        raise IOError('HTTP %d' % codice)
    # 416: il pezzo e' piu' corto del previsto e quella parte non esiste
    if any(e[0] not in (206, 416) for e in esiti):
        raise IOError('parti non accettate')
    dati = b''.join(e[1] for e in esiti)
    if len(dati) != peso:
        raise IOError('pezzo incompleto')
    _ANT['peso'] = peso
    return dati, tipo


def _lavoratore(srv):
    def serve(percorso, arrivo):
        if _PROXY['server'] is not srv or arrivo.rifare:
            return False
        # un pezzo che Kodi sta aspettando serve sempre, anche se nel frattempo ne ha chiesto un altro
        return bool(_ANT['aspettati'].get(percorso)) or \
            (_nella_finestra(percorso) and (arrivo.diviso or not urgenze()))

    def urgenze(recenti=False):
        return any(e.diviso and (_ANT['aspettati'].get(c) or _nella_finestra(c)) and
                   not (recenti and time.time() - e.inizio > DA_SOLO) for c, e in list(_ANT['in_corso'].items()))

    while True:
        with _ANT_LOCK:
            while _PROXY['server'] is srv and not _ANT['coda']:
                _ANT_SEGNALE.wait(5)
        # dopo un salto Kodi chiede due pezzi quasi insieme, a volte prima il secondo: si parte da quello da guardare
        time.sleep(0.03)
        with _ANT_LOCK:
            if _PROXY['server'] is not srv:
                return
            if not _ANT['coda']:
                continue
            # prima quello che Kodi aspetta, poi i piu' vicini
            _ANT['coda'].sort(key=lambda c: (not _ANT['aspettati'].get(c), _distanza(c)))
            percorso = _ANT['coda'][0]
            atteso = bool(_ANT['aspettati'].get(percorso))
            urgente = _urgente(percorso)
            # se il server tarda, un altro pezzo urgente parte lo stesso
            if urgenze(recenti=True) if urgente or atteso else urgenze():
                _ANT_SEGNALE.wait(0.2)
                continue
            _ANT['coda'].pop(0)
            if percorso in _ANT['cache'] or percorso in _ANT['in_corso'] or \
                    not (atteso or _nella_finestra(percorso)):
                continue
            evento = _ANT['in_corso'][percorso] = _Arrivo(urgente)
        pezzo, interrotto = None, False
        try:
            pezzo = _scarica_pezzo(percorso, lambda: serve(percorso, evento), evento)
        except _NonServe:
            interrotto = True
        except Exception as e:
            logger.debug('vidxgo anticipo: %s non scaricato: %s' % (percorso[-40:], str(e)[:100]))
        with _ANT_LOCK:
            if _ANT['in_corso'].get(percorso) is evento:
                del _ANT['in_corso'][percorso]
                if pezzo is not None:
                    _ANT['cache'][percorso] = pezzo
                elif interrotto and percorso not in _ANT['coda'] and \
                        (_ANT['aspettati'].get(percorso) or _nella_finestra(percorso)):
                    _ANT['coda'].append(percorso)
            _ANT_SEGNALE.notify_all()
        evento.set()


def _pezzo_anticipato(percorso, collegato, manda):
    """Il pezzo gia' pronto o in arrivo, e prenotazione dei successivi; None se va scaricato come sempre.
    collegato: dice se Kodi aspetta ancora la risposta (dopo un salto chiude il collegamento).
    manda: consegna a Kodi un pezzo mentre arriva; in quel caso si restituisce True."""
    with _ANT_LOCK:
        if percorso not in _SEQ:
            return None
        pl, i = _SEQ[percorso]
        # insieme al pezzo da guardare Kodi chiede gia' quello dopo: la posizione resta sul primo
        if not (_ANT['pos'].get(pl) == i - 1 and _ANT['aspettati'].get(_ORDINE[pl][i - 1])):
            _ANT['pos'][pl] = i
        pos = _ANT['pos'][pl]
        ultimo = _ANT['ultimo'].get(pl, -9)
        _ANT['ultimo'][pl] = i
        if percorso not in _ANT['cache'] and not ultimo <= i <= ultimo + 2:
            _ANT['salto'][pl] = i    # avvio o salto nel video
        for chiave in list(_ANT['cache']):
            if _SEQ.get(chiave, (None,))[0] == pl and not _nella_finestra(chiave, INDIETRO) and chiave != percorso:
                del _ANT['cache'][chiave]
        _ANT['coda'] = [c for c in _ANT['coda'] if _nella_finestra(c) or _ANT['aspettati'].get(c)]
        for altro in [percorso] + _ORDINE.get(pl, [])[pos + 1:pos + 1 + ANTICIPO]:
            if altro not in _ANT['cache'] and altro not in _ANT['in_corso'] and altro not in _ANT['coda']:
                _ANT['coda'].append(altro)
        pezzo = _ANT['cache'].get(percorso)
        if pezzo is None:
            _ANT['aspettati'][percorso] = _ANT['aspettati'].get(percorso, 0) + 1
        for chiave, arrivo in _ANT['in_corso'].items():
            if _urgente(chiave) and not arrivo.diviso and len(arrivo.parti[0]) * 2 < (arrivo.peso or 1):
                arrivo.rifare = True
        _ANT_SEGNALE.notify_all()
    if pezzo is not None:
        _ANT['pronti'] += 1
        return pezzo
    _ANT['attesi'] += 1
    fine = time.time() + ATTESA_PEZZO
    try:
        while time.time() < fine and _PROXY['server'] is not None and collegato():
            with _ANT_LOCK:
                pezzo = _ANT['cache'].get(percorso)
                evento = _ANT['in_corso'].get(percorso)
                if pezzo is None and evento is None and percorso not in _ANT['coda']:
                    return None    # scaricamento non riuscito
            if pezzo is not None:
                return pezzo
            if evento is not None and not evento.rifare and evento.peso and evento.parti[0]:
                manda(evento)
                return True
            if evento is not None:
                evento.wait(0.05)
            else:
                time.sleep(0.05)
    finally:
        with _ANT_LOCK:
            n = _ANT['aspettati'].pop(percorso, 1) - 1
            if n > 0:
                _ANT['aspettati'][percorso] = n
    return None


def _azzera_anticipo():
    with _ANT_LOCK:
        if _ANT['pronti'] or _ANT['attesi']:
            logger.info('vidxgo anticipo: pezzi pronti %d, con attesa %d' % (_ANT['pronti'], _ANT['attesi']))
        _ANT.update(cache={}, in_corso={}, coda=[], pos={}, salto={}, ultimo={}, aspettati={}, peso=0, pronti=0, attesi=0)
        _SEQ.clear()
        _ORDINE.clear()
        _ANT_SEGNALE.notify_all()


def _start_proxy():
    _stop_proxy()
    import http.server, socketserver

    from core.hls_anticipo import AttesaRichieste

    class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

        def handle_error(self, request, client_address):
            pass

    class _Handler(AttesaRichieste, http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = 20

        def _scarica(self, url, headers, rt):
            r = _sessione().get(url, headers=headers, timeout=rt, stream=True)
            if _da_rinnovare(r.status_code) and _PROXY.get('embed_url') and \
                    time.time() - _PROXY['t0'] > REFRESH_GRACE:
                r.close()
                if _refresh_token():
                    url = _remoto(self.path.partition('?')[0])
                    r = _sessione().get(url, headers=headers, timeout=rt, stream=True)
            return r

        def _collegato(self):
            # Kodi non manda altro mentre aspetta la risposta: se il collegamento e' leggibile e vuoto l'ha chiuso
            try:
                return not select.select([self.connection], [], [], 0)[0] or bool(self.connection.recv(1, socket.MSG_PEEK))
            except Exception:
                return False

        def _manda(self, arrivo):
            # a Kodi il pezzo mentre arriva dal server
            try:
                self.send_response(200)
                self.send_header('Content-Type', arrivo.tipo)
                self.send_header('Content-Length', str(arrivo.peso))
                self.end_headers()
                mandati, ultimo = 0, time.time()
                while mandati < arrivo.peso:
                    finito = arrivo.is_set()
                    dati = arrivo.leggi(mandati)
                    if dati:
                        self.wfile.write(dati)
                        mandati += len(dati)
                        ultimo = time.time()
                    elif finito or time.time() - ultimo > ATTESA_PEZZO or not self._collegato():
                        break
                    else:
                        time.sleep(0.02)
                if mandati < arrivo.peso:
                    # scaricamento interrotto: il collegamento si chiude, Kodi non deve credere di avere tutto
                    self.close_connection = True
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                self.close_connection = True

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
            if not playlist and con_corpo and self.headers.get('Range') in (None, 'bytes=0-'):
                pezzo = _pezzo_anticipato(path, self._collegato, self._manda)
                if pezzo is True:
                    return
                if pezzo is not None:
                    try:
                        self._invia_playlist(200, pezzo[1], pezzo[0], True)
                    except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                        pass
                    return
                if not self._collegato():
                    self.close_connection = True
                    return
            url = _remoto(path)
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
    from core.hls_anticipo import servi
    threading.Thread(target=servi, args=(srv,), daemon=True).start()
    threading.Thread(target=_custode, args=(srv,), daemon=True).start()
    for _ in range(PARALLELI):
        threading.Thread(target=_lavoratore, args=(srv,), daemon=True).start()
    logger.info('vidxgo proxy su 127.0.0.1:%d' % _PROXY['port'])
    return _PROXY['port']


_XOR_BLOCK_RE = re.compile(r"var\s+\w+\s*=\s*'([^']*)'\s*,\s*d\s*=\s*atob\(\s*'([^']*)'", re.S)
_SCRIPT_RE = re.compile(r'<script[^>]*>(.*?)</script>', re.S | re.I)
_K_RE = re.compile(r"var\s+k\s*=\s*['\"]([^'\"]+)['\"]")
_ATOB_RE = re.compile(r"atob\(\s*['\"]([^'\"]+)['\"]\s*\)")


# Token del video. La pagina del player ora porta l'indirizzo con il token vuoto (t=&e=0): il player del sito lo
# chiede a parte quando si preme play, e senza token il server video risponde 403. Stessi passi del player:
# 1) POST /bt/<id> con il codice della pagina -> biglietto usa e getta  2) GET /t/<id> con il biglietto -> token.
# Se il biglietto manca serve la prova "ck", chiesta con un heartbeat po=1 (nessuna visione registrata).
# Durante la visione il token si rinnova con GET /t/<id> e il token in uso.
# Dal 22/12/2026 il player chiede i link a codice (X-Opq): il token e' un codice che sta nel percorso,
# https://<server>/<codice>/<file>, al posto di t= ed e=. I link con il token nella query rispondono 404.
_CODICE_RE = re.compile(r'^(https?://[^/]+)/([a-z2-7]{40,90})/[A-Za-z0-9._-]+$')

def _percorso_token():
    return '/t/' + urllib.parse.urlparse(_PROXY['embed_url']).path.strip('/')


def _intestazioni(extra):
    h = {'Referer': _PROXY['embed_url'], 'Origin': HOST, 'Accept': '*/*',
         'Sec-Fetch-Dest': 'empty', 'Sec-Fetch-Mode': 'cors', 'Sec-Fetch-Site': 'same-origin'}
    h.update(extra)
    return h


def _leggi_json(r):
    try:
        if r.code == 200 and r.data:
            return json.loads(r.data)
    except Exception:
        pass
    return None


def _salva_ck(r):
    j = _leggi_json(r)
    if j and j.get('ck'):
        _HB['ck'] = j['ck']
        _HB['ck_at'] = time.time()


def _prova_ck():
    if _HB['ck'] and time.time() - _HB['ck_at'] < 100:
        return
    dati = {"sid": _HB['sid'], "v": 2, "po": 1, "ps": _PAGINA.get(_PROXY['embed_url'], ''),
            "imdb": _PROXY['imdb'], "type": _PROXY['hb_type']}
    try:
        r = httptools.downloadpage(HOST + '/hb', post=json.dumps(dati),
                                   headers=_intestazioni({'Content-Type': 'application/json'}),
                                   timeout=5, alfa_s=True)
        _salva_ck(r)
    except Exception:
        logger.error('vidxgo prova ck: ' + traceback.format_exc()[-200:])


def _usa_token(dati):
    """Mette nel query dell'indirizzo il token e la scadenza ricevuti, come il player (signUrl)."""
    if not dati or not dati.get('url') or not dati.get('expire'):
        return False
    m = _CODICE_RE.match(dati['url'])
    if m:
        if not _PROXY['fisso']:
            _PROXY['base'] = m.group(1)  # il rinnovo puo' spostare il video su un altro server
        _PROXY.update(codice=m.group(2), token=m.group(2), fresh_query='', expire_ms=int(dati['expire']),
                      rinnovo=time.time())
        return True
    m = re.search(r'[?&]t=([^&]+)', dati['url'])
    if not m or _PROXY['codice']:
        return False
    q = _PROXY['fresh_query'] or urllib.parse.urlparse(dati['url']).query
    tk = urllib.parse.quote(urllib.parse.unquote(m.group(1)), safe='')
    q = re.sub(r'(^|&)t=[^&]*', r'\1t=' + tk, q) if re.search(r'(^|&)t=', q) else q + '&t=' + tk
    q = re.sub(r'(^|&)e=[^&]*', r'\1e=' + str(dati['expire']), q) if re.search(r'(^|&)e=', q) else q + '&e=' + str(dati['expire'])
    _PROXY['fresh_query'] = q.lstrip('&')
    _PROXY['token'] = urllib.parse.unquote(m.group(1))
    _PROXY['expire_ms'] = int(dati['expire'])
    return True


def _biglietto_token():
    cs = _HB['sid']
    url = HOST + _percorso_token()
    ps = _PAGINA.get(_PROXY['embed_url'], '')
    b = None
    try:
        b = _leggi_json(httptools.downloadpage(url.replace('/t/', '/bt/', 1), post='',
                                               headers=_intestazioni({'X-Pt': ps, 'X-Cs': cs}),
                                               timeout=TIMEOUT_PLAYLIST[1], alfa_s=True))
    except Exception:
        pass
    if b and b.get('b'):
        h = {'X-Bt': b['b'], 'X-Cs': cs}
    else:
        h = {'X-Pt': ps, 'X-Ck': _HB['ck'], 'X-Cs': cs}
    try:
        h['X-Opq'] = '1'
        r = httptools.downloadpage(url, headers=_intestazioni(h), timeout=TIMEOUT_PLAYLIST[1], alfa_s=True)
    except Exception:
        return False
    if r.code != 200:
        logger.error('vidxgo token: risposta %s (biglietto %s)' % (str(r.code)[:40], 'si' if b and b.get('b') else 'no'))
    return _usa_token(_leggi_json(r))


def _primo_token():
    if _biglietto_token():
        return True
    # come il player: dopo un primo rifiuto si chiede la prova ck e si riprova una volta
    time.sleep(1.2)
    _prova_ck()
    return _biglietto_token()


def _ruota_token():
    if not _PROXY.get('token'):
        return _primo_token()
    _prova_ck()
    try:
        r = httptools.downloadpage(HOST + _percorso_token(),
                                   headers=_intestazioni({'X-Ck': _HB['ck'], 'X-Cs': _HB['sid'],
                                                          'X-Tk': _PROXY['token'], 'X-Opq': '1'}),
                                   timeout=TIMEOUT_PLAYLIST[1], alfa_s=True)
        if _usa_token(_leggi_json(r)):
            return True
    except Exception:
        pass
    # giro non riconosciuto: si riparte con un biglietto
    return _biglietto_token()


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
            mp = re.search(r'PAGE_PS\s*=\s*["\']([^"\']+)["\']', blob)
            if mp:
                _PAGINA[embed_url] = mp.group(1)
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


def _scegli_server(pagina, percorso):
    """Il server indicato con il token e, se non risponde, quello scritto nella pagina. False se nessuno dei due e'
    raggiungibile: Kodi resterebbe ad aspettare a vuoto."""
    raggiunto, indicato = None, _PROXY['base']
    for base in dict.fromkeys((indicato, pagina)):
        _PROXY['base'] = base
        try:
            r = _sessione().get(_remoto(percorso), timeout=TIMEOUT_PLAYLIST, stream=True)
            r.close()
        except Exception as e:
            import requests
            if isinstance(e, requests.exceptions.ConnectionError):
                logger.error('vidxgo: server video %s non raggiungibile' % urllib.parse.urlparse(base).netloc)
            else:
                raggiunto = raggiunto or base  # collegato ma lento: Kodi puo' comunque aspettarlo
            continue
        if r.status_code == 200:
            _PROXY['fisso'] = base != indicato
            return True
        logger.error('vidxgo: server video %s, risposta %d' % (urllib.parse.urlparse(base).netloc, r.status_code))
        raggiunto = raggiunto or base
    if raggiunto:
        _PROXY['base'] = raggiunto
    return bool(raggiunto)


# serie con i video di un'altra su vidxgo: si scartano, cosi' si passa all'altro server.
# 3323254: Bordertown animata (2016), al suo posto c'e' la serie finlandese con lo stesso nome
VIDEO_SBAGLIATI = ['3323254']


def test_video_exists(page_url):
    if urllib.parse.urlparse(page_url).path.strip('/').split('/')[0] in VIDEO_SBAGLIATI:
        return False, 'Contenuto non disponibile su vidxgo'
    try:
        if urllib.parse.urlparse(page_url).path.strip('/'):
            url, _, codice = _leggi_embed(page_url, controllo=True)
            if not url:
                if codice in (404, 410):
                    return False, 'Contenuto non disponibile su vidxgo'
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
                      t0=time.time(), last_hb=time.time(), codice='', fisso=False)
        _HB['sid'] = str(uuid.uuid4())
        _HB['ck'] = ''
        _PROXY['token'] = ''
        if not re.search(r'(^|&)t=[^&]', u.query):
            # indirizzo senza token: lo si chiede al sito come fa il player
            if not _primo_token():
                logger.error('vidxgo: token del video non ottenuto')
                return []
            logger.info('vidxgo: token del video ottenuto%s' % (' (link a codice)' if _PROXY['codice'] else ''))
        if not _scegli_server(u.scheme + '://' + u.netloc, u.path):
            return []
        port = _start_proxy()
        if not port:
            return []
        return [['vidxgo', 'http://127.0.0.1:%d%s' % (port, u.path)]]
    except Exception:
        logger.error('vidxgo: ' + traceback.format_exc())
        return []
