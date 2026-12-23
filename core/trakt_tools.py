# -*- coding: utf-8 -*-
# -*- Tools for trakt sync -*-
# -*- Created for Alfa-addon -*-
# -*- By the Alfa Develop Group -*

import os, uuid
import sys
import hashlib
import json
import calendar
import time
import traceback
from threading import Thread, Lock

import xbmc

from core import httptools, jsontools
from core.item import Item
from platformcode import config, logger

if sys.version_info[0] >= 3:
    from concurrent import futures
    from urllib.parse import urlencode
else:
    from concurrent_py2 import futures
    from urllib import urlencode

client_id = "zzm0oXxVRk0RodM-ryxy8ODJJToVNVhiYvaT9Kp0COw"
client_secret = ""

AUTH_URL = "https://auth.trakt.tv"
API_URL = "https://api.trakt.tv"
REDIRECT_URI = "urn:ietf:wg:oauth:2.0:oob"
# I token e la cache dei visti stanno in due file: la cache si riscrive spesso, anche da servizio e plugin insieme,
# e nello stesso file poteva cancellare o ripristinare i token
TOKEN_FILE = "trakt_data.json"
SYNC_FILE = "trakt_sync.json"

TIMEOUT_AUTH = 15
TIMEOUT_API = 30
LIMIT_MOVIES = 250
LIMIT_SHOWS = 100
MAX_PAGES = 200
CHECK_INTERVAL = 900
PLAYBACK_INTERVAL = 60       # con Riprendi da Trakt le pause fatte altrove devono arrivare presto
RETRY_DELAY = 120
REFRESH_MARGIN = 3600
REFRESH_COOLDOWN = 300
AUTH_COOLDOWN = 300
SEASON_TTL = 21600
LISTING_FILE = 'trakt_listing.json'
LISTING_TTL = 43200
REFRESH_PROP = 's4me.trakt_refresh'
DRAWN_PROP = 's4me.trakt_drawn'     # impronta dei visti che la lista a schermo sta mostrando
LAUNCH_PROP = 's4me.trakt_launch'
RENEW_PROP = 's4me.trakt_renew'
RENEW_WAIT = 20
REFRESH_ARM = 1800
REFRESH_FLAG_TTL = 10
PLAYER_STEP = 0.4              # secondi tra due letture del player
WATCHED_READS, WATCHED_SPAN = 3, 1.0     # letture coerenti di fila, e per quanti secondi, prima di segnare visto
PLAYBACK_TTL = 30
PAUSE_TTL = 120               # attesa della conferma di Trakt per una pausa appena fatta
RESUME_TOLERANCE = 180
SHORT_MOVIE, SHORT_EPISODE = 4800, 1200
REFRESH_CALM = 3
DIALOG_WAIT = 600                 # secondi di attesa massima con una finestra aperta dopo lo stop
OVERLAY_WATCHED = 5

_file_lock = Lock()
_refresh_lock = Lock()
_sync_lock = Lock()
_last_refresh_fail = 0

_DEVICE_MESSAGES = {
    'pending': 'Autorizzazione non ancora completata',
    'invalid': 'Codice non valido, riavvia la procedura',
    'used': 'Codice gia utilizzato, riavvia la procedura',
    'expired': 'Codice scaduto, riavvia la procedura',
    'denied': 'Autorizzazione rifiutata',
    'slow': 'Troppe richieste, riprova tra qualche secondo',
    'error': 'Errore di comunicazione con Trakt',
}


def _headers(token=None):
    h = {'Content-Type': 'application/json',
         'Accept': 'application/json',
         'trakt-api-key': client_id,
         'trakt-api-version': '2'}
    if token:
        h['Authorization'] = 'Bearer %s' % token
    return h


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _header(headers, name):
    try:
        value = headers.get(name)
        if value is not None:
            return value
        for key in headers:
            if key.lower() == name.lower():
                return headers[key]
    except Exception:
        pass
    return None


def _notify(text, title="Trakt"):
    try:
        from platformcode import platformtools
        platformtools.dialog_notification(title, text)
    except Exception:
        logger.error(traceback.format_exc())


def _request(url, post=None, headers=None, timeout=TIMEOUT_API):
    opt = {'headers': headers or _headers(), 'timeout': timeout,
           'alfa_s': True, 'cookies': False}
    if post is not None:
        opt['post'] = post
    try:
        resp = httptools.downloadpage(url, **opt)
    except Exception:
        logger.error(traceback.format_exc())
        return 0, {}, {}

    code = getattr(resp, 'code', 0)
    if not isinstance(code, int):
        logger.error('Trakt: connessione fallita verso %s: %s' % (url, str(code)[-300:]))
        return 0, {}, {}

    body = getattr(resp, 'data', '')
    data = {}
    if body:
        try:
            data = jsontools.load(body)
        except Exception:
            data = {}
    return code, data, (getattr(resp, 'headers', {}) or {})


def _data_path(name):
    return os.path.join(config.get_data_path(), 'settings_channels', name)


def _read_json(path):
    # Contenuto del file: dict, None se il file non c'e', False se non si legge. Una lettura rovinata si ripete,
    # perche' un altro processo puo' essere a meta' di una scrittura
    for _ in range(6):
        try:
            if not os.path.exists(path):
                return None
            with open(path, 'rb') as f:
                data = json.loads(f.read().decode('utf-8'))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        time.sleep(0.1)
    logger.error('Trakt: file non leggibile: %s' % path)
    return False


