# -*- coding: utf-8 -*-
# --------------------------------------------------------------------------------
# FlareSolverr sullo stesso PC di Kodi: download (solo la prima volta) e avvio automatico
# --------------------------------------------------------------------------------
# Programma pronto (solo a 64 bit x86, non ne esistono altri): Windows e Linux. Su Linux serve anche Xvfb.
# Immagine Docker ufficiale (x86, x64, ARM): Linux su Raspberry e simili, e macOS, se Docker e installato.
# Android e gli altri usano S4Me Assistant o un FlareSolverr su un altro computer.
#
# Il programma parte insieme a Kodi, cosi la ricerca non aspetta il suo avvio, e si chiude con Kodi (start_with_kodi
# e stop_ours, chiamati da service.py). La finestra si vede solo se la si vuole. Si chiude solo quello avviato da
# S4Me: uno aperto a mano, in Docker o su un altro computer non si tocca.
#
# Vale solo quando Kodi e FlareSolverr stanno sullo stesso PC. Con un indirizzo di
# un altro computer (macchina virtuale, NAS) qui non si fa nulla.

import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile

import xbmc
import xbmcgui

from platformcode import config, logger

try:
    from urllib.request import urlopen, Request
    from urllib.parse import urlparse
except ImportError:
    from urllib2 import urlopen, Request
    from urlparse import urlparse

TITLE = "FlareSolverr"
WINDOWS, LINUX, DOCKER = "windows", "linux", "docker"
ASSETS = {WINDOWS: "flaresolverr_windows_x64.zip", LINUX: "flaresolverr_linux_x64.tar.gz"}
DOCKER_IMAGE = "ghcr.io/flaresolverr/flaresolverr:latest"
DOCKER_NAME = "flaresolverr"
RELEASES_LATEST = "https://github.com/FlareSolverr/FlareSolverr/releases/latest"
DIRECT_URL = "https://github.com/FlareSolverr/FlareSolverr/releases/latest/download/"
SIZES = {WINDOWS: "circa 400 MB da scaricare, 850 MB sul disco", LINUX: "circa 250 MB da scaricare, 750 MB sul disco",
         DOCKER: "immagine Docker ufficiale, alcune centinaia di MB"}
NO_XVFB = "Su Linux FlareSolverr ha bisogno di Xvfb.\nInstallalo e riprova (per esempio: sudo apt install xvfb)."
START_TIMEOUT = 90
# dopo un download fallito non si ripropone per questi secondi: basta per finire la ricerca in corso
FAILED_PAUSE = 180
# impostazione "Finestra di FlareSolverr"
WINDOW_ASK, WINDOW_HIDDEN, WINDOW_VISIBLE = "Chiedi", "Nascosta", "Visibile"
# proprieta della finestra Home: durano fino alla chiusura di Kodi, anche tra una ricerca e l'altra
PROP_DECLINED = "s4me_flaresolverr_declined"
PROP_FAILED = "s4me_flaresolverr_failed"
PROP_CHOSEN = "s4me_flaresolverr_chosen"
PROP_PROBLEM = "s4me_flaresolverr_problem"

_lock = threading.Lock()


def _use_app_instead():
    """Chi non vuole FlareSolverr usa S4Me Assistant su un dispositivo o un emulatore Android."""
    from core import s4me_assistant
    current = config.get_setting("s4me_remote_ip", default="127.0.0.1:8787") or "127.0.0.1:8787"
    address = xbmcgui.Dialog().input("Indirizzo mostrato da S4Me Assistant (IP:porta)", str(current))
    if not address:
        return False
    config.set_setting("s4me_remote_ip", address.strip())
    config.set_setting("s4me_cf_method", 0)
    ok, message = s4me_assistant._raw_test_connection()
    logger.info("S4Me: su questo PC si usa l'app, indirizzo %s, risponde: %s" % (address.strip(), ok))
    if ok:
        _notify("Uso S4Me Assistant su %s" % address.strip())
    else:
        xbmcgui.Dialog().ok("S4Me Assistant", "L'app non risponde su %s.\nAprila sul dispositivo e controlla "
                                              "l'indirizzo nelle impostazioni di S4Me." % address.strip())
    return True


def _system(name):
    return bool(xbmc.getCondVisibility("system.platform.%s" % name))


def _find(program):
    # Kodi su macOS non eredita il PATH del terminale
    places = os.environ.get("PATH", "").split(os.pathsep) + ["/usr/bin", "/usr/local/bin", "/opt/homebrew/bin",
                                                             "/storage/.kodi/addons/service.system.docker/bin"]
    if _system("windows"):
        program += ".exe"
        places.append(os.path.join(os.environ.get("ProgramFiles", "C:\\Program Files"), "Docker", "Docker", "resources", "bin"))
    for folder in places:
        path = os.path.join(folder, program)
        if folder and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _linux_x64():
    # Kodi a 32 bit su un sistema a 64 bit: probabilmente mancano le librerie, il programma non partirebbe
    return _system("linux") and not _system("android") and platform.machine().lower() in ("amd64", "x86_64") \
        and sys.maxsize > 2 ** 32


def _no_window():
    # su Windows un comando da riga di comando aprirebbe per un attimo una finestra nera
    return {"creationflags": 0x08000000} if _system("windows") else {}


