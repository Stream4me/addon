# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# core/hlsdl.py — download HLS (m3u8) -> file locale
#
# ffmpeg (se presente) : remux .mp4 con -c copy (via preferita)
# fallback Python      : segmenti IN PARALLELO -> .ts
#                        AES-128 SUPPORTATO: pycryptodome con discovery
#                        multi-livello (Cryptodome / Crypto / addon Kodi
#                        / lib dell'addon) o cryptography
#
# RESUME [RESUME]: sidecar <file>.hlsdl con i segmenti completati.
#   Crash/riavvio -> al rilancio salta i segmenti gia' scritti e
#   APPENDE. Sidecar atomico ogni 10 segmenti. Rimosso al completamento.
#
# MEMORIA [MEM-FIX]: finestra scorrevole — solo ~workers*3 segmenti
#   in volo; i buffer vengono liberati appena scritti.
#
# PATIENT: retry con backoff ~40s per segmento.
#
# COSMETIC: popup con "[xx%]" nell'heading.
#
# AUDIO SEPARATO: se la playlist ha l'audio a parte (EXT-X-MEDIA) si
#   scaricano i pezzi di video e audio e si uniscono in un solo .ts.
#
# AES-FIX [AES]: su Windows Kodi il pacchetto e' sotto il namespace
#   'Cryptodome' (non 'Crypto'): discovery in ordine Cryptodome ->
#   Crypto -> addon Kodi (script.module.pycryptodome / lib dell'addon)
#   -> cryptography. Ogni tentativo e' loggato: nel kodi.log si vede
#   SEMPRE quale backend e' stato trovato (o perche' no).
# ------------------------------------------------------------

import os, re, struct, time, subprocess, traceback
from platformcode import logger

FFMPEG = 'ffmpeg'      # percorso completo se un giorno lo installi
WORKERS = 6            # connessioni parallele (6 = safe per il CDN)


def _notify(msg):
    try:
        import xbmcgui
        xbmcgui.Dialog().notification('HLS download', msg,
                                      xbmcgui.NOTIFICATION_INFO, 5000)
    except Exception:
        pass


# creato da download(): un Monitor nato dopo l'inizio della chiusura non riceve piu' il segnale
# fermato: funzione di chi scarica, True se l'utente ha fermato, messo in pausa o eliminato il download
_MONITOR = {'kodi': None, 'fermato': None}


def in_chiusura(secondi=0):
    """True se Kodi si sta chiudendo o il download e' stato fermato; con secondi aspetta, ma smette subito in quei casi"""
    monitor, fermato = _MONITOR['kodi'], _MONITOR['fermato']
    fine = time.time() + secondi
    while True:
        if (monitor and monitor.abortRequested()) or (fermato and fermato()):
            return True
        resto = min(1, fine - time.time())
        if resto <= 0:
            return False
        if monitor:
            monitor.waitForAbort(resto)
        else:
            time.sleep(resto)


_AES_BACKEND = None


class _ProgressWithPct(object):
    """DialogProgressBG col titolo nell'heading e i dati del download sotto.
    La percentuale la scrive gia Kodi accanto all'heading."""

    def __init__(self):
        try:
            import xbmcgui
            self._d = xbmcgui.DialogProgressBG()
            self._heading = 'HLS download'
        except Exception:
            self._d = None

    def create(self, title=None, msg=''):
        if self._d is None:
            return
        try:
            if title:
                self._heading = str(title)
            self._d.create(self._heading, msg)
        except Exception:
            pass

    def update(self, pct, msg=''):
        if self._d is None:
            return
        try:
            p = max(0, min(100, int(pct)))
            self._d.update(p, self._heading, msg)
        except Exception:
            pass

    def close(self):
        if self._d is None:
            return
        try:
            self._d.close()
        except Exception:
            pass


def _unita(byte):
    for nome in ('B', 'KB', 'MB'):
        if byte < 1024:
            return byte, nome
        byte /= 1024.0
    return byte, 'GB'