def _write_json(path, data):
    # Scrittura atomica: chi legge trova il file vecchio o quello nuovo, mai uno a meta'
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    # nome casuale: servizio e plugin girano nello stesso processo e l'ora puo' essere identica
    tmp = '%s.%s.tmp' % (path, uuid.uuid4().hex)
    try:
        with open(tmp, 'wb') as f:
            f.write(json.dumps(data).encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(20):
            try:
                if hasattr(os, 'replace'):
                    os.replace(tmp, path)
                else:                                        # python 2
                    if os.path.exists(path) and os.name == 'nt':
                        os.remove(path)
                    os.rename(tmp, path)
                return True
            except OSError:                                  # su Windows il file puo' essere aperto da chi legge
                if attempt == 19:
                    raise
                time.sleep(0.05)
    except Exception:
        logger.error(traceback.format_exc())
        try:
            os.remove(tmp)
        except OSError:
            pass
    return False


def _settings():
    # Impostazioni Trakt salvate (token compresi), lette tutte insieme. None se il file c'e' ma non si legge
    data = _read_json(_data_path(TOKEN_FILE))
    if data is False:
        return None
    settings = (data or {}).get('settings')
    return settings if isinstance(settings, dict) else {}


def _get(name):
    return (_settings() or {}).get(name) or ''


def _set(force=False, **values):
    # Salva piu' valori in una sola scrittura. Se il file non si legge non lo si sovrascrive, tranne con force (accesso)
    with _file_lock:
        data = _read_json(_data_path(TOKEN_FILE))
        if data is False and not force:
            return False
        data = data or {}
        settings = data.get('settings')
        settings = settings if isinstance(settings, dict) else {}
        if not force and all(settings.get(k) == values[k] for k in values):
            return True
        settings.update(values)
        data['settings'] = settings
        return _write_json(_data_path(TOKEN_FILE), data)


def _get_token():
    return _get("token_trakt")


def needs_login():
    # Vero solo se le impostazioni si leggono e il token manca davvero
    settings = _settings()
    return settings is not None and not settings.get('token_trakt')


def _save_tokens(data):
    created = _to_int(data.get('created_at')) or int(time.time())
    expires_in = _to_int(data.get('expires_in')) or 7 * 86400
    values = {"token_trakt": data["access_token"], "token_expires_trakt": str(created + expires_in),
              "client_id_trakt": client_id, "auth_fail_trakt": "", "logged_out_trakt": ""}
    if data.get('refresh_token'):
        values["refresh_token_trakt"] = data["refresh_token"]
    _set(force=True, **values)


def _clear_tokens(**others):
    _set(force=True, token_trakt="", refresh_token_trakt="", token_expires_trakt="", **others)
    _store_username("")


def _store_username(name):
    # Il nome si salva nelle impostazioni di S4Me: la riga "Account Trakt" lo mostra.
    # Si scrive solo se cambia, per non toccare il file a ogni lista
    try:
        if (config.get_setting("trakt_username") or "") != name:
            config.set_setting("trakt_username", name)
    except Exception:
        logger.error(traceback.format_exc())


def update_username(force=False):
    # Legge da Trakt il nome dell'account e lo salva. Senza token svuota la riga.
    # Dopo un errore si attende prima di riprovare, per non chiamare Trakt a ogni lista
    try:
        if not _get_token():
            if needs_login():
                _store_username("")
            return
        if config.get_setting("trakt_username") and not force:
            return
        last = _to_int(_get("username_fail_trakt"))
        if not force and last and 0 <= time.time() - last < AUTH_COOLDOWN:
            return
        res = _api_get('/users/settings')
        if res and res[0] == 200 and isinstance(res[1], dict):
            user = res[1].get('user') or {}
            name = user.get('username') or user.get('name') or ''
            if name:
                _store_username(name)
                _set(username_fail_trakt="")
                return
        _set(username_fail_trakt=str(int(time.time())))
        logger.error('Trakt: nome utente non disponibile')
    except Exception:
        logger.error(traceback.format_exc())


def update_username_async(force=False):
    t = Thread(target=update_username, kwargs={'force': force})
    t.daemon = True
    t.start()


def reset_if_client_changed():
    try:
        # token e client_id dalla stessa lettura: con due letture la seconda poteva risultare vuota e azzerare il token
        settings = _settings()
        if settings and settings.get('token_trakt') and settings.get('client_id_trakt') != client_id:
            logger.info('trakt: token di un\'altra app, azzerato')
            _clear_tokens()
    except Exception:
        logger.error(traceback.format_exc())


def is_logged_in():
    return bool(_get_token())


def logout_trakt():
    # Esce dall'account Trakt di S4Me: azzera i token, la pausa dopo un errore e i dati dei visti.
    # Il flag impedisce che l'autorizzazione riparta da sola alla lista successiva
    try:
        _close_settings_dialog()
        _clear_tokens(client_id_trakt="", auth_fail_trakt="", logged_out_trakt="1")
        _save_node({})
        logger.info('Trakt: uscito dall\'account')
        return True
    except Exception:
        logger.error(traceback.format_exc())
        return False


def _settings_open():
    return xbmc.getCondVisibility('Window.IsVisible(addonsettings)')


def _close_settings_dialog():
    # Con le impostazioni aperte Kodi ignora le scritture delle impostazioni: il nome dell'account non si salverebbe.
    # Si chiudono prima di salvarlo. Restituisce True se erano aperte. Si chiudono con OK (pulsante 28 di Kodi):
    # chiuse in altro modo valgono come Annulla e le scelte appena fatte nelle impostazioni andrebbero perse
    if not _settings_open():
        return False
    xbmc.executebuiltin('SendClick(addonsettings,28)')
    monitor = xbmc.Monitor()
    for _ in range(8):
        if not _settings_open() or monitor.waitForAbort(0.25):
            break
    if _settings_open():
        xbmc.executebuiltin('Dialog.Close(addonsettings,true)')
    monitor = xbmc.Monitor()
    for _ in range(40):
        if not _settings_open() or monitor.waitForAbort(0.25):
            break
    # la copia delle impostazioni tenuta da S4Me e di prima dell'OK: si rilegge, altrimenti la prossima scrittura
    # rimetterebbe i valori vecchi
    import xbmcaddon
    config.__settings__ = xbmcaddon.Addon(id=config.__settings__.getAddonInfo('id'))
    return True


def login_trakt():
    # Accesso dal menu: toglie il flag di uscita e la pausa dopo un errore, poi avvia subito l'autorizzazione
    _set(logged_out_trakt="", auth_fail_trakt="")
    auth_trakt(manual=True)
    if is_logged_in():
        # le impostazioni si chiudono senza riaprirle: riaperte da qui, su Android restava sotto la finestra vecchia
        _close_settings_dialog()
        config.set_setting('trakt_sync', True)
        update_username(force=True)
        from platformcode import platformtools
        # dopo un aggiornamento senza riavvio Kodi non ha ancora il testo nuovo: avviso senza nome
        message = config.get_localized_string(80070)
        if '%s' in message:
            message = message % (config.get_setting("trakt_username") or 'Trakt')
        else:
            message = config.get_localized_string(60256)
        platformtools.dialog_notification(config.get_localized_string(60255), message)


def refresh_access_token(used_token=None):
    global _last_refresh_fail
    with _refresh_lock:
        settings = _settings()
        if not settings:
            return False
        current = settings.get('token_trakt') or ''
        if used_token and current and current != used_token:
            return True

        if time.time() - _last_refresh_fail < REFRESH_COOLDOWN:
            return False

        refresh = settings.get("refresh_token_trakt")
        if not refresh:
            return False

        # Servizio e plugin sono processi diversi e il refresh token vale una volta sola: se un altro processo sta
        # rinnovando si aspetta il suo risultato
        if 0 <= time.time() - _get_float_prop(RENEW_PROP) < RENEW_WAIT:
            for _ in range(RENEW_WAIT):
                time.sleep(1)
                now = _get_token()
                if now and now != current:
                    return True
                if not _get_float_prop(RENEW_PROP):
                    break

        _set_prop(RENEW_PROP, time.time())
        try:
            body = {'refresh_token': refresh, 'client_id': client_id,
                    'redirect_uri': REDIRECT_URI, 'grant_type': 'refresh_token'}
            if client_secret:
                body['client_secret'] = client_secret

            code, data, _ = _request(AUTH_URL + "/oauth/token", post=jsontools.dump(body),
                                     timeout=TIMEOUT_AUTH)

            if code == 200 and isinstance(data, dict) and data.get('access_token'):
                _save_tokens(data)
                _last_refresh_fail = 0
                logger.info('Trakt: token rinnovato')
                return True

            _last_refresh_fail = time.time()
            error = data.get('error') if isinstance(data, dict) else ''
            desc = data.get('error_description') if isinstance(data, dict) else ''
            logger.error('Trakt: rinnovo del token fallito (HTTP %s, error=%s, %s)' % (code, error, desc))
            if code == 400 and error == 'invalid_grant':
                # il refresh token puo' essere stato appena usato da un altro processo: in quel caso i token nuovi sono
                # gia' salvati e non vanno cancellati
                time.sleep(2)
                settings = _settings()
                if settings is None:
                    return False
                if settings.get('refresh_token_trakt') and settings['refresh_token_trakt'] != refresh:
                    logger.info('Trakt: token gia rinnovato da un altro processo')
                    _last_refresh_fail = 0
                    return True
                _clear_tokens()
                _notify('Sessione Trakt scaduta: riautorizza l\'account dalle impostazioni')
            return False
        finally:
            _set_prop(RENEW_PROP, 0)


def get_valid_token():
    settings = _settings() or {}
    token = settings.get('token_trakt') or ''
    if not token:
        return ''
    expires_at = _to_int(settings.get("token_expires_trakt"))
    if expires_at and time.time() > expires_at - REFRESH_MARGIN:
        refresh_access_token(token)
        token = _get_token()
    return token


def _api_get(path, params=None, retry=True):
    token = get_valid_token()
    if not token:
        return None
    url = API_URL + path
    if params:
        url += '?' + urlencode(params)
    code, data, headers = _request(url, headers=_headers(token))
    if code == 401 and retry:
        if refresh_access_token(token):
            return _api_get(path, params, retry=False)
    return code, data, headers


def _auth_in_cooldown():
    last = _to_int(_get("auth_fail_trakt"))
    return bool(last) and 0 <= time.time() - last < AUTH_COOLDOWN


def _auth_failed():
    _set(auth_fail_trakt=str(int(time.time())))


def _in_widget():
    # lista caricata da un widget della schermata principale: niente finestre, comparirebbero da sole
    from platformcode import platformtools
    return platformtools.get_window() == 'WINDOW_HOME'


def auth_trakt(manual=False):
    # Il launcher chiama questa funzione a ogni lista finche manca il token:
    # dopo un errore si attende prima di riprovare, per non martellare Trakt.
    # Dopo l'uscita voluta dall'account (logout_trakt) non riparte da sola: solo con l'accesso dal menu (manual)
    if not manual and (_get("logged_out_trakt") or _in_widget()):
        return
    if _auth_in_cooldown():
        return
    item = Item(manual=manual)
    folder = (config.get_platform() == "plex")
    item.folder = folder
    try:
        post = jsontools.dump({'client_id': client_id})
        code, data, _ = _request(AUTH_URL + "/oauth/device/code", post=post, timeout=TIMEOUT_AUTH)
        if code != 200 or not isinstance(data, dict) or 'device_code' not in data:
            logger.error('Trakt: richiesta del codice dispositivo fallita (HTTP %s): %s' % (code, data))
            _auth_failed()
            _notify('Impossibile contattare Trakt, riprova piu tardi')
            return

        item.verify_url = data["verification_url"]
        item.user_code = data["user_code"]
        item.device_code = data["device_code"]
        item.intervalo = data.get("interval", 5)
        item.expires_in = data.get("expires_in", 600)
        if not item.folder:
            token_trakt(item)
        else:
            itemlist = []
            title = config.get_localized_string(60248) % item.verify_url
            itemlist.append(item.clone(title=title, action=""))
            title = config.get_localized_string(60249) % item.user_code
            itemlist.append(item.clone(title=title, action=""))
            title = config.get_localized_string(60250)
            itemlist.append(item.clone(title=title, action="token_trakt"))
            return itemlist
    except Exception:
        logger.error(traceback.format_exc())
        _auth_failed()


def _poll_device_token(device_code):
    post = jsontools.dump({'code': device_code, 'client_id': client_id})
    code, data, _ = _request(AUTH_URL + "/oauth/device/token", post=post, timeout=TIMEOUT_AUTH)
    if code == 200 and isinstance(data, dict) and data.get('access_token'):
        return 'ok', data
    status = {400: 'pending', 404: 'invalid', 409: 'used',
              410: 'expired', 418: 'denied', 429: 'slow'}.get(code, 'error')
    if status == 'error':
        logger.error('Trakt: controllo del device token fallito (HTTP %s)' % code)
    return status, data


QR_ACTIVATE_URL = "https://trakt.tv/activate/%s"   # pagina di attivazione con il codice gia inserito


def _qr_file(user_code):
    # Immagine del QR nella cartella temporanea di Kodi. Il nome contiene il codice:
    # Kodi tiene in cache le immagini per nome e con un nome fisso mostrerebbe il QR di un accesso precedente
    try:
        import pyqrcode
        path = config.get_temp_file('s4me_trakt_qr_%s.png' % user_code)
        pyqrcode.create(QR_ACTIVATE_URL % user_code).png(path, scale=8, quiet_zone=2)
        return path
    except Exception:
        logger.error(traceback.format_exc())
        return ''


PROGRESS_WIDTH = 620   # larghezza interna della barra in TraktLogin.xml


def _qr_dialog(item):
    # Finestra con QR e codice, con la grafica della finestra di avanzamento di Kodi. None se non si puo mostrare:
    # si usa allora la finestra di avanzamento con solo il testo
    from platformcode import platformtools
    if platformtools.get_window() in ('WINDOW_HOME', 'WINDOW_SETTINGS_MENU', 'WINDOW_SETTINGS_INTERFACE',
                                      'WINDOW_SKIN_SETTINGS', 'SKIN'):
        return None                                          # widget: come prima, nessuna finestra
    image = _qr_file(item.user_code)
    if not image:
        return None
    try:
        import xbmcgui

        class TraktLogin(xbmcgui.WindowXMLDialog):
            def __init__(self, *args, **kwargs):
                self.canceled = False
                self.image = image
                self.total = float(_to_int(getattr(item, 'expires_in', 600), 600) or 600)
                self.text = (config.get_localized_string(80066) + '\n\n' +
                             config.get_localized_string(80067) % item.verify_url + '\n' +
                             '[B][COLOR FF2FB5DB]%s[/COLOR][/B]' % item.user_code + '\n' +
                             config.get_localized_string(80068))

            def onInit(self):
                self.getControl(501).setImage(self.image, False)
                self.getControl(502).setText(self.text)
                self.setFocusId(504)

            def onClick(self, control_id):
                if control_id == 504:
                    self.canceled = True

            def onAction(self, action):
                if action.getId() in (xbmcgui.ACTION_PREVIOUS_MENU, xbmcgui.ACTION_NAV_BACK):
                    self.canceled = True

            def iscanceled(self):
                return self.canceled

            def set_remaining(self, seconds):
                try:
                    seconds = max(int(seconds), 0)
                    self.getControl(503).setLabel(config.get_localized_string(80069) % ('%d:%02d' % divmod(seconds, 60)))
                    # barra di avanzamento: si riempie con il tempo passato, come quella di Kodi
                    self.getControl(505).setWidth(max(int(PROGRESS_WIDTH * (1 - min(seconds / self.total, 1.0))), 1))
                except Exception:
                    pass

            def close(self):
                xbmcgui.WindowXMLDialog.close(self)
                try:
                    os.remove(self.image)
                except Exception:
                    pass

        dialog = TraktLogin('TraktLogin.xml', config.get_runtime_path())
        dialog.show()
        return dialog
    except Exception:
        logger.error(traceback.format_exc())
        try:
            os.remove(image)
        except Exception:
            pass
        return None


def _wait_for_authorization(item):
    from platformcode import platformtools

    monitor = xbmc.Monitor()
    dialog_auth = _qr_dialog(item) or platformtools.dialog_progress(
        config.get_localized_string(60251),
        config.get_localized_string(60252) % item.verify_url + '\n' +
        config.get_localized_string(60253) % item.user_code + '\n' +
        config.get_localized_string(60254))

    interval = max(_to_int(getattr(item, 'intervalo', 5), 5), 1)
    expires_in = _to_int(getattr(item, 'expires_in', 600), 600) or 600
    deadline = time.time() + expires_in
    errors = 0
    token = ''

    try:
        while time.time() < deadline:
            waited = 0.0
            while waited < interval:
                if hasattr(dialog_auth, 'set_remaining'):
                    dialog_auth.set_remaining(deadline - time.time())
                if dialog_auth.iscanceled() or monitor.waitForAbort(0.5):
                    config.set_setting("trakt_sync", False)
                    return None
                waited += 0.5

            status, data = _poll_device_token(item.device_code)
            if status == 'ok':
                _save_tokens(data)
                token = data["access_token"]
                break
            if status == 'pending':
                errors = 0
                continue
            if status == 'slow':
                interval += 5
                continue
            if status == 'error':
                errors += 1
                if errors >= 5:
                    _notify(_DEVICE_MESSAGES['error'])
                    break
                continue
            _notify(_DEVICE_MESSAGES[status])
            break
        else:
            _notify(_DEVICE_MESSAGES['expired'])
    finally:
        try:
            dialog_auth.close()
        except Exception:
            pass

    return token


def token_trakt(item):
    from platformcode import platformtools

    token = ""
    try:
        if item.extra == "renew":
            return refresh_access_token()

        if item.action == "token_trakt":
            status, data = _poll_device_token(item.device_code)
            if status == 'ok':
                _save_tokens(data)
                token = data["access_token"]
            else:
                _notify(_DEVICE_MESSAGES.get(status, _DEVICE_MESSAGES['error']))
        else:
            token = _wait_for_authorization(item)
            if token is None:
                return
    except Exception:
        logger.error(traceback.format_exc())
        token = ""
        _notify('Errore durante l\'autorizzazione di Trakt')

    if not item.folder:
        if token and not item.manual:
            platformtools.dialog_notification(config.get_localized_string(60255),
                                              config.get_localized_string(60256))
            xbmc.executebuiltin("Container.Refresh")
        return

    itemlist = []
    if token:
        itemlist.append(item.clone(title=config.get_localized_string(60256), action=""))
    else:
        itemlist.append(item.clone(title=config.get_localized_string(60260), action=""))

    return itemlist


def set_trakt_info(item):
    logger.debug()
    refresh_playback()
    import xbmcgui
    try:
        info = item.infoLabels or {}
        tmdb = info.get('tmdb_id') or info.get('tmdb_id_show')
        # niente slug: ricavato dal titolo italiano o dell'episodio puo' indicare a Trakt un'altra serie
        ids = jsontools.dump({'tmdb': tmdb, 'tvdb': info.get('tvdb_id'), 'imdb': info.get('imdb_id', '')})
        xbmcgui.Window(10000).setProperty('script.trakt.ids', ids)
        logger.info('Trakt: ids per script.trakt: %s anno=%s tipo=%s' % (ids, info.get('year'), item.contentType))
    except Exception:
        logger.info('Trakt: ids per script.trakt non impostati: %s' % traceback.format_exc())


def _fetch_all(path, params, limit):
    items = []
    seen = set()
    page = 1
    while page <= MAX_PAGES:
        query = dict(params or {})
        query['page'] = page
        query['limit'] = limit
        res = _api_get(path, query)
        if res is None:
            return None
        code, data, headers = res
        if code != 200 or not isinstance(data, list):
            logger.error('Trakt: %s pagina %s non riuscita (HTTP %s)' % (path, page, code))
            return None
        if not data:
            break

        signature = json.dumps(data[0], sort_keys=True)
        if signature in seen:
            logger.info('Trakt: %s pagina %s ripete dati gia ricevuti, mi fermo' % (path, page))
            break
        seen.add(signature)
        items.extend(data)

        page_count = _to_int(_header(headers, 'X-Pagination-Page-Count'))
        if page_count and page >= page_count:
            break
        page += 1
    else:
        logger.error('Trakt: raggiunto il limite di %s pagine per %s' % (MAX_PAGES, path))
        return None
    return items


def _parse_movies(items, id_type):
    id_list = []
    for it in items:
        try:
            value = it['movie']['ids'].get(id_type)
        except (KeyError, TypeError, AttributeError):
            continue
        if value:
            id_list.append(str(value))
    return id_list


def _parse_shows(items, id_map=None, complete=None, aired_map=None):
    dict_show = {}
    no_seasons = 0
    for it in items:
        try:
            ids = it['show']['ids']
            tmdb = ids.get('tmdb')
        except (KeyError, TypeError, AttributeError):
            continue
        if not tmdb:
            continue
        seasons = it.get('seasons')
        if seasons is None:
            no_seasons += 1
            continue

        reset_at = it.get('reset_at')
        season_dict = {}
        watched_count = 0
        for season in seasons:
            number = season.get('number')
            if number is None:
                continue
            episodes = []
            for episode in season.get('episodes', []):
                if episode.get('number') is None:
                    continue
                if reset_at and (episode.get('last_watched_at') or '') < reset_at:
                    continue
                episodes.append(str(episode['number']))
            if episodes:
                season_dict[str(number)] = episodes
                if number != 0:
                    watched_count += len(episodes)
        if season_dict:
            dict_show[str(tmdb)] = season_dict
            aired = _to_int((it.get('show') or {}).get('aired_episodes'))
            if aired_map is not None and aired:
                aired_map[str(tmdb)] = aired
            if complete is not None and aired and watched_count >= aired:
                complete.append(str(tmdb))
            if id_map is not None and ids.get('trakt'):
                id_map[str(tmdb)] = ids['trakt']

    if no_seasons:
        logger.error('Trakt: %s serie senza il campo "seasons": la risposta non contiene '
                     'stagioni ed episodi (verificare extended=progress)' % no_seasons)
    return dict_show


def _fetch_watched(mediatype, id_type='tmdb', id_map=None, complete=None, aired_map=None):
    if mediatype == 'movies':
        items = _fetch_all('/sync/watched/movies', {}, LIMIT_MOVIES)
        return None if items is None else _parse_movies(items, id_type)
    if mediatype == 'shows':
        items = _fetch_all('/sync/watched/shows', {'extended': 'progress'}, LIMIT_SHOWS)
        return None if items is None else _parse_shows(items, id_map, complete, aired_map)
    return None


def _sync_path():
    return os.path.join(config.get_data_path(), 'settings_channels', SYNC_FILE)


def _load_node():
    data = _read_json(_sync_path())
    if data is None:                                         # prima versione: la cache era nel file dei token
        data = _read_json(_data_path(TOKEN_FILE))
    node = data.get('TRAKT') if data else {}
    return node if isinstance(node, dict) else {}


def _save_node(node):
    first = not os.path.exists(_sync_path())
    if _write_json(_sync_path(), {'TRAKT': node}) and first:
        # una volta sola: si toglie la vecchia cache dal file dei token
        with _file_lock:
            data = _read_json(_data_path(TOKEN_FILE))
            if data and 'TRAKT' in data:
                data.pop('TRAKT')
                _write_json(_data_path(TOKEN_FILE), data)


def _shows_meta_missing(node):
    return 'show_ids' not in node or 'shows_complete' not in node or 'show_aired' not in node


def get_trakt_watched(id_type, mediatype, update=False):
    logger.debug()

    empty = {} if mediatype == 'shows' else []
    if not _get_token():
        return empty

    if id_type != 'tmdb':
        data = _fetch_watched(mediatype, id_type)
        return empty if data is None else data

    node = _load_node()
    cached = node.get(mediatype)
    if cached is not None and not update:
        return cached

    id_map = {} if mediatype == 'shows' else None
    complete = [] if mediatype == 'shows' else None
    aired_map = {} if mediatype == 'shows' else None
    data = _fetch_watched(mediatype, 'tmdb', id_map, complete, aired_map)
    if data is None:
        return cached if cached is not None else empty

    node[mediatype] = data
    if id_map is not None:
        node['show_ids'] = id_map
        node['shows_complete'] = complete
        node['show_aired'] = aired_map
    _save_node(node)
    return data


def sync_if_changed(kinds=None, force=False, full=False):
    kinds = kinds or ('movies', 'shows')
    if not _get_token():
        return
    if not _sync_lock.acquire(False):
        return
    try:
        node = _load_node()
        meta = node.get('sync_meta') or {}
        now = int(time.time())
        interval = PLAYBACK_INTERVAL if _resume_on() else CHECK_INTERVAL

        due = [k for k in kinds
               if force or node.get(k) is None
               or (k == 'shows' and _shows_meta_missing(node))
               or (_resume_on() and k not in (node.get('playback') or {}))
               # dopo una visione si ricontrolla subito: tornando indietro la lista mostra gia l'episodio visto
               or _to_int(node.get('play_end')) >= _to_int((meta.get(k) or {}).get('checked'))
               or now - _to_int((meta.get(k) or {}).get('checked')) >= interval]
        if not due:
            return

        activities = None
        res = _api_get('/sync/last_activities')
        if res and res[0] == 200 and isinstance(res[1], dict):
            activities = res[1]
        else:
            logger.error('Trakt: last_activities non disponibile')

        changed = False
        fetched = []
        for kind in due:
            m = meta.get(kind) or {}
            meta[kind] = m
            retry_at = now - interval + RETRY_DELAY

            if activities is None and node.get(kind) is not None:
                m['checked'] = retry_at
                continue

            section = (activities or {}).get('movies' if kind == 'movies' else 'episodes') or {}
            stamp = section.get('watched_at')

            if full or node.get(kind) is None or stamp is None or stamp != m.get('activity') \
                    or (kind == 'shows' and _shows_meta_missing(node)):
                id_map = {} if kind == 'shows' else None
                complete = [] if kind == 'shows' else None
                aired_map = {} if kind == 'shows' else None
                data = _fetch_watched(kind, 'tmdb', id_map, complete, aired_map)
                if data is None:
                    m['checked'] = retry_at
                    continue
                node[kind] = data
                changed = True
                fetched.append(kind)
                if id_map is not None:
                    node['show_ids'] = id_map
                    node['shows_complete'] = complete
                    node['show_aired'] = aired_map
                m['activity'] = stamp
            m['checked'] = now
            _fetch_playback(node, kind, activities, full)    # full: spariscono anche i punti tolti da Trakt

        if changed:
            _apply_pending(node, fetched)
        if activities is not None and _send_missing(node):
            changed = True
        node['sync_meta'] = meta
        _save_node(node)
        return changed
    except Exception:
        logger.error(traceback.format_exc())
    finally:
        _sync_lock.release()


def _mark(info, watched):
    if watched:
        info['playcount'] = 1
        info['overlay'] = OVERLAY_WATCHED
    elif _to_int(info.get('overlay')) == OVERLAY_WATCHED:
        info.pop('overlay', None)
        info.pop('playcount', None)


def _is_library_item(item):
    action = str(getattr(item, 'action', '') or '').lower()
    return 'library' in action or 'videoteca' in action


def get_completed_shows():
    get_trakt_watched('tmdb', 'shows')
    return set(_load_node().get('shows_complete') or [])


def _is_season(info):
    mediatype = info.get('mediatype')
    if mediatype == 'season':
        return True
    return mediatype == 'tvshow' and info.get('season') not in (None, '')


def _lookup_trakt_id(tmdb_id):
    res = _api_get('/search/tmdb/%s' % tmdb_id, {'type': 'show'})
    if res and res[0] == 200 and isinstance(res[1], list):
        for result in res[1]:
            ids = (result.get('show') or {}).get('ids') or {}
            if str(ids.get('tmdb')) == str(tmdb_id) and ids.get('trakt'):
                return ids['trakt']
    logger.info('Trakt: nessun id Trakt trovato per la serie tmdb %s' % tmdb_id)
    return None


def get_completed_seasons(tmdb_id, imdb_id=''):
    tmdb_id = str(tmdb_id or '')
    if not tmdb_id or not _get_token():
        return set()

    node = _load_node()
    if tmdb_id not in (node.get('shows') or {}):
        return set()

    activity = ((node.get('sync_meta') or {}).get('shows') or {}).get('activity')
    entry = (node.get('season_progress') or {}).get(tmdb_id)
    stale = set(entry.get('complete', [])) if entry else set()
    now = int(time.time())
    if entry and 'aired' in entry and now - _to_int(entry.get('checked')) < SEASON_TTL \
            and entry.get('activity') == activity:
        return stale

    ref = (node.get('show_ids') or {}).get(tmdb_id) or imdb_id
    if not ref:
        ref = _lookup_trakt_id(tmdb_id)
        if not ref:
            return stale
        node.setdefault('show_ids', {})[tmdb_id] = ref

    res = _api_get('/shows/%s/progress/watched' % ref, {'specials': 'true', 'count_specials': 'false'})
    if not res or res[0] != 200 or not isinstance(res[1], dict):
        logger.error('Trakt: progresso della serie %s non disponibile (HTTP %s)' % (ref, res[0] if res else None))
        return stale

    complete, aired_map = [], {}
    for season in res[1].get('seasons') or []:
        number = season.get('number')
        if number is None:
            continue
        aired, completed = season.get('aired'), season.get('completed')
        if aired is None or completed is None:
            episodes = season.get('episodes') or []
            aired = len(episodes)
            completed = len([e for e in episodes if e.get('completed')])
        aired_map[str(number)] = aired
        if aired and completed >= aired:
            complete.append(str(number))

    node.setdefault('season_progress', {})[tmdb_id] = {'checked': now, 'activity': activity,
                                                       'complete': complete, 'aired': aired_map}
    _save_node(node)
    return set(complete)


def _user_rating(info, ratings):
    if not ratings:
        return 0
    from core import trakt_extra
    return trakt_extra.rating_for_info(info, ratings)


def trakt_check(itemlist, sync_trakt=True):
    if type(itemlist) != list:
        return

    def sync(item, id_result):
        info = item.infoLabels
        try:
            if _is_library_item(item):
                info.pop('playcount', None)
                info.pop('overlay', None)
                return
            rating = _user_rating(info, id_result.get('ratings'))
            if rating:
                info['userrating'] = rating
            else:
                info.pop('userrating', None)
            from core import trakt_extra
            trakt_extra.plot_with_rating(info, rating)

            mediatype = info.get('mediatype')
            tmdb_id = str(info.get('tmdb_id') or '')

            if mediatype == 'movie':
                if tmdb_id and tmdb_id in id_result.get('movie', ()):
                    info['playcount'] = 1
            elif _is_season(info):
                done = bool(tmdb_id) and info.get('season') is not None and \
                    str(info['season']) in id_result.get('season', {}).get(tmdb_id, ())
                _mark(info, done)
            elif mediatype == 'tvshow':
                _mark(info, bool(tmdb_id) and tmdb_id in id_result.get('tvshow', ()))
            elif mediatype == 'episode':
                season = info.get('season')
                episode = info.get('episode')
                done = bool(tmdb_id) and season is not None and episode is not None and \
                    tmdb_id in id_result.get('episode', {}) and \
                    str(episode) in id_result['episode'][tmdb_id].get(str(season), [])
                if done:
                    info['playcount'] = 1
                elif _to_int(info.get('overlay')) == OVERLAY_WATCHED:
                    _mark(info, False)
        except Exception:
            logger.debug('Trakt: controllo visto non riuscito: %s' % traceback.format_exc())

    # tipi presenti nella lista: possono essere piu di uno, es. film e serie di un attore
    types = set()
    if itemlist and itemlist[0].channel != 'videolibrary':
        for it in itemlist:
            if 'mediatype' in it.infoLabels:
                types.add('season' if _is_season(it.infoLabels) else it.infoLabels['mediatype'])
        types &= {'movie', 'tvshow', 'season', 'episode'}

    if types:
        if sync_trakt:                       # False quando la lista viene ridisegnata dopo una visione: niente rete
            sync_if_changed([kind for kind, present in (('movies', 'movie' in types), ('shows', types - {'movie'})) if present])

        id_result = {}
        try:
            from core import trakt_extra
            id_result['ratings'] = _load_node().get('ratings') or {}
            trakt_extra.sync_ratings_later()
        except Exception:
            logger.error(traceback.format_exc())
        if 'movie' in types:
            id_result['movie'] = set(get_trakt_watched('tmdb', 'movies'))
        if 'episode' in types:
            id_result['episode'] = get_trakt_watched('tmdb', 'shows')
        if 'tvshow' in types:
            id_result['tvshow'] = get_completed_shows()
        if 'season' in types:
            get_trakt_watched('tmdb', 'shows')
            id_result['season'] = {}
            for it in itemlist:
                tid = str(it.infoLabels.get('tmdb_id') or '')
                if tid and _is_season(it.infoLabels) and tid not in id_result['season']:
                    id_result['season'][tid] = get_completed_seasons(tid, it.infoLabels.get('imdb_id'))

        with futures.ThreadPoolExecutor() as executor:
            [executor.submit(sync, it, id_result) for it in itemlist]

    return itemlist


def get_sync_from_file():
    logger.debug()
    sync_if_changed(force=True)


def update_trakt_data(mediatype, trakt_data):
    logger.debug()

    if os.path.exists(_sync_path()) or os.path.exists(_data_path(TOKEN_FILE)):
        trakt_node = _load_node()
        trakt_node[mediatype] = trakt_data
        _save_node(trakt_node)


def ask_install_script():
    logger.debug()
    if _in_widget():
        return

    from platformcode import platformtools

    respuesta = platformtools.dialog_yesno(config.get_localized_string(20000), config.get_localized_string(70521))
    if respuesta:
        xbmc.executebuiltin("InstallAddon(script.trakt)")
        return
    else:
        config.set_setting('install_trakt', False)
        return


def resume_mode():
    # punto di visione (resume_store): 0 senza database locale (come la stable), 1 con database locale.
    # La vecchia scelta resume_mode (nascosta) aveva 1 database locale e 2 "Da Trakt": si converte una volta,
    # 2 diventa database locale con "Riprendi la visione da Trakt" attivo
    old = config.get_setting('resume_mode')
    if old in (1, 2):
        if old == 2:
            config.set_setting('trakt_resume', True)
        config.set_setting('resume_store', 1)
        config.set_setting('resume_mode', 0)
        return 1
    return 1 if config.get_setting('resume_store') == 1 else 0


def _resume_on():
    # con Trakt attivo e "Riprendi la visione da Trakt" acceso vale Trakt, qualunque sia il punto di visione scelto
    resume_mode()
    return bool(config.get_setting('trakt_sync')) and bool(config.get_setting('trakt_resume'))


def status_icons():
    # icone di stato di serie e stagioni: con il database locale oppure con la ripresa da Trakt
    return resume_mode() == 1 or _resume_on()


def _epoch(stamp):
    # "2026-11-30T18:05:00.000Z" in secondi. Niente strptime: in Kodi non e' sicuro nei thread
    try:
        date, clock = stamp[:19].split('T')
        y, mo, d = [int(x) for x in date.split('-')]
        h, mi, s = [int(x) for x in clock.split(':')]
        return calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0))
    except (TypeError, ValueError, AttributeError):
        return 0


