# -*- coding: utf-8 -*-
# ----------------------------------------------------------------------------
# S4Me Assistant - Modulo Python per addon Kodi
# Gestisce il bypass Cloudflare tramite app Android S4Me Assistant
# Supporta modalita LOCALE (stesso dispositivo) e REMOTA (dispositivi diversi)
# ----------------------------------------------------------------------------

import os
import re
import sys
import time
import hashlib
import threading

try:
    import urllib.parse as urlparse
    import http.cookiejar as cookielib
except ImportError:
    import urlparse
    import cookielib

from platformcode import config, logger

# ============================================================================
# COSTANTI E PERCORSI CONDIVISI
# ============================================================================

# Percorsi base condivisi (speculari all'app Android)
# Primario: /sdcard/data/com.s4meapp/ (fuori Android/data, leggibile senza permessi)
# Fallback: /sdcard/Download/S4MEAssistant/
# Supporto multi-utente: /storage/emulated/0 per utente principale, /1 per secondario ecc.

def _get_android_user_id():
    """Ottiene l'ID utente Android corrente.
    Android assegna UID = user_id * 100000 + app_id
    Utente principale = 0, secondario = 1, ecc.
    """
    try:
        uid = os.getuid()
        return uid // 100000
    except Exception:
        return 0

_ANDROID_USER_ID = _get_android_user_id()

_SHARED_PATHS = [
    "/sdcard/data/com.s4meapp",
    "/storage/emulated/%d/data/com.s4meapp" % _ANDROID_USER_ID,
    "/sdcard/Download/S4MEAssistant",
    "/storage/emulated/%d/Download/S4MEAssistant" % _ANDROID_USER_ID,
]

def _get_shared_base_path():
    """Trova il path base condiviso con l'app (cerca in ordine di priorita)."""
    for path in _SHARED_PATHS:
        if os.path.isdir(path):
            return path
    return _SHARED_PATHS[0]

SHARED_BASE_PATH = _get_shared_base_path()

# File heartbeat - scritto dall'app ogni 30 secondi
HEARTBEAT_FILE_PATH = os.path.join(SHARED_BASE_PATH, "s4me_running.flag")

# Cartella backup cookie (solo per debug/ispezione)
SHARED_COOKIES_PATH = os.path.join(SHARED_BASE_PATH, "cookies")

# Porta di default del server HTTP nell'app
DEFAULT_PORT = 8787

# Timeout di default per la risoluzione (millisecondi)
DEFAULT_RESOLVE_TIMEOUT = 120000

# Massimo numero di tentativi per risolvere un dominio
MAX_RESOLVE_RETRIES = 3

# Ricerca globale: attesa per la verifica di un sito (millisecondi), con un solo tentativo.
# Sulla Fire TV Stick la verifica puo durare poco piu di 60 s: con 60 l'app la chiudeva all'ultimo
# passo. Se la verifica e ferma l'app rinuncia prima da sola (al massimo dopo 75 s)
GLOBAL_SEARCH_RESOLVE_TIMEOUT = 85000

# Ricerca globale: per questo tempo (secondi) si salta un sito la cui verifica non e stata completata
FAILED_SKIP_SECONDS = 300

# Soglia heartbeat: se piu vecchio di N secondi, app considerata non attiva
HEARTBEAT_MAX_AGE = 60

# Timeout connessione HTTP verso l'app (secondi)
HTTP_CONNECT_TIMEOUT = 5

# Timeout lettura risposta dall'app (secondi - alto per dare tempo alla WebView e al cambio DNS)
HTTP_READ_TIMEOUT = 130

# Header Netscape cookie file
NO_CHALLENGE_MARKER = "# S4Me: nessuna challenge"
NETSCAPE_HEADER = "# Netscape HTTP Cookie File\n# https://curl.haxx.se/rfc/cookie_spec.html\n# This is a generated file! Do not edit.\n"

# ============================================================================
# LOCK PER DOMINIO (thread-safe)
# ============================================================================

_domain_locks = {}
_domain_locks_lock = threading.Lock()

# Domini per cui i cookie sono gia stati caricati nel jar in questa sessione
_cookies_loaded_domains = set()

# Mappa fallback: dominio originale -> dominio effettivo (es. "1337x.to" -> "x1337x.cc")
_domain_fallback_map = {}


def _get_fallback_map_file():
    """Path del file che salva il mapping fallback su disco."""
    return os.path.join(config.get_data_path(), "cookies", "fallback_map.json")


def _load_fallback_map():
    """Carica il mapping fallback da disco."""
    global _domain_fallback_map
    try:
        path = _get_fallback_map_file()
        if os.path.isfile(path):
            import json
            with open(path, "r") as f:
                _domain_fallback_map = json.load(f)
            logger.debug("S4Me: fallback map caricata: %s" % str(_domain_fallback_map))
    except Exception:
        pass


def _save_fallback_map():
    """Salva il mapping fallback su disco."""
    try:
        path = _get_fallback_map_file()
        cookies_dir = os.path.dirname(path)
        if not os.path.isdir(cookies_dir):
            os.makedirs(cookies_dir)
        import json
        with open(path, "w") as f:
            json.dump(_domain_fallback_map, f)
    except Exception:
        pass


_fallback_map_loaded = False

def get_effective_domain(domain):
    """Restituisce il dominio effettivo (dopo fallback) o il dominio stesso."""
    global _fallback_map_loaded
    if not _fallback_map_loaded:
        _load_fallback_map()
        _fallback_map_loaded = True
        logger.info("S4Me: fallback map caricata da disco: %s" % str(_domain_fallback_map))
    result = _domain_fallback_map.get(domain, domain)
    if result != domain:
        logger.info("S4Me: effective domain: %s -> %s" % (domain, result))
    return result


def _set_fallback(original, effective):
    """Registra un mapping fallback e lo salva su disco."""
    _domain_fallback_map[original] = effective
    _save_fallback_map()


# Ricerca globale in corso (contatore) e siti con verifica non completata {dominio: fino a quando saltarlo}
_global_search_count = 0
_global_search_lock = threading.Lock()
_failed_until = {}


_global_abort = threading.Event()


def global_search_abort():
    """Ricerca globale chiusa dall'utente: le verifiche in coda non partono piu."""
    _global_abort.set()
    # la richiesta gia in corso a FlareSolverr si interrompe chiudendo la sua sessione
    t = threading.Thread(target=_close_flaresolverr_session)
    t.daemon = True
    t.start()


def global_search_begin():
    """Da chiamare all'inizio della ricerca globale."""
    global _global_search_count
    _global_abort.clear()
    with _global_search_lock:
        _global_search_count += 1


def global_search_end():
    """Da chiamare alla fine della ricerca globale."""
    global _global_search_count
    with _global_search_lock:
        _global_search_count = max(0, _global_search_count - 1)


def in_global_search():
    return _global_search_count > 0


def _mark_failed(domain):
    _failed_until[domain] = time.time() + FAILED_SKIP_SECONDS


def _recently_failed(domain):
    return _failed_until.get(domain, 0) > time.time()


def _get_domain_lock(domain):
    """Restituisce un Lock specifico per il dominio (creato lazy)."""
    with _domain_locks_lock:
        if domain not in _domain_locks:
            _domain_locks[domain] = threading.Lock()
        return _domain_locks[domain]


# ============================================================================
# CONFIGURAZIONE (lettura impostazioni addon)
# ============================================================================

def is_enabled():
    """Controlla se S4Me Assistant e abilitato nelle impostazioni."""
    return config.get_setting("s4me_enabled", default=False)


def _parse_address():
    """Legge l'impostazione 'IP:porta'. La porta e facoltativa (predefinita 8787)."""
    value = str(config.get_setting("s4me_remote_ip", default="127.0.0.1:%d" % DEFAULT_PORT) or "").strip()
    for prefix in ("http://", "https://"):
        if value.lower().startswith(prefix):
            value = value[len(prefix):]
    value = value.split("/")[0]
    host, port = value, DEFAULT_PORT
    if ":" in value:
        host, _, p = value.rpartition(":")
        try:
            port = int(p)
        except ValueError:
            host, port = value, DEFAULT_PORT
    return host.strip(), port


def get_remote_ip():
    """Restituisce l'IP del server S4Me Assistant."""
    return _parse_address()[0]


def get_remote_port():
    """Restituisce la porta del server."""
    return _parse_address()[1]


def is_local():
    """Restituisce True se l'IP configurato e localhost (stesso dispositivo)."""
    ip = get_remote_ip()
    return ip in ("127.0.0.1", "localhost", "")


def get_base_url():
    """Costruisce l'URL base del server S4Me Assistant."""
    ip = get_remote_ip()
    port = get_remote_port()
    if not ip:
        ip = "127.0.0.1"
    return "http://%s:%d" % (ip, port)


# ============================================================================
# GESTIONE NOMI FILE COOKIE
# ============================================================================

def _sanitize_domain(domain):
    """Sanitizza il dominio per usarlo come nome file.
    Sostituisce punti e caratteri problematici con underscore.
    Es: hd4me.net -> hd4me_net
    """
    # Rimuove eventuale punto iniziale
    domain = domain.lstrip(".")
    # Sostituisce caratteri non alfanumerici con underscore
    safe = ""
    for c in domain:
        if c.isalnum() or c == "_":
            safe += c
        else:
            safe += "_"
    return safe


def get_cookie_filename(domain):
    """Restituisce il percorso assoluto del file cookie per un dominio.
    Il file viene salvato nella cartella privata dell'addon:
    config.get_data_path()/cookies/<dominio_sanitizzato>.txt
    """
    cookies_dir = os.path.join(config.get_data_path(), "cookies")
    if not os.path.exists(cookies_dir):
        try:
            os.makedirs(cookies_dir)
        except OSError:
            pass
    filename = _sanitize_domain(domain) + ".txt"
    return os.path.join(cookies_dir, filename)


# ============================================================================
# VERIFICA VALIDITA COOKIE
# ============================================================================

# Durata massima di sicurezza dei cookie CF in secondi (24 ore).
# I cookie si riusano finche Cloudflare non risponde con una challenge: in quel caso
# handle_protection_retry li invalida e li rifa. Se il cookie riporta una scadenza, vale quella.
CF_COOKIE_MAX_AGE = 86400


def cookies_valid(domain):
    """Verifica se esistono cookie validi (non scaduti) per un dominio.
    Controlla anche il dominio fallback se il file per il dominio originale non esiste.
    """
    # Prova prima il dominio richiesto, poi il fallback
    domains_to_check = [domain]
    effective = get_effective_domain(domain)
    if effective != domain:
        domains_to_check.append(effective)
    
    for check_domain in domains_to_check:
        cookie_file = get_cookie_filename(check_domain)
        if not os.path.isfile(cookie_file):
            continue

        try:
            file_age = time.time() - os.path.getmtime(cookie_file)
            if file_age > CF_COOKIE_MAX_AGE:
                try:
                    os.remove(cookie_file)
                except Exception:
                    pass
                _cookies_loaded_domains.discard(check_domain)
                continue
        except Exception:
            continue

        # Verifica che contenga cf_clearance
        try:
            with open(cookie_file, "r") as f:
                for line in f:
                    line = line.strip()
                    if line == NO_CHALLENGE_MARKER:
                        # FlareSolverr ha caricato la pagina senza challenge: non c'e cf_clearance da attendere
                        return True
                    if not line or line.startswith("#"):
                        continue
                    parts = line.split("\t")
                    if len(parts) >= 7 and parts[5] == "cf_clearance":
                        try:
                            expires = int(parts[4])
                        except ValueError:
                            expires = 0
                        if expires and expires < time.time():
                            logger.info("S4Me: cf_clearance di %s scaduto" % check_domain)
                            _invalidate_domain_cookies(check_domain)
                            break
                        remaining = CF_COOKIE_MAX_AGE - file_age
                        logger.debug("S4Me: cf_clearance valido per %s (resta ~%.0f min)" 
                                     % (check_domain, remaining / 60))
                        return True
        except Exception:
            continue

    return False


def _invalidate_domain_cookies(domain):
    """Invalida i cookie di un dominio: cancella il file e resetta la cache."""
    cookie_file = get_cookie_filename(domain)
    try:
        if os.path.isfile(cookie_file):
            os.remove(cookie_file)
    except Exception:
        pass
    _cookies_loaded_domains.discard(domain)
    # Rimuovi anche l'UA cached per forzare un refresh
    _domain_user_agents.pop(domain, None)


