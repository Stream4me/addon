# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Prima configurazione: videoteca di Kodi, poi siti protetti da Cloudflare. Ogni domanda compare una volta sola.
# ------------------------------------------------------------
# Le risposte stanno in un file a parte. In settings.xml non bastano: se Kodi lo legge mentre viene scritto, o se e
# rimasto a meta dopo uno spegnimento, show_once risulta vuoto e la domanda ricompare a chi ha gia risposto.

import io, json, os
from xml.etree import ElementTree

import xbmc, xbmcgui
from platformcode import config, logger, platformtools

VIDEOLIBRARY = 'videolibrary'
SITES = 'protected_sites'
TITLE = 'Siti protetti da Cloudflare'
LATER = 'Puoi farlo quando vuoi da Impostazioni, S4Me Assistant.'
PROP_OPEN = 's4me_first_setup'


def _path(name):
    return os.path.join(config.get_data_path(), name)


def _answers():
    try:
        with io.open(_path('first_setup.json'), encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def answered(step):
    """Segna la domanda come gia fatta. Non vale se il dialogo si e chiuso solo perche Kodi si sta chiudendo."""
    if xbmc.Monitor().abortRequested():
        return
    data = _answers()
    data[step] = True
    path = _path('first_setup.json')
    try:
        with open(path + '.tmp', 'wb') as f:
            f.write(json.dumps(data).encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(path):
            os.remove(path)
        os.rename(path + '.tmp', path)
    except Exception as e:
        logger.error('first_setup.json non salvato: %s' % e)
    if step == VIDEOLIBRARY and not config.get_setting('show_once'):
        config.set_setting('show_once', True)


def read_settings(name='settings.xml'):
    """Valori salvati nel file. None se il file manca, e vuoto o e rimasto a meta."""
    try:
        with open(_path(name), 'rb') as f:
            root = ElementTree.fromstring(f.read())
        return {s.get('id'): (s.text or '') for s in root.iter('setting')}
    except Exception:
        return None


def _needs_videolibrary():
    """True se la domanda sulla videoteca non e mai stata fatta. Se settings.xml e rovinato lo ripristina."""
    done = VIDEOLIBRARY in _answers()
    if config.get_setting('show_once'):
        if not done:
            answered(VIDEOLIBRARY)  # chi aveva gia risposto con una versione precedente
        return False

    saved, backup = read_settings(), read_settings('settings.bak')
    if saved is None and os.path.exists(_path('settings.xml')):
        logger.error('corrupted settings.xml!!')
        if backup:
            from core import filetools
            filetools.copy(_path('settings.bak'), _path('settings.xml'), True)
            logger.info('restored settings.xml from backup')
            saved = backup
        else:
            with open(_path('settings.xml'), 'wb') as f:
                f.write(b'<settings version="2">\n</settings>')  # resetted settings
            return False  # Kodi lo rilegge alla prossima apertura: adesso le risposte non verrebbero salvate

    if done or any(s and s.get('show_once') == 'true' for s in (saved, backup)):
        logger.info('show_once non letto, ma la prima configurazione era gia stata fatta')
        answered(VIDEOLIBRARY)
        return False
    return True


# True quando la prima configurazione ha rimandato la scansione della videoteca: la fa launcher.run dopo il menu
pending_scan = False


def check(item):
    """Chiamata a ogni apertura di S4Me. True se ha mostrato le domande della prima configurazione."""
    global pending_scan
    window = xbmcgui.Window(10000)
    if window.getProperty(PROP_OPEN):
        return False  # la domanda e gia aperta: un'altra richiesta (widget, secondo clic) non la ripete
    import traceback
    shown = False
    try:
        # vuoto anche quando Kodi non ha letto settings.xml: i valori di adesso sono quelli iniziali, non i veri
        readable = config.get_setting('show_once')
        first = False
        try:
            if _needs_videolibrary():
                readable = first = shown = True
                window.setProperty(PROP_OPEN, '1')
                from platformcode import xbmc_videolibrary
                pending_scan = xbmc_videolibrary.ask_set_content(silent=False, defer_scan=True)
        except Exception:
            # un errore della videoteca non deve saltare la domanda sui siti protetti
            logger.error(traceback.format_exc())
        # subito dopo la videoteca; le altre volte solo aprendo il menu, non da un widget o mentre parte un video
        if readable and (first or item.action == 'getmainlist') and SITES not in _answers() \
                and not xbmc.Monitor().abortRequested():
            window.setProperty(PROP_OPEN, '1')
            shown = True
            _ask_sites()
    except Exception:
        logger.error(traceback.format_exc())
    finally:
        window.clearProperty(PROP_OPEN)
    return shown


# ------------------------------------------------------------ siti protetti

def _sites_ready():
    """True se c'e gia quello che serve: niente da chiedere."""
    from core import flaresolverr_pc, s4me_assistant
    if not s4me_assistant.is_enabled():
        return False
    # su Android vale solo l'app che risponde davvero, non il fatto di essere su Android
    return flaresolverr_pc.is_installed() or s4me_assistant._flaresolverr_ready() \
        or s4me_assistant._raw_test_connection()[0]


def _ask_sites():
    if _sites_ready():
        answered(SITES)
        return
    now = platformtools.dialog_yesno(TITLE, 'Alcuni siti hanno protezioni anti bot e richiedono una configurazione '
                                            'aggiuntiva.\nCosa vuoi fare?', nolabel='Più tardi', yeslabel='Configura ora')
    answered(SITES)
    if now and not _choose_method():
        platformtools.dialog_ok(TITLE, LATER)


def _choose_method():
    """Fa scegliere il metodo e prepara quello che serve. Ritorna False se non si e configurato niente."""
    from core import flaresolverr_pc, s4me_assistant
    android, here = s4me_assistant._is_android(), flaresolverr_pc.kind()
    # stesso ordine dei valori di s4me_cf_method: 0 app, 1 FlareSolverr, 2 Automatico
    if android:
        method = 0      # su Android FlareSolverr non si installa: solo l'app
    else:
        names = ['S4Me Assistant (App per Android)', 'FlareSolverr (App per Windows e per Linux)', 'Entrambi']
        method = platformtools.dialog_select('Metodi disponibili', names, preselect=1)
    if method < 0:
        return False
    # il bypass si accende solo con un metodo scelto, e resta acceso solo se qualcosa e stato configurato
    before = {k: config.get_setting(k) for k in ('s4me_enabled', 's4me_cf_method')}
    config.set_setting('s4me_enabled', True)
    config.set_setting('s4me_cf_method', method)
    ok = False
    if method in (1, 2):
        ok = _setup_flaresolverr() if here else _setup_address()
    if method in (0, 2):
        ok = (_setup_app() if android else _setup_remote_app()) or ok
    if not ok:
        config.set_setting('s4me_enabled', bool(before['s4me_enabled']))
        if before['s4me_cf_method'] is not None:
            config.set_setting('s4me_cf_method', before['s4me_cf_method'])
    return ok


def _setup_flaresolverr():
    from core import flaresolverr_pc
    if flaresolverr_pc.is_installed():
        flaresolverr_pc._ready()
    else:
        flaresolverr_pc.download_from_settings()
    return bool(flaresolverr_pc.is_installed())


def _setup_app():
    from core import s4me_assistant
    if s4me_assistant._raw_test_connection()[0]:
        platformtools.dialog_ok(TITLE, 'S4Me Assistant è già attivo su questo dispositivo.')
        return True
    # 1 = scarica, 2 = gia installata
    choice = xbmcgui.Dialog().yesnocustom(TITLE, "Su questo dispositivo serve l'app S4Me Assistant.\nLa scarico?",
                                          customlabel='Già installata', nolabel='Annulla', yeslabel='Scarica')
    if choice == 2:
        s4me_assistant.open_app()
        return True
    return choice == 1 and s4me_assistant.download_apk()


def _setup_remote_app():
    """Kodi non e su Android: l'app sta su un altro dispositivo della stessa rete, serve il suo indirizzo."""
    from core import s4me_assistant
    while True:
        # 1 = indirizzo, 2 = QR code
        choice = xbmcgui.Dialog().yesnocustom(TITLE, "Installa S4Me Assistant su un dispositivo Android della "
                                              "stessa rete, aprila e scrivi qui il suo indirizzo.",
                                              customlabel='QR code', nolabel='Annulla', yeslabel='Indirizzo')
        if choice != 2:
            break
        s4me_assistant.show_apk_qr()
    if choice != 1:
        return False
    current = '' if s4me_assistant.is_local() else str(config.get_setting('s4me_remote_ip'))
    address = (platformtools.dialog_input(current, 'Indirizzo, per esempio 192.168.1.20') or '').strip()
    if not address:
        return False
    config.set_setting('s4me_remote_ip', address)
    if s4me_assistant._raw_test_connection()[0]:
        platformtools.dialog_ok(TITLE, 'S4Me Assistant risponde: S4Me è pronto.')
    else:
        platformtools.dialog_ok(TITLE, "S4Me Assistant non risponde a %s.\nL'indirizzo è salvato: controlla che l'app sia "
                                       "aperta." % address)
    return True


def _setup_address():
    from core import flaresolverr_pc, s4me_assistant
    text = 'Qui FlareSolverr non si può installare, ma S4Me può usarne uno su un altro computer o in Docker.'
    if flaresolverr_pc._linux_x64():
        text = flaresolverr_pc.NO_XVFB + '\nOppure usane uno su un altro computer.'
    if not platformtools.dialog_yesno(TITLE, text + "\nVuoi scrivere l'indirizzo?", nolabel='Annulla', yeslabel='Scrivi'):
        return False
    url = platformtools.dialog_input(s4me_assistant.get_flaresolverr_url(), 'Indirizzo di FlareSolverr')
    if not url:
        return False
    config.set_setting('s4me_flaresolverr_url', url.strip())
    url = s4me_assistant.get_flaresolverr_url()
    if flaresolverr_pc._is_running(url):
        platformtools.dialog_ok(TITLE, 'FlareSolverr risponde: S4Me è pronto.')
    else:
        platformtools.dialog_ok(TITLE, "FlareSolverr non risponde a %s.\nL'indirizzo è salvato: controlla che sia acceso." % url)
    return True