def _parse_playback(items, kind):
    # {tmdb: [percentuale, data]} per i film, {tmdb: {'1x5': [percentuale, data]}} per le serie. Tiene il piu recente
    result = {}
    for it in items:
        try:
            value = [float(it['progress']), _epoch(it.get('paused_at'))]
            if kind == 'movies':
                box, key = result, str(it['movie']['ids']['tmdb'])
            else:
                tmdb = str(it['show']['ids']['tmdb'])
                key = '%dx%d' % (int(it['episode']['season']), int(it['episode']['number']))
                box = result.setdefault(tmdb, {})
            if key not in box or box[key][1] < value[1]:
                box[key] = value
        except (KeyError, TypeError, ValueError):
            continue
    return result


def _note_play_end():
    # fine di una visione: la prossima lista ricontrolla Trakt senza aspettare l'intervallo
    locked = False
    try:
        locked = _sync_lock.acquire(True, 5)
        node = _load_node()
        if node:
            node['play_end'] = int(time.time())
            _save_node(node)
    except Exception:
        logger.error(traceback.format_exc())
    finally:
        if locked:
            _sync_lock.release()


def _drop_kodi_list_copies():
    # Kodi salva una copia delle pagine lente a caricarsi (special://temp/archive_cache) e tornando indietro mostra
    # quella, senza richiamare S4Me: dopo una visione stagioni e serie resterebbero senza il punto appena salvato.
    # Si cancellano solo le copie delle pagine di S4Me, cosi Kodi le richiede e S4Me le ridisegna aggiornate
    try:
        try:
            import xbmcvfs
            folder = xbmcvfs.translatePath('special://temp/archive_cache')
        except AttributeError:                   # Kodi 18
            folder = xbmc.translatePath('special://temp/archive_cache')
        if not os.path.isdir(folder):
            return
        for name in os.listdir(folder):
            if not name.endswith('.fi'):
                continue
            path = os.path.join(folder, name)
            try:
                with open(path, 'rb') as f:
                    found = b'plugin.video.s4me' in f.read()
                if found:
                    os.remove(path)
            except (IOError, OSError):
                pass
    except Exception:
        logger.error(traceback.format_exc())