def _docker(*args, **kwargs):
    """Esegue un comando docker. Ritorna (riuscito, testo)."""
    try:
        p = subprocess.Popen([_find("docker")] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             **_no_window())
        timer = threading.Timer(kwargs.get("timeout", 10), p.kill)
        timer.start()
        try:
            out = p.communicate()[0].decode("utf-8", "replace").strip()
        finally:
            timer.cancel()
        return p.returncode == 0, out
    except Exception as e:
        return False, str(e)


_kind_state = None


def kind():
    """Come si puo avere FlareSolverr su questo dispositivo: WINDOWS, LINUX, DOCKER, oppure None."""
    global _kind_state
    if _kind_state is None:
        found = ""
        if _system("windows"):
            if platform.machine().lower() in ("amd64", "x86_64"):
                found = WINDOWS
        elif _system("android"):
            pass
        elif _linux_x64() and _find("Xvfb"):
            found = LINUX
        elif (_system("linux") or _system("osx")) and _find("docker") and _docker("version")[0]:
            found = DOCKER  # risponde anche il servizio, non solo il comando
        _kind_state = found
    return _kind_state or None


def uses_folder():
    """True se il programma si scarica in una cartella: solo allora serve la riga nelle impostazioni."""
    return kind() in (WINDOWS, LINUX) or (kind() is None and _linux_x64())


def sync_settings():
    """Le righe di FlareSolverr su questo PC si vedono sempre, tranne dove il programma non puo girare (Android, ARM).
    Predefinito cancella sia questo segno sia la cartella: il servizio li controlla all'avvio e a ogni modifica.
    Aggiorna anche la riga Installa / Rimuovi. Ritorna True se FlareSolverr c'era e non c'e piu."""
    hidden = not uses_folder()
    if bool(config.get_setting("s4me_flaresolverr_hidden")) != hidden:
        config.set_setting("s4me_flaresolverr_hidden", hidden)
    if not hidden and not config.get_setting("s4me_flaresolverr_dir"):
        # cartella predefinita: cosi il percorso si vede nella riga delle impostazioni
        config.set_setting("s4me_flaresolverr_dir", config.get_data_path().rstrip("\\/"))
    before, now = bool(config.get_setting("s4me_flaresolverr_installed")), bool(exe_path())
    if before != now:
        config.set_setting("s4me_flaresolverr_installed", now)
    if not now:
        _show_version("")
    return before and not now


def _show_version(version):
    """Versione installata, a destra della riga "Controlla aggiornamenti di FlareSolverr" ('' la toglie)."""
    version = str(version or "").lstrip("vV")
    if (config.get_setting("s4me_flaresolverr_update") or "") != version:
        config.set_setting("s4me_flaresolverr_update", version)


def _supported():
    return kind() is not None


def _chosen_dir():
    """Cartella scelta dall'utente nelle impostazioni, altrimenti quella dei dati dell'addon."""
    chosen = (config.get_setting("s4me_flaresolverr_dir", default="") or "").strip()
    if chosen:
        try:
            import xbmcvfs
            chosen = xbmcvfs.translatePath(chosen)
        except Exception:
            pass
    return chosen or config.get_data_path()


def _base_dir():
    """Cartella in cui si scarica: FlareSolverr dentro quella scelta, o quella scelta se si chiama gia cosi."""
    chosen = _chosen_dir()
    if os.path.basename(os.path.normpath(chosen)).lower() == "flaresolverr":
        return chosen
    return os.path.join(chosen, "FlareSolverr")


def _nearest_dir(path):
    """La cartella, o la prima esistente risalendo. None se manca anche il disco (per esempio una chiavetta tolta)."""
    path = os.path.normpath(path)
    while not os.path.isdir(path):
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent
    return path


def _set_dir(path):
    """Salva la cartella. La modifica arriva anche al servizio: il segno gli dice che qui ci pensa gia il chiamante."""
    if os.path.normpath(path) != os.path.normpath(config.get_setting("s4me_flaresolverr_dir", default="") or "."):
        xbmcgui.Window(10000).setProperty(PROP_CHOSEN, os.path.normpath(path))
    config.set_setting("s4me_flaresolverr_dir", path.rstrip("\\/") if len(path) > 3 else path)


def choose_folder():
    """Fa scegliere dove salvare ed eseguire FlareSolverr. Ritorna False se l'utente annulla."""
    # la cartella salvata puo non esistere piu: si parte da una che esiste
    path = xbmcgui.Dialog().browse(3, "Dove si trova FlareSolverr, o dove scaricarlo", "files", "", False, True,
                                   _nearest_dir(_chosen_dir()) or config.get_data_path())
    if not path:
        return False
    _set_dir(path)
    logger.info("S4Me: FlareSolverr, cartella scelta: %s" % path)
    return True


def _exe_name():
    return "flaresolverr.exe" if kind() == WINDOWS else "flaresolverr"


def exe_path():
    """Percorso del programma, oppure None. Va bene anche una copia scaricata a mano: si guarda nella cartella
    scelta e in quelle con i nomi dell'archivio ufficiale (flaresolverr, flaresolverr_windows_x64)."""
    if kind() not in (WINDOWS, LINUX):
        return None
    chosen = _chosen_dir()
    for first in ("", "FlareSolverr", "flaresolverr", ASSETS[kind()].split(".")[0]):
        for second in ("", "flaresolverr"):
            folder = os.path.join(chosen, first, second)
            # senza le sue cartelle il programma non parte: una copia rimasta a meta vale come mancante
            if os.path.isfile(os.path.join(folder, _exe_name())) and \
                    any(os.path.isdir(os.path.join(folder, name)) for name in ("_internal", "chrome")):
                return os.path.normpath(os.path.join(folder, _exe_name()))
    return None