def _dettagli(scritti, fatti, bytes_done, secondi, workers):
    """Stessa riga di core/downloader: scaricati, totale, velocita', connessioni, tempo.
    Il totale di un HLS non si conosce prima: si ricava dai pezzi gia' scritti."""
    try:
        from platformcode import config
        totale = scritti / fatti
        velocita = bytes_done / secondi
        resta = time.strftime('%H:%M:%S', time.gmtime((totale - scritti) / velocita))
        riga = config.get_localized_string(59983) % (_unita(scritti) + _unita(totale) + _unita(velocita) + (workers, workers))
        return riga + ' ' + config.get_localized_string(60202) % resta
    except Exception:
        return ''


def _progress():
    try:
        return _ProgressWithPct()
    except Exception:
        class _N:
            def create(self, *a, **k): pass
            def update(self, *a, **k): pass
            def close(self, *a, **k): pass
        return _N()


def _abs(base, u):
    """Risolve URL relativi (segmenti/key/map) contro l'URL della playlist."""
    u = u.strip()
    if u.startswith('http'):
        return u
    if u.startswith('/'):
        return re.match(r'(https?://[^/]+)', base).group(1) + u
    return base.rsplit('/', 1)[0] + '/' + u


# ---------------------------------------------------------- AES-128 ----

# [AES-FIX] addon che possono fornire pycryptodome (oltre al namespace
# gia' presente nel Python di Kodi). Includiamo anche la nostra lib/:
_AES_ADDON_CANDIDATES = (
    'script.module.pycryptodome',
    'plugin.video.s4me',        # la nostra lib/ se il fork la bundla
)


def _safe_addon_path(addon_id):
    """Ritorna il path dell'addon se esiste, altrimenti None."""
    try:
        import xbmcaddon
        return xbmcaddon.Addon(addon_id).getAddonInfo('path')
    except Exception:
        return None


def _find_package_dir(base, package_name):
    """Cerca ricorsivamente `package_name` sotto `base` (max 3 livelli).
    Ritorna il path della directory che CONTIENE il package, o None."""
    target = os.path.join(base, package_name)
    if os.path.isdir(target):
        return base
    try:
        for root, dirs, _files in os.walk(base):
            depth = root[len(base):].count(os.sep)
            if depth > 3:
                dirs[:] = []
                continue
            if package_name in dirs:
                return root
    except Exception:
        pass
    return None


def _try_import_pycryptodome():
    """[AES-FIX] Ordine di tentativi:
       1) 'Cryptodome' (fork ufficiale, E' quello che Kodi spedisce su
          Windows/Android in system/Python/Lib/site-packages)
       2) 'Crypto'     (namespace classico)
       3) come addon Kodi: 'Cryptodome' o 'Crypto' nel path dell'addon
          (script.module.pycryptodome, o la lib del nostro addon)
    Ritorna il modulo AES oppure None."""
    # 1) Cryptodome
    try:
        from Cryptodome.Cipher import AES as _AES
        logger.info('hlsdl: pycryptodome trovato come Cryptodome')
        return _AES
    except Exception:
        pass

    # 2) Crypto
    try:
        from Crypto.Cipher import AES as _AES
        logger.info('hlsdl: pycryptodome trovato come Crypto')
        return _AES
    except Exception:
        pass

    # 3) come addon Kodi
    import sys
    for addon_id in _AES_ADDON_CANDIDATES:
        base = _safe_addon_path(addon_id)
        if not base:
            logger.info('hlsdl: addon %s non presente' % addon_id)
            continue
        logger.info('hlsdl: addon %s trovato in %s' % (addon_id, base))

        for pkg_name in ('Cryptodome', 'Crypto'):
            # rimuovi eventuali import falliti precedenti
            for m in list(sys.modules):
                if m == pkg_name or m.startswith(pkg_name + '.'):
                    del sys.modules[m]
            pkg_parent = _find_package_dir(base, pkg_name)
            if not pkg_parent:
                continue
            logger.info('hlsdl: "%s" trovato in %s' % (pkg_name, pkg_parent))
            if pkg_parent not in sys.path:
                sys.path.insert(0, pkg_parent)
            try:
                if pkg_name == 'Cryptodome':
                    from Cryptodome.Cipher import AES as _AES
                else:
                    from Crypto.Cipher import AES as _AES
                return _AES
            except Exception as e:
                logger.error('hlsdl: import %s.Cipher fallito: %s'
                             % (pkg_name, e))

    return None