def _set_pause(node, kind, tmdb, season, episode, value):
    box = node['playback'][kind]
    if kind == 'movies':
        box[tmdb] = value
    else:
        box.setdefault(tmdb, {})['%dx%d' % (season, episode)] = value


def _apply_paused(node, kind):
    # Rimette le pause appena fatte che Trakt non ha ancora restituito: quando un video parte Trakt toglie la sua, e la
    # rimette solo qualche secondo dopo lo stop. Si scartano se confermate, se il titolo e' visto o dopo PAUSE_TTL secondi
    keep = []
    now = int(time.time())
    for entry in node.get('paused') or []:
        try:
            k, tmdb, season, episode, progress, ts = entry
            if k != kind:
                keep.append(entry)
                continue
            box = node['playback'][kind]
            found = box.get(tmdb) if kind == 'movies' else (box.get(tmdb) or {}).get('%dx%d' % (season, episode))
            if now - ts > PAUSE_TTL or _is_marked(node, kind, tmdb, season, episode) or (found and found[1] >= ts - 60):
                continue
            _set_pause(node, kind, tmdb, season, episode, [progress, ts])
            keep.append(entry)
        except Exception:
            continue
    if keep:
        node['paused'] = keep
    else:
        node.pop('paused', None)


def _fetch_playback(node, kind, activities, force=False):
    # Punti di ripresa salvati su Trakt: si riscaricano solo se Trakt segnala una pausa o una visione nuova.
    # Ritorna True se i dati sono cambiati
    if not _resume_on() or not activities:
        return False
    section = activities.get('movies' if kind == 'movies' else 'episodes') or {}
    stamp = '%s|%s' % (section.get('paused_at'), section.get('watched_at'))
    meta = node.setdefault('playback_meta', {})
    # una pausa che Trakt non ha confermato in tempo si ricontrolla
    force = force or any(e[0] == kind and time.time() - e[5] > PAUSE_TTL for e in node.get('paused') or [])
    if not force and meta.get(kind) == stamp and kind in (node.get('playback') or {}):
        return False
    items = _fetch_all('/sync/playback/%s' % ('movies' if kind == 'movies' else 'episodes'), {}, 100)
    if items is None:
        return False
    node.setdefault('playback', {})[kind] = _parse_playback(items, kind)
    meta[kind] = stamp
    _apply_paused(node, kind)
    return True


def refresh_playback():
    # Prima di riprodurre: controllo leggero (last_activities), cosi il punto lasciato su un altro dispositivo e' aggiornato
    global _playback_node, _playback_checked
    if not _resume_on() or not _get_token() or time.time() - _playback_checked < PLAYBACK_TTL:
        return
    locked = False
    try:
        locked = _sync_lock.acquire(True, 5)
        if not locked:
            return
        _playback_checked = time.time()
        res = _api_get('/sync/last_activities')
        if not res or res[0] != 200 or not isinstance(res[1], dict):
            return
        node = _load_node()
        changed = [_fetch_playback(node, kind, res[1]) for kind in ('movies', 'shows')]
        if any(changed):
            _save_node(node)
        _playback_node = None
    except Exception:
        logger.error(traceback.format_exc())
    finally:
        if locked:
            _sync_lock.release()


_playback_node = None
_playback_checked = 0
_resume_pending = None


def get_resume(item, local_time, local_seconds=0):
    # Secondi da cui riprendere secondo Trakt, oppure None se vale il punto locale (voce disattivata, dati di Trakt mai
    # scaricati, o punto locale della stessa pausa di Trakt). Con la voce attiva un titolo che su Trakt non e'
    # in pausa non ha punto di ripresa: 0. local_time() e' la data del punto locale. Trakt salva una percentuale: i secondi usano la durata dei dati del titolo e si correggono quando il
    # video e' partito (vedi _adjust_resume)
    global _playback_node, _resume_pending
    _resume_pending = None
    # item.trakt_pausa: titolo aperto da "Continua a guardare", riprende da Trakt anche con la voce disattivata
    own = item.trakt_pausa or None
    if not (_resume_on() or own) or not _get_token():
        return None
    try:
        info = item.infoLabels
        tmdb = str(info.get('tmdb_id') or '')
        if not tmdb:
            return None
        if _playback_node is None:
            _playback_node = _load_node()
        node = _playback_node
        playback = (node.get('playback') or {}) if _resume_on() else {}
        if info.get('mediatype') == 'movie':
            kind, season, episode = 'movies', None, None
            entry = (playback.get('movies') or {}).get(tmdb)
        else:
            kind, season, episode = 'shows', int(info.get('season')), int(info.get('episode'))
            entry = ((playback.get('shows') or {}).get(tmdb) or {}).get('%dx%d' % (season, episode))
        if own and (not entry or own[1] > entry[1]):
            entry = own
        elif kind not in playback:
            return None
        if not entry or not 0 < entry[0] < _watched_ratio() * 100:
            return 0
        # con la voce attiva vale solo Trakt: il punto locale si usa solo se e' la stessa pausa,
        # perche' i suoi secondi sono piu precisi della percentuale di Trakt. Una pausa locale diversa non conta
        if local_seconds > 30 and abs(entry[1] - local_time()) <= RESUME_TOLERANCE:
            return None
        if _is_marked(node, kind, tmdb, season, episode):
            return 0
        # senza durata se ne usa una prudente: partire oltre la fine del video lo chiuderebbe subito
        from platformcode import platformtools
        duration = platformtools.get_duration(item) or (SHORT_MOVIE if kind == 'movies' else SHORT_EPISODE)
        seconds = entry[0] / 100.0 * duration
        _resume_pending = {'item': (kind, tmdb, season, episode), 'progress': entry[0], 'seconds': seconds}
        return seconds
    except (TypeError, ValueError):
        return None
    except Exception:
        logger.error(traceback.format_exc())
        return None


def show_progress(info, local_points):
    # Serie o stagione in corso, come la videoteca di Kodi: (episodi visti, lasciati a meta, totale). None se non e'
    # iniziata o e' tutta vista. local_points() sono gli episodi con un punto locale, {'1x2', ...}
    global _playback_node
    try:
        tmdb = str(info.get('tmdb_id') or '')
        if not tmdb or info.get('mediatype') not in ('tvshow', 'season') or _to_int(info.get('playcount')):
            return None
        season = str(info.get('season')) if _is_season(info) else None
        node = {}
        if config.get_setting('trakt_sync') and _get_token():
            if _playback_node is None:
                _playback_node = _load_node()
            node = _playback_node
        playback = node.get('playback') or {}
        if _resume_on() and 'shows' in playback:
            limit = _watched_ratio() * 100
            pauses = playback['shows'].get(tmdb) or {}
            points = [p for p in pauses if 0 < pauses[p][0] < limit]
        else:
            points = local_points()

        seasons = (node.get('shows') or {}).get(tmdb) or {}
        done = node.get('season_progress') or {}
        done = done.get(tmdb) or {}
        if season is None:
            if tmdb in [str(t) for t in node.get('shows_complete') or []]:
                return None
            watched = sum(len(set(seasons[n])) for n in seasons if str(n) != '0')
            total = _to_int((node.get('show_aired') or {}).get(tmdb))
        else:
            if season in (done.get('complete') or []):
                return None
            watched = len(set(seasons.get(season) or []))
            total = _to_int((done.get('aired') or {}).get(season))
        progress = 0
        for p in set(points):
            s, e = p.split('x')
            if (s == season if season is not None else s != '0') and e not in [str(x) for x in seasons.get(s) or []]:
                progress += 1
        if not watched and not progress:
            return None
        # senza il totale se ne usa uno piu alto dei visti: la serie non e' finita
        return watched, progress, max(total, watched + 1)
    except Exception:
        logger.error(traceback.format_exc())
        return None


def _pause_local(kind, tmdb, season, episode, progress):
    # Mette subito nella cache la pausa del video in corso: la lista la mostra senza aspettare Trakt, che poi la conferma
    # (anche "Continua a guardare", che non dipende da "Riprendi la visione da Trakt")
    global _playback_node
    if not 1 <= progress < _watched_ratio() * 100:
        return
    locked = False
    try:
        locked = _sync_lock.acquire(True, 5)
        node = _load_node()
        box = (node.get('playback') or {}).get(kind)
        resume = _resume_on()
        if not _get_token() or (resume and not isinstance(box, dict)):    # dati mai scaricati: ci pensa sync_if_changed
            return
        value = [round(progress, 2), int(time.time())]
        if resume:
            _set_pause(node, kind, tmdb, season, episode, value)
        # senza la ripresa da Trakt nessuno toglie le pause scadute: si scartano qui
        node['paused'] = [e for e in node.get('paused') or [] if e[:4] != [kind, tmdb, season, episode]
                          and (resume or value[1] - e[5] <= PAUSE_TTL)]
        node['paused'].append([kind, tmdb, season, episode] + value)
        _save_node(node)
        _playback_node = None
    except Exception:
        logger.error(traceback.format_exc())
    finally:
        if locked:
            _sync_lock.release()


def _adjust_resume(pending):
    # Il video e' partito dal punto stimato: ora che la durata vera e' nota ci si sposta alla percentuale di Trakt.
    # Se si e' scelto di partire dall'inizio non si tocca nulla
    try:
        monitor, player = xbmc.Monitor(), xbmc.Player()
        if pending['seconds'] < 90:                      # vicino all'inizio non si distingue, e l'errore e' di pochi secondi
            return
        far = 0
        for _ in range(75):
            if monitor.waitForAbort(1):
                return
            if not player.isPlayingVideo():
                continue
            total, now = player.getTotalTime(), player.getTime()
            if not total:
                continue
            playing = _playing_item(player)
            if playing and playing != pending['item']:
                return
            if now > total:
                continue                                     # tempi assurdi per un attimo, all'avvio da un punto
            if now > 15 and abs(now - pending['seconds']) > 60:
                far += 1
                if far > 2:
                    return
                continue
            far = 0
            if abs(now - pending['seconds']) <= 60:
                target = pending['progress'] / 100.0 * total
                if abs(target - now) > 10 and target < total - 60:
                    player.seekTime(target)
                return
    except Exception:
        logger.debug('Trakt: punto di ripresa non corretto: %s' % traceback.format_exc())


def _update_after_play():
    # Le richieste di rete aprono il database locale (cache DNS): se resta aperto, il suo thread tiene vivo lo script
    # e Kodi si blocca in chiusura
    try:
        update_all(full=False)
    finally:
        try:
            from core import db
            db.close()
        except Exception:
            logger.debug('Trakt: database non chiuso: %s' % traceback.format_exc())


def wait_for_update_trakt():
    logger.debug()
    if _resume_pending:
        a = Thread(target=_adjust_resume, args=(_resume_pending,))
        a.daemon = True
        a.start()
    # Dopo una riproduzione basta il controllo con last_activities: niente scaricamento completo
    t = Thread(target=_update_after_play)
    t.daemon = True
    t.start()


def _refresh_list(expected=None):
    # Ridisegna la lista S4Me aperta, cosi' le spunte nuove si vedono senza uscire e rientrare.
    # expected = percorso della lista da cui e' partita la visione: se nel frattempo si e' aperta un'altra
    # lista (altra serie, altra pagina) non si tocca, altrimenti il refresh cadrebbe su quella sbagliata.
    # Ritorna True se ha eseguito il refresh
    try:
        if not _can_refresh():
            return False
        folder = xbmc.getInfoLabel('Container.FolderPath')
        if expected and folder != expected and 'plugin.video.s4me' in folder:
            return None                      # un'altra lista S4Me e' gia aperta: non si tocca
        if 'plugin.video.s4me' in folder:
            # il launcher, vedendo questo segno, ridisegna l'ultima lista salvata invece di rifare lo scraping
            # del canale (vedi load_listing / launcher.actions)
            import xbmcgui
            xbmcgui.Window(10000).setProperty(REFRESH_PROP, str(time.time()))
            xbmc.executebuiltin('Container.Refresh')
            return True
    except Exception:
        logger.error(traceback.format_exc())
    return False