def _save_cookies_txt(domain, cookies_txt):
    """Salva la stringa cookie Netscape nel file dedicato al dominio."""
    cookie_file = get_cookie_filename(domain)
    try:
        with open(cookie_file, "w") as f:
            f.write(cookies_txt)
        logger.info("S4Me: cookie salvati in %s" % cookie_file)
        return True
    except Exception as e:
        logger.error("S4Me: errore salvataggio cookie per %s: %s" % (domain, str(e)))
        return False


# Cache in memoria degli User-Agent per dominio
_domain_user_agents = {}


def _save_user_agent(domain, user_agent):
    """Salva lo User-Agent della WebView per un dominio.
    Lo salva sia in memoria che su file per persistenza.
    Usa la stessa cartella dei cookie (addon_data/cookies/) per funzionare su tutte le piattaforme.
    """
    _domain_user_agents[domain] = user_agent
    try:
        cookies_dir = os.path.join(config.get_data_path(), "cookies")
        if not os.path.exists(cookies_dir):
            os.makedirs(cookies_dir)
        ua_file = os.path.join(cookies_dir, _sanitize_domain(domain) + ".ua")
        with open(ua_file, "w") as f:
            f.write(user_agent)
    except Exception:
        pass


def has_resolved_cookies(domain):
    """True se per il dominio (o il suo fallback) esiste un file cookie salvato da app o FlareSolverr."""
    try:
        for d in {domain, get_effective_domain(domain)}:
            if os.path.isfile(get_cookie_filename(d)):
                return True
    except Exception:
        pass
    return False


def get_domain_user_agent(domain):
    """Restituisce lo User-Agent per un dominio CF. Prova anche il fallback."""
    # Cache in memoria
    if domain in _domain_user_agents:
        return _domain_user_agents[domain]
    # File su disco
    try:
        cookies_dir = os.path.join(config.get_data_path(), "cookies")
        ua_file = os.path.join(cookies_dir, _sanitize_domain(domain) + ".ua")
        if os.path.isfile(ua_file):
            with open(ua_file, "r") as f:
                ua = f.read().strip()
            if ua:
                _domain_user_agents[domain] = ua
                return ua
    except Exception:
        pass
    # Prova dominio fallback
    effective = get_effective_domain(domain)
    if effective != domain:
        if effective in _domain_user_agents:
            return _domain_user_agents[effective]
        try:
            cookies_dir = os.path.join(config.get_data_path(), "cookies")
            ua_file = os.path.join(cookies_dir, _sanitize_domain(effective) + ".ua")
            if os.path.isfile(ua_file):
                with open(ua_file, "r") as f:
                    ua = f.read().strip()
                if ua:
                    _domain_user_agents[effective] = ua
                    _domain_user_agents[domain] = ua
                    return ua
        except Exception:
            pass
    return None


def _sanitize_domain(domain):
    """Sanitizza un dominio per usarlo come nome file."""
    return domain.strip('.').replace('.', '_').replace(':', '_')


def load_domain_cookies(domain, force=False):
    """Carica i cookie di un dominio nel jar globale di httptools."""
    from core import httptools

    if not force and domain in _cookies_loaded_domains:
        return True

    cookie_file = get_cookie_filename(domain)
    
    # Se il file non esiste, prova il dominio fallback
    if not os.path.isfile(cookie_file):
        effective = get_effective_domain(domain)
        if effective != domain:
            cookie_file = get_cookie_filename(effective)
            if os.path.isfile(cookie_file):
                logger.info("S4Me: cookie per %s non trovati, uso fallback %s" % (domain, effective))
            else:
                logger.info("S4Me: file cookie non trovato per %s ne %s" % (domain, effective))
                return False
        else:
            logger.info("S4Me: file cookie non trovato per %s" % domain)
            return False

    try:
        # Log contenuto file per debug
        with open(cookie_file, "r") as f:
            raw = f.read()
        logger.info("S4Me: === FILE COOKIE %s ===" % domain)
        logger.info("S4Me: path=%s" % cookie_file)
        # nel log non si scrivono i valori dei cookie (sono legati all'IP e non vanno condivisi)
        masked = []
        for _l in raw.split("\n"):
            _p = _l.split("\t")
            if len(_p) >= 7 and not _l.startswith("#"):
                _p[6] = "<%d caratteri>" % len(_p[6])
                _l = "\t".join(_p)
            masked.append(_l)
        logger.info("S4Me: contenuto=%s" % "\n".join(masked)[:500])
        
        count = 0
        lines = raw.strip().split("\n")
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                logger.info("S4Me: riga ignorata (parts=%d): %s" % (len(parts), line[:80]))
                continue
            
            c_domain = parts[0]
            c_path = parts[2]
            c_secure = parts[3].upper() == "TRUE"
            try:
                c_expires = int(parts[4])
                if c_expires < time.time():
                    c_expires = int(time.time()) + 86400
            except (ValueError, IndexError):
                c_expires = int(time.time()) + 86400
            c_name = parts[5]
            c_value = parts[6] if len(parts) > 6 else ""
            
            logger.info("S4Me: cookie: name=%s domain=%s valore=%d caratteri" % (c_name, c_domain, len(c_value)))
            
            ck = cookielib.Cookie(
                version=0,
                name=str(c_name),
                value=str(c_value),
                port=None,
                port_specified=False,
                domain=c_domain,
                domain_specified=True,
                domain_initial_dot=c_domain.startswith("."),
                path=c_path,
                path_specified=True,
                secure=c_secure,
                expires=c_expires,
                discard=False,
                comment=None,
                comment_url=None,
                rest={},
                rfc2109=False
            )
            httptools.cj.set_cookie(ck)
            count += 1

        if count > 0:
            httptools.save_cookies()
            
            # Aggiorna User-Agent GLOBALE
            user_agent = get_domain_user_agent(domain)
            if user_agent:
                httptools.default_headers["User-Agent"] = user_agent
                logger.info("S4Me: UA globale aggiornato: %s" % user_agent[:60])
            
            _cookies_loaded_domains.add(domain)
            _mark_cookie_used(cookie_file)
            logger.info("S4Me: %d cookie di %s caricati OK" % (count, domain))
            
            # Verifica: cerca cf_clearance nel jar
            jar_cookies = httptools.cj._cookies.get(c_domain, {}).get("/", {})
            if "cf_clearance" in jar_cookies:
                logger.info("S4Me: VERIFICA OK - cf_clearance trovato nel jar per %s" % c_domain)
            else:
                logger.info("S4Me: VERIFICA FAIL - cf_clearance NON trovato nel jar per %s" % c_domain)
                # Prova tutte le varianti
                for d in httptools.cj._cookies:
                    if domain.replace(".", "") in d.replace(".", ""):
                        logger.info("S4Me: jar contiene dominio simile: %s -> %s" % (d, list(httptools.cj._cookies[d].get("/", {}).keys())))
        else:
            logger.info("S4Me: NESSUN cookie valido trovato nel file per %s" % domain)
            
        return count > 0
    except Exception as e:
        import traceback
        logger.error("S4Me: errore caricamento cookie per %s: %s" % (domain, traceback.format_exc()))
        return False


# ============================================================================
# VERIFICA HEARTBEAT (solo modalita locale)
# ============================================================================

def is_app_alive():
    """Verifica se l'app S4Me Assistant e attiva controllando il file heartbeat.
    Utile solo in modalita locale per evitare tentativi inutili.
    
    Returns:
        True se l'app sembra attiva, False altrimenti
    """
    if not os.path.isfile(HEARTBEAT_FILE_PATH):
        logger.debug("S4Me: file heartbeat non trovato, app non avviata")
        return False

    try:
        with open(HEARTBEAT_FILE_PATH, "r") as f:
            ts_str = f.read().strip()
            ts = int(ts_str)

        age = time.time() - ts
        if age < HEARTBEAT_MAX_AGE:
            logger.debug("S4Me: heartbeat valido (eta: %.1f sec)" % age)
            return True
        else:
            logger.debug("S4Me: heartbeat vecchio (eta: %.1f sec), app probabilmente non attiva" % age)
            return False
    except Exception as e:
        logger.error("S4Me: errore lettura heartbeat: %s" % str(e))
        return False


# ============================================================================
# RILEVAMENTO PROTEZIONE (analisi risposta HTTP)
# ============================================================================

# Pattern noti nelle pagine di challenge Cloudflare
# Segni presenti solo nella pagina della verifica ("Just a moment...") di Cloudflare.
# "challenge-platform" non basta: lo script /cdn-cgi/challenge-platform/ e' in tutti i siti dietro
# Cloudflare (AnimeWorld), e c'e' anche nel blocco del firewall "Attention Required" (vidxgo),
# che con l'app non si supera
CF_CHALLENGE_MARKERS = [
    "cf_chl_opt",
    "cf-browser-verification",
    "jschl_vc",
    "jschl_answer",
]

CF_CHALLENGE_PATTERNS = [
    "cf-browser-verification",
    "cf_chl_opt",
    "challenge-platform",
    "/cdn-cgi/challenge-platform/",
    "jschl_vc",
    "jschl_answer",
    "cf-turnstile",
    "challenges.cloudflare.com",
    "Just a moment...",
    "Checking your browser",
    "Verifica del browser in corso",
    "Attendere prego",
    "Ci siamo quasi",
]


def is_protection_detected(response):
    """Analizza la risposta HTTP per capire se e una pagina di challenge CF.
    
    Args:
        response: oggetto response (deve avere .content o .text o essere string-like)
    
    Returns:
        True se la pagina sembra una challenge Cloudflare
    """
    try:
        if hasattr(response, 'text'):
            data = response.text
        elif hasattr(response, 'content'):
            data = response.content
            if isinstance(data, bytes):
                data = data.decode('utf-8', errors='ignore')
        elif isinstance(response, str):
            data = response
        else:
            data = str(response)

        # La pagina della verifica e' piccola: basta l'inizio
        check_data = data[:20000].lower() if data else ""

        found = [m for m in CF_CHALLENGE_MARKERS if m in check_data]
        if found:
            logger.debug("S4Me: verifica Cloudflare rilevata (%s)" % ", ".join(found))
            return True

        return False
    except Exception as e:
        logger.error("S4Me: errore analisi protezione: %s" % str(e))
        return False


# ============================================================================
# RISOLUZIONE DOMINIO (comunicazione con l'app)
# ============================================================================

# ============================================================================
# RISOLUZIONE CHALLENGE: S4Me Assistant (app sul telefono), FlareSolverr o entrambi
# ============================================================================

CF_NAME = "cf_clearance"

# Una sola challenge alla volta sull'app (la WebView e una sola)
_app_lock = threading.Lock()
_flare_lock = threading.Lock()
_flare_manager = None
_flare_users = 0  # siti che stanno usando, o aspettano, la sessione condivisa
_flare_manager_url = None
_flare_notified = False
_flare_request_lock = threading.Lock()
_flare_challenge_notified = False


def get_cf_method():
    """Metodo scelto nelle impostazioni: 'app', 'flaresolverr' oppure 'auto'."""
    value = config.get_setting("s4me_cf_method", default="Automatico")
    if value in ("FlareSolverr", 1, "1"):
        return "flaresolverr"
    if value in ("Automatico", 2, "2"):
        return "auto"
    # PC (Windows, Linux, Mac) con l'indirizzo predefinito (127.0.0.1): l'app c'e solo con un emulatore Android.
    # Se risponde si usa, altrimenti FlareSolverr. Con l'indirizzo di un telefono si usa sempre l'app.
    if is_local() and _flaresolverr_here() and not _local_app_open():
        return "flaresolverr"
    return "app"


_local_app_state = (0, False)


def _local_app_open():
    """True se sulla porta dell'app di questo stesso PC risponde qualcuno (emulatore Android).
    Attesa breve: su Windows una porta chiusa fa aspettare circa 2 secondi."""
    global _local_app_state
    checked, state = _local_app_state
    if time.time() - checked < 30:
        return state
    import socket
    try:
        socket.create_connection(("127.0.0.1", get_remote_port()), timeout=0.3).close()
        state = True
    except Exception:
        state = False
    _local_app_state = (time.time(), state)
    return state


def needs_flaresolverr():
    """True se prima di una ricerca conviene avviare FlareSolverr: con 'Automatico' se c'e, o se l'app non risponde."""
    method = get_cf_method()
    if method != "auto":
        return method == "flaresolverr"
    if not _flaresolverr_here():
        return False
    if _flaresolverr_ready():
        return True
    return not (_local_app_open() if is_local() else _raw_test_connection()[0])


_flare_ready_state = (0, False)