def _try_import_cryptography():
    try:
        from cryptography.hazmat.primitives.ciphers import (Cipher as _C,
                                                            algorithms as _al,
                                                            modes as _mo)
        return (_C, _al, _mo)
    except Exception:
        return None


def _aes_backend():
    """[AES-FIX] Trova un backend AES con discovery multi-livello.
    Ritorna (nome, obj) oppure (None, None). Cachato in _AES_BACKEND."""
    global _AES_BACKEND
    if _AES_BACKEND is not None:
        return _AES_BACKEND

    aes = _try_import_pycryptodome()
    if aes is not None:
        _AES_BACKEND = ('pc', aes)
        logger.info('hlsdl: AES backend = pycryptodome')
        return _AES_BACKEND

    cg = _try_import_cryptography()
    if cg is not None:
        _AES_BACKEND = ('cg', cg)
        logger.info('hlsdl: AES backend = cryptography')
        return _AES_BACKEND

    logger.error('hlsdl: nessun backend AES disponibile (Cryptodome/Crypto/'
                 'cryptography). Su Windows: verifica che esista '
                 'system/Python/Lib/site-packages/Cryptodome, oppure '
                 'installa script.module.pycryptodome, oppure ffmpeg.')
    _notify('playlist cifrata: nessun backend AES')
    _AES_BACKEND = (None, None)
    return _AES_BACKEND


def _aes_decrypt(key, iv, data):
    """AES-128-CBC decrypt + strip PKCS7 (i segmentatori HLS usano PKCS7)."""
    name, obj = _aes_backend()
    if name == 'pc':
        out = obj.new(key, obj.MODE_CBC, iv).decrypt(data)
    elif name == 'cg':
        C, al, mo = obj
        d = C(al.AES(key), mo.CBC(iv)).decryptor()
        out = d.update(data) + d.finalize()
    else:
        raise RuntimeError('nessun backend AES disponibile')
    n = out[-1] if out else 0
    if 1 <= n <= 16 and out.endswith(bytes([n]) * n):
        out = out[:-n]
    return out


def _parse_ext_x_key(line):
    d = {'method': 'NONE', 'uri': None, 'iv': None}
    m = re.search(r'METHOD=([^,\s]+)', line)
    if m:
        d['method'] = m.group(1)
    m = re.search(r'URI="([^"]+)"', line)
    if m:
        d['uri'] = m.group(1)
    m = re.search(r'IV=0[xX]([0-9a-fA-F]+)', line)
    if m:
        d['iv'] = bytes.fromhex(m.group(1).zfill(32))[:16]   # pad a sx -> 16 byte
    return d


# ------------------------------------------------------------ ffmpeg ----

def download_hls_ffmpeg(m3u8_url, dest, headers=None, ua=None):
    """Remux senza ricodifica. Se ffmpeg non c'e', ritorna None -> fallback."""
    cmd = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-nostdin', '-y']
    if ua:
        cmd += ['-user_agent', ua]
    for k, v in (headers or []):
        cmd += ['-headers', '%s: %s\r\n' % (k, v)]     # CRLF obbligatorio
    cmd += ['-reconnect', '1', '-reconnect_streamed', '1',
            '-reconnect_delay_max', '5']
    cmd += ['-i', m3u8_url, '-c', 'copy',
            '-bsf:a', 'aac_adtstoasc', '-movflags', '+faststart', dest]
    logger.info('hlsdl: ' + ' '.join(cmd))
    try:
        d = os.path.dirname(dest)
        if d:
            os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    out = b''
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        while True:
            try:
                out, _ = p.communicate(timeout=1)
                break
            except subprocess.TimeoutExpired:
                if in_chiusura():
                    p.kill()
    except FileNotFoundError:
        logger.info('hlsdl: ffmpeg non installato -> fallback Python')
        return None
    except Exception:
        logger.error('hlsdl ffmpeg: ' + traceback.format_exc()[-300:])
        return None
    if p.returncode == 0 and os.path.isfile(dest) and os.path.getsize(dest) > 0:
        logger.info('hlsdl ffmpeg ok: %s (%d byte)' % (dest, os.path.getsize(dest)))
        return dest
    logger.error('hlsdl ffmpeg fallito (%s): %s'
                 % (p.returncode, (out or b'')[-400:]))
    try:
        if os.path.isfile(dest):
            os.remove(dest)
    except Exception:
        pass
    return None