def _can_refresh():
    # con un video in corso o una finestra aperta (scelta del server dopo UpNext) l'aggiornamento si accavalla a quello
    # di Kodi: la lista puo restare vuota o incompleta, o Kodi chiudersi
    return not xbmc.Player().isPlaying() and not xbmc.getCondVisibility('System.HasActiveModalDialog')


def _listing_path():
    return os.path.join(config.get_data_path(), LISTING_FILE)


def _snapshot_hash():
    return hashlib.md5(str(_watched_snapshot()).encode('utf-8')).hexdigest()


def note_drawn():
    _set_prop(DRAWN_PROP, _snapshot_hash())


def _list_outdated():
    try:
        import xbmcgui
        drawn = xbmcgui.Window(10000).getProperty(DRAWN_PROP)
        return bool(drawn) and drawn != _snapshot_hash()
    except Exception:
        return False


def save_listing(itemlist):
    # Salva l'ultima lista mostrata (una sola, sovrascritta ogni volta). Serve per ridisegnarla dopo una visione
    # senza rifare lo scraping del canale: come TMDb Helper, che ridisegna da dati gia in cache.
    # Da chiamare DOPO render_items: la lista e' gia visibile.
    try:
        if any(it.lista_trakt for it in itemlist if isinstance(it, Item)):
            return                                   # queste liste cambiano dopo ogni visione: si rifanno sempre
        items = [it.tourl() for it in itemlist if isinstance(it, Item)]
        if not items:
            return
        data = json.dumps({'key': sys.argv[2], 'ts': int(time.time()), 'items': items})
        path = _listing_path()
        tmp = path + '.tmp'
        with open(tmp, 'w') as f:
            f.write(data)
        try:
            os.replace(tmp, path)
        except AttributeError:                       # python 2
            if os.path.exists(path):
                os.remove(path)
            os.rename(tmp, path)
    except Exception:
        logger.debug('Trakt: lista non salvata: %s' % traceback.format_exc())


def _set_prop(name, value):
    try:
        import xbmcgui
        xbmcgui.Window(10000).setProperty(name, str(value))
    except Exception:
        pass


def _get_float_prop(name):
    try:
        import xbmcgui
        return float(xbmcgui.Window(10000).getProperty(name) or 0)
    except Exception:
        return 0.0


def _arm_refresh():
    # Chiamata appena il titolo e' segnato come visto, durante la riproduzione: il segno per usare la lista
    # salvata vale gia da adesso (e a lungo), cosi anche il refresh che Kodi lancia da solo allo stop,
    # prima che il servizio se ne accorga, ridisegna dalla cache invece di rifare lo scraping.
    # Allo stop _refresh_list lo riporta a una scadenza breve.
    _set_prop(REFRESH_PROP, time.time() + REFRESH_ARM)


def load_listing():
    # Se _refresh_list ha chiesto un refresh e la lista da ridisegnare e' QUELLA salvata, la ritorna;
    # in ogni altro caso (nessun segno, segno scaduto, altra lista, errore) None: si procede come sempre.
    try:
        import xbmcgui
        win = xbmcgui.Window(10000)
        win.setProperty(LAUNCH_PROP, str(time.time()))      # serve a update_all per non duplicare un refresh
        stamp = win.getProperty(REFRESH_PROP)
        if not stamp:
            return None
        # il segno NON si cancella: dopo una visione partono due refresh quasi insieme (il nostro e quello
        # di Kodi) e devono usare tutti e due la lista salvata. Scade da solo dopo REFRESH_FLAG_TTL secondi.
        now = time.time()
        if now - float(stamp) > REFRESH_FLAG_TTL:
            win.clearProperty(REFRESH_PROP)
            return None
        with open(_listing_path()) as f:
            data = json.load(f)
        if data.get('key') != sys.argv[2] or now - _to_int(data.get('ts')) > LISTING_TTL:
            return None
        itemlist = [Item().fromurl(url, silent=True) for url in data.get('items') or []]
        if itemlist and itemlist[0].channel == 'videolibrary':
            # la videoteca prende i visti dal suo .nfo, non da trakt_check: la copia salvata li avrebbe vecchi.
            # Rileggerla e' veloce (file locali, niente rete)
            return None
        for it in itemlist:
            # le spunte si rifanno da zero con trakt_check, cosi una visione tolta da Trakt sparisce
            if it.channel != 'videolibrary' and isinstance(it.infoLabels, dict):
                it.infoLabels.pop('playcount', None)
        return itemlist or None
    except Exception:
        logger.debug('Trakt: lista salvata non usata: %s' % traceback.format_exc())
        return None


def _stamps():
    # Segni di modifica salvati con i dati Trakt: cambiano quando qualunque processo aggiorna i visti
    meta = _load_node().get('sync_meta') or {}
    return (str((meta.get('movies') or {}).get('activity')), str((meta.get('shows') or {}).get('activity')))


def _watched_ratio():
    # Stessa soglia di S4Me: impostazione "Segna automaticamente come visto" (watched_setting, in percentuale),
    # la stessa che usa xbmc_videolibrary.mark_auto_as_watched. Se manca o e' non valida: 80%
    try:
        value = float(config.get_setting('watched_setting')) / 100.0
        if 0 < value <= 1:
            return value
    except (TypeError, ValueError):
        pass
    return 0.8


def _non_ultima_parte(item):
    # parte di un episodio diviso dal sito che non e l'ultima: Trakt ha l'episodio intero e lo vuole alla fine
    return 0 < _to_int(item.anime_parte) < _to_int(item.anime_parti)


def _parte_anime(player):
    # come _non_ultima_parte, per il video in riproduzione
    try:
        return player.getPlayingItem().getProperty('s4me_no_trakt') == '1'
    except Exception:
        return False


def _playing_item(player):
    # Titolo in riproduzione, letto dal player: platformtools.set_uniqueids() imposta 'tmdb' per i film e
    # 'tmdbshow' (id della serie) per gli episodi. Serve Kodi 19+; altrimenti (o se non e' un play di S4Me) None.
    try:
        tag = player.getVideoInfoTag()
        mediatype = tag.getMediaType()
        if mediatype == 'episode' and _parte_anime(player):
            return None
        if mediatype == 'movie':
            tmdb = tag.getUniqueID('tmdb')
            return ('movies', str(tmdb), None, None) if tmdb else None
        if mediatype == 'episode':
            tmdb = tag.getUniqueID('tmdbshow')
            season, episode = tag.getSeason(), tag.getEpisode()
            if tmdb and season >= 0 and episode > 0:
                return ('shows', str(tmdb), season, episode)
    except Exception:
        pass
    return None


def _mark_local(kind, tmdb, season=None, episode=None, sent=False):
    # Segna subito il titolo come visto nella cache locale, senza aspettare Trakt (stessa struttura di
    # _parse_movies / _parse_shows). Ritorna True se la cache e' cambiata.
    # Si prende lo stesso lock di sync_if_changed, cosi un download in corso non cancella il segno.
    locked = False
    try:
        locked = _sync_lock.acquire(True, 5)
        node = _load_node()
        if not _get_token() or node.get(kind) is None:        # cache non ancora creata: ci pensa sync_if_changed
            return False
        if kind == 'movies':
            if not isinstance(node['movies'], list) or tmdb in node['movies']:
                return False
            node['movies'].append(tmdb)
        else:
            if not isinstance(node['shows'], dict):
                return False
            episodes = node['shows'].setdefault(tmdb, {}).setdefault(str(season), [])
            if str(episode) in episodes:
                return False
            episodes.append(str(episode))
            _update_complete(node, tmdb)
        # si ricorda il segno: se Trakt risponde con dati vecchi (le sue risposte hanno un ritardo) la
        # sincronizzazione lo rimette finche Trakt non lo conferma (vedi _apply_pending)
        node.setdefault('pending', []).append([kind, str(tmdb), season, episode, int(time.time())])
        key = _pending_key(kind, tmdb, season, episode)
        node['sent'] = [k for k in node.get('sent') or [] if k != key] + ([key] if sent else [])
        _save_node(node)
        return True
    except Exception:
        logger.error(traceback.format_exc())
        return False
    finally:
        if locked:
            _sync_lock.release()


def _update_complete(node, tmdb):
    # Serie completa o no, dagli episodi in cache e da quanti ne sono usciti (speciali esclusi): la spunta della serie
    # si aggiorna subito anche se Trakt risponde ancora con dati vecchi
    aired = _to_int((node.get('show_aired') or {}).get(tmdb))
    if not aired:
        return
    seasons = (node.get('shows') or {}).get(tmdb) or {}
    count = sum(len(set(str(e) for e in seasons[n])) for n in seasons if str(n) != '0')
    complete = [t for t in node.get('shows_complete') or [] if str(t) != tmdb]
    if count >= aired:
        complete.append(tmdb)
    node['shows_complete'] = complete


PENDING_TTL = 600
PENDING_KEEP = 7 * 86400     # un segno mai arrivato a Trakt e non ancora inviato
SEND_AFTER = 60              # secondi dopo i quali lo invia S4Me
SEND_MAX = 20


def _is_marked(node, kind, tmdb, season, episode):
    if kind == 'movies':
        return tmdb in (node.get('movies') or [])
    return str(episode) in ((node.get('shows') or {}).get(tmdb) or {}).get(str(season), [])


def _pending_key(kind, tmdb, season, episode):
    return '%s|%s|%s|%s' % (kind, tmdb, season, episode)


def _apply_pending(node, fetched):
    # Rimette nella cache i titoli segnati in locale che Trakt non ha ancora restituito. fetched = tipi appena
    # scaricati: solo per quelli la cache dice cosa ha Trakt (per gli altri il segno presente e' il nostro, non una
    # conferma). Un segno si toglie quando Trakt lo conferma; altrimenti resta finche _send_missing non lo invia.
    # Ritorna True se ha rimesso qualcosa.
    pending = node.get('pending') or []
    if not pending:
        return False
    now = int(time.time())
    sent = node.get('sent') or []
    keep, reapplied = [], False
    for entry in pending:
        try:
            kind, tmdb, season, episode, ts = entry
            if now - int(ts) > (PENDING_TTL if _pending_key(kind, tmdb, season, episode) in sent else PENDING_KEEP):
                continue
            if _is_marked(node, kind, tmdb, season, episode):
                if kind not in fetched:
                    keep.append(entry)
                continue
            if kind == 'movies':
                if not isinstance(node.get('movies'), list):
                    continue
                node['movies'].append(tmdb)
            else:
                if not isinstance(node.get('shows'), dict):
                    continue
                node['shows'].setdefault(tmdb, {}).setdefault(str(season), []).append(str(episode))
                _update_complete(node, tmdb)
            keep.append(entry)
            reapplied = True
        except Exception:
            continue
    keys = [_pending_key(*e[:4]) for e in keep]
    node['sent'] = [k for k in sent if k in keys]
    if keep:
        node['pending'] = keep
    else:
        node.pop('pending', None)
    return reapplied


def _unsent(node):
    # segni abbastanza vecchi che Trakt avrebbe gia dovuto ricevere (da script.trakt o dal nostro scrobble)
    now = int(time.time())
    sent = node.get('sent') or []
    return [e for e in node.get('pending') or []
            if now - int(e[4]) >= SEND_AFTER and _pending_key(*e[:4]) not in sent]


def _send_missing(node):
    # Un titolo segnato visto da S4Me che non e' arrivato su Trakt (script.trakt non l'ha registrato, soglia di
    # S4Me sotto l'80%, rete assente) lo aggiunge S4Me allo storico: altrimenti la spunta sparirebbe.
    # Chiamata con il lock di sync_if_changed. Ritorna True se ha modificato la cache.
    try:
        due = _unsent(node)
        if not due or xbmc.Player().isPlaying():       # durante la visione lo scrobble puo ancora arrivare
            return False
        # si riscaricano i visti prima di inviare: se nel frattempo Trakt li ha, niente doppioni nello storico
        kinds = sorted(set(e[0] for e in due))
        for kind in kinds:
            id_map = {} if kind == 'shows' else None
            complete = [] if kind == 'shows' else None
            aired_map = {} if kind == 'shows' else None
            data = _fetch_watched(kind, 'tmdb', id_map, complete, aired_map)
            if data is None:
                return False
            node[kind] = data
            if id_map is not None:
                node['show_ids'] = id_map
                node['shows_complete'] = complete
                node['show_aired'] = aired_map
        _apply_pending(node, kinds)
        for entry in _unsent(node)[:SEND_MAX]:
            kind, tmdb, season, episode, ts = entry
            watched_at = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(int(ts)))
            if kind == 'movies':
                body = {'movies': [{'ids': {'tmdb': int(tmdb)}, 'watched_at': watched_at}]}
            else:
                body = {'shows': [{'ids': {'tmdb': int(tmdb)}, 'seasons': [
                    {'number': int(season), 'episodes': [{'number': int(episode), 'watched_at': watched_at}]}]}]}
            res = _api_post('/sync/history', body)
            if not res or res[0] != 201:
                logger.error('Trakt: visione non inviata, si riprova (HTTP %s)' % (res[0] if res else None))
                break
            if not _changed(res, 201, 'added', kind):
                logger.error('Trakt: titolo non trovato su Trakt: %s' % _pending_key(kind, tmdb, season, episode))
            logger.info('Trakt: visione mancante inviata da S4Me: %s' % _pending_key(kind, tmdb, season, episode))
            node.setdefault('sent', []).append(_pending_key(kind, tmdb, season, episode))
        return True
    except Exception:
        logger.error(traceback.format_exc())
        return False