def _flaresolverr_ready():
    """True se FlareSolverr risponde all'indirizzo impostato (programma, Docker, altro computer) o se e su
    questo PC e basta avviarlo. La risposta vale 30 secondi: un indirizzo spento fa perdere tempo."""
    global _flare_ready_state
    checked, state = _flare_ready_state
    if time.time() - checked < 30:
        return state
    try:
        from core import flaresolverr_pc
        state = flaresolverr_pc.is_ready(get_flaresolverr_url())
    except Exception:
        state = False
    _flare_ready_state = (time.time(), state)
    return state


def get_flaresolverr_url():
    """Indirizzo del server FlareSolverr, sempre terminato con /v1."""
    url = config.get_setting("s4me_flaresolverr_url", default="http://127.0.0.1:8191/v1")
    url = str(url or "").strip() or "http://127.0.0.1:8191/v1"
    if not url.endswith("/v1"):
        url = url.rstrip("/") + "/v1"
    return url


def _b64q(text):
    """Base64 con caratteri sicuri per la query string."""
    import base64
    try:
        from urllib.parse import quote
    except ImportError:
        from urllib import quote
    return quote(base64.b64encode(text.encode("utf-8")).decode("ascii"), safe="")


def _http_get(url, timeout):
    try:
        from urllib.request import urlopen, Request
    except ImportError:
        from urllib2 import urlopen, Request
    data = urlopen(Request(url, headers={"Connection": "close"}), timeout=timeout).read()
    return data.decode("utf-8", "replace")


def _bare(domain):
    return domain[4:] if domain.startswith("www.") else domain


def _final_domain(requested, final_url):
    """Dominio effettivo dopo i redirect (es. 1337x.to -> altro dominio), altrimenti quello richiesto."""
    try:
        host = urlparse.urlparse(final_url).netloc.split(":")[0]
    except Exception:
        return requested
    if not host or _bare(host) == _bare(requested):
        return requested
    return host


def _cookies_to_netscape(domain, cookies):
    """
    Converte una lista di cookie (dict con name, value e, se noti, domain, path, secure, expires)
    nel formato Netscape che il resto del modulo sa gia leggere.
    """
    now = int(time.time())
    lines = [NETSCAPE_HEADER.rstrip("\n")]
    for c in cookies:
        name = c.get("name")
        if not name:
            continue
        c_domain = c.get("domain") or ("." + _bare(domain))
        flag = "TRUE" if c_domain.startswith(".") else "FALSE"
        path = c.get("path") or "/"
        secure = "TRUE" if c.get("secure", True) else "FALSE"
        try:
            expires = int(float(c.get("expires", 0)))
        except (TypeError, ValueError):
            expires = 0
        if expires <= now:
            expires = now + 86400
        lines.append("\t".join([c_domain, flag, path, secure, str(expires), str(name), str(c.get("value", ""))]))
    return "\n".join(lines) + "\n"


# Istante (secondi) in cui sono stati salvati gli ultimi cookie di ogni dominio
_resolved_at = {}


def _cookies_saved_at(domain):
    """Quando sono stati salvati i cookie del dominio (o del suo fallback). 0 se non ci sono."""
    best = 0
    for d in {domain, get_effective_domain(domain)}:
        if d in _resolved_at:
            best = max(best, _resolved_at[d])
            continue
        try:
            best = max(best, os.path.getmtime(get_cookie_filename(d)))
        except Exception:
            pass
    return best


def _apply_resolution(domain, resolved_domain, cookies_txt, user_agent):
    """Salva cookie e user agent e li carica nel jar, anche per il dominio originale se e cambiato."""
    now = time.time()
    _resolved_at[resolved_domain] = now
    _resolved_at[domain] = now
    _save_cookies_txt(resolved_domain, cookies_txt)
    if user_agent:
        _save_user_agent(resolved_domain, user_agent)
    load_domain_cookies(resolved_domain, force=True)
    if resolved_domain != domain:
        _set_fallback(domain, resolved_domain)
        _save_cookies_txt(domain, cookies_txt)
        if user_agent:
            _save_user_agent(domain, user_agent)
        load_domain_cookies(domain, force=True)
    return True


# ---------------------------------------------------------------- provider 1: app

def _watch_click(domain, done):
    """Mentre l'app lavora, avvisa in Kodi appena la verifica chiede di spuntare la casella."""
    import json
    bare = _bare(domain)
    while not done.wait(1):
        try:
            need = json.loads(_http_get(get_base_url() + "/ping", 3)).get("needClick") or ""
        except Exception:
            continue
        if need and _bare(need) == bare:
            where = "" if is_local() else " su %s" % get_remote_ip()
            logger.info("S4Me: %s chiede di spuntare la casella" % bare)
            _notify("%s chiede di spuntare la casella: apro l'app%s" % (bare, where))
            return


def _page_loaded(data, html):
    """False se l'app non e riuscita ad aprire il sito: errore di rete o di certificato, pagina vuota."""
    if data.get("loadError") or not html:
        return False
    if not str(data.get("url") or "").lower().startswith("http"):
        return False
    # senza titolo non e il sito: pagina bianca di un caricamento fallito, oppure verifica rimasta a meta
    # perche il dispositivo era troppo carico per rispondere
    return bool((data.get("title") or "").strip())


def _resolve_with_app(domain):
    """Apre la pagina nella WebView dell'app (telefono o stesso dispositivo) e raccoglie i cookie."""
    import json
    # Il lock serve solo a non avviare l'app due volte. Le richieste partono subito e si mettono
    # in fila nell'app, che passa dall'una all'altra senza chiudersi e riaprirsi.
    with _app_lock:
        alive = _ensure_server_running()
    if not alive:
        logger.error("S4Me: app non raggiungibile, impossibile risolvere %s" % domain)
        return False
    # In ricerca globale nessuno sta guardando l'app: un solo tentativo con attesa breve,
    # senza riaprire l'app, cosi una casella non spuntata non tiene ferma la ricerca
    global_search = in_global_search()
    wait_ms = GLOBAL_SEARCH_RESOLVE_TIMEOUT if global_search else DEFAULT_RESOLVE_TIMEOUT
    attempts = 1 if global_search else MAX_RESOLVE_RETRIES
    target = "https://%s" % domain
    query = "url=%s&time=%d&returnWhenCookieNameFound=%s" % (
        _b64q(target), wait_ms, _b64q(target + "|" + CF_NAME))
    url = get_base_url() + "/getSourceByPageFinished?" + query
    app_opened = False
    for attempt in range(1, attempts + 1):
        try:
            logger.info("S4Me: app, risoluzione %s (tentativo %d/%d%s)"
                        % (domain, attempt, attempts, ", ricerca globale" if global_search else ""))
            # in fila dietro altre verifiche si puo aspettare piu del tempo di una sola
            done = threading.Event()
            watcher = threading.Thread(target=_watch_click, args=(domain, done))
            watcher.daemon = True
            watcher.start()
            try:
                data = json.loads(_http_get(url, HTTP_READ_TIMEOUT * 3))
            finally:
                done.set()
        except Exception as e:
            logger.error("S4Me: app, errore per %s: %s" % (domain, e))
            if attempt == attempts:
                if not global_search:
                    _notify_app_not_running()
            else:
                time.sleep(2)
            continue
        if data.get("error"):
            logger.error("S4Me: app, errore: %s" % data["error"])
            return False
        cookies = [c for c in data.get("cookies", []) if c.get("name")]
        if not any(c["name"] == CF_NAME for c in cookies):
            html = next((s.get("source") for s in data.get("htmlSources") or [] if s.get("source")), "")
            # l'app riconosce la verifica anche dal titolo tradotto (es. "Ci siamo quasi...")
            challenge = is_protection_detected(html) or bool(data.get("blocked") and data.get("title"))
            if (html or data.get("loadError")) and not challenge and not _page_loaded(data, html):
                # l'app non ha aperto il sito (es. indirizzo bloccato dal provider): non si sa se ha una
                # verifica, quindi non si segna tra i siti che non ce l'hanno
                logger.error("S4Me: app, pagina di %s non caricata (%s)"
                             % (domain, data.get("loadError") or "pagina vuota"))
                if attempt >= min(2, attempts):
                    return False
                time.sleep(2)
                continue
            if html and not challenge:
                # l'app ha aperto il sito senza nessuna verifica: la verifica vista da Kodi riguarda solo
                # un indirizzo (es. la vecchia ricerca di GuardaserieX), non il sito. Inutile riaprire
                # l'app o chiedere un clic: per un po' non la si richiama per questo dominio
                logger.info("S4Me: app, %s si apre senza verifica (titolo: %s): nessun cookie da prendere"
                            % (domain, data.get("title", "")))
                remember_no_challenge(domain)
                return False
            logger.error("S4Me: app, challenge non risolta per %s (titolo: %s)" % (domain, data.get("title", "")))
            # Forse la verifica chiede un clic: si apre l'app e si riprova una volta
            # (non in ricerca globale: si va avanti con gli altri canali)
            if not app_opened and not global_search:
                app_opened = True
                opened, msg = open_app()
                logger.info("S4Me: app aperta per la verifica di %s: %s" % (domain, msg))
                _notify("Completa la verifica di %s sull'app" % domain if opened else msg)
                if opened:
                    continue
            return False
        resolved = _final_domain(domain, data.get("url", ""))
        logger.info("S4Me: app, %s risolto" % resolved)
        return _apply_resolution(domain, resolved, _cookies_to_netscape(resolved, cookies),
                                 data.get("userAgent", ""))
    return False


# ---------------------------------------------------------------- provider 2: FlareSolverr

def _flaresolverr_is_program():
    """True se FlareSolverr e un programma di questo PC: in Docker 127.0.0.1 sarebbe il contenitore, non Kodi."""
    try:
        from core import flaresolverr_pc
        return urlparse.urlparse(get_flaresolverr_url()).hostname in ("127.0.0.1", "localhost") \
            and flaresolverr_pc.started_by_us()
    except Exception:
        return False


def _get_flaresolverr(reset=False):
    """Manager FlareSolverr condiviso: la sessione viene creata una volta e riusata."""
    global _flare_manager, _flare_manager_url
    url = get_flaresolverr_url()
    with _flare_lock:
        if reset or _flare_manager is None or _flare_manager_url != url:
            from core.flaresolverr import FlareSolverrManager
            # Ogni sessione di FlareSolverr e un'istanza di Chromium: si eliminano quelle rimaste
            # aperte da risoluzioni precedenti (anche di altri processi Kodi) prima di crearne una nuova
            try:
                FlareSolverrManager(flaresolverr_url=url, session_id="cleanup").clear_flaresolverr_sessions()
            except Exception:
                pass
            # Chromium di FlareSolverr esce solo in IPv4, come Kodi: il cookie resta valido
            try:
                from core import ipv4proxy
                proxy = ipv4proxy.proxy_url(_flaresolverr_is_program())
            except Exception as e:
                logger.error("S4Me: proxy IPv4 non disponibile: %s" % e)
                proxy = None
            manager = FlareSolverrManager(flaresolverr_url=url, proxy=proxy)
            if not manager.flaresolverr_session and proxy:
                # versioni di FlareSolverr che rifiutano il proxy sulla sessione: si riprova senza
                logger.info("S4Me: FlareSolverr, sessione con proxy non creata, riprovo senza")
                manager = FlareSolverrManager(flaresolverr_url=url)
            if not manager.flaresolverr_session:
                _flare_manager = None
                return None
            _flare_manager = manager
            _flare_manager_url = url
        return _flare_manager


def _show_flaresolverr_problem(manager, received_before, domain):
    """Spiega perche non va quando FlareSolverr risponde. Ritorna True se ha detto qualcosa all'utente."""
    try:
        if _global_abort.is_set():
            return True  # ricerca chiusa dall'utente: non c'e niente da spiegare
        if not _test_flaresolverr()[0]:
            return False
        problem = _flaresolverr_problem(manager, received_before)
        if problem:
            from core import flaresolverr_pc
            flaresolverr_pc.show_problem(problem, not in_global_search())
        elif manager and "ERR_" in manager.last_message:
            import xbmcgui
            xbmcgui.Dialog().notification("FlareSolverr", "%s non si apre" % domain, xbmcgui.NOTIFICATION_WARNING, 5000)
            return True
        return bool(problem)
    except Exception:
        import traceback
        logger.error(traceback.format_exc())
        return False


def _notify_flaresolverr_unreachable():
    global _flare_notified
    if _flare_notified:
        return
    _flare_notified = True
    try:
        import xbmcgui
        xbmcgui.Dialog().notification(
            "FlareSolverr",
            "Server non raggiungibile (%s)" % get_flaresolverr_url(),
            xbmcgui.NOTIFICATION_WARNING, 8000)
    except Exception:
        pass