# ---------------------------------------------------- audio separato ----

def _audio_separato(master, stream_inf):
    """Indirizzo della playlist audio da unire alla variante scelta: italiano, altrimenti la traccia predefinita,
    altrimenti la prima. None se l'audio e' gia' nel video."""
    gruppo = re.search(r'AUDIO="([^"]+)"', stream_inf)
    if not gruppo:
        return None
    tracce = []
    for riga in re.findall(r'#EXT-X-MEDIA:[^\n]*TYPE=AUDIO[^\n]*', master):
        uri = re.search(r'URI="([^"]+)"', riga)
        if uri and 'GROUP-ID="%s"' % gruppo.group(1) in riga:
            lingua = re.search(r'LANGUAGE="([^"]*)"', riga)
            lingua = lingua.group(1).lower() if lingua else ''
            tracce.append((not lingua.startswith('it'), 'DEFAULT=YES' not in riga, len(tracce), uri.group(1), lingua))
    if not tracce:
        return None
    logger.info('hlsdl: audio separato, lingua %s (%d tracce)' % (min(tracce)[4] or '?', len(tracce)))
    return min(tracce)[3]


def _crc_mpeg(dati):
    crc = 0xffffffff
    for b in bytearray(dati):
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04c11db7 if crc & 0x80000000 else crc << 1) & 0xffffffff
    return struct.pack('>I', crc)