def _watched_snapshot():
    # Impronta dei visti in cache, indipendente dall'ordine, per capire se Trakt ha aggiunto qualcosa
    # rispetto a quello che la lista mostra gia
    try:
        node = _load_node()
        movies = sorted(str(m) for m in (node.get('movies') or []))
        shows = node.get('shows') or {}
        shows = sorted((str(t), sorted((str(s), sorted(str(e) for e in eps)) for s, eps in seasons.items()))
                       for t, seasons in shows.items())
        return json.dumps([movies, shows])
    except Exception:
        return None


def _api_post(path, body, retry=True):
    token = get_valid_token()
    if not token:
        return None
    code, data, headers = _request(API_URL + path, post=jsontools.dump(body), headers=_headers(token))
    if code == 401 and retry:
        if refresh_access_token(token):
            return _api_post(path, body, retry=False)
    return code, data, headers


def _unmark_local(kind, tmdb, season=None, episode=None):
    # Toglie il titolo dalla cache locale, compresi i segni in attesa e lo stato di serie e stagione completate
    locked = False
    try:
        locked = _sync_lock.acquire(True, 5)
        node = _load_node()
        if kind == 'movies':
            node['movies'] = [m for m in node.get('movies') or [] if str(m) != tmdb]
        else:
            seasons = (node.get('shows') or {}).get(tmdb) or {}
            if str(season) in seasons:
                seasons[str(season)] = [e for e in seasons[str(season)] if str(e) != str(episode)]
            node['shows_complete'] = [t for t in node.get('shows_complete') or [] if str(t) != tmdb]
            (node.get('season_progress') or {}).pop(tmdb, None)
        keep = [e for e in node.get('pending') or []
                if [e[0], str(e[1]), str(e[2]), str(e[3])] != [kind, tmdb, str(season), str(episode)]]
        if keep:
            node['pending'] = keep
        else:
            node.pop('pending', None)
        _save_node(node)
    except Exception:
        logger.error(traceback.format_exc())
    finally:
        if locked:
            _sync_lock.release()


def _trakt_target(item):
    # Dati del film o dell'episodio per le richieste a Trakt: (kind, tmdb, stagione, episodio, body, nome) oppure None
    info = item.infoLabels
    tmdb = str(info.get('tmdb_id') or '')
    if not tmdb.isdigit() or _non_ultima_parte(item):
        return None
    if item.contentType == 'movie':
        return ('movies', tmdb, None, None, {'movies': [{'ids': {'tmdb': int(tmdb)}}]},
                item.contentTitle or item.fulltitle or item.title)
    try:
        season, episode = int(info.get('season')), int(info.get('episode'))
    except (TypeError, ValueError):
        return None
    body = {'shows': [{'ids': {'tmdb': int(tmdb)},
                       'seasons': [{'number': season, 'episodes': [{'number': episode}]}]}]}
    return 'shows', tmdb, season, episode, body, '%s %dx%02d' % (item.contentSerieName or item.fulltitle, season, episode)


def _changed(res, code, field, kind):
    # True se Trakt ha davvero aggiunto o tolto almeno una visione
    if not res or res[0] != code or not isinstance(res[1], dict):
        return False
    return _to_int((res[1].get(field) or {}).get('movies' if kind == 'movies' else 'episodes')) > 0


def opzioni_trakt(item):
    # Voce "Opzioni Trakt S4Me" del menu contestuale: voti, visto, watchlist, collezione, sincronizzazione.
    # I comandi "Segna come visto/non visto" di Kodi scrivono solo nel database di Kodi: S4Me mostra i visti di Trakt,
    # quindi la spunta non cambierebbe
    from core import trakt_extra
    trakt_extra.menu(item)


def _trakt_group(item):
    # Serie o stagione intera: (tmdb, stagione oppure None, imdb, nome) oppure None
    info = item.infoLabels
    tmdb = str(info.get('tmdb_id') or '')
    if not tmdb.isdigit():
        return None
    name = item.contentSerieName or item.fulltitle
    if not _is_season(info):
        return tmdb, None, info.get('imdb_id') or '', name
    try:
        season = int(info.get('season'))
    except (TypeError, ValueError):
        return None
    return tmdb, season, info.get('imdb_id') or '', '%s - Stagione %d' % (name, season)


def _group_progress(tmdb, season, imdb):
    # Episodi gia usciti secondo Trakt, di tutta la serie: {stagione: {episodio: visto}}. None se Trakt non risponde.
    # Speciali esclusi, tranne quando si chiede proprio la stagione 0
    ref = (_load_node().get('show_ids') or {}).get(tmdb) or imdb or _lookup_trakt_id(tmdb)
    if not ref:
        return None
    specials = 'true' if season == 0 else 'false'
    res = _api_get('/shows/%s/progress/watched' % ref, {'specials': specials, 'count_specials': 'false'})
    if not res or res[0] != 200 or not isinstance(res[1], dict):
        logger.error('Trakt: episodi della serie %s non disponibili (HTTP %s)' % (ref, res[0] if res else None))
        return None
    progress = {}
    for s in res[1].get('seasons') or []:
        number = s.get('number')
        if number is None or (number == 0 and season != 0):
            continue
        progress[number] = dict((e['number'], bool(e.get('completed'))) for e in s.get('episodes') or []
                                if e.get('number') is not None)
    return progress


def _group_body(tmdb, episodes):
    return {'shows': [{'ids': {'tmdb': int(tmdb)},
                       'seasons': [{'number': s, 'episodes': [{'number': e} for e in sorted(episodes[s])]}
                                   for s in sorted(episodes)]}]}


def _pick(progress, watched):
    picked = {}
    for s, eps in progress.items():
        numbers = [e for e, done in eps.items() if done == watched]
        if numbers:
            picked[s] = numbers
    return picked


def _update_group(tmdb, episodes, watched, progress):
    # Riporta nella cache locale gli episodi appena segnati o tolti, insieme a stagioni e serie completate.
    # progress e' lo stato letto da Trakt subito prima
    locked = False
    try:
        locked = _sync_lock.acquire(True, 5)
        node = _load_node()
        shows = node.get('shows')
        if not isinstance(shows, dict):                       # cache non ancora creata: ci pensa sync_if_changed
            return
        show = shows.setdefault(tmdb, {})
        now = int(time.time())
        pending = node.get('pending') or []
        complete = []
        for s in progress:
            changed = [str(e) for e in episodes.get(s) or []]
            seen = [str(e) for e in progress[s] if progress[s][e]]
            old = [str(e) for e in show.get(str(s)) or []]
            if watched:
                show[str(s)] = old + [e for e in seen + changed if e not in old]
                pending += [['shows', tmdb, s, int(e), now] for e in changed]
                keys = [_pending_key('shows', tmdb, s, int(e)) for e in changed]    # gia inviati a Trakt
                node['sent'] = [k for k in node.get('sent') or [] if k not in keys] + keys
            else:
                show[str(s)] = [e for e in old if e not in changed]
                pending = [x for x in pending if not (x[0] == 'shows' and str(x[1]) == tmdb
                                                      and str(x[2]) == str(s) and str(x[3]) in changed)]
            if progress[s] and all(str(e) in show[str(s)] for e in progress[s]):
                complete.append(str(s))
        if pending:
            node['pending'] = pending
        else:
            node.pop('pending', None)
        entry = (node.get('season_progress') or {}).get(tmdb)
        if entry:
            entry['complete'] = complete
        aired = sum(len(progress[s]) for s in progress if s != 0)
        if aired:
            node.setdefault('show_aired', {})[tmdb] = aired
        _update_complete(node, tmdb)
        _save_node(node)
    except Exception:
        logger.error(traceback.format_exc())
    finally:
        if locked:
            _sync_lock.release()


def _segna_gruppo(target, watched):
    from platformcode import platformtools
    tmdb, season, imdb, name = target
    progress = _group_progress(tmdb, season, imdb)
    if progress is None:
        platformtools.dialog_notification('Trakt', 'Episodi non disponibili o Trakt non risponde')
        return
    # si toccano solo gli episodi da cambiare: niente doppioni nello storico
    episodes = _pick(progress if season is None else dict((n, progress[n]) for n in progress if n == season), not watched)
    number = sum(len(e) for e in episodes.values())
    if not number:
        platformtools.dialog_notification('Trakt', ('Gia visto: %s' if watched else 'Nessuna visione: %s') % name, sound=False)
        return
    count = '1 episodio' if number == 1 else '%d episodi' % number
    if watched:
        question = 'Segnare come visti su Trakt %s?\n%s' % (count, name)
    else:
        question = ('Togliere dai visti di Trakt %s?\n%s\nLe visioni vengono cancellate '
                    'dallo storico e non si possono recuperare.' % (count, name))
    if not platformtools.dialog_yesno('Trakt', question):
        return
    res = _api_post('/sync/history' if watched else '/sync/history/remove', _group_body(tmdb, episodes))
    if not _changed(res, 201 if watched else 200, 'added' if watched else 'deleted', 'shows'):
        logger.error('Trakt: episodi non aggiornati (HTTP %s)' % (res[0] if res else None))
        platformtools.dialog_notification('Trakt', 'Non aggiornato: titolo non trovato o Trakt non risponde')
        return
    _update_group(tmdb, episodes, watched, progress)
    platformtools.dialog_notification('Trakt', ('Segnato come visto: %s' if watched else 'Tolto dai visti: %s') % name, sound=False)
    platformtools.itemlist_refresh()


def _segna_gruppo_visto(target):
    _segna_gruppo(target, True)


def _segna_gruppo_non_visto(target):
    _segna_gruppo(target, False)


def _segna_visto(target):
    from platformcode import platformtools
    kind, tmdb, season, episode, body, name = target
    if _is_marked(_load_node(), kind, tmdb, season, episode):
        # niente doppioni nello storico
        platformtools.dialog_notification('Trakt', 'Gia visto: %s' % name, sound=False)
        return
    res = _api_post('/sync/history', body)
    if not _changed(res, 201, 'added', kind):
        logger.error('Trakt: visione non aggiunta (HTTP %s)' % (res[0] if res else None))
        platformtools.dialog_notification('Trakt', 'Non segnato: titolo non trovato o Trakt non risponde')
        return
    _mark_local(kind, tmdb, season, episode, sent=True)
    platformtools.dialog_notification('Trakt', 'Segnato come visto: %s' % name, sound=False)
    platformtools.itemlist_refresh()


def _segna_non_visto(target):
    from platformcode import platformtools
    kind, tmdb, season, episode, body, name = target
    if not platformtools.dialog_yesno('Trakt', 'Togliere dai visti di Trakt?\n%s\nLe visioni vengono cancellate '
                                               'dallo storico e non si possono recuperare.' % name):
        return
    res = _api_post('/sync/history/remove', body)
    if not _changed(res, 200, 'deleted', kind):
        logger.error('Trakt: visione non rimossa (HTTP %s)' % (res[0] if res else None))
        platformtools.dialog_notification('Trakt', 'Non rimosso: nessuna visione trovata o Trakt non risponde')
        return
    _unmark_local(kind, tmdb, season, episode)
    platformtools.dialog_notification('Trakt', 'Tolto dai visti: %s' % name, sound=False)
    platformtools.itemlist_refresh()


def _own_scrobble():
    # Come TMDb Helper, S4Me manda lo scrobble da solo, ma solo se script.trakt non e' attivo: con script.trakt
    # lo scrobble lo fa lui e il nostro sarebbe un doppione.
    try:
        if xbmc.getCondVisibility('System.AddonIsEnabled(script.trakt)'):
            return False
    except Exception:
        return False
    return bool(_get_token())


def _scrobble(action, item, progress, name=''):
    # action: start, pause, stop. Ritorna True se Trakt ha accettato (200, 201) o se la visione era gia
    # registrata (409)
    try:
        kind, tmdb, season, episode = item
        if kind == 'movies':
            body = {'movie': {'ids': {'tmdb': int(tmdb)}}}
        else:
            body = {'show': {'ids': {'tmdb': int(tmdb)}},
                    'episode': {'season': int(season), 'number': int(episode)}}
        return _scrobble_send(action, body, progress, name)
    except Exception:
        logger.error(traceback.format_exc())
        return False


def _scrobble_send(action, body, progress, name=''):
    try:
        body = dict(body)
        kind = 'movie' if 'movie' in body else 'episode'
        if not config.get_setting('trakt_scrobble_' + kind) and config.get_setting('trakt_scrobble_' + kind) is not None:
            return True                                  # scrobble di questo tipo spento nelle impostazioni
        body['progress'] = round(max(0.0, min(100.0, float(progress))), 2)
        res = _api_post('/scrobble/%s' % action, body)
        if action in ('pause', 'stop') and res and not res[0]:
            # connessione fallita (es. allo stop, tabella della cache DNS chiusa in quel momento dal launcher):
            # senza un secondo invio Trakt perderebbe il punto di ripresa o la visione
            time.sleep(2)
            res = _api_post('/scrobble/%s' % action, body)
        ok = bool(res) and res[0] in (200, 201, 409)
        logger.debug('Trakt: scrobble %s %s%% -> %s' % (action, body['progress'], res[0] if res else None))
        if ok and action in ('start', 'stop') and config.get_setting('trakt_scrobble_notify'):
            _notify('Scrobble: %s' % name if name else 'Scrobble eseguito')
        return ok
    except Exception:
        logger.error(traceback.format_exc())
        return False


def _rate_min():
    # "Tempo minimo di visione" per chiedere il voto, in percentuale (script.trakt: 75)
    value = config.get_setting('trakt_rate_min')
    return 75 if value in (None, '') else _to_int(value)


def _start_offset():
    # "Ritardo di inizio dello scrobble" in minuti, come in script.trakt
    return max(0, _to_int(config.get_setting('trakt_scrobble_offset'))) * 60