def container():
    """Nome del contenitore Docker di FlareSolverr gia creato su questo computer, oppure None."""
    if kind() is None or not _find("docker"):
        return None
    ok, out = _docker("ps", "-a", "--format", "{{.Names}}|{{.Image}}")
    if not ok:
        return None
    found = [line.strip().split("|", 1) for line in out.splitlines() if "|" in line]
    for name, image in found:
        if name == DOCKER_NAME:
            return name
    for name, image in found:
        if "flaresolverr" in image.lower():
            return name
    return None


def is_installed():
    return bool(exe_path() or container())


def _default_dir():
    return os.path.normpath(_chosen_dir()) == os.path.normpath(config.get_data_path())


def is_ready(url):
    """True se FlareSolverr risponde, o se e su questo PC e basta avviarlo. Usato dal metodo Automatico."""
    if _is_running(url, 2):
        return True
    return _supported() and _is_this_pc(urlparse(url).hostname) and is_installed()


def _root_url(url):
    return url[:-3] if url.endswith("/v1") else url


def _is_running(url, timeout=3):
    try:
        data = urlopen(Request(_root_url(url), headers={"Connection": "close"}), timeout=timeout).read()
        return "FlareSolverr" in data.decode("utf-8", "replace")
    except Exception:
        return False


def _is_this_pc(host):
    if host in ("127.0.0.1", "localhost"):
        return True
    try:
        from core import ipv4proxy
        return host == ipv4proxy.lan_ip()
    except Exception:
        return False


def _notify(message, ms=5000):
    xbmcgui.Dialog().notification(TITLE, message, xbmcgui.NOTIFICATION_INFO, ms, False)


def files_to_allow():
    """I file da consentire nell'antivirus, oppure None se FlareSolverr non e un programma di questo PC."""
    exe = exe_path()
    if not exe:
        return None
    folder = os.path.dirname(exe)
    chrome = os.path.join(folder, "_internal", "chrome", "chrome.exe" if kind() == WINDOWS else "chrome")
    return [exe, chrome]


def show_problem(what, wait=True):
    """Spiega perche FlareSolverr non va, una volta per ogni apertura di Kodi. La finestra resta finche non la si
    chiude; con wait=False (ricerca in corso) si chiude da sola dopo 30 secondi per non fermare la ricerca."""
    window = xbmcgui.Window(10000)
    if window.getProperty(PROP_PROBLEM) == what:
        return
    window.setProperty(PROP_PROBLEM, what)
    files = files_to_allow()
    text = "%s\nSpesso lo blocca un antivirus o un firewall, anche senza avvisare." % what
    if files:
        text += " Consenti questi file:\n%s" % "\n".join(files)
    logger.error("S4Me: FlareSolverr, %s" % text.replace("\n", " "))
    if wait:
        xbmcgui.Dialog().textviewer(TITLE, text)
    else:
        xbmcgui.Dialog().yesno(TITLE, text, nolabel="Chiudi", yeslabel="OK", autoclose=30000)


def _release():
    """Indirizzo dell'ultima versione, dal link diretto di GitHub (niente API, quindi nessun limite di richieste).
    Senza API non c'e lo sha256 ufficiale: restano il collegamento https e il controllo della dimensione."""
    return DIRECT_URL + ASSETS[kind()], ""


def _download_docker():
    """Scarica l'immagine ufficiale. Il contenitore lo crea _start la prima volta."""
    progress = xbmcgui.DialogProgress()
    progress.create(TITLE, "Scarico l'immagine Docker, possono servire alcuni minuti...")
    try:
        result = {}
        worker = threading.Thread(target=lambda: result.update(r=_docker("pull", DOCKER_IMAGE, timeout=1800)))
        worker.daemon = True
        worker.start()
        monitor = xbmc.Monitor()
        while worker.is_alive():
            if progress.iscanceled() or monitor.waitForAbort(0.5):
                return False
        ok, out = result.get("r", (False, ""))
        if not ok:
            logger.error("S4Me: FlareSolverr, docker pull fallito: %s" % out[-300:])
            xbmcgui.Dialog().ok(TITLE, "Download non riuscito: %s" % out[-200:])
        return ok
    finally:
        progress.close()