class _Unione(object):
    """Unisce i pezzi MPEG-TS di video e audio: aggiunge l'audio alla tabella dei flussi (PMT) e mette i suoi pacchetti
    tra quelli del video in ordine di tempo. I pezzi vanno passati in ordine."""

    AUDIO = (0x0f, 0x11, 0x03, 0x04, 0x81, 0x87, 0x06)     # AAC, MP3, AC3, E-AC3
    VIDEO = (0x1b, 0x24, 0x02)                             # H264, H265, MPEG2

    def __init__(self):
        self.flusso = None        # (tipo, pid, descrittori) dell'audio
        self.pid = None           # pid dell'audio nel file unito
        self.contatori = {}

    @staticmethod
    def _pid(p):
        return ((p[1] & 0x1f) << 8) | p[2]

    @staticmethod
    def _carico(p):
        campi = (p[3] >> 4) & 3
        if not campi & 1:
            return b''
        return p[5 + p[4]:] if campi & 2 else p[4:]

    @staticmethod
    def _pacchetti(dati):
        if len(dati) < 188 or dati[0] != 0x47:
            raise RuntimeError('audio separato: pezzo non MPEG-TS (serve ffmpeg)')
        return [dati[i:i + 188] for i in range(0, len(dati) - 187, 188)]

    def _sezione(self, p):
        c = self._carico(p)
        c = c[1 + c[0]:]
        return c[:3 + (((c[1] & 0x0f) << 8) | c[2])]

    def _tabella(self, pacchetti):
        """(pid della PMT, PMT, flussi)"""
        pmt = None
        for p in pacchetti:
            if not p[1] & 0x40:
                continue
            if pmt is None and self._pid(p) == 0:
                s = self._sezione(p)
                pmt = ((s[10] & 0x1f) << 8) | s[11]
            elif pmt is not None and self._pid(p) == pmt:
                s = self._sezione(p)
                i = 12 + (((s[10] & 0x0f) << 8) | s[11])
                flussi = []
                while i < len(s) - 4:
                    n = ((s[i + 3] & 0x0f) << 8) | s[i + 4]
                    flussi.append((s[i], ((s[i + 1] & 0x1f) << 8) | s[i + 2], s[i + 5:i + 5 + n]))
                    i += 5 + n
                return pmt, s, flussi
        raise RuntimeError('audio separato: tabella dei flussi non trovata')

    def _tempo(self, p):
        c = self._carico(p)
        if len(c) < 19 or c[:3] != b'\x00\x00\x01' or not c[7] & 0x80:
            return None
        t = c[14:19] if c[7] & 0x40 else c[9:14]           # DTS se c'e', altrimenti PTS
        return ((t[0] >> 1) & 7) << 30 | t[1] << 22 | (t[2] >> 1) << 15 | t[3] << 7 | t[4] >> 1

    def _gruppi(self, pacchetti, pid):
        """[tempo, pacchetti] per ogni fotogramma"""
        gruppi, tempo = [], None
        for p in pacchetti:
            inizio = self._pid(p) == pid and p[1] & 0x40
            if inizio:
                nuovo = self._tempo(p)
                tempo = tempo if nuovo is None else nuovo
            if inizio or not gruppi:
                gruppi.append([tempo, []])
            gruppi[-1][1].append(p)
        return gruppi

    def _numera(self, p, pid):
        # contatore continuo da un pezzo all'altro
        if p[3] & 0x10:
            self.contatori[pid] = (self.contatori.get(pid, -1) + 1) & 0x0f
        return p[:3] + bytes([(p[3] & 0xf0) | self.contatori.get(pid, 0)]) + p[4:]

    def unisci(self, video, audio):
        """video: un pezzo; audio: lista dei pezzi (anche vuota) che cadono nello stesso tempo"""
        pv = self._pacchetti(video)
        pmt, sezione, flussi = self._tabella(pv)
        ga = []
        for pezzo in audio:
            pa = self._pacchetti(pezzo)
            tracce = [f for f in self._tabella(pa)[2] if f[0] in self.AUDIO]
            if not tracce:
                raise RuntimeError('audio separato: traccia non riconosciuta')
            if self.flusso is None:
                self.flusso = tracce[0]
                occupati = [f[1] for f in flussi] + [pmt]
                self.pid = [p for p in range(0x1f0, 0x1ff) if p not in occupati][0]
            ga += self._gruppi([p for p in pa if self._pid(p) == tracce[0][1]], tracce[0][1])

        tabella = None
        if self.flusso:
            tipo, _, desc = self.flusso
            corpo = sezione[:-4] + struct.pack('>BHH', tipo, 0xe000 | self.pid, 0xf000 | len(desc)) + desc
            corpo = corpo[:1] + struct.pack('>H', ((corpo[1] & 0xf0) << 8) | (len(corpo) + 1)) + corpo[3:]
            tabella = (b'\x00' + corpo + _crc_mpeg(corpo)).ljust(184, b'\xff')

        def di_audio(gruppo):
            testa = struct.pack('>H', self.pid)
            return [self._numera(p[:1] + bytes([(p[1] & 0xe0) | bytearray(testa)[0]]) + testa[1:] + p[3:], self.pid)
                    for p in gruppo[1]]

        def di_video(p):
            pid = self._pid(p)
            if tabella and pid == pmt and p[1] & 0x40:
                p = p[:3] + bytes([0x10 | (p[3] & 0x0f)]) + tabella
            return self._numera(p, pid)

        principale = [f[1] for f in flussi if f[0] in self.VIDEO]
        if not principale:
            raise RuntimeError('audio separato: video non riconosciuto')
        uscita, j = [], 0
        for tempo, gruppo in self._gruppi(pv, principale[0]):
            while tempo is not None and uscita and j < len(ga) and (ga[j][0] is None or ga[j][0] <= tempo):
                uscita += di_audio(ga[j])
                j += 1
            uscita += [di_video(p) for p in gruppo]
        for gruppo in ga[j:]:
            uscita += di_audio(gruppo)
        return b''.join(uscita)