def _alt_body(player):
    # Titolo senza id TMDB: lo scrobble va per titolo e anno (impostazione "Scrobble per titolo"), come script.trakt
    try:
        tag = player.getVideoInfoTag()
        mediatype = tag.getMediaType()
        if mediatype == 'movie':
            title, year = tag.getTitle(), tag.getYear()
            if title:
                movie = {'title': title}
                if year:
                    movie['year'] = int(year)
                return {'movie': movie}
        elif mediatype == 'episode':
            show, season, episode = tag.getTVShowTitle(), tag.getSeason(), tag.getEpisode()
            if show and season >= 0 and episode > 0:
                return {'show': {'title': show}, 'episode': {'season': int(season), 'number': int(episode)}}
    except Exception:
        pass
    return None


def _playing_name(player, item):
    # Titolo per le finestre (voto a fine visione): serie per gli episodi, titolo per i film
    try:
        tag = player.getVideoInfoTag()
        return (tag.getTVShowTitle() if item[0] == 'shows' else tag.getTitle()) or tag.getTitle() or ''
    except Exception:
        return ''


def _track_alt(state, player):
    # Scrobble per titolo e anno: start all'inizio, il progresso si legge ogni giro. Lo stop lo manda update_all
    total = player.getTotalTime()
    if not total:
        return
    state['progress'] = max(0.0, min(100.0, player.getTime() / total * 100.0))
    state.setdefault('t0', time.time())
    if not state['started'] and time.time() - state['t0'] >= _start_offset():
        state['started'] = True
        thread = Thread(target=_scrobble_send, args=('start', state['alt'], state['progress'], state['name']))
        thread.daemon = True
        thread.start()


def _scrobble_async(state, action, item, progress):
    # non blocca il controllo ogni secondo del player
    def run():
        ok = _scrobble(action, item, progress, state.get('name', ''))
        if action == 'stop' and progress >= _watched_ratio() * 100 - 0.01:
            state['scrobbled'] = ok
    t = Thread(target=run)
    t.daemon = True
    t.start()


def _track_playback(state):
    # Chiamata ogni PLAYER_STEP secondi durante la riproduzione: appena si supera la soglia di S4Me il titolo viene
    # segnato nella cache locale. Senza script.trakt manda anche lo scrobble (start all'inizio, stop alla soglia).
    # state = {'item', 'done', 'changed', 'own', 'started', 'scrobbled', 'progress'}
    try:
        player = xbmc.Player()
        if not player.isPlayingVideo():
            return                           # video non ancora aperto: Kodi scriverebbe un errore a ogni lettura
        if state['item'] is None:
            state['item'] = _playing_item(player)
            if state['item']:
                state['name'] = _playing_name(player, state['item'])
            elif state['own'] and not state['alt'] and config.get_setting('trakt_scrobble_title'):
                state['alt'] = _alt_body(player)
                if state['alt']:
                    try:
                        state['name'] = player.getVideoInfoTag().getTVShowTitle() or player.getVideoInfoTag().getTitle()
                    except Exception:
                        pass
        if state['item'] is None:
            if state['alt']:
                _track_alt(state, player)
            return
        total = player.getTotalTime()
        if not (state['item'] and total):
            return
        current = player.getTime()
        # all'avvio e nei salti Kodi da per un attimo tempi assurdi, che farebbero segnare visto il titolo: vale solo una
        # lettura che segue la precedente, con la stessa durata e il tempo andato avanti in modo normale
        now, last = time.time(), state['last']
        state['last'] = (now, current, total)
        if current > total or not last or abs(total - last[2]) > 2 or not -1 <= current - last[1] <= now - last[0] + 3:
            state['over'], state['reads'] = None, 0
            return
        state['progress'] = current / total * 100.0
        if not state['paused'] and state['progress'] >= 1:
            state['paused'] = True               # gia durante il video: allo stop Kodi ridisegna subito la lista
            _pause_local(*(state['item'] + (state['progress'],)))
        state.setdefault('t0', now)
        if state['own'] and not state['started'] and now - state['t0'] >= _start_offset():
            state['started'] = True
            _scrobble_async(state, 'start', state['item'], state['progress'])
        if current < total * _watched_ratio():
            state['over'], state['reads'] = None, 0
            return
        state['over'] = state['over'] or now
        state['reads'] += 1
        if not state['done'] and state['reads'] >= WATCHED_READS and now - state['over'] >= WATCHED_SPAN:
            state['done'] = True
            state['changed'] = _mark_local(*state['item'])
            if state['changed']:
                _arm_refresh()
            if state['own']:
                # Trakt segna visto solo dall'80%: con una soglia di S4Me piu bassa lo stop resterebbe una pausa
                _scrobble_async(state, 'stop', state['item'], max(state['progress'], 80.0))
    except Exception:
        logger.debug('Trakt: tracking riproduzione: %s' % traceback.format_exc())


def _refresh_when_ready(tries=10, expected=None):
    # subito dopo lo stop la finestra puo essere ancora quella del video: si riprova per qualche secondo.
    # Servono piu conferme di seguito: con UpNext il video successivo e la scelta del server partono subito dopo lo stop
    monitor = xbmc.Monitor()
    calm = 0
    inizio = time.time()
    count = 0
    while count < tries + REFRESH_CALM:
        if _get_float_prop(LAUNCH_PROP) >= inizio and not _list_outdated():
            # nel frattempo la lista e' gia stata ridisegnata (da Kodi allo stop) con i dati di adesso:
            # un altro refresh sarebbe solo un doppio ridisegno
            return True
        if not _can_refresh():
            calm = 0
            if xbmc.Player().isPlaying():
                if time.time() - inizio > tries:
                    return False             # e' partito un altro video: alla sua fine ci pensa il controllo successivo
            elif time.time() - inizio < DIALOG_WAIT:
                # finestra aperta (la scelta del server si riapre se si ferma prima del visto): si aspetta che
                # venga chiusa senza contare i tentativi, poi la lista si ridisegna
                if monitor.waitForAbort(1):
                    return True
                continue
        elif calm < REFRESH_CALM:
            calm += 1
        else:
            done = _refresh_list(expected)
            if done is None:                     # si e' passati a un'altra lista: niente refresh
                return True
            if done:
                return True
        count += 1
        if monitor.waitForAbort(1):
            return True                          # Kodi si chiude
    return False


def ask_refresh_after_stop(expected, stop, salvato):
    # La ricarica la fa il servizio (service.py, onNotification): se il video e' partito da una voce cartella (i film degli
    # elenchi anime) Kodi resta in caricamento finche lo script non e' finito, e scarta le ricariche chieste da qui
    _set_prop(REFRESH_PROP, time.time())
    xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'JSONRPC.NotifyAll',
                                    'params': {'sender': 'plugin.video.s4me', 'message': 'ridisegna_lista',
                                               'data': {'expected': expected, 'stop': stop, 'salvato': salvato}}}))


def refresh_after_stop(expected, stop, salvato):
    # Lo stop e' gia confermato da Kodi e non parte un altro episodio: la lista si ridisegna subito, appena torna sullo
    # schermo. Se non torna entro qualche secondo (finestra aperta, altro video) si passa all'attesa prudente.
    # stop e salvato: quando e' finito il video e quando e' stato salvato il punto
    limite = time.time() + 10
    while time.time() < limite:
        # a volte Kodi ricarica la lista da solo allo stop: una seconda ricarica nel mezzo la lascia vuota per diversi
        # secondi. Lo si lascia finire e si rifa solo se aveva letto i dati prima del salvataggio
        disegnata = _get_float_prop('s4me.lista_disegnata')
        if disegnata >= max(stop, salvato):
            return
        in_corso = _get_float_prop('s4me.lista_chiesta') >= stop and disegnata < stop
        if not in_corso and not xbmc.getCondVisibility('Container.IsUpdating'):
            break
        xbmc.sleep(50)
    limite = time.time() + 5
    while time.time() < limite:
        chiesto = time.time()
        esito = _refresh_list(expected)
        if esito is None:
            return
        if esito:
            # Kodi scarta la richiesta se sta ancora caricando: si controlla che la lista sia davvero ripartita
            while time.time() - chiesto < 2:
                if _get_float_prop('s4me.lista_chiesta') >= chiesto:
                    return
                xbmc.sleep(50)
        else:
            xbmc.sleep(50)
    _refresh_when_ready(tries=30, expected=expected)


def update_all(full=True):
    # full=True (avvio del servizio): ricarica sempre i visti da Trakt, cosi una visione
    # tolta dal sito sparisce. full=False (dopo una riproduzione): ricarica solo se Trakt segnala modifiche
    logger.debug()
    # attese interrompibili: con sleep il thread non si accorge della chiusura di Kodi e la blocca
    monitor = xbmc.Monitor()
    if full:
        from core import trakt_extra
        if monitor.waitForAbort(20 + trakt_extra.startup_delay()):
            return
        while xbmc.Player().isPlaying():
            if monitor.waitForAbort(20):
                return
        sync_if_changed(force=True, full=True)
        try:
            # senza script.trakt i visti nella videoteca e nella libreria di Kodi li porta S4Me
            from platformcode import xbmc_videolibrary
            xbmc_videolibrary.visti_da_trakt_senza_script()
        except Exception:
            logger.error(traceback.format_exc())
        try:
            # voti dell'utente, e collezione se attiva
            from core import trakt_extra
            trakt_extra.sync_ratings()
            trakt_extra.kodi_ratings()
            from core import trakt_kodisync
            if trakt_kodisync.opt('on_update'):
                trakt_kodisync.run()
        except Exception:
            logger.error(traceback.format_exc())
        return

    before = _stamps()
    folder = xbmc.getInfoLabel('Container.FolderPath')
    folder = folder if 'plugin.video.s4me' in folder else None     # lista da cui parte la visione
    # attende l'avvio e poi la fine della riproduzione, controllando ogni secondo
    for _ in range(60):
        if xbmc.Player().isPlaying():
            break
        if monitor.waitForAbort(1):
            return
    state = {'item': None, 'done': False, 'changed': False, 'own': _own_scrobble(), 'started': False,
             'scrobbled': False, 'progress': 0.0, 'paused': False, 'last': None, 'over': None, 'reads': 0,
             'name': '', 'alt': None}
    while xbmc.Player().isPlaying():
        # senza script.trakt si segue il player per tutta la visione (serve il progresso per lo stop finale)
        if not state['done'] or (state['own'] and state['item'] is not None):
            _track_playback(state)
        if monitor.waitForAbort(PLAYER_STEP):
            break                            # Kodi si chiude: si salva comunque il punto
    if state['own'] and state['item'] and state['started'] and not state['scrobbled'] and state['progress'] >= 1:
        # visione interrotta sotto la soglia: Trakt salva il punto di ripresa
        _scrobble('stop', state['item'], state['progress'])
    if state['own'] and state['alt'] and state['started']:
        # titolo senza id: stop per titolo e anno, visto se oltre la soglia, altrimenti punto di ripresa
        seen = state['progress'] >= _watched_ratio() * 100 - 0.01
        _scrobble_send('stop', state['alt'], max(state['progress'], 80.0) if seen else state['progress'], state['name'])
    if state['item'] and not state['done']:
        _pause_local(*(state['item'] + (state['progress'],)))
    if state['item'] or state['alt']:
        _note_play_end()
        _drop_kodi_list_copies()
    if state['item'] and state['progress'] >= _rate_min():
        try:
            from core import trakt_extra
            trakt_extra.start_prompt(state['item'], state['name'])     # voto a fine visione, se attivo
        except Exception:
            logger.error(traceback.format_exc())
    paused_time = time.time()
    stop_time = time.time() - 1.5            # lo stop e' avvenuto al piu un ciclo di controllo fa
    refreshed = False
    shown = None
    if state['changed']:
        # spunta subito dalla cache locale: non si aspetta ne lo scrobble di script.trakt ne il download da Trakt
        shown = _watched_snapshot()
        if _get_float_prop(LAUNCH_PROP) >= stop_time:
            # Kodi ha gia rilanciato il plugin allo stop (con il segno attivo, quindi dalla cache):
            # un secondo refresh sarebbe solo un doppio ridisegno
            _set_prop(REFRESH_PROP, time.time())
            refreshed = True
        else:
            refreshed = _refresh_when_ready(expected=folder)
    elif state['item'] and not state['done'] and state['progress'] >= 1 \
            and _get_float_prop(LAUNCH_PROP) < paused_time:
        # video interrotto: la lista aperta deve mostrare subito l'icona da finire
        _refresh_when_ready(tries=30, expected=folder)
    elif folder and _list_outdated():
        # episodio successivo chiuso subito: la lista e' ancora quella disegnata prima dei segni precedenti
        refreshed = _refresh_when_ready(expected=folder)
        shown = _watched_snapshot()
    # script.trakt invia la visione a Trakt qualche secondo dopo lo stop: si chiede a Trakt (solo last_activities,
    # leggero) se e' arrivata, per tenere i dati allineati. La lista si ridisegna una seconda volta solo se quella
    # gia mostrata non conteneva quello che dice Trakt (altrimenti sarebbe un refresh inutile).
    # I dati possono essere aggiornati anche dal servizio: si confrontano i segni salvati.
    # Le richieste si fanno solo quando su Trakt puo essere cambiato qualcosa, sempre piu distanziate:
    # - video non partito o fermato subito: nessuna, su Trakt non cambia nulla
    # - fermato prima della soglia del visto: una sola, per il punto di ripresa
    # - segnato come visto: al massimo cinque, finche Trakt non lo conferma
    if not state['item'] or state['progress'] < 1:
        return
    for attesa in ((3, 6, 12, 24, 45) if state['done'] else (10,)):
        if monitor.waitForAbort(attesa):
            return
        sync_if_changed(force=True, full=False)
        if _stamps() != before:
            # si ridisegna solo se la lista sullo schermo non mostra ancora quello che dice Trakt
            if _list_outdated() or (not refreshed and _watched_snapshot() != shown):
                _refresh_when_ready(expected=folder)
            return