# errori di rete di Chromium: non e la verifica a fallire, e il browser che non esce
FLARE_BLOCKED = ("ERR_PROXY_CONNECTION_FAILED", "ERR_NETWORK_ACCESS_DENIED", "ERR_INTERNET_DISCONNECTED",
                 "ERR_ADDRESS_UNREACHABLE")


def _flare_error_page(data):
    """Se il sito non si apre FlareSolverr risponde lo stesso "ok" con la pagina di errore di Chromium.
    Ritorna il codice di quell'errore (ERR_...), oppure una stringa vuota."""
    page = (data.get("solution") or {}).get("response") or ""
    if 'id="main-frame-error"' not in page and "chrome-error://" not in str((data.get("solution") or {}).get("url")):
        return ""
    found = re.search(r"ERR_[A-Z_]+", page)
    return found.group(0) if found else "ERR_FAILED"


def _flaresolverr_problem(manager, received_before):
    """Perche FlareSolverr non ha dato la pagina, in parole semplici. Stringa vuota se non si sa."""
    message = manager.last_message if manager else ""
    if not manager:
        return "Il browser di FlareSolverr non si apre."
    from core import ipv4proxy
    if any(e in message for e in FLARE_BLOCKED) or \
            (("ERR_" in message or "timeout" in message.lower()) and ipv4proxy.received == received_before):
        return "Il browser di FlareSolverr non riesce a collegarsi a internet."
    return ""


def _notify_flaresolverr_challenge():
    """Avvisa (una volta) che FlareSolverr non supera la challenge e suggerisce la lingua del browser."""
    global _flare_challenge_notified
    if _flare_challenge_notified:
        return
    _flare_challenge_notified = True
    try:
        import xbmcgui
        xbmcgui.Dialog().notification(
            "FlareSolverr",
            "Challenge non superata. Avvia FlareSolverr con LANG=en-US, disattiva VPN o DNS alternativi, oppure usa l'app S4Me Assistant",
            xbmcgui.NOTIFICATION_WARNING, 10000)
    except Exception:
        pass