def _abbina(video, audio):
    """Per ogni pezzo video la lista dei pezzi audio che iniziano nello stesso tempo"""
    if len(video) == len(audio):
        return [[a] for a in audio]
    gruppi = [[] for _ in video]
    i = 0
    for a in audio:
        while i + 1 < len(video) and video[i + 1][3] <= a[3] + 0.05:
            i += 1
        gruppi[i].append(a)
    return gruppi


# ------------------------------------------------------------ python ----

def download_hls_python(m3u8_url, dest_ts, headers=None, ua=None, workers=WORKERS, avanzamento=None):
    """Fallback senza ffmpeg: segmenti IN PARALLELO, scritti IN ORDINE.
    AES-128 supportato (discovery multi-livello).
    [RESUME] sidecar <dest>.hlsdl: al rilancio salta i segmenti gia'
    scritti e APPENDE — niente ripartenza da 0 dopo crash/riavvio.
    [MEM-FIX] finestra scorrevole: solo ~workers*3 segmenti in volo.
    [PATIENT] retry con backoff ~40s per segmento."""
    import requests
    from collections import deque
    from requests.adapters import HTTPAdapter
    from concurrent.futures import ThreadPoolExecutor, wait

    sidecar = dest_ts + '.hlsdl'

    # --- [RESUME] segmenti gia' scritti? --- "segmenti byte": oltre quei byte il file si taglia, un'interruzione
    # puo' aver lasciato pezzi non ancora segnati. I sidecar vecchi hanno solo il numero dei segmenti
    resume_from, resume_size = 0, None
    if os.path.isfile(sidecar) and os.path.isfile(dest_ts):
        try:
            with open(sidecar) as _sf:
                valori = _sf.read().split()
            resume_from = max(0, int(valori[0]))
            if len(valori) > 1:
                resume_size = int(valori[1])
                if os.path.getsize(dest_ts) < resume_size:
                    resume_from = 0
        except Exception:
            resume_from = 0

    s = requests.Session()
    s.headers.update({'User-Agent': ua or 'Mozilla/5.0'})
    for k, v in (headers or []):
        s.headers[k] = v
    adapter = HTTPAdapter(pool_connections=workers + 2, pool_maxsize=workers + 2)
    s.mount('http://', adapter)
    s.mount('https://', adapter)

    def get(u, binary=False, tries=6):
        """[PATIENT] retry con backoff: 1+2+4+8+16+20s ≈ 40s di tolleranza
        per segmento — assorbe blip VPN e pause del CDN senza abortire."""
        last = None
        for attempt in range(tries):
            if in_chiusura(min(20, 2 ** (attempt - 1)) if attempt else 0):
                raise RuntimeError('download interrotto, riprende quando si rilancia')
            try:
                r = s.get(u, timeout=30)
                r.raise_for_status()
                return r.content if binary else r.text
            except Exception as e:
                last = e
        raise last

    data = get(m3u8_url)
    audio_url = None
    if '#EXT-X-STREAM-INF' in data:                # master -> variante max
        varianti = re.findall(r'(#EXT-X-STREAM-INF[^\n]*BANDWIDTH=(\d+)[^\n]*)\n([^\n#][^\n]*)', data)
        if not varianti:
            logger.error('hlsdl: master senza varianti leggibili')
            return None
        scelta = max(varianti, key=lambda p: int(p[1]))
        audio_url = _audio_separato(data, scelta[0])
        if audio_url:
            audio_url = _abs(m3u8_url, audio_url)
        m3u8_url = _abs(m3u8_url, scelta[2].strip())
        data = get(m3u8_url)

    def leggi_segmenti(testo, base):
        # parsing playlist: [(url, key_dict|None, media_sequence, inizio in secondi)], None se la cifratura non e' gestita
        lista = []
        numero, chiave, inizio, durata = 0, None, 0.0, 0.0
        for line in testo.splitlines():
            line = line.strip()
            if line.startswith('#EXT-X-MEDIA-SEQUENCE:'):
                try:
                    numero = int(line.split(':', 1)[1])
                except Exception:
                    numero = 0
            elif line.startswith('#EXTINF:'):
                try:
                    durata = float(line[8:].split(',')[0])
                except Exception:
                    durata = 0.0
            elif line.startswith('#EXT-X-KEY:'):
                k = _parse_ext_x_key(line)
                if k['method'] in ('NONE', ''):
                    chiave = None
                elif k['method'] == 'AES-128' and k['uri']:
                    k['uri'] = _abs(base, k['uri'])
                    chiave = k
                else:
                    logger.error('hlsdl: metodo chiave non supportato: %s (serve ffmpeg)'
                                 % k['method'])
                    _notify('cifratura non supportata: installa ffmpeg')
                    return None
            elif line and not line.startswith('#'):
                lista.append((_abs(base, line), chiave, numero, inizio))
                numero += 1
                inizio += durata
        return lista

    segs = leggi_segmenti(data, m3u8_url)
    if segs is None:
        return None

    audio, unione = [[] for _ in segs], None
    if audio_url:
        testo_audio = get(audio_url)
        segs_audio = leggi_segmenti(testo_audio, audio_url)
        if not segs_audio or '#EXT-X-MAP' in data or '#EXT-X-MAP' in testo_audio:
            logger.error('hlsdl: audio separato in un formato non gestito (serve ffmpeg)')
            _notify('audio separato non supportato: installa ffmpeg')
            return None
        audio, unione = _abbina(segs, segs_audio), _Unione()
        if resume_from and resume_size is None:
            logger.info('hlsdl: il download a meta non ha l\'audio: si riparte da 0')
            resume_from = 0

    if not segs:
        logger.error('hlsdl: nessun segmento nella playlist')
        return None

    # --- [RESUME] sanity: il sidecar non puo' superare la playlist ---
    if resume_from >= len(segs):
        logger.info('hlsdl: sidecar (%d) >= playlist (%d): reset'
                    % (resume_from, len(segs)))
        resume_from = 0

    # --- chiavi AES: scaricate una volta per URI (solo per i segmenti da fare) ---
    keys = {}
    da_fare = [p for v, a in zip(segs[resume_from:], audio[resume_from:]) for p in [v] + a]
    encrypted = any(p[1] is not None for p in da_fare)
    if encrypted:
        name, _o = _aes_backend()
        if name is None:
            logger.error('hlsdl: playlist cifrata ma nessun backend AES '
                         '(vedi log discovery qui sopra).')
            return None
        logger.info('hlsdl: playlist cifrata AES-128, backend: %s' % name)
        for _, k, _sq, _t in da_fare:
            if k and k['uri'] not in keys:
                kb = get(k['uri'], binary=True)
                if len(kb) != 16:
                    logger.error('hlsdl: chiave AES di %d byte (attesi 16)' % len(kb))
                    return None
                keys[k['uri']] = kb

    m = re.search(r'#EXT-X-MAP:URI="?([^",\s]+)"?', data)   # fMP4: init segment
    init_uri = _abs(m3u8_url, m.group(1)) if m else None

    def fetch_one(args):
        u, k, sq, _t = args
        b = get(u, binary=True)
        if k is None:
            return b
        iv = k['iv'] or sq.to_bytes(16, 'big')   # IV assente -> media sequence
        return _aes_decrypt(keys[k['uri']], iv, b)

    def fetch_pair(args):
        # il pezzo video e i suoi pezzi audio, da unire quando si scrivono
        return fetch_one(args[0]), [fetch_one(a) for a in args[1]]

    todo = list(zip(segs[resume_from:], audio[resume_from:]))
    INFLIGHT = max(4, workers * 3) if workers > 1 else 1
    logger.info('hlsdl: %d segmenti (%s), %d worker, finestra %d, resume da %d'
                % (len(segs), 'cifrati' if encrypted else 'in chiaro',
                   workers, INFLIGHT, resume_from))

    # [COSMETIC] titolo del film nell'heading (senza estensione)
    prog = _progress()
    prog.create(os.path.basename(dest_ts).rsplit('.', 1)[0], '')

    ok = 0                      # segmenti scritti IN QUESTA sessione
    t0 = time.time()
    bytes_done = 0
    next_ms = 0.1 if resume_from == 0 else (float(resume_from + 1) / len(segs))
    ex = ThreadPoolExecutor(max_workers=workers)
    window = deque()
    seg_iter = iter(todo)

    def _submit_more(n):
        added = 0
        while added < n:
            try:
                a = next(seg_iter)
            except StopIteration:
                return
            window.append(ex.submit(fetch_pair, a))
            added += 1

    scritti = [0]               # byte nel file, contati alla scrittura

    def _save_sidecar():
        try:
            tmp = sidecar + '.tmp'
            with open(tmp, 'w') as _sf:
                _sf.write('%d %d' % (resume_from + ok, scritti[0]))
            os.replace(tmp, sidecar)
        except Exception:
            pass

    try:
        mode = 'ab' if resume_from else 'wb'    # append se riprendiamo
        if resume_from:
            if resume_size is not None:
                with open(dest_ts, 'r+b') as f:
                    f.truncate(resume_size)
            scritti[0] = os.path.getsize(dest_ts)
        with open(dest_ts, mode) as f:
            if resume_from == 0 and init_uri:
                testa = get(init_uri, binary=True)
                f.write(testa)
                scritti[0] += len(testa)
            _submit_more(INFLIGHT)
            while window:
                while not in_chiusura() and not wait([window[0]], timeout=1).done:
                    pass
                if in_chiusura():
                    logger.info('hlsdl: download fermato, riprende quando si rilancia')
                    break
                fut = window.popleft()
                content, suono = fut.result()
                if unione:
                    content = unione.unisci(content, suono)
                f.write(content)
                scritti[0] += len(content)
                ok += 1
                bytes_done += len(content)
                del content, suono              # [MEM-FIX] libera subito
                _submit_more(1)                 # tieni la finestra piena
                if ok % 10 == 0:
                    f.flush()
                    _save_sidecar()
                pct = (resume_from + ok) / float(len(segs))
                prog.update(int(pct * 100), _dettagli(scritti[0], pct, bytes_done, time.time() - t0, workers))
                if avanzamento:
                    avanzamento(int(pct * 100))
                if pct >= next_ms:
                    dt = time.time() - t0
                    if dt > 0:
                        logger.info('hlsdl: %d%% (%.1f MB/s medi)' %
                                    (int(pct * 100), bytes_done / dt / 1e6))
                    next_ms += 0.1
    except Exception:
        logger.error('hlsdl segmento %d/%d: %s'
                     % (resume_from + ok + 1, len(segs),
                        traceback.format_exc()[-300:]))
    finally:
        for fut in window:                      # errore: i pezzi in attesa non servono piu'
            fut.cancel()
        ex.shutdown(wait=True)
        _save_sidecar()
        prog.close()

    if resume_from + ok == len(segs):
        # completo: il sidecar non serve piu'
        try:
            os.remove(sidecar)
        except Exception:
            pass
        logger.info('hlsdl: %d/%d segmenti -> %s' % (len(segs), len(segs), dest_ts))
        return dest_ts
    logger.info('hlsdl: %d/%d segmenti (resume da %d) -> %s'
                % (resume_from + ok, len(segs), resume_from, dest_ts))
    if resume_from + ok:
        logger.info('hlsdl: download parziale (riprendibile)')
    return None


def download(m3u8_url, dest_base, headers=None, ua=None, workers=WORKERS, fermato=None, avanzamento=None):
    """Entry point: ffmpeg (.mp4) se c'e', altrimenti Python parallelo (.ts).
    fermato(): True per interrompere. avanzamento(percento): chiamata a ogni pezzo scritto."""
    if not m3u8_url:
        return None
    _MONITOR['fermato'] = fermato
    try:
        import xbmc
        _MONITOR['kodi'] = xbmc.Monitor()
    except Exception:
        pass
    r = download_hls_ffmpeg(m3u8_url, dest_base + '.mp4', headers, ua)
    if r:
        _notify('Download completato')
        return r
    if in_chiusura():
        return None
    r = download_hls_python(m3u8_url, dest_base + '.ts', headers, ua, workers, avanzamento)
    if r:
        _notify('Download completato')
    return r