# ---------- Liste del canale TMDb: "Continua a guardare" e "Prossimi episodi" ----------
# Come in TMDb Helper: le pause di Trakt dalla piu recente, e il primo episodio da vedere di ogni serie iniziata

NEXT_LIMIT = 50


def is_active():
    # vero con l'accesso fatto e la sincronizzazione accesa
    return bool(config.get_setting('trakt_sync')) and is_logged_in()


def is_watched(tmdb, season=None, episode=None):
    return _is_marked(_load_node(), 'movies' if episode is None else 'shows', str(tmdb), season, episode)


def _hidden_shows():
    # id TMDB delle serie abbandonate o nascoste su Trakt: i prossimi episodi le escludono gia, le pause no
    hidden = set()
    for section in ('dropped', 'progress_watched'):
        for it in _fetch_all('/users/hidden/%s' % section, {'type': 'show'}, 100) or []:
            hidden.add(str(((it.get('show') or {}).get('ids') or {}).get('tmdb')))
    return hidden


def continue_watching():
    # Film ed episodi lasciati a meta: [{'tmdb', 'season', 'episode', 'pausa': [percentuale, data]}], dal piu recente.
    # Di ogni serie solo l'episodio in pausa piu recente. Lista vuota se Trakt non risponde
    items = _fetch_all('/sync/playback', {}, 100)
    if items is None:
        logger.error('Trakt: titoli in pausa non disponibili')
        return []
    sync_if_changed()
    node = _load_node()
    node['playback'] = {'movies': _parse_playback([x for x in items if x.get('movie')], 'movies'),
                        'shows': _parse_playback([x for x in items if x.get('show')], 'shows')}
    # le pause appena fatte che Trakt non ha ancora registrato (node non si salva)
    for kind in ('movies', 'shows'):
        _apply_paused(node, kind)
    found = [{'tmdb': tmdb, 'season': None, 'episode': None, 'pausa': value}
             for tmdb, value in node['playback']['movies'].items()
             if not _is_marked(node, 'movies', tmdb, None, None)]
    hidden = _hidden_shows() if node['playback']['shows'] else ()
    for tmdb, episodes in node['playback']['shows'].items():
        if tmdb in hidden:
            continue
        paused = []
        for key, value in episodes.items():
            season, episode = [int(n) for n in key.split('x')]
            if not _is_marked(node, 'shows', tmdb, season, episode):
                paused.append({'tmdb': tmdb, 'season': season, 'episode': episode, 'pausa': value})
        if paused:
            found.append(max(paused, key=lambda x: x['pausa'][1]))
    return sorted([x for x in found if x['tmdb'].isdigit()], key=lambda x: x['pausa'][1], reverse=True)


def next_episodes(page=1):
    # Primo episodio da vedere delle serie iniziate: ([{'tmdb', 'season', 'episode'}], altre pagine si o no), dalla serie
    # vista piu di recente. Lista vuota se Trakt non risponde
    res = _api_get('/sync/progress/up_next_nitro', {'intent': 'continue', 'limit': NEXT_LIMIT, 'page': page})
    if not res or res[0] != 200 or not isinstance(res[1], list):
        logger.error('Trakt: prossimi episodi non disponibili')
        return [], False
    sync_if_changed(['shows'])
    found = []
    for it in res[1]:
        try:
            progress = it['progress']
            episode = progress['next_episode']
            if _epoch(episode.get('first_aired')) > time.time():
                continue                             # non ancora uscito
            found.append(({'tmdb': str(int(it['show']['ids']['tmdb'])), 'season': int(episode['season']),
                           'episode': int(episode['number'])}, _epoch(progress.get('last_watched_at'))))
        except (KeyError, TypeError, ValueError):
            continue
    found.sort(key=lambda x: x[1], reverse=True)
    return [x[0] for x in found], len(res[1]) >= NEXT_LIMIT


# ---------- Menu "Trakt" del canale TMDb, come quello di TMDb Helper ----------

TITLES_PAGE = 20
CALENDAR_DAYS = 14
# elenchi uguali per tutti, anche senza accesso: gia in ordine e a pagine
PUBLIC_LISTS = {'tendenza': '/%s/trending', 'popolari': '/%s/popular', 'piu_visti': '/%s/played/weekly',
                'attesi': '/%s/anticipated', 'botteghino': '/%s/boxoffice'}
# elenchi dell'account: (indirizzo, campi per l'ordine). Si leggono interi, perche Trakt non li da in quest'ordine
OWN_LISTS = {'watchlist': ('/users/me/watchlist/%s', ('listed_at',)),
             'collezione': ('/users/me/collection/%s', ('collected_at', 'last_collected_at')),
             'preferiti': ('/users/me/favorites/%s', ('listed_at',)),
             'recenti': ('/users/me/watched/%s', ('last_watched_at',)),
             'miei_piu_visti': ('/users/me/watched/%s', ('plays',))}


def _title_id(entry, kind):
    # id TMDB del film o della serie: alcuni elenchi danno il titolo da solo, altri dentro 'movie' o 'show'
    title = entry.get('movie' if kind == 'movies' else 'show') or entry
    return _to_int((title.get('ids') or {}).get('tmdb'))


def _sort_value(entry, fields):
    value = next((entry[f] for f in fields if entry.get(f)), 0)
    return value if isinstance(value, int) else _epoch(value)


def title_list(name, kind, page=1, intero=False):
    # Una pagina di un elenco di film (kind 'movies') o serie ('shows'): ([id TMDB], altre pagine si o no).
    # intero: tutto l'elenco dell'account, senza pagine. None se Trakt non risponde
    if name in PUBLIC_LISTS:
        code, items, headers = _request('%s%s?%s' % (API_URL, PUBLIC_LISTS[name] % kind,
                                                     urlencode({'page': page, 'limit': TITLES_PAGE})))
        if code != 200 or not isinstance(items, list):
            logger.error('Trakt: elenco %s non riuscito (HTTP %s)' % (name, code))
            return None
        more = page < _to_int(_header(headers, 'X-Pagination-Page-Count'))
    else:
        if name == 'consigliati':
            res = _api_get('/recommendations/%s' % kind, {'limit': 100, 'ignore_collected': 'true',
                                                          'ignore_watchlisted': 'true'})
            items = res[1] if res and res[0] == 200 and isinstance(res[1], list) else None
        elif name == 'da_guardare':
            # come "Still to Watch" di TMDb Helper: la watchlist senza i titoli gia visti
            items = _fetch_all('/users/me/watchlist/%s' % kind, {}, 100)
            seen = _fetch_all('/users/me/watched/%s' % kind, {}, 100) if items else []
            if items is None or seen is None:
                items = None
            else:
                watched = set(_title_id(x, kind) for x in seen)
                items = [x for x in items if _title_id(x, kind) not in watched]
                items.sort(key=lambda x: _sort_value(x, ('listed_at',)), reverse=True)
        else:
            path, fields = OWN_LISTS[name]
            items = _fetch_all(path % kind, {}, 100)
            if items:
                items.sort(key=lambda x: _sort_value(x, fields), reverse=True)
        if items is None:
            logger.error('Trakt: elenco %s non disponibile' % name)
            return None
        if intero:
            more = False
        else:
            start = (page - 1) * TITLES_PAGE
            more = len(items) > start + TITLES_PAGE
            items = items[start:start + TITLES_PAGE]
    return [x for x in (_title_id(it, kind) for it in items) if x], more


def my_calendar(path='/calendars/my/shows', days=CALENDAR_DAYS, day=None):
    # Episodi in uscita da oggi: [{'tmdb', 'season', 'episode', 'date'}], data locale. None se Trakt non risponde.
    # path: le serie seguite, le loro prime puntate (/premieres), le serie nuove (/new) o tutte (/calendars/all/shows).
    # day = 'AAAA-MM-GG': solo le uscite di quel giorno.
    # Trakt ragiona in UTC: si parte dal giorno prima e si scartano gli episodi fuori dai giorni chiesti
    if day:
        y, m, d = [int(x) for x in day.split('-')]
        begin = time.mktime((y, m, d, 0, 0, 0, 0, 0, -1))
        days = 1
    else:
        begin = time.time()
    start = time.strftime('%Y-%m-%d', time.gmtime(begin - 86400))
    res = _api_get('%s/%s/%d' % (path, start, days + 2))
    if not res or res[0] != 200 or not isinstance(res[1], list):
        logger.error('Trakt: calendario %s non disponibile' % path)
        return None
    first = day or time.strftime('%Y-%m-%d')
    last = time.strftime('%Y-%m-%d', time.localtime(begin + (days - 1) * 86400))
    found = []
    for it in res[1]:
        aired, episode, tmdb = _epoch(it.get('first_aired')), it.get('episode') or {}, _title_id(it, 'shows')
        date = time.strftime('%Y-%m-%d', time.localtime(aired))
        if tmdb and aired and first <= date <= last:
            found.append((aired, {'tmdb': tmdb, 'season': _to_int(episode.get('season')),
                                  'episode': _to_int(episode.get('number')), 'date': date}))
    return [x[1] for x in sorted(found, key=lambda x: x[0])]


# ---------- Dati di visione: eliminare, salvare e ripristinare ----------
# Punti locali: tabelle viewed e viewed_time di db.sqlite, piu resume_local per i video senza TMDB (RaiPlay,
# Mediaset...) e continua_canale per "Continua a guardare" dei canali anime. Dati di Trakt salvati qui: trakt_sync.json e la lista
# salvata per il ridisegno. L'accesso a Trakt (trakt_data.json) non si tocca mai.

WATCH_BACKUP_VERSION = 1


def _local_tables():
    from core import db
    return db, db['viewed'], db['viewed_time']


def _solo_locali(tabella):
    # le voci "tmdb:" (visto e durata) e le copie con l'indirizzo del sito riguardano titoli gia contati in viewed
    return len([k for k in tabella.keys() if not str(k).startswith('tmdb:') and not (tabella[k] or {}).get('copia')])


def count_local_points():
    db, viewed, times = _local_tables()
    try:
        return len(viewed) + _solo_locali(db['resume_local'])
    finally:
        db.close()


def count_continua():
    # titoli negli elenchi "Continua a guardare" dei canali
    from core import db
    try:
        tabella = db['continua_canale']
        return sum(len(tabella[k] or {}) for k in tabella.keys())
    finally:
        db.close()


def clear_local_points():
    # punti di ripresa salvati da S4Me su questo dispositivo, con gli elenchi "Continua a guardare" dei canali
    db, viewed, times = _local_tables()
    try:
        local = db['resume_local']
        removed = len(viewed) + _solo_locali(local)
        viewed.clear()
        times.clear()
        local.clear()
        db['continua_canale'].clear()
        return removed
    finally:
        db.close()


def clear_trakt_cache():
    # copia locale dei dati di Trakt: si riscarica alla prossima sincronizzazione. L'account non cambia
    global _playback_node
    with _sync_lock:
        removed = False
        for path in (_sync_path(), _listing_path()):
            try:
                if os.path.exists(path):
                    os.remove(path)
                    removed = True
            except Exception:
                logger.error(traceback.format_exc())
        _playback_node = None
    _set_prop(REFRESH_PROP, '')
    return removed


def export_watch_data(folder):
    # un solo file JSON con i punti locali e la copia dei dati di Trakt. Ritorna il percorso del file
    db, viewed, times = _local_tables()
    try:
        data = {'s4me_watch_backup': WATCH_BACKUP_VERSION, 'created': int(time.time()),
                'viewed': dict((k, viewed[k]) for k in viewed.keys()),
                'viewed_time': dict((k, times[k]) for k in times.keys()),
                'resume_local': dict((k, db['resume_local'][k]) for k in db['resume_local'].keys()),
                'continua_canale': dict((k, db['continua_canale'][k]) for k in db['continua_canale'].keys()),
                'trakt': _load_node()}
    finally:
        db.close()
    from core import filetools
    name = 'S4Me_dati_visione_%s.json' % time.strftime('%Y%m%d_%H%M')
    path = filetools.join(folder, name)
    if not filetools.write(path, json.dumps(data, indent=1)):
        return None
    return path


def import_watch_data(path):
    # rimette i dati di un file salvato con export_watch_data. Ritorna il numero di punti locali, None se il file
    # non e' una copia di S4Me
    from core import filetools
    try:
        data = json.loads(filetools.read(path) or '')
    except Exception:
        return None
    if not isinstance(data, dict) or data.get('s4me_watch_backup') != WATCH_BACKUP_VERSION:
        return None
    viewed_data = data.get('viewed') or {}
    times_data = data.get('viewed_time') or {}
    # una copia fatta prima di resume_local non lo contiene: in quel caso quei punti restano come sono
    local_data = data.get('resume_local')
    continua_data = data.get('continua_canale')
    if not isinstance(viewed_data, dict) or not isinstance(times_data, dict) \
            or (local_data is not None and not isinstance(local_data, dict)) \
            or (continua_data is not None and not isinstance(continua_data, dict)):
        return None
    db, viewed, times = _local_tables()
    try:
        viewed.clear()
        times.clear()
        for k, v in viewed_data.items():
            viewed[k] = v
        for k, v in times_data.items():
            times[k] = v
        if local_data is not None:
            local = db['resume_local']
            local.clear()
            for k, v in local_data.items():
                local[k] = v
        if continua_data is not None:
            continua = db['continua_canale']
            continua.clear()
            for k, v in continua_data.items():
                continua[k] = v
    finally:
        db.close()
    node = data.get('trakt')
    if isinstance(node, dict) and node:
        global _playback_node
        with _sync_lock:
            _save_node(node)
            _playback_node = None
            try:
                if os.path.exists(_listing_path()):
                    os.remove(_listing_path())
            except Exception:
                pass
    return len(viewed_data) + len(local_data or {})