def _extract(archive, folder):
    if archive.endswith(".zip.part"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(folder)
        return
    with tarfile.open(archive, "r:gz") as t:
        if hasattr(tarfile, "data_filter"):
            t.extractall(folder, filter="data")
        else:
            root = os.path.realpath(folder) + os.sep
            for member in t.getmembers():
                if not os.path.realpath(os.path.join(folder, member.name)).startswith(root):
                    raise IOError("percorso non valido nell'archivio")
            t.extractall(folder)


def _install(source, target):
    """Mette i file nella cartella sostituendo solo quelli con lo stesso nome: il resto della cartella non si tocca.
    Se qualcosa va storto (per esempio il programma e aperto) rimette tutto come prima."""
    done = []
    try:
        for name in os.listdir(source):
            path, old = os.path.join(target, name), os.path.join(target, name + ".s4me_old")
            if os.path.isdir(old):
                shutil.rmtree(old)
            elif os.path.exists(old):
                os.remove(old)
            had = os.path.exists(path)
            if had:
                os.rename(path, old)
            done.append((path, old, had))
            os.rename(os.path.join(source, name), path)
    except Exception:
        for path, old, had in reversed(done):
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            elif os.path.exists(path):
                os.remove(path)
            if had:
                os.rename(old, path)
        raise
    for path, old, had in done:
        if os.path.isdir(old):
            shutil.rmtree(old, ignore_errors=True)
        elif had:
            try:
                os.remove(old)
            except Exception:
                pass


def download():
    """Scarica e scompatta l'ultima versione. Ritorna True se l'eseguibile e pronto."""
    import hashlib
    if kind() == DOCKER:
        return _download_docker()
    # se c'e gia si aggiorna quello, dovunque sia
    base = os.path.dirname(exe_path() or "") or _base_dir()
    part = os.path.join(base, ASSETS[kind()] + ".part")
    new_dir = os.path.join(base, "nuovo")
    progress = xbmcgui.DialogProgress()
    progress.create(TITLE, "Collegamento a GitHub...")
    try:
        if not os.path.isdir(base):
            os.makedirs(base)
        url, sha = _release()
        response = urlopen(Request(url, headers={"User-Agent": "S4Me"}), timeout=30)
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        digest = hashlib.sha256()
        with open(part, "wb") as f:
            while True:
                chunk = response.read(262144)
                if not chunk:
                    break
                f.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress.iscanceled():
                    return False
                if total:
                    progress.update(int(done * 90 / total),
                                    "Download %d di %d MB" % (done // 1048576, total // 1048576))
        if total and done != total:
            raise IOError("download incompleto")
        if sha and digest.hexdigest() != sha:
            raise IOError("il file scaricato non corrisponde a quello ufficiale")

        progress.update(90, "Estrazione in corso, attendere...")
        shutil.rmtree(new_dir, ignore_errors=True)
        _extract(part, new_dir)
        source = os.path.join(new_dir, "flaresolverr")
        if not os.path.isfile(os.path.join(source, _exe_name())):
            raise IOError("%s non trovato nell'archivio" % _exe_name())
        if kind() == LINUX:
            os.chmod(os.path.join(source, _exe_name()), 0o755)
            if not os.access(os.path.join(source, _exe_name()), os.X_OK):
                raise IOError("in questa cartella non si possono eseguire programmi, scegline un'altra")
        stop_ours()
        _install(source, base)
        logger.info("S4Me: FlareSolverr installato in %s" % base)
        sync_settings()
        return True
    except Exception as e:
        logger.error("S4Me: FlareSolverr, download fallito: %s" % e)
        xbmcgui.Dialog().ok(TITLE, "Download non riuscito: %s" % e)
        return False
    finally:
        progress.close()
        shutil.rmtree(new_dir, ignore_errors=True)
        try:
            os.remove(part)
        except Exception:
            pass


def _start_docker(parsed):
    local = parsed.hostname in ("127.0.0.1", "localhost")
    name = container()
    if name:
        logger.info("S4Me: FlareSolverr, avvio il contenitore Docker %s" % name)
        ok, out = _docker("start", name, timeout=30)
    else:
        # in locale la porta si apre solo per questo computer
        ok, out = _docker("run", "-d", "--name", DOCKER_NAME, "-e", "LOG_LEVEL=info", "-p",
                          "%s%d:8191" % ("127.0.0.1:" if local else "", parsed.port or 8191), DOCKER_IMAGE, timeout=60)
    if not ok:
        logger.error("S4Me: FlareSolverr, contenitore non avviato: %s" % out[-300:])
    return ok


def _show_window():
    """Con o senza finestra: lo chiede una volta sola, poi vale la risposta (si cambia nelle impostazioni)."""
    choice = config.get_setting("s4me_flaresolverr_window", default=WINDOW_ASK)
    if choice in (WINDOW_HIDDEN, WINDOW_VISIBLE):
        return choice == WINDOW_VISIBLE
    # due scelte, sempre salvate: chiudere la finestra o non rispondere entro 20 secondi vale "Nascosta"
    visible = xbmcgui.Dialog().yesno(
        TITLE, "FlareSolverr sta per essere avviato.\n"
               "Visibile: la finestra di FlareSolverr resta aperta sul desktop.\n"
               "Nascosta: FlareSolverr funziona in background.\n"
               "Modificabile nelle impostazioni di S4Me, sezione S4Me Assistant.",
        nolabel="Nascosta", yeslabel="Visibile", autoclose=20000)
    config.set_setting("s4me_flaresolverr_window", WINDOW_VISIBLE if visible else WINDOW_HIDDEN)
    return bool(visible)


def _pid_file():
    return os.path.join(config.get_data_path(), "flaresolverr_avviato.json")


def _remember(pid, exe):
    """Segna il programma avviato da S4Me: il file vale anche dopo un riavvio di Kodi."""
    try:
        with open(_pid_file(), "w") as f:
            json.dump({"pid": pid, "exe": exe}, f)
    except Exception as e:
        logger.error("S4Me: FlareSolverr, pid non salvato: %s" % e)


def _process_exe(pid):
    """Percorso del programma con quel pid, oppure None: il numero puo essere passato a un altro programma."""
    if not _system("windows"):
        try:
            return os.readlink("/proc/%d/exe" % pid)
        except Exception:
            return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                  ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(1024)
        name = ctypes.create_unicode_buffer(size.value)
        return name.value if kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)) else None
    finally:
        kernel.CloseHandle(handle)


def _started():
    """Quello che _remember ha salvato: (pid, programma), oppure (None, None)."""
    try:
        with open(_pid_file()) as f:
            data = json.load(f)
        return int(data["pid"]), data["exe"]
    except Exception:
        return None, None


def _same(path):
    return os.path.normcase(os.path.realpath(path))


def _our_pid():
    """Pid del FlareSolverr avviato da S4Me, se e ancora aperto."""
    pid, exe = _started()
    running = _process_exe(pid) if pid else None
    return pid if running and _same(running) == _same(exe) else None


def _processes():
    """Elenco (pid, pid di chi lo ha aperto, nome) dei programmi aperti."""
    found = []
    if not _system("windows"):
        for name in os.listdir("/proc") if os.path.isdir("/proc") else []:
            if name.isdigit():
                found.append((int(name), 0, ""))
        return found
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("pid", wintypes.DWORD),
                    ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                    ("name", wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot in (None, ctypes.c_void_p(-1).value):
        return found
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found.append((entry.pid, entry.parent, entry.name.lower()))
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return found


def _orphans(exe, old_pid=None, detached=False):
    """Pid dei browser rimasti senza il loro FlareSolverr. Se quel FlareSolverr e aperto li sta usando: nessuno.
    Con detached si cercano invece quelli staccati da un FlareSolverr aperto: capita che Chromium si riapra da solo
    con un altro processo, e FlareSolverr chiude solo il primo. Da usare quando nessun sito lo sta usando."""
    folder = os.path.dirname(_same(exe))
    inside = tuple(os.path.join(folder, name) + os.sep for name in ("_internal", "chrome"))
    found, parents, running = [], {}, set()
    for pid, parent, name in _processes():
        parents[pid] = parent
        if name and "chrome" not in name and name != _exe_name():
            continue
        path = _process_exe(pid)
        path = _same(path) if path else ""
        if path == _same(exe):
            running.add(pid)
        elif path.startswith(inside) or (old_pid and parent == old_pid and "chromedriver" in name):
            found.append(pid)
    if not running:
        return found
    if not detached or not _system("windows"):
        return []

    def belongs(pid):
        for step in range(20):
            if pid in running:
                return True
            pid = parents.get(pid)
            if not pid:
                return False
        return True
    return [pid for pid in found if not belongs(pid)]


def close_detached():
    """Nessun sito sta usando FlareSolverr: se S4Me lo ha avviato, chiude i browser che si e lasciato dietro."""
    if _our_pid():
        _close_orphans(_started()[1], detached=True)


def _close_orphans(exe, old_pid=None, detached=False):
    """Se FlareSolverr viene terminato da solo (un altro programma, la X della finestra) il suo browser resta aperto.
    Chiude solo i programmi dentro la cartella di FlareSolverr, e il chromedriver aperto da quello terminato."""
    try:
        for attempt in range(5):
            left = _orphans(exe, old_pid, detached)
            if not left:
                return
            if _system("windows"):
                command = ["taskkill", "/F"]
                for pid in left:
                    command += ["/PID", str(pid)]
                subprocess.call(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                **_no_window())
            else:
                import signal
                for pid in left:
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except OSError:
                        pass  # si e chiuso da solo
            logger.info("S4Me: FlareSolverr, chiusi %d processi del browser rimasti aperti" % len(left))
            time.sleep(0.3)  # mentre si chiude il browser puo aprire un altro processo: si ricontrolla
    except Exception as e:
        logger.error("S4Me: FlareSolverr, pulizia del browser non riuscita: %s" % e)


def started_by_us():
    return _our_pid() is not None


def stop_ours():
    """Chiude FlareSolverr, e il browser che ha aperto, solo se lo ha avviato S4Me."""
    if not os.path.isfile(_pid_file()):
        return
    old_pid, exe = _started()
    try:
        pid = _our_pid()
        if pid:
            if _system("windows"):
                subprocess.call(["taskkill", "/PID", str(pid), "/T", "/F"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **_no_window())
            else:
                import signal
                os.killpg(pid, signal.SIGTERM)
            limit = time.time() + 3
            while _process_exe(pid) and time.time() < limit:
                time.sleep(0.1)
            logger.info("S4Me: FlareSolverr chiuso")
    except Exception as e:
        logger.error("S4Me: FlareSolverr, chiusura non riuscita: %s" % e)
    if exe:
        _close_orphans(exe, old_pid)
    try:
        os.remove(_pid_file())
    except Exception:
        pass


def _update_file():
    return os.path.join(config.get_data_path(), "flaresolverr_update.json")


def _update_state():
    try:
        with open(_update_file()) as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_update_state(data):
    try:
        with open(_update_file(), "w") as f:
            json.dump(data, f)
    except Exception as e:
        logger.info("S4Me: FlareSolverr, controllo aggiornamenti non salvato: %s" % e)


def _version_tuple(text):
    try:
        return tuple(int(x) for x in str(text).lstrip("vV").split("."))
    except ValueError:
        return ()


def _running_version(url):
    """Versione di FlareSolverr in esecuzione (la dice la sua pagina principale), '' se non si legge."""
    try:
        data = urlopen(Request(_root_url(url), headers={"Connection": "close"}), timeout=5).read()
        return str(json.loads(data.decode("utf-8", "replace")).get("version") or "")
    except Exception:
        return ""


def _latest_tag():
    """Ultima versione, letta dal reindirizzamento di github.com/.../releases/latest verso .../tag/vX.Y.Z:
    e una pagina normale, non l'API di GitHub, quindi non consuma il suo limite di richieste."""
    try:
        final = urlopen(Request(RELEASES_LATEST, headers={"User-Agent": "S4Me"}), timeout=15).geturl()
        tag = final.rstrip("/").rsplit("/", 1)[-1]
        return tag if _version_tuple(tag) else ""
    except Exception as e:
        logger.info("S4Me: FlareSolverr, versione piu recente non letta: %s" % e)
        return ""


def check_update(url):
    """All'apertura di Kodi: se su GitHub c'e una versione piu nuova di quella
    installata chiede se aggiornarla. Solo per il programma scaricato da S4Me (non Docker). 'Non ora' ricorda la
    versione, cosi non si richiede finche non ne esce un'altra."""
    if kind() == DOCKER or not exe_path() or xbmc.Player().isPlaying():
        return
    state = _update_state()
    installed, latest = _running_version(url), _latest_tag()
    if not _version_tuple(installed) or not _version_tuple(latest):
        return
    logger.info("S4Me: FlareSolverr installato %s, ultima versione %s" % (installed, latest))
    if _version_tuple(latest) <= _version_tuple(installed) or state.get("declined") == latest:
        return
    # senza risposta entro 30 secondi vale "No"
    if xbmcgui.Dialog().yesno(TITLE, "Esiste FlareSolverr %s (hai la %s).\nLo aggiorno adesso? %s"
                              % (latest.lstrip("vV"), installed, SIZES[kind()]),
                              nolabel="Non ora", yeslabel="Aggiorna", autoclose=30000):
        if download():
            _ready()
    else:
        state["declined"] = latest
        _save_update_state(state)


def start_with_kodi(lost=False):
    """All'apertura di Kodi: avvia FlareSolverr se e scelto nelle impostazioni ed e gia su questo PC.
    Qui non si propone di scaricarlo: lo fa ensure_running quando un sito lo richiede.
    lost: era installato ed e sparito, per esempio cancellato a mano o su un disco scollegato."""
    try:
        from core import s4me_assistant
        url = s4me_assistant.get_flaresolverr_url()
        if not _supported() or not s4me_assistant.is_enabled() or s4me_assistant.get_cf_method() == "app" \
                or not _is_this_pc(urlparse(url).hostname):
            return
        with _lock:
            if _is_running(url):
                pass
            elif is_installed():
                _start(url, quiet=True)
            elif lost:
                logger.info("S4Me: FlareSolverr non trovato in %s" % _chosen_dir())
                _notify("Non si trova più in %s. Puoi reinstallarlo dalle impostazioni di S4Me" % _chosen_dir(), 10000)
        check_update(url)
    except Exception:
        import traceback
        logger.error(traceback.format_exc())


def _start(url, quiet=False):
    """Avvia FlareSolverr (su Windows con o senza finestra) e aspetta che risponda."""
    parsed = urlparse(url)
    exe = exe_path()
    if not exe:
        if not _start_docker(parsed):
            _notify("Il contenitore Docker non si avvia", 8000)
            return False
        return _wait_ready(url, None, "docker logs", quiet)
    log_file = os.path.join(config.get_data_path(), "flaresolverr.log")
    # _our_pid: lo sta gia avviando il servizio insieme a Kodi, basta aspettare
    visible = not _our_pid() and kind() == WINDOWS and _show_window()
    if _our_pid():
        return _wait_ready(url, None, log_file, quiet)
    _close_orphans(exe, _started()[0])
    env = dict(os.environ)
    # Con il PC in italiano FlareSolverr non riconosce la challenge: serve LANG con il trattino
    env["LANG"] = "en-US"
    env["PORT"] = str(parsed.port or 8191)
    # in locale non apre porte verso la rete (e Windows non chiede il permesso del firewall)
    env["HOST"] = "127.0.0.1" if parsed.hostname in ("127.0.0.1", "localhost") else "0.0.0.0"
    env["LOG_FILE"] = log_file
    env = dict((str(k), str(v)) for k, v in env.items())

    try:
        if kind() == WINDOWS:
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            # 0 = nascosta, 7 = ridotta a icona senza togliere il primo piano a Kodi
            startupinfo.wShowWindow = 7 if visible else 0
            process = subprocess.Popen([exe], cwd=os.path.dirname(exe), env=env, startupinfo=startupinfo,
                                       creationflags=0x00000010)  # CREATE_NEW_CONSOLE
        else:
            # le librerie e il Python di Kodi non devono finire nel programma
            for name in ("LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONHOME", "PYTHONPATH"):
                env.pop(name, None)
            with open(os.devnull, "r+b") as nothing:
                process = subprocess.Popen([exe], cwd=os.path.dirname(exe), env=env, stdin=nothing, stdout=nothing,
                                           stderr=nothing, close_fds=True, preexec_fn=os.setsid)
    except Exception as e:
        logger.error("S4Me: FlareSolverr, avvio fallito: %s" % e)
        show_problem("FlareSolverr non si avvia: %s" % e, quiet)
        return False
    _remember(process.pid, exe)
    return _wait_ready(url, process, env["LOG_FILE"], quiet)


def _wait_ready(url, process, log_file, quiet=False):
    if not quiet:
        _notify("Avvio in corso...")
    monitor = xbmc.Monitor()
    limit = time.time() + START_TIMEOUT
    while time.time() < limit:
        if _is_running(url, 2):
            logger.info("S4Me: FlareSolverr avviato")
            if exe_path():
                _show_version(_running_version(url))
            return True
        if (process and process.poll() is not None) or monitor.waitForAbort(1):
            break
    if monitor.abortRequested():
        return False
    logger.error("S4Me: FlareSolverr non risponde dopo l'avvio (log: %s)" % log_file)
    if exe_path():
        show_problem("FlareSolverr si è chiuso subito dopo l'avvio." if process and process.poll() is not None
                     else "FlareSolverr è partito ma non risponde.", quiet)
    else:
        _notify("Il contenitore Docker non risponde", 8000)
    return False


def ensure_running(url):
    """
    Da chiamare prima di usare FlareSolverr. Se e sullo stesso PC e spento lo avvia;
    se non e mai stato scaricato chiede il permesso di scaricarlo.
    Non blocca nulla negli altri casi (altro computer, altro sistema).
    """
    if not _supported() or not _is_this_pc(urlparse(url).hostname):
        return
    with _lock:
        if _is_running(url):
            return
        if not is_installed():
            window = xbmcgui.Window(10000)
            if window.getProperty(PROP_DECLINED):
                logger.info("S4Me: FlareSolverr non scaricato, rifiutato in questa sessione di Kodi")
                return
            if time.time() - float(window.getProperty(PROP_FAILED) or 0) < FAILED_PAUSE:
                logger.info("S4Me: FlareSolverr, download appena fallito, non lo ripropongo subito")
                return
            logger.info("S4Me: FlareSolverr non scaricato, chiedo il permesso")
            # senza risposta entro 30 secondi vale "No": la ricerca non resta in attesa
            lost = "" if kind() == DOCKER or _default_dir() else "FlareSolverr non si trova in %s.\n" % _chosen_dir()
            choice = xbmcgui.Dialog().yesnocustom(
                "Verifica Cloudflare",
                lost + "Alcuni siti chiedono una verifica. Puoi usare FlareSolverr su questo PC (%s; se lo hai gia, scegli la "
                "sua cartella) oppure l'app S4Me Assistant su un dispositivo Android." % SIZES[kind()],
                customlabel="Usa l'app", nolabel="Non ora", yeslabel="FlareSolverr", autoclose=30000)
            if choice == 2 and _use_app_instead():
                return
            if choice != 1 or not (kind() == DOCKER or choose_folder()):
                logger.info("S4Me: FlareSolverr, scaricamento rifiutato")
                window.setProperty(PROP_DECLINED, "1")
                return
            if not (exe_path() or download()):
                window.setProperty(PROP_FAILED, str(time.time()))
                return
        _start(url)


def _forget():
    """L'utente ha scelto di nuovo: i rifiuti e gli errori di prima non valgono piu."""
    window = xbmcgui.Window(10000)
    for name in (PROP_DECLINED, PROP_FAILED, PROP_PROBLEM):
        window.clearProperty(name)


def download_from_settings():
    """Riga "Installa FlareSolverr". Funziona qualunque cartella sia salvata, anche se non esiste piu."""
    if not _supported():
        xbmcgui.Dialog().ok(TITLE, NO_XVFB if _linux_x64() else
                            "Il download è per Windows e Linux a 64 bit. Su Raspberry, altri ARM e Mac serve Docker.\n"
                            "Su Android usa S4Me Assistant oppure l'indirizzo di un FlareSolverr "
                            "su un altro computer.")
        return
    _forget()
    if kind() == DOCKER:
        if xbmcgui.Dialog().yesno(TITLE, "Scarico l'immagine Docker (%s)?" % SIZES[DOCKER]) and download():
            _ready()
        return
    before = exe_path()
    if before:
        text = "FlareSolverr è in %s.\nLo scarico di nuovo nella stessa cartella?" % os.path.dirname(before)
    else:
        # testo corto: con un percorso lungo il messaggio non entra nella finestra e scorre
        if _nearest_dir(_chosen_dir()):
            text = "Scarico FlareSolverr in %s?" % _base_dir()
        else:
            text = "Il disco di %s non c'è.\nScarico FlareSolverr nella cartella di S4Me?" % _chosen_dir()
    # 1 = scarica, 2 = altra cartella
    choice = xbmcgui.Dialog().yesnocustom(TITLE, "%s\nServono %s." % (text, SIZES[kind()]), customlabel="Altra cartella",
                                          nolabel="Annulla", yeslabel="Scarica")
    if choice == 2:
        if not choose_folder():
            return
        if exe_path() and exe_path() != before:
            _found()
            return
    elif choice != 1:
        return
    elif not _nearest_dir(_chosen_dir()):
        _set_dir(config.get_data_path())
    if download():
        _ready()


def _remove(folder):
    """Elimina solo i file di FlareSolverr; le cartelle se ne vanno solo se restano vuote. Alza un errore, senza aver
    toccato niente, se il programma e aperto."""
    exe, internal = os.path.join(folder, _exe_name()), os.path.join(folder, "_internal")
    old = internal + ".s4me_old"
    shutil.rmtree(old, ignore_errors=True)
    limit = time.time() + 15
    while True:
        try:
            os.rename(internal, old)  # con il programma aperto non riesce
            try:
                os.remove(exe)
            except Exception:
                os.rename(old, internal)
                raise
            break
        except Exception:
            if time.time() > limit:
                raise
            time.sleep(0.5)  # appena chiuso: il sistema sta ancora liberando i file
    shutil.rmtree(old, ignore_errors=True)
    log = os.path.join(folder, "flaresolverr.log")
    if os.path.isfile(log):
        os.remove(log)
    while os.path.basename(folder).lower() in ("flaresolverr", ASSETS[kind()].split(".")[0]) and not os.listdir(folder):
        os.rmdir(folder)
        folder = os.path.dirname(folder)


def update_from_settings():
    """Riga "Controlla aggiornamenti di FlareSolverr". L'ultima versione si legge dalla pagina releases/latest di
    GitHub (vedi _latest_tag), non dall'API: nessun limite di richieste."""
    from core import s4me_assistant
    url = s4me_assistant.get_flaresolverr_url()
    if kind() == DOCKER or not exe_path():
        xbmcgui.Dialog().ok(TITLE, "Il controllo vale per FlareSolverr scaricato da S4Me su questo PC.")
        return
    _forget()
    _notify("Controllo degli aggiornamenti...")
    installed = _running_version(url)
    if not installed:
        # spento: la versione la dice solo FlareSolverr acceso
        with _lock:
            if not _is_running(url):
                _start(url, quiet=True)
        installed = _running_version(url)
    if not _version_tuple(installed):
        xbmcgui.Dialog().ok(TITLE, "FlareSolverr non risponde: non so quale versione hai.")
        return
    _show_version(installed)
    latest = _latest_tag()
    if not _version_tuple(latest):
        xbmcgui.Dialog().ok(TITLE, "Non riesco a leggere l'ultima versione da GitHub. Riprova più tardi.\nHai la %s."
                            % installed)
        return
    logger.info("S4Me: FlareSolverr installato %s, ultima versione %s" % (installed, latest))
    if _version_tuple(latest) <= _version_tuple(installed):
        xbmcgui.Dialog().ok(TITLE, "Hai già l'ultima versione (%s)." % installed)
        return
    if xbmcgui.Dialog().yesno(TITLE, "Esiste FlareSolverr %s (hai la %s).\nLo aggiorno adesso? %s"
                              % (latest.lstrip("vV"), installed, SIZES[kind()]),
                              nolabel="Non ora", yeslabel="Aggiorna"):
        if download():
            _ready()


def remove_from_settings():
    """Riga "Rimuovi FlareSolverr"."""
    exe = exe_path()
    if not exe:
        sync_settings()
        xbmcgui.Dialog().ok(TITLE, "FlareSolverr non si trova in %s.\nNon c'è niente da rimuovere." % _chosen_dir())
        return
    folder = os.path.dirname(exe)
    if not os.path.isdir(os.path.join(folder, "_internal", "chrome")):
        xbmcgui.Dialog().ok(TITLE, "Questa versione va cancellata a mano. Si trova in %s" % folder)
        return
    if not xbmcgui.Dialog().yesno(TITLE, "Elimino FlareSolverr da %s?\nGli altri file nella cartella restano. Puoi "
                                         "reinstallarlo quando vuoi." % folder):
        return
    with _lock:
        stop_ours()
        try:
            _remove(folder)
        except Exception as e:
            logger.error("S4Me: FlareSolverr, rimozione non riuscita: %s" % e)
            sync_settings()
            xbmcgui.Dialog().ok(TITLE, "Rimozione non riuscita. Se FlareSolverr è aperto, chiudilo e riprova.\n%s" % e)
            return
        sync_settings()
    _forget()
    logger.info("S4Me: FlareSolverr rimosso da %s" % folder)
    xbmcgui.Dialog().ok(TITLE, "FlareSolverr è stato rimosso.")


def _ready():
    """Appena installato: si avvia subito, senza aspettare la prossima apertura di Kodi."""
    _forget()
    start_with_kodi()
    xbmcgui.Dialog().ok(TITLE, "FlareSolverr è pronto.\nSi avvia da solo insieme a Kodi.")


def _found():
    _forget()
    sync_settings()
    logger.info("S4Me: FlareSolverr trovato in %s" % exe_path())
    start_with_kodi()
    xbmcgui.Dialog().ok(TITLE, "Trovato in %s\nSi avvia da solo insieme a Kodi." % os.path.dirname(exe_path()))


def folder_changed(previous=""):
    """Scelta una nuova cartella nelle impostazioni: se FlareSolverr c'e lo si usa, altrimenti offre di scaricarlo li."""
    if not previous and _default_dir():
        return  # la cartella predefinita l'ha scritta il servizio, non l'utente
    window = xbmcgui.Window(10000)
    ours = window.getProperty(PROP_CHOSEN)
    window.clearProperty(PROP_CHOSEN)
    if ours and ours == os.path.normpath(_chosen_dir()):
        return
    _forget()
    if kind() is None and _linux_x64():
        xbmcgui.Dialog().ok(TITLE, NO_XVFB)
        return
    if not uses_folder():
        return
    from core import s4me_assistant
    if _default_dir() and (not s4me_assistant.is_enabled() or s4me_assistant.get_cf_method() == "app"):
        return  # tornati ai valori predefiniti, senza FlareSolverr: niente da proporre
    if exe_path():
        _found()
        return
    if xbmcgui.Dialog().yesno(TITLE, "FlareSolverr non è in questa cartella (%s).\nLo scarico adesso?" % SIZES[kind()]):
        if download():
            _ready()