def _flare_cookies_for(domain):
    """Cookie gia salvati per il dominio, nel formato richiesto da FlareSolverr (nome, valore, dominio, percorso)."""
    out = []
    try:
        cookie_file = get_cookie_filename(domain)
        if not os.path.isfile(cookie_file):
            return out
        with open(cookie_file, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 7:
                    out.append({"name": parts[5], "value": parts[6],
                                "domain": parts[0].lstrip("."), "path": parts[2] or "/"})
    except Exception:
        return []
    return out


# attese (secondi) tra una richiesta e la successiva mentre FlareSolverr finisce la challenge
FLARE_POLL_WAITS = (1, 1, 1.5, 1.5, 2, 2, 2, 2, 2, 2)


def _close_flaresolverr_session():
    """Chiude la sessione (e quindi Chromium) dopo la risoluzione, per non occupare RAM."""
    global _flare_manager
    with _flare_lock:
        manager = _flare_manager
        _flare_manager = None
    if manager is not None:
        try:
            manager.close_session()
        except Exception:
            pass


def _close_detached_browsers():
    """Chiude i browser che FlareSolverr si e lasciato dietro, solo se nessun sito lo sta usando. Il blocco impedisce
    che intanto ne parta uno nuovo."""
    try:
        from core import flaresolverr_pc
        with _flare_lock:
            if _flare_users <= 0:
                flaresolverr_pc.close_detached()
    except Exception as e:
        logger.error("S4Me: FlareSolverr, browser rimasti: %s" % e)


def _resolve_with_flaresolverr(domain):
    global _flare_users
    # su PC: se FlareSolverr e spento lo avvia, la prima volta chiede di scaricarlo
    try:
        from core import flaresolverr_pc
        flaresolverr_pc.ensure_running(get_flaresolverr_url())
        if get_cf_method() == "app":
            # alla domanda l'utente ha scelto di usare l'app
            return _resolve_with_app(domain)
    except Exception:
        import traceback
        logger.error(traceback.format_exc())
    with _flare_lock:
        _flare_users += 1
    try:
        return _resolve_with_flaresolverr_inner(domain)
    finally:
        # in ricerca globale piu siti usano lo stesso browser: lo chiude l'ultimo, non il primo che finisce
        with _flare_lock:
            _flare_users -= 1
            last = _flare_users <= 0
        if last:
            _close_flaresolverr_session()
            _close_detached_browsers()


def _resolve_with_flaresolverr_inner(domain):
    """Chiede a FlareSolverr di superare la challenge e raccoglie cookie e user agent."""
    global _flare_notified
    target = "https://%s" % domain
    t_start = time.time()
    from core import ipv4proxy
    received = ipv4proxy.received
    manager = None
    logger.info("S4Me: FlareSolverr, avvio risoluzione di %s" % domain)
    for attempt in (1, 2):
        # una sola richiesta alla volta: la sessione FlareSolverr e condivisa tra i thread
        with _flare_request_lock:
            if _global_abort.is_set():
                return False
            manager = _get_flaresolverr(reset=(attempt == 2))
            if not manager:
                continue
            try:
                logger.info("S4Me: FlareSolverr, risoluzione %s (tentativo %d/2, %.1f s dall'avvio)"
                            % (domain, attempt, time.time() - t_start))
                t_req = time.time()
                saved = _flare_cookies_for(domain) if attempt == 1 else []
                try:
                    resp = manager.request(target, tries=1, cookies=saved or None)
                except Exception:
                    if not saved:
                        raise
                    # cookie rifiutati (es. dominio non valido): si riprova senza
                    logger.info("S4Me: FlareSolverr, cookie salvati rifiutati, riprovo senza")
                    resp = manager.request(target, tries=1)
                data = resp.json() if resp else {}
                # Con Windows in italiano Cloudflare titola la challenge "Ci siamo quasi..." e FlareSolverr,
                # che cerca il titolo inglese, la scambia per una pagina normale e risponde subito.
                # Si ripete la richiesta nella stessa sessione dando tempo al browser di finire.
                for poll, wait in enumerate(FLARE_POLL_WAITS, 1):
                    sol = data.get("solution") or {}
                    if data.get("status") != "ok" or sol.get("status") != 200:
                        break
                    if any(c.get("name") == CF_NAME for c in (sol.get("cookies") or [])):
                        break
                    if not is_protection_detected(sol.get("response") or ""):
                        break
                    logger.info("S4Me: FlareSolverr, %s ancora in challenge, attendo %.1f s e ripeto (%d/%d)"
                                % (domain, wait, poll, len(FLARE_POLL_WAITS)))
                    time.sleep(wait)
                    if _global_abort.is_set():
                        return False
                    resp = manager.request(target, tries=1)
                    data = resp.json() if resp else {}
            except Exception as e:
                logger.error("S4Me: FlareSolverr, errore per %s: %s" % (domain, e))
                if time.time() - t_req > 50:
                    # FlareSolverr ha provato per tutto il tempo massimo senza superare la challenge:
                    # una nuova sessione non cambia nulla, si evita di aspettare un altro minuto
                    logger.error("S4Me: FlareSolverr, challenge di %s non risolta entro il tempo massimo" % domain)
                    if not _show_flaresolverr_problem(manager, received, domain):
                        _notify_flaresolverr_challenge()
                    return False
                continue
        solution = data.get("solution") or {}
        status = solution.get("status")
        if _flare_error_page(data):
            manager.last_message = _flare_error_page(data)
            logger.error("S4Me: FlareSolverr, il browser non apre %s: %s" % (domain, manager.last_message))
            continue
        if data.get("status") != "ok" or status != 200:
            logger.error("S4Me: FlareSolverr, risposta non valida per %s: stato=%s http=%s messaggio=%s"
                         % (domain, data.get("status"), status, data.get("message", "")))
            if time.time() - t_req > 50:
                # FlareSolverr ha usato tutto il tempo massimo senza risolvere: un'altra sessione non serve
                _notify_flaresolverr_challenge()
                return False
            continue
        page = solution.get("response") or ""
        cookies = [c for c in (solution.get("cookies") or []) if c.get("name")]
        has_clearance = any(c["name"] == CF_NAME for c in cookies)
        if not has_clearance and is_protection_detected(page):
            # Nessun cf_clearance e la pagina sembra una challenge o un blocco: FlareSolverr non l'ha riconosciuta
            m = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
            logger.error("S4Me: FlareSolverr, %s senza %s e con pagina di challenge o blocco. Titolo: %s | Inizio pagina: %s"
                         % (domain, CF_NAME, (m.group(1).strip() if m else "-"),
                            re.sub(r"\s+", " ", page[:300])))
            # Dopo tutte le attese la challenge non si e risolta: un'altra sessione non cambia nulla,
            # si smette subito invece di ripetere tutto
            _notify_flaresolverr_challenge()
            return False
        if not solution.get("userAgent"):
            logger.error("S4Me: FlareSolverr, nessun userAgent per %s" % domain)
        _flare_notified = False
        resolved = _final_domain(domain, solution.get("url", ""))
        cookies_txt = _cookies_to_netscape(resolved, cookies)
        if not any(c["name"] == CF_NAME for c in cookies):
            # Challenge non scattata per il browser di FlareSolverr: la pagina e valida, si salvano
            # comunque cookie e user agent e si segna il dominio come risolto
            logger.info("S4Me: FlareSolverr, %s senza challenge (cookie ricevuti: %s), salvo user agent e cookie"
                        % (domain, ",".join(c["name"] for c in cookies)))
            cookies_txt = cookies_txt.replace(NETSCAPE_HEADER.rstrip("\n"),
                                              NETSCAPE_HEADER.rstrip("\n") + "\n" + NO_CHALLENGE_MARKER, 1)
        else:
            logger.info("S4Me: FlareSolverr, %s risolto in %.1f s" % (resolved, time.time() - t_start))
        return _apply_resolution(domain, resolved, cookies_txt, solution.get("userAgent", ""))
    if not _show_flaresolverr_problem(manager, received, domain):
        _notify_flaresolverr_unreachable()
    return False


# ---------------------------------------------------------------- dispatcher

def _automatic_order():
    """Metodi da provare con 'Automatico', uno alla volta: l'app si cerca solo se serve."""
    flare_first = _flaresolverr_ready()
    # su Android con l'indirizzo iniziale (questo dispositivo) FlareSolverr non c'e e non si puo installare
    flare = flare_first or _flaresolverr_here() or \
        urlparse.urlparse(get_flaresolverr_url()).hostname not in ("127.0.0.1", "localhost")
    if flare_first:
        yield _resolve_with_flaresolverr
    if is_local() and not _is_android():
        # non siamo su Android: l'app c'e solo con un emulatore, si guarda la porta con un'attesa
        # breve perche il ping su Windows impiega circa 2 secondi a fallire
        alive = _local_app_open()
    else:
        alive = _raw_test_connection()[0]
    if alive or not flare or (_is_android() and is_local()):
        yield _resolve_with_app
    if flare and not flare_first:
        yield _resolve_with_flaresolverr


def resolve_domain(domain):
    """
    Risolve la challenge di un dominio con il metodo scelto nelle impostazioni.
    Con 'Automatico' prova prima FlareSolverr, se c'e, e poi l'app (se raggiungibile): l'app puo chiedere
    di spuntare una casella e senza risposta tiene fermi per minuti, FlareSolverr fa da solo.
    Ritorna True se cookie e user agent sono stati salvati e caricati.
    """
    method = get_cf_method()
    if method == "flaresolverr":
        order = [_resolve_with_flaresolverr]
    elif method == "auto":
        order = _automatic_order()
    else:
        order = [_resolve_with_app]
    for provider in order:
        try:
            if provider(domain):
                return True
        except Exception:
            import traceback
            logger.error(traceback.format_exc())
    return False


def is_remote():
    """Verifica se Kodi NON gira sullo stesso dispositivo Android dell'app.
    In modalita remota, i cookie CF non funzionano perche sono legati
    all'IP/fingerprint del telefono. Serve usare /fetch.
    """
    try:
        import xbmc
        return not xbmc.getCondVisibility('System.Platform.Android')
    except:
        return True  # Se non siamo in Kodi, siamo sicuramente remoti


def fetch_page(url, headers=None):
    """Scarica una pagina tramite l'app S4Me (modo proxy/remoto).
    L'app fa la richiesta HTTP con i propri cookie CF e fingerprint TLS.
    
    Args:
        url: URL completo da scaricare
        headers: dict opzionale di header extra
    
    Returns:
        dict con 'data', 'url', 'status_code' se successo, None se fallito
    """
    from lib import requests as lib_requests
    import json

    base_url = get_base_url()
    if not base_url:
        logger.error("S4Me: URL base non configurato per fetch")
        return None

    fetch_url = base_url + "/fetch"
    
    payload = {
        "url": url,
        "timeout": DEFAULT_RESOLVE_TIMEOUT
    }
    if headers:
        payload["headers"] = headers

    try:
        logger.info("S4Me: fetch remoto di %s" % url)
        resp = lib_requests.post(
            fetch_url,
            json=payload,
            timeout=(HTTP_CONNECT_TIMEOUT, HTTP_READ_TIMEOUT)
        )

        if resp.status_code != 200:
            logger.error("S4Me: fetch HTTP %d" % resp.status_code)
            return None

        data = resp.json()

        if data.get("success"):
            html = data.get("data", "")
            status_code = data.get("status_code", 200)
            final_url = data.get("url", url)
            logger.info("S4Me: fetch OK, status=%d, html=%d chars" % (status_code, len(html)))
            return {
                "data": html,
                "url": final_url,
                "status_code": status_code
            }
        else:
            error = data.get("error", "errore sconosciuto")
            logger.error("S4Me: fetch fallito: %s" % error)
            return None

    except Exception as e:
        logger.error("S4Me: errore fetch: %s" % str(e))
        return None


# ============================================================================
# ENSURE DOMAIN READY (funzione principale per la pre-risoluzione)
# ============================================================================

def ensure_domain_ready(domain, stale_before=0):
    """
    Assicura che un dominio abbia cookie validi prima di procedere.
    stale_before: istante in cui e partita la richiesta che e stata bloccata. I cookie salvati
    prima di quell'istante non funzionano piu e vengono rifatti; quelli salvati dopo li ha
    appena creati un altro thread e si riusano senza rilanciare la challenge.
    """
    if not is_enabled():
        return True

    # Controlla anche il dominio fallback
    effective = get_effective_domain(domain)
    
    lock = _get_domain_lock(domain)
    lock.acquire()
    try:
        # Cookie piu vecchi della richiesta bloccata: non funzionano piu, si rifa la challenge
        if stale_before and (cookies_valid(domain) or (effective != domain and cookies_valid(effective))):
            if _cookies_saved_at(domain) < stale_before:
                logger.info("S4Me: cookie di %s piu vecchi della richiesta bloccata, forzo nuova risoluzione" % domain)
                _invalidate_domain_cookies(domain)
                if effective != domain:
                    _invalidate_domain_cookies(effective)
            else:
                logger.info("S4Me: cookie di %s appena creati da un altro thread, li riuso" % domain)

        # Primo check: cookie gia validi per il dominio o il suo fallback?
        if cookies_valid(domain):
            logger.debug("S4Me: cookie gia validi per %s" % domain)
            return True
        if effective != domain and cookies_valid(effective):
            logger.debug("S4Me: cookie validi per fallback %s (originale: %s)" % (effective, domain))
            # Carica i cookie del fallback
            load_domain_cookies(effective, force=True)
            return True

        # L'app ha appena aperto questo sito senza trovare verifiche: richiamarla non serve
        if had_no_challenge(domain) or (effective != domain and had_no_challenge(effective)):
            logger.info("S4Me: %s si apriva senza verifica nell'app meno di %d minuti fa: app non richiamata"
                        % (domain, NO_CHALLENGE_MINUTES))
            return False

        # In ricerca globale un sito con verifica non completata da poco si salta: senza questo
        # ogni nuova richiesta allo stesso sito faceva ripartire tutta l'attesa
        global_search = in_global_search()
        if global_search and (_recently_failed(domain) or (effective != domain and _recently_failed(effective))):
            logger.info("S4Me: %s saltato in ricerca globale: verifica non completata da meno di %d minuti"
                        % (domain, FAILED_SKIP_SECONDS // 60))
            return False

        # Tenta la risoluzione (app, FlareSolverr o entrambi, secondo le impostazioni)
        result = resolve_domain(domain)
        if result:
            _failed_until.pop(domain, None)
        else:
            _mark_failed(domain)
            if global_search:
                logger.info("S4Me: %s, verifica non completata: in ricerca globale si salta per %d minuti"
                            % (domain, FAILED_SKIP_SECONDS // 60))
        return result

    finally:
        lock.release()


# Lock e stato per avvio app: solo un thread alla volta tenta di avviare
_server_check_lock = threading.Lock()
_server_confirmed_alive = False
_server_confirmed_time = 0


def _ensure_server_running():
    """Verifica se il server S4Me e attivo. Se non lo e, tenta di avviarlo.
    Thread-safe: solo il primo thread tenta l'avvio, gli altri aspettano il risultato.
    
    Returns:
        True se il server e raggiungibile, False altrimenti
    """
    global _server_confirmed_alive, _server_confirmed_time
    
    # Se confermato attivo negli ultimi 30 secondi, non ricontrollare
    if _server_confirmed_alive and (time.time() - _server_confirmed_time) < 30:
        return True
    
    # Quick check senza lock
    success, _ = _raw_test_connection()
    if success:
        _server_confirmed_alive = True
        _server_confirmed_time = time.time()
        global _app_not_running_notified
        _app_not_running_notified = False
        return True
    
    # Lock: solo un thread tenta l'avvio
    with _server_check_lock:
        # Ricontrolla: un altro thread potrebbe aver avviato nel frattempo
        if _server_confirmed_alive and (time.time() - _server_confirmed_time) < 30:
            return True
        
        success, _ = _raw_test_connection()
        if success:
            _server_confirmed_alive = True
            _server_confirmed_time = time.time()
            return True
        
        logger.info("S4Me: server non attivo su %s" % get_base_url())
        
        # Avvio automatico solo se l'app e sullo stesso dispositivo (IP locale)
        # Se l'IP e remoto (es. un altro dispositivo Android), non avviare app localmente
        if _is_android() and is_local():
            try:
                import xbmc
                logger.info("S4Me: lancio app S4Me Assistant (locale)...")
                xbmc.executebuiltin('StartAndroidActivity("com.s4me.assistant","","","com.s4me.assistant.MainActivity")')
                
                for wait in range(10):
                    time.sleep(2)
                    success, msg = _raw_test_connection()
                    if success:
                        logger.info("S4Me: server avviato dopo %d secondi" % ((wait + 1) * 2))
                        _server_confirmed_alive = True
                        _server_confirmed_time = time.time()
                        return True
                    logger.debug("S4Me: attendo avvio server... (%d/10)" % (wait + 1))
                
                logger.error("S4Me: timeout avvio app")
                return False
                
            except Exception as e:
                logger.error("S4Me: errore avvio app: %s" % str(e))
                return False
        else:
            logger.error("S4Me: server remoto non raggiungibile (%s). Aprire l'app manualmente." % get_base_url())
            _notify_app_not_running()
            return False


def open_app():
    """Apre la schermata dell'app. Restituisce (riuscito, messaggio).

    Con Kodi su Android e l'app sullo stesso dispositivo usa StartAndroidActivity.
    Con l'app su un altro dispositivo (es. Kodi sul PC, app su un dispositivo Android) lo chiede
    all'app stessa con /open: funziona se l'app e attiva in sottofondo.
    """
    if _is_android() and is_local():
        import xbmc
        xbmc.executebuiltin('StartAndroidActivity("com.s4me.assistant","","","com.s4me.assistant.MainActivity")')
        return True, "Apertura app..."
    ip = get_remote_ip() or "127.0.0.1"
    try:
        import json
        risposta = json.loads(_http_get(get_base_url() + "/open", 10))
    except Exception as e:
        if '404' in str(e):
            return False, "Aggiorna l'app su %s: questa versione non si apre a distanza" % ip
        logger.info("S4Me: /open non riuscito su %s: %s" % (ip, e))
        return False, "L'app non risponde su %s: aprila sul dispositivo" % ip
    if risposta.get("opened"):
        return True, "App aperta su %s" % ip
    if not risposta.get("permission", True):
        return False, "Su %s apri l'app, menu Apertura da Kodi, e consenti" % ip
    return False, "L'app su %s non si e aperta: aprila sul dispositivo" % ip


# ---------------------------------------------------------------- aggiornamento dell'app

APP_UPDATE_JSON = "https://github.com/aandroide/Assistant/releases/download/latest/update.json"
# quanto si aspetta l'aggiornamento prima di far partire comunque la ricerca
APP_UPDATE_WAIT = 180
# la release si ricontrolla dopo 30 minuti; con "Dopo" la stessa versione non si richiede per 24 ore
APP_UPDATE_CHECK_EVERY = 30 * 60
APP_UPDATE_SKIP_HOURS = 24


def _app_update_file():
    # fuori dalla cartella dei cookie, che "Elimina tutti i cookie" svuota
    return os.path.join(config.get_data_path(), "app_update.json")


def _load_app_update():
    import json
    try:
        with open(_app_update_file(), "r") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_app_update(data):
    import json
    try:
        path = _app_update_file()
        folder = os.path.dirname(path)
        if not os.path.isdir(folder):
            os.makedirs(folder)
        with open(path, "w") as f:
            json.dump(data, f)
    except Exception as e:
        logger.error("S4Me: salvataggio stato aggiornamento app: %s" % e)


def _version_code(name):
    """1.0.N -> 4000 + N, come i versionCode dell'app. 0 se il nome non e di quella forma."""
    m = re.match(r"^1\.0\.(\d+)", name or "")
    return 4000 + int(m.group(1)) if m else 0


def _latest_app_release():
    """(versionCode, versionName) dell'ultima release dell'app, con la cache di 30 minuti."""
    import json
    data = _load_app_update()
    if time.time() - data.get("checked", 0) < APP_UPDATE_CHECK_EVERY and data.get("code"):
        return data["code"], data.get("name", "")
    m = json.loads(_http_get(APP_UPDATE_JSON, HTTP_CONNECT_TIMEOUT))
    if m.get("applicationId") != "com.s4me.assistant":
        return 0, ""
    data.update({"checked": time.time(), "code": int(m.get("versionCode", 0)),
                 "name": m.get("versionName", "")})
    _save_app_update(data)
    return data["code"], data["name"]


def _ask_app_update(name):
    """Chiede se aggiornare: True per aggiornare ora, False per dopo.
    Le novita le mostra l'app nella sua finestra di aggiornamento."""
    import xbmcgui
    return bool(xbmcgui.Dialog().yesno(
        "S4Me Assistant %s" % name,
        "C'è una nuova versione dell'app. Aggiornarla ora? La ricerca partirà dopo l'aggiornamento.",
        nolabel="Dopo", yeslabel="Aggiorna"))


def _wait_app_update(installed, name):
    """Chiede all'app di aggiornarsi e aspetta che risponda con la nuova versione."""
    import json
    import xbmcgui
    ip = get_remote_ip() or "127.0.0.1"
    try:
        risposta = json.loads(_http_get(get_base_url() + "/update", 10))
        hint = "" if risposta.get("opened") else "Apri l'app su %s: l'aggiornamento parte da solo." % ip
    except Exception as e:
        # versioni fino alla 1.0.11: niente /update, si apre l'app e si aggiorna da li
        logger.info("S4Me: /update non disponibile (%s), apro l'app" % e)
        opened, msg = open_app()
        hint = "Nell'app scegli Cerca aggiornamenti e poi Installa." if opened else msg
    progress = xbmcgui.DialogProgress()
    progress.create("Aggiornamento di S4Me Assistant", "Avvio dell'aggiornamento...")
    start = time.time()
    done = False
    later = False
    try:
        while time.time() - start < APP_UPDATE_WAIT:
            if progress.iscanceled():
                logger.info("S4Me: attesa aggiornamento app annullata")
                break
            try:
                ping = json.loads(_http_get(get_base_url() + "/ping", 3))
                code = ping.get("versionCode") or _version_code(ping.get("assistantVersion", ""))
                if code > installed:
                    done = True
                    logger.info("S4Me: app aggiornata alla %s" % ping.get("assistantVersion", ""))
                    break
                state = (ping.get("update") or "").replace("Aggiornamenti: ", "")
                if state.startswith("sei alla versione") or state.startswith("rimandato"):
                    logger.info("S4Me: aggiornamento app non fatto (%s)" % state)
                    later = state.startswith("rimandato")
                    break
                if not state:
                    state = "In attesa dell'app..."
            except Exception:
                state = "Installazione: l'app si sta riavviando..."
            text = "%s\nSul dispositivo dell'app scegli Installa e conferma." % state
            if hint:
                text += "\n" + hint
            elapsed = time.time() - start
            progress.update(int(elapsed * 100 / APP_UPDATE_WAIT), text)
            time.sleep(2)
    finally:
        progress.close()
    global _server_confirmed_alive
    _server_confirmed_alive = False
    if done:
        _notify("App aggiornata alla %s" % name)
    elif later:
        _notify("Aggiornamento dell'app rimandato")
    else:
        _notify("Aggiornamento dell'app non completato: la ricerca parte lo stesso")
    return done


def check_app_update_before_search():
    """Prima della ricerca globale: se c'e una nuova versione dell'app chiede se aggiornarla
    e, se si, aspetta che l'aggiornamento finisca. La ricerca parte comunque dopo."""
    import json
    try:
        if not is_enabled() or get_cf_method() == "flaresolverr" or not get_base_url():
            return
        try:
            ping = json.loads(_http_get(get_base_url() + "/ping", 2))
        except Exception:
            return  # app non raggiungibile: ci pensano i controlli della ricerca
        installed = ping.get("versionCode") or _version_code(ping.get("assistantVersion", ""))
        if not installed:
            return
        latest, name = _latest_app_release()
        if latest <= installed:
            return
        data = _load_app_update()
        if data.get("skip_code") == latest and data.get("skip_until", 0) > time.time():
            return
        logger.info("S4Me: app %s, disponibile la %s" % (ping.get("assistantVersion", ""), name))
        if _ask_app_update(name):
            _wait_app_update(installed, name)
        else:
            data.update({"skip_code": latest, "skip_until": time.time() + APP_UPDATE_SKIP_HOURS * 3600})
            _save_app_update(data)
    except Exception as e:
        logger.error("S4Me: controllo aggiornamento app: %s" % e)


# Flag per evitare notifiche ripetute nella stessa sessione
_app_not_running_notified = False


def _notify_app_not_running():
    """Mostra una notifica visibile in Kodi quando l'app S4Me non e raggiungibile."""
    global _app_not_running_notified
    if _app_not_running_notified:
        return
    _app_not_running_notified = True
    try:
        import xbmcgui
        base_url = get_base_url()
        xbmcgui.Dialog().notification(
            "S4Me Assistant",
            "App non raggiungibile! Verifica che sia stata avviata sul dispositivo (%s)" % (base_url or "IP non configurato"),
            xbmcgui.NOTIFICATION_WARNING,
            8000  # 8 secondi
        )
    except Exception:
        pass


def _notify(msg):
    try:
        import xbmcgui
        xbmcgui.Dialog().notification("S4Me Assistant", msg, xbmcgui.NOTIFICATION_INFO, 8000)
    except Exception:
        pass


def _flaresolverr_here():
    """True se FlareSolverr puo girare su questo stesso dispositivo (vedi core/flaresolverr_pc.py)."""
    try:
        from core import flaresolverr_pc
        return flaresolverr_pc.kind() is not None
    except Exception:
        return False


def _is_android():
    """Verifica se Kodi e in esecuzione su Android."""
    try:
        import xbmc
        return xbmc.getCondVisibility("system.platform.android")
    except Exception:
        return False


# ============================================================================
# PRE-RISOLUZIONE DOMINI (per ricerca globale)
# ============================================================================

def _extract_domain_from_url(url):
    """Estrae il dominio da un URL."""
    try:
        parsed = urlparse.urlparse(url)
        domain = parsed.netloc
        # Rimuove eventuale porta
        if ":" in domain:
            domain = domain.split(":")[0]
        return domain
    except:
        return ""


def get_channel_domains(channels_list):
    """Estrae i domini unici dai canali coinvolti nella ricerca.
    
    Args:
        channels_list: lista di nomi canali (es. ['hd4me', 'cineblog01'])
    
    Returns:
        set di domini unici
    """
    domains = set()
    for channel_name in channels_list:
        try:
            url = config.get_channel_url(name=channel_name)
            if url:
                domain = _extract_domain_from_url(url)
                if domain:
                    domains.add(domain)
        except Exception:
            # Canale potrebbe usare findhost o non avere URL diretto
            try:
                module = __import__('channels.%s' % channel_name, 
                                     fromlist=["channels.%s" % channel_name])
                host = getattr(module, 'host', '')
                if host:
                    domain = _extract_domain_from_url(host)
                    if domain:
                        domains.add(domain)
            except Exception:
                pass
    return domains


def pre_resolve_domains(channels_list, timeout=120):
    """Pre-risolve i domini CF prima della ricerca globale.
    
    Risolve solo i domini che:
    - Hanno un file cookie CF scaduto (quindi sappiamo che avevano CF)
    - Hanno "cloudflare": true nel JSON del canale
    
    Per tutti gli altri domini, il fallback handle_protection_retry in httptools
    rileva la challenge nella risposta e manda la richiesta all'app al volo.
    
    Args:
        channels_list: lista di nomi canali
        timeout: timeout globale in secondi
    
    Returns:
        dict con {dominio: True/False} per ogni dominio processato
    """
    if not is_enabled():
        return {}

    domains_to_resolve = set()

    for channel_name in channels_list:
        domain = _get_domain_for_channel(channel_name)
        if not domain:
            continue

        # 1. Se ha cookie validi, non serve risolvere
        if cookies_valid(domain):
            continue

        # 2. Se ha cookie scaduti, sappiamo che aveva CF -> pre-risolvi
        if _has_expired_cf_cookie(domain):
            domains_to_resolve.add(domain)

    if not domains_to_resolve:
        logger.debug("S4Me: nessun dominio da pre-risolvere tra i %d canali" % len(channels_list))
        return {}

    logger.info("S4Me: pre-risoluzione di %d domini: %s" 
                % (len(domains_to_resolve), ", ".join(domains_to_resolve)))

    results = {}
    start_time = time.time()

    # Tutti i domini insieme: le richieste si mettono in fila nell'app, che le risolve una dopo
    # l'altra senza chiudersi e riaprirsi tra una e l'altra
    def _one(d):
        results[d] = ensure_domain_ready(d)
        if not results[d]:
            logger.error("S4Me: pre-risoluzione fallita per %s" % d)

    threads = [threading.Thread(target=_one, args=(d,)) for d in domains_to_resolve]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(max(0, timeout - (time.time() - start_time)))
    for d in domains_to_resolve:
        if d not in results:
            logger.error("S4Me: timeout globale pre-risoluzione raggiunto per %s" % d)
            results[d] = False

    resolved = sum(1 for v in results.values() if v)
    logger.info("S4Me: pre-risoluzione completata: %d/%d domini pronti" 
                % (resolved, len(results)))
    return results


def _get_domain_for_channel(channel_name):
    """Estrae il dominio di un canale leggendo channels.json o il modulo .py."""
    # 1. Prova channels.json -> direct
    try:
        url = config.get_channel_url(name=channel_name)
        if url:
            return _extract_domain_from_url(url)
    except Exception:
        pass
    
    # 2. Prova importando il modulo e leggendo host
    try:
        module = __import__('channels.%s' % channel_name, 
                             fromlist=["channels.%s" % channel_name])
        host = getattr(module, 'host', '')
        if host:
            return _extract_domain_from_url(host)
    except Exception:
        pass
    
    return None


def domain_had_cloudflare(domain):
    """True se per questo dominio (o il suo fallback) e gia stato salvato un cf_clearance."""
    effective = get_effective_domain(domain)
    return _has_expired_cf_cookie(domain) or (effective != domain and _has_expired_cf_cookie(effective))


def _has_expired_cf_cookie(domain):
    """Controlla se esiste un file cookie CF scaduto per questo dominio.
    Se esiste un file ma i cookie sono scaduti, sappiamo che il dominio aveva CF.
    """
    cookie_file = get_cookie_filename(domain)
    if not os.path.isfile(cookie_file):
        return False
    try:
        with open(cookie_file, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 7 and parts[5] == "cf_clearance":
                    return True  # Ha/aveva cf_clearance
    except Exception:
        pass
    return False




# ============================================================================
# RETRY DOPO 403 (fallback per downloadpage)
# ============================================================================

def handle_protection_retry(url, response_code, response_obj, opt):
    """Gestisce il retry automatico dopo un 403/429/503 con protezione CF.
    Da chiamare dentro httptools.downloadpage() dopo aver ottenuto la risposta.
    
    Args:
        url: URL della richiesta originale
        response_code: codice HTTP della risposta
        response_obj: oggetto response (per analisi HTML)
        opt: dizionario opzioni di downloadpage
    
    Returns:
        True se bisogna fare retry, False altrimenti
    """
    if not is_enabled():
        return False

    # Non fare retry se gia tentato
    if opt.get('_s4me_retry'):
        return False

    # Codici di protezione, oppure 200 con pagina di challenge (succede con la challenge localizzata)
    if response_code not in [200, 403, 429, 503]:
        return False

    # Analizza la risposta per confermare che e una challenge CF
    if not is_protection_detected(response_obj):
        return False

    # Estrai il dominio
    try:
        parsed = urlparse.urlparse(url)
        domain = parsed.netloc
        if ":" in domain:
            domain = domain.split(":")[0]
    except:
        return False

    # Se i cookie esistono ma CF risponde ancora 403, sono invalidi lato CF: ensure_domain_ready li
    # invalida solo se piu vecchi della richiesta bloccata (altrimenti li ha appena creati un altro thread)
    t0 = opt.get('_s4me_t0') or time.time()

    # Tenta la risoluzione
    logger.info("S4Me: protezione rilevata per %s, tentativo risoluzione al volo" % domain)
    success = ensure_domain_ready(domain, stale_before=t0)

    if success:
        # Segna il retry per evitare loop
        opt['_s4me_retry'] = True
        return True

    return False


# ============================================================================
# TEST CONNESSIONE
# ============================================================================

def _raw_test_connection():
    """Test connessione all'app (GET /ping), senza avvio automatico."""
    import json
    base_url = get_base_url()
    if not base_url:
        return False, "URL non configurato"
    try:
        data = json.loads(_http_get(base_url + "/ping", HTTP_CONNECT_TIMEOUT))
        return True, "Connesso! App %s, WebView %s" % (
            data.get("assistantVersion", "?"), data.get("wvbVersion", "?"))
    except Exception as e:
        return False, str(e)


def _test_flaresolverr():
    """Test connessione a FlareSolverr (GET sulla pagina principale)."""
    import json
    url = get_flaresolverr_url()
    root = url[:-3] if url.endswith("/v1") else url
    try:
        data = json.loads(_http_get(root, HTTP_CONNECT_TIMEOUT))
        return True, "FlareSolverr %s attivo" % data.get("version", "")
    except Exception as e:
        return False, "FlareSolverr: %s" % e


def _test_flaresolverr_page():
    """Apre una pagina vera con FlareSolverr: rispondere non basta, un firewall puo bloccare solo il suo browser."""
    import json
    from core import flaresolverr_pc, ipv4proxy
    from core.flaresolverr import FlareSolverrManager
    ok, message = _test_flaresolverr()
    if not ok:
        return False, "FlareSolverr non risponde su %s" % get_flaresolverr_url()
    received = ipv4proxy.received
    manager = FlareSolverrManager(flaresolverr_url=get_flaresolverr_url(),
                                  proxy=ipv4proxy.proxy_url(_flaresolverr_is_program()))
    try:
        data = {}
        if manager.flaresolverr_session:
            data = json.loads(manager._post_request({"cmd": "request.get", "url": TEST_PAGE, "maxTimeout": 20000,
                                                     "session": manager.flaresolverr_session}) or "{}")
        if _flare_error_page(data):
            manager.last_message = _flare_error_page(data)
        elif data.get("status") == "ok" and (data.get("solution") or {}).get("status") == 200:
            return True, message + ", il suo browser apre le pagine"
        problem = _flaresolverr_problem(manager if manager.flaresolverr_session else None, received)
        files = flaresolverr_pc.files_to_allow()
        if problem:
            problem += " Spesso lo blocca un antivirus o un firewall."
            if files:
                problem += " Consenti questi file:\n" + "\n".join(files)
        return False, problem or "FlareSolverr risponde ma non apre le pagine: %s" % manager.last_message[:200]
    finally:
        manager.close_session()


TEST_PAGE = "https://example.com/"


def test_connection():
    """
    Testa la connessione secondo il metodo scelto. NON avvia l'app.
    Con 'Automatico' basta che uno dei due risponda.
    Returns:
        tuple (success: bool, message: str, complete: bool): complete e False se uno dei due non va
    """
    method = get_cf_method()
    results = []
    if method in ("app", "auto"):
        ok, msg = _raw_test_connection()
        results.append((ok, ("App: " + msg) if method == "auto" else msg))
    if method in ("flaresolverr", "auto"):
        results.append(_test_flaresolverr_page())
    oks = [ok for ok, _ in results]
    return any(oks), "\n".join(msg for _, msg in results), all(oks)


# ============================================================================
# PULIZIA COOKIE SCADUTI
# ============================================================================

# un sito non piu aperto da questi giorni perde il suo cookie: se serve di nuovo si rifa la verifica
COOKIE_UNUSED_DAYS = 3


def _mark_cookie_used(cookie_file):
    """Segna l'ultimo uso nella data del file .ua: quella del .txt indica quando il cookie e' stato preso."""
    try:
        ua_file = cookie_file[:-4] + ".ua"
        if os.path.isfile(ua_file) and time.time() - os.path.getmtime(ua_file) > 3600:
            os.utime(ua_file, None)
    except Exception:
        pass


def _cookie_file_expired(path, now):
    """True se il cookie di Cloudflare nel file e' scaduto; senza cf_clearance, se sono scaduti tutti."""
    clearance, others = [], []
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            try:
                expires = int(parts[4])
            except ValueError:
                expires = 0
            # 0 = cookie di sessione, senza scadenza: lo elimina il limite sui giorni
            (clearance if parts[5] == "cf_clearance" else others).append(bool(expires) and expires < now)
    found = clearance or others
    return bool(found) and all(found)


def cleanup_expired_cookies():
    """Elimina i cookie dell'app o di FlareSolverr scaduti o non usati da COOKIE_UNUSED_DAYS giorni.
    La chiama il servizio all'avvio di Kodi e poi ogni 6 ore. Restituisce quanti siti ha tolto."""
    cookies_dir = os.path.join(config.get_data_path(), "cookies")
    if not os.path.isdir(cookies_dir):
        return 0
    now = time.time()
    names = set(f.rsplit(".", 1)[0] for f in os.listdir(cookies_dir) if f.endswith((".txt", ".ua")))
    removed = []
    domains = set()
    for name in names:
        files = [p for p in (os.path.join(cookies_dir, name + ext) for ext in (".txt", ".ua")) if os.path.isfile(p)]
        try:
            txt = os.path.join(cookies_dir, name + ".txt")
            last_use = max(os.path.getmtime(p) for p in files)
            # un .ua senza il suo .txt non serve piu; un'ora di margine se la verifica e' in corso
            orphan = not os.path.isfile(txt) and now - last_use > 3600
            if not (orphan or now - last_use > COOKIE_UNUSED_DAYS * 86400
                    or (os.path.isfile(txt) and _cookie_file_expired(txt, now))):
                continue
            if os.path.isfile(txt):
                with open(txt, "r") as f:
                    domains.update(l.split("\t")[0] for l in f if "\tcf_clearance\t" in l)
            for p in files:
                os.remove(p)
            removed.append(name)
        except Exception as e:
            logger.info("S4Me: cookie di %s non eliminato: %s" % (name, e))

    if domains:
        # stesso cookie nell'archivio generale (cookies.dat): si rilegge, perche il servizio resta acceso
        # e nel frattempo le altre azioni di S4Me possono averlo aggiornato
        try:
            from core import httptools
            httptools.load_cookies()
            for cookie in [c for c in httptools.cj if c.name == "cf_clearance" and c.domain in domains]:
                httptools.cj.clear(cookie.domain, cookie.path, cookie.name)
            httptools.save_cookies()
        except Exception as e:
            logger.info("S4Me: archivio dei cookie non aggiornato: %s" % e)
    if removed:
        logger.info("S4Me: eliminati i cookie vecchi di %d siti: %s" % (len(removed), ", ".join(sorted(removed))))
    return len(removed)


def clear_app_cookies():
    """Chiede a S4Me Assistant di eliminare i cookie del suo browser.
    Senza questo l'app riusa il cookie di Cloudflare ancora valido e la verifica non riparte.

    Returns:
        True se l'app ha risposto, False se non e attiva o non risponde
    """
    if not is_enabled() or get_cf_method() == "flaresolverr":
        return False
    try:
        _http_get(get_base_url() + "/clearCookies", 5)
        logger.info("S4Me: cookie dell'app eliminati")
        return True
    except Exception as e:
        logger.info("S4Me: cookie dell'app non eliminati: %s" % e)
        return False


def clear_all_cookies(all_sites=False):
    """Elimina TUTTI i cookie e gli User-Agent salvati da S4Me Assistant, anche quelli dell'app.
    Da usare quando i cookie salvati sono invalidi e causano problemi.

    Args:
        all_sites: elimina anche tutti gli altri cookie salvati da S4Me (cookies.dat), non solo cf_clearance

    Returns:
        tuple (numero di siti, message)
    """
    global _domain_user_agents
    # si contano i siti, non i cookie: un sito puo averne molti, e S4Me salva piu file per ogni verifica
    sites, verified = set(), set()

    def add(name, check):
        name = _sanitize_domain(name)
        name = name[4:] if name.startswith("www_") else name
        sites.add(name)
        if check:
            verified.add(name)
    
    # 1. Cookie nella cartella privata dell'addon
    cookies_dir = os.path.join(config.get_data_path(), "cookies")
    if os.path.isdir(cookies_dir):
        for filename in os.listdir(cookies_dir):
            try:
                filepath = os.path.join(cookies_dir, filename)
                if os.path.isfile(filepath):
                    os.remove(filepath)
                    add(filename.rsplit(".", 1)[0], filename.endswith(".txt"))
            except Exception:
                pass

    # 2. Cookie e UA nella cartella condivisa
    if os.path.isdir(SHARED_COOKIES_PATH):
        for filename in os.listdir(SHARED_COOKIES_PATH):
            try:
                filepath = os.path.join(SHARED_COOKIES_PATH, filename)
                if os.path.isfile(filepath):
                    os.remove(filepath)
                    add(filename.rsplit(".", 1)[0], filename.endswith(".txt"))
            except Exception:
                pass

    # 3. Cache UA in memoria
    _domain_user_agents.clear()
    
    # 3b. Reset tracking domini caricati
    _cookies_loaded_domains.clear()

    # 4. Rimuovi anche i cookie CF dal jar globale di httptools
    try:
        from core import httptools
        to_remove = []
        for cookie in httptools.cj:
            if all_sites or cookie.name == "cf_clearance":
                to_remove.append(cookie)
        for cookie in to_remove:
            httptools.cj.clear(cookie.domain, cookie.path, cookie.name)
            add(cookie.domain, cookie.name == "cf_clearance")
        if to_remove:
            httptools.save_cookies()
    except Exception:
        pass

    # 5. Cookie del browser dell'app
    app_cleared = clear_app_cookies()
    msg = "Eliminati i cookie di %d %s" % (len(sites), "sito" if len(sites) == 1 else "siti")
    if verified:
        msg += ", %d con verifica" % len(verified)
    if app_cleared:
        msg = msg + ", e quelli dell'app" if sites else "Eliminati i cookie dell'app (in S4Me non ce n'erano)"
    else:
        msg = msg if sites else "Nessun cookie S4Me da eliminare"
        if is_enabled() and get_cf_method() != "flaresolverr":
            msg += "; app non raggiungibile"
    # le pagine scaricate dall'app e i siti senza verifica ripartono da zero insieme ai cookie
    _save_app_pages({})
    try:
        if os.path.isfile(_no_challenge_file()):
            os.remove(_no_challenge_file())
    except Exception:
        pass
    logger.info("S4Me: %s" % msg)
    return len(sites), msg


# ============================================================================
# PAGINE SCARICATE DALL'APP
# ============================================================================
# Alcuni siti, dopo la casella da spuntare, rifiutano a Kodi il cookie appena preso dall'app,
# mentre l'app lo usa senza problemi (visto con toonitalia.xyz da un PC con l'app su un telefono
# Xiaomi, dicembre 2026). In quel caso la pagina la apre l'app e Kodi usa quella.

# per quante ore un sito resta tra quelli da aprire con l'app
APP_PAGES_HOURS = 6
# attesa massima per una pagina aperta dall'app (ms): basta per una casella da spuntare
APP_PAGE_TIMEOUT = 60000
# l'app viene davanti solo se la pagina non si apre entro questo tempo (ms), cioe se compare
# una verifica: di solito con il cookie valido si apre in 3-4 s e l'app resta dietro
APP_PAGE_SHOW_AFTER = 5000


def _app_pages_file():
    return os.path.join(config.get_data_path(), "cookies", "app_pages.json")


def _load_app_pages():
    import json
    try:
        with open(_app_pages_file(), "r") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_app_pages(data):
    import json
    try:
        path = _app_pages_file()
        if not data:
            if os.path.isfile(path):
                os.remove(path)
            return
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            json.dump(data, f)
    except Exception as e:
        logger.info("S4Me: elenco pagine dall'app non salvato: %s" % e)


def use_app_pages(domain):
    """True se per questo sito Kodi viene rifiutato anche con il cookie dell'app
    e le pagine vanno chieste all'app."""
    since = _load_app_pages().get(_bare(domain))
    return bool(since) and time.time() - since < APP_PAGES_HOURS * 3600


def remember_app_pages(domain):
    data = _load_app_pages()
    now = time.time()
    data = dict((d, t) for d, t in data.items() if now - t < APP_PAGES_HOURS * 3600)
    if _bare(domain) not in data:
        logger.info("S4Me: %s rifiuta a Kodi il cookie dell'app, per %d ore le pagine le apre l'app"
                    % (_bare(domain), APP_PAGES_HOURS))
    data[_bare(domain)] = now
    _save_app_pages(data)


# Siti che l'app ha aperto senza nessuna verifica, mentre Kodi ne aveva vista una su un singolo indirizzo:
# per questo tempo non si richiama l'app per quel dominio (salvato su disco: ogni azione di Kodi e' un processo nuovo)
NO_CHALLENGE_MINUTES = 60


def _no_challenge_file():
    return os.path.join(config.get_data_path(), "cookies", "senza_verifica.json")


def _load_no_challenge():
    import json
    try:
        with open(_no_challenge_file(), "r") as f:
            data = json.load(f)
        now = time.time()
        return dict((d, t) for d, t in data.items() if now - t < NO_CHALLENGE_MINUTES * 60) \
            if isinstance(data, dict) else {}
    except Exception:
        return {}


def had_no_challenge(domain):
    return _bare(domain) in _load_no_challenge()


def remember_no_challenge(domain):
    import json
    data = _load_no_challenge()
    data[_bare(domain)] = time.time()
    try:
        path = _no_challenge_file()
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            json.dump(data, f)
    except Exception as e:
        logger.info("S4Me: elenco siti senza verifica non salvato: %s" % e)


def fetch_page_with_app(url):
    """Fa aprire all'app la pagina esatta e ne restituisce il contenuto.

    Returns:
        (html, url finale) oppure None se l'app non c'e o la pagina non si apre
    """
    import json
    if not is_enabled() or get_cf_method() == "flaresolverr":
        return None
    with _app_lock:
        alive = _ensure_server_running()
    if not alive:
        logger.info("S4Me: app non raggiungibile, pagina non scaricata: %s" % url)
        return None
    query = "url=%s&time=%d&showAfter=%d" % (_b64q(url), APP_PAGE_TIMEOUT, APP_PAGE_SHOW_AFTER)
    start = time.time()
    try:
        data = json.loads(_http_get(get_base_url() + "/getSourceByPageFinished?" + query,
                                    APP_PAGE_TIMEOUT / 1000.0 + 15))
    except Exception as e:
        logger.info("S4Me: pagina dall'app non arrivata (%s): %s" % (e, url))
        return None
    html = ""
    final_url = data.get("url") or url
    for src in data.get("htmlSources") or []:
        if src.get("source"):
            html = src["source"]
            final_url = src.get("url") or final_url
            break
    if not data.get("solved") or not html:
        logger.info("S4Me: l'app non ha aperto la pagina (titolo: %s): %s" % (data.get("title", ""), url))
        return None
    logger.info("S4Me: pagina aperta dall'app in %.1f s: %s" % (time.time() - start, url))
    return html, final_url


# ============================================================================
# DNS BLOCK DETECTION
# ============================================================================

def _is_dns_blocked(domain):
    """Verifica se un dominio e bloccato dal DNS del provider.
    Confronta risoluzione DNS di sistema con DNS-over-HTTPS.
    
    Returns:
        True se bloccato (sistema fallisce ma DoH funziona)
    """
    import socket
    
    # Step 1: prova DNS di sistema
    system_ip = None
    try:
        result = socket.getaddrinfo(domain, 443, socket.AF_INET)
        if result:
            system_ip = result[0][4][0]
    except Exception:
        pass
    
    # Se il DNS di sistema funziona, non e bloccato
    if system_ip:
        # Verifica che non sia un IP di blocco noto
        blocked_ips = {"0.0.0.0", "127.0.0.1"}
        if system_ip not in blocked_ips:
            return False
    
    # Step 2: prova DoH (Cloudflare)
    doh_ip = _resolve_doh(domain)
    
    if doh_ip and not system_ip:
        # DoH funziona ma sistema no -> bloccato dal provider
        logger.warning("S4Me DNS: %s bloccato dal provider (sistema FAIL, DoH -> %s)" % (domain, doh_ip))
        return True
    
    if doh_ip and system_ip and system_ip != doh_ip:
        # IP diversi: il provider redirige a pagina di blocco
        logger.warning("S4Me DNS: %s possibile blocco (sistema -> %s, DoH -> %s)" % (domain, system_ip, doh_ip))
        return True
    
    return False


def _resolve_doh(domain):
    """Risolve un dominio via DNS-over-HTTPS (Cloudflare/Google).
    Returns: IP string o None
    """
    try:
        from lib import requests as req
    except ImportError:
        import requests as req
    
    providers = [
        "https://1.0.0.1/dns-query?name=%s&type=A" % domain,
        "https://8.8.4.4/resolve?name=%s&type=A" % domain,
    ]
    
    import re
    ip_pattern = re.compile(r'"data"\s*:\s*"(\d+\.\d+\.\d+\.\d+)"')
    
    for url in providers:
        try:
            resp = req.get(url, headers={"Accept": "application/dns-json"}, timeout=5)
            if resp.status_code == 200:
                match = ip_pattern.search(resp.text)
                if match:
                    return match.group(1)
        except Exception:
            pass
    return None


def _notify_dns_blocked(domain):
    """Mostra una notifica in Kodi quando un dominio e bloccato dal DNS del provider."""
    try:
        import xbmcgui
        dialog = xbmcgui.Dialog()
        dialog.notification(
            "S4Me - DNS bloccato",
            "Necessario il cambio dei DNS per %s" % domain,
            xbmcgui.NOTIFICATION_WARNING,
            8000
        )
    except Exception:
        pass
    logger.warning("S4Me: dominio %s bloccato dal DNS del provider. Necessario cambio DNS." % domain)


# ============================================================================
# DOWNLOAD E INSTALLAZIONE DELL'APK
# ============================================================================

DEFAULT_APK_URL = "https://github.com/aandroide/Assistant/releases/latest/download/S4MeAssistant.apk"
DEFAULT_APK_DIR = "/storage/emulated/0/Download/kodi_apk/"


def _apk_download_dir():
    """Cartella dove salvare l'APK: Download di Android, oppure Download dell'utente su PC."""
    if _is_android():
        folder = DEFAULT_APK_DIR
    else:
        folder = os.path.join(os.path.expanduser("~"), "Downloads")
        if not os.path.isdir(folder):
            folder = os.path.join(config.get_data_path(), "apk")
    if not os.path.isdir(folder):
        try:
            os.makedirs(folder)
        except Exception:
            folder = os.path.join(config.get_data_path(), "apk")
            try:
                os.makedirs(folder)
            except Exception:
                pass
    return folder


# Gestori file conosciuti: nome del pacchetto, nome da mostrare, come si apre direttamente sulla cartella dell'APK
# ("documento": indirizzo dei documenti di Android; "cartella": percorso, con la schermata da aprire; None: non si sa)
FILE_MANAGERS = (
    ("com.alphainventor.filemanager", "File Manager +", "documento"),
    ("com.ghisler.android.TotalCommander", "Total Commander", "cartella"),
    ("com.lonelycatgames.Xplore", "X-plore", None),
    ("com.cxinventor.file.explorer", "Cx Gestore file", None),
    ("pl.solidexplorer2", "Solid Explorer", None),
    ("com.estrongs.android.pop", "ES Gestore file", None),
    ("com.mixplorer", "MiXplorer", None),
    ("me.zhanghai.android.files", "Material Files", None),
    ("com.google.android.apps.nbu.files", "Files di Google", None),
)


def _installed_file_managers():
    """Gestori file installati, tra quelli conosciuti."""
    try:
        import xbmcvfs
        dirs, files = xbmcvfs.listdir("androidapp://sources/apps/")
        apps = set(name.strip("/").split("/")[-1] for name in list(dirs) + list(files))
    except Exception as e:
        logger.error("S4Me: elenco delle app non disponibile: %s" % e)
        return []
    return [fm for fm in FILE_MANAGERS if fm[0] in apps]


def _open_apk_folder(path):
    """Fa scegliere con quale gestore file aprire la cartella dell'APK: Kodi non puo installarlo da solo."""
    from platformcode import platformtools
    managers = _installed_file_managers()
    where = path.replace("/storage/emulated/0/", "")
    if not managers:
        platformtools.dialog_ok("S4Me Assistant", "APK salvato in:\n%s\nAprilo con un gestore file per installarlo." % where)
        return
    choice = platformtools.dialog_select("APK scaricato. Con cosa vuoi aprirlo?", [fm[1] for fm in managers])
    if choice < 0:
        platformtools.dialog_ok("S4Me Assistant", "APK salvato in:\n%s\nPuoi aprirlo quando vuoi dal gestore file." % where)
        return
    package, name, mode = managers[choice]
    import xbmc
    folder = os.path.dirname(where)
    if not path.startswith("/storage/emulated/0/"):
        mode = None
    # La schermata da aprire si puo indicare solo da Kodi 20
    if mode == "cartella" and config.get_platform(True)["num_version"] < 20:
        mode = None
    # Il nome dell'app va sempre indicato: con il nome vuoto Kodi 22 si chiude
    if mode == "documento":
        try:
            from urllib.parse import quote
        except ImportError:
            from urllib import quote
        xbmc.executebuiltin('StartAndroidActivity("%s","android.intent.action.VIEW","resource/folder",'
                            '"content://com.android.externalstorage.documents/document/%s")'
                            % (package, quote("primary:" + folder, safe="")))
    elif mode == "cartella":
        # /sdcard e non /storage: Kodi 22 trasforma gli indirizzi che iniziano con /storage, e l'app non li capirebbe
        xbmc.executebuiltin('StartAndroidActivity("%s","android.intent.action.VIEW","resource/folder",'
                            '"folder:///sdcard/%s","","","","","%s.TotalCommander")' % (package, folder, package))
    else:
        platformtools.dialog_ok("S4Me Assistant", "Si apre %s.\nCerca il file in:\n%s" % (name, where))
        xbmc.executebuiltin('StartAndroidActivity("%s")' % package)


def download_apk():
    """Scarica l'APK dall'indirizzo impostato (o usa un percorso locale) e prova ad avviare l'installazione."""
    from platformcode import platformtools
    try:
        from urllib.request import urlopen, Request
    except ImportError:
        from urllib2 import urlopen, Request

    src = DEFAULT_APK_URL  # indirizzo fisso: un valore salvato in precedenza viene ignorato
    if src.startswith("/"):
        path = src
    else:
        apk_dir = _apk_download_dir()
        path = os.path.join(apk_dir, os.path.basename(urlparse.urlparse(src).path) or "S4MeAssistant.apk")
        progress = platformtools.dialog_progress("S4Me Assistant", "Download in corso")
        try:
            resp = urlopen(Request(src, headers={"User-Agent": "Mozilla/5.0"}), timeout=30)
            total = int(resp.info().get("Content-Length") or 0)
            done = 0
            with open(path, "wb") as f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if total:
                        progress.update(int(done * 100 / total))
                    if progress.iscanceled():
                        raise Exception("annullato")
        except Exception as e:
            progress.close()
            platformtools.dialog_ok("S4Me Assistant", "Download fallito:\n%s" % e)
            return False
        progress.close()

    if not os.path.isfile(path):
        platformtools.dialog_ok("S4Me Assistant", "File non trovato:\n%s" % path)
        return False
    if _is_android():
        _open_apk_folder(path)
    else:
        platformtools.dialog_ok("S4Me Assistant",
                                "Questo non e un dispositivo Android: l'APK e stato solo scaricato in:\n%s\n"
                                "Copialo sul telefono oppure usa il QR code." % path)
    return True


def show_apk_qr():
    """Mostra a schermo il QR code con l'indirizzo di download dell'APK."""
    from platformcode import platformtools
    import xbmc
    src = DEFAULT_APK_URL  # indirizzo fisso: un valore salvato in precedenza viene ignorato
    if not src or src.startswith("/"):
        platformtools.dialog_ok("S4Me Assistant", "Imposta prima l'indirizzo web del file APK.")
        return False
    try:
        from lib import segno
        folder = os.path.join(config.get_data_path(), "apk")
        if not os.path.isdir(folder):
            os.makedirs(folder)
        qr_path = os.path.join(folder, "qr_apk.png")
        segno.make(src, error="m").save(qr_path, scale=10, border=4)
    except Exception as e:
        logger.error("S4Me: QR code non creato: %s" % e)
        platformtools.dialog_ok("S4Me Assistant", "QR code non creato:\n%s" % e)
        return False
    xbmc.executebuiltin('Dialog.Close(addonsettings)')
    try:
        import xbmcgui

        def _solid_png(path, rgb):
            """Crea un PNG 8x8 di un solo colore (serve per sfondo e pulsante)."""
            import zlib, struct
            row = b"\x00" + bytes(bytearray(rgb)) * 8
            raw = row * 8

            def chunk(tag, data):
                c = struct.pack(">I", len(data)) + tag + data
                return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
            png = (b"\x89PNG\r\n\x1a\n"
                   + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
                   + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
            with open(path, "wb") as f:
                f.write(png)

        black = os.path.join(folder, "bg_nero.png")
        gray = os.path.join(folder, "btn_grigio.png")
        blue = os.path.join(folder, "btn_blu.png")
        _solid_png(black, (0, 0, 0))
        _solid_png(gray, (70, 70, 70))
        _solid_png(blue, (30, 110, 200))

        class _QRWindow(xbmcgui.WindowDialog):
            def __init__(self):
                xbmcgui.WindowDialog.__init__(self)
                size = 300
                # la finestra e una griglia 1280x720 che Kodi allarga fino ai bordi dello schermo: sui telefoni, piu
                # larghi del 16:9, il QR verrebbe schiacciato. La larghezza si corregge con le proporzioni vere
                try:
                    ratio = (1280.0 / 720) / (float(xbmcgui.getScreenWidth()) / xbmcgui.getScreenHeight())
                except Exception:
                    ratio = 1.0
                width = int(round(size * ratio))
                x = (1280 - width) // 2
                y = 110
                self.addControl(xbmcgui.ControlImage(0, 0, 1280, 720, black))
                self.addControl(xbmcgui.ControlImage(x, y, width, size, qr_path, aspectRatio=0))
                self.addControl(xbmcgui.ControlLabel(40, y + size + 15, 1200, 35,
                                                     "Scansiona il QR code con il telefono o scarica l'APK manualmente all'indirizzo:",
                                                     alignment=2))
                self.addControl(xbmcgui.ControlLabel(40, y + size + 50, 1200, 35, src,
                                                     textColor="FF6CB4FF", alignment=2))
                self.btn = xbmcgui.ControlButton((1280 - 220) // 2, y + size + 110, 220, 50, "Esci",
                                                 focusTexture=blue, noFocusTexture=gray, alignment=2 | 4)
                self.addControl(self.btn)
                self.setFocus(self.btn)

            def onControl(self, control):
                # si confronta l'id: l'oggetto passato da Kodi non e lo stesso di self.btn
                try:
                    if control.getId() == self.btn.getId():
                        self.close()
                except Exception:
                    self.close()

            def onClick(self, controlId):
                if controlId == self.btn.getId():
                    self.close()

            def onAction(self, action):
                aid = action.getId()
                # indietro, menu precedente, stop: chiudono la finestra
                if aid in (9, 10, 13, 92):
                    self.close()
                # clic del mouse o Invio sul pulsante Esci
                elif aid in (7, 100):
                    try:
                        if self.getFocusId() == self.btn.getId():
                            self.close()
                    except Exception:
                        pass

        win = _QRWindow()
        win.doModal()
        del win
    except Exception as e:
        logger.error("S4Me: finestra QR non disponibile (%s), uso la visualizzazione immagine" % e)
        xbmc.executebuiltin('ShowPicture(%s)' % qr_path)
    return True
