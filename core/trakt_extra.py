# -*- coding: utf-8 -*-
# -*- Funzioni Trakt che prima erano solo di script.trakt: voti, watchlist, collezione, sincronizzazione manuale -*-
# Crediti: comportamento, voci e valori di serie ripresi da script.trakt di Trakt.tv e Razzeee
# (https://github.com/trakt/script.trakt). Le API sono quelle di Trakt: https://trakt.tv

import re
import time
import traceback
from threading import Thread

import xbmc

from core import trakt_tools as tt
from platformcode import config, logger

RATINGS = ((10, 'Capolavoro'), (9, 'Superbo'), (8, 'Ottimo'), (7, 'Buono'), (6, 'Discreto'),
           (5, 'Medio'), (4, 'Mediocre'), (3, 'Scarso'), (2, 'Pessimo'), (1, 'Orribile'))
RATING_KINDS = ('movies', 'shows', 'seasons', 'episodes')
RATING_CHECK = 900                 # secondi tra due controlli dei voti mentre si sfogliano le liste
COLLECTION_LIMIT = 250

_ratings_checked = 0
_ratings_busy = False


# ---------- Titolo scelto dal menu ----------

def _target(item):
    # Film, serie, stagione o episodio per le richieste a Trakt:
    # {'type': movie|show|season|episode, 'tmdb', 'season', 'episode', 'name'} oppure None
    info = item.infoLabels or {}
    tmdb = str(info.get('tmdb_id') or '')
    if not tmdb.isdigit():
        return None
    if item.contentType == 'movie':
        return {'type': 'movie', 'tmdb': tmdb, 'name': item.contentTitle or item.fulltitle or item.title}
    name = item.contentSerieName or item.fulltitle or item.title
    try:
        if item.contentType == 'episode':
            season, episode = int(info.get('season')), int(info.get('episode'))
            return {'type': 'episode', 'tmdb': tmdb, 'season': season, 'episode': episode,
                    'name': '%s %dx%02d' % (name, season, episode)}
        if tt._is_season(info):
            season = int(info.get('season'))
            return {'type': 'season', 'tmdb': tmdb, 'season': season, 'name': '%s - Stagione %d' % (name, season)}
    except (TypeError, ValueError):
        return None
    return {'type': 'show', 'tmdb': tmdb, 'name': name}


def _body(t, rating=None):
    extra = {} if rating is None else {'rating': int(rating)}
    ids = {'tmdb': int(t['tmdb'])}
    kind = t['type']
    if kind == 'movie':
        return {'movies': [dict({'ids': ids}, **extra)]}
    if kind == 'show':
        return {'shows': [dict({'ids': ids}, **extra)]}
    if kind == 'season':
        return {'shows': [{'ids': ids, 'seasons': [dict({'number': t['season']}, **extra)]}]}
    return {'shows': [{'ids': ids, 'seasons': [{'number': t['season'],
                                                'episodes': [dict({'number': t['episode']}, **extra)]}]}]}


def _total(res, ok, field):
    # Quanti elementi ha toccato Trakt. None se la richiesta e' fallita
    if not res or res[0] not in ok or not isinstance(res[1], dict):
        return None
    return sum(tt._to_int(v) for v in (res[1].get(field) or {}).values())


def _notify(text):
    from platformcode import platformtools
    platformtools.dialog_notification('Trakt', text, sound=False)


def _refresh_list():
    try:
        from platformcode import platformtools
        platformtools.itemlist_refresh()
    except Exception:
        logger.error(traceback.format_exc())


# ---------- Voti ----------

def _local_rating(node, t):
    box = node.get('ratings') or {}
    kind = t['type']
    if kind == 'movie':
        return (box.get('movies') or {}).get(t['tmdb'])
    if kind == 'show':
        return (box.get('shows') or {}).get(t['tmdb'])
    if kind == 'season':
        return ((box.get('seasons') or {}).get(t['tmdb']) or {}).get(str(t['season']))
    return ((box.get('episodes') or {}).get(t['tmdb']) or {}).get('%dx%d' % (t['season'], t['episode']))


def _store_rating(t, rating):
    # rating None: voto tolto
    locked = False
    try:
        locked = tt._sync_lock.acquire(True, 5)
        node = tt._load_node()
        box = node.setdefault('ratings', dict((k, {}) for k in RATING_KINDS))
        for k in RATING_KINDS:
            box.setdefault(k, {})
        kind = t['type']
        if kind in ('movie', 'show'):
            target, key = box['movies' if kind == 'movie' else 'shows'], t['tmdb']
        elif kind == 'season':
            target, key = box['seasons'].setdefault(t['tmdb'], {}), str(t['season'])
        else:
            target, key = box['episodes'].setdefault(t['tmdb'], {}), '%dx%d' % (t['season'], t['episode'])
        if rating is None:
            target.pop(key, None)
        else:
            target[key] = int(rating)
        tt._save_node(node)
    except Exception:
        logger.error(traceback.format_exc())
    finally:
        if locked:
            tt._sync_lock.release()


def ask_rating(name, current=None):
    # Finestra del voto: ritorna 1 a 10, 0 per togliere il voto, None se si annulla
    from platformcode import platformtools
    labels = ['%d  %s' % (n, text) for n, text in RATINGS]
    default = current or (tt._to_int(config.get_setting('trakt_rate_default')) or 7)       # "Voto predefinito"
    pre = next((i for i, (n, _) in enumerate(RATINGS) if n == default), 0)
    title = 'Vota: %s' % name
    if current:
        labels.append('Togli il voto (attuale %d)' % current)
    choice = platformtools.dialog_select(title, labels, preselect=pre)
    if choice < 0:
        return None
    if choice >= len(RATINGS):
        return 0
    return RATINGS[choice][0]


def set_rating(t, rating, refresh=True):
    # rating 1 a 10 per votare, 0 per togliere il voto
    if rating:
        res = tt._api_post('/sync/ratings', _body(t, rating))
        done = _total(res, (200, 201), 'added')
        if not done:
            logger.error('Trakt: voto non salvato (HTTP %s)' % (res[0] if res else None))
            _notify('Voto non salvato: titolo non trovato o Trakt non risponde')
            return False
        _store_rating(t, rating)
        kodi_ratings_later()
        _notify('Voto %d salvato: %s' % (rating, t['name']))
    else:
        res = tt._api_post('/sync/ratings/remove', _body(t))
        done = _total(res, (200, 201), 'deleted')
        if not done:
            logger.error('Trakt: voto non tolto (HTTP %s)' % (res[0] if res else None))
            _notify('Voto non tolto: nessun voto trovato o Trakt non risponde')
            return False
        _store_rating(t, None)
        kodi_ratings_later(t)
        _notify('Voto tolto: %s' % t['name'])
    if refresh:
        _refresh_list()
    return True


def _rate_again():
    return bool(config.get_setting('trakt_rate_again'))


def rate_menu(t):
    current = _local_rating(tt._load_node(), t)
    if current and not _rate_again():
        _notify('Gia votato (%d): %s' % (current, t['name']))      # "Permetti di votare di nuovo", spento
        return
    rating = ask_rating(t['name'], current)
    if rating is None:
        return
    if current and rating == current:
        rating = 0                                       # stesso voto con il nuovo voto permesso: lo toglie
    set_rating(t, rating)


RATED_PROP = 's4me.trakt_rate_asked'
PLOT_PREFIX = 'Il tuo voto su Trakt: '


def plot_with_rating(info, rating):
    # Il voto utente di Kodi non e' visibile in tutte le skin: si mostra anche in cima alla trama (solo nelle liste)
    plot = info.get('plot') or ''
    if plot.startswith(PLOT_PREFIX):
        plot = plot.split('\n', 1)[1] if '\n' in plot else ''
    if rating:
        info['plot'] = '%s%d/10\n%s' % (PLOT_PREFIX, rating, plot)
    elif 'plot' in info and info['plot'] != plot:
        info['plot'] = plot


def strip_rating_plot(info):
    # Prima di salvare in videoteca: la riga del voto non deve finire nella trama salvata
    plot_with_rating(info, 0)


def _already_asked(key):
    # La finestra puo' partire da due controlli (lista e videoteca): una sola volta per titolo
    try:
        import xbmcgui
        win = xbmcgui.Window(10000)
        last = win.getProperty(RATED_PROP).split('|')
        if len(last) == 2 and last[0] == key and time.time() - tt._to_int(last[1]) < 300:
            return True
        win.setProperty(RATED_PROP, '%s|%d' % (key, time.time()))
    except Exception:
        pass
    return False


def prompt_after_play(item, name):
    # Voto a fine visione (impostazione "Chiedi il voto a fine visione"). item = (kind, tmdb, stagione, episodio)
    # come lo legge _playing_item, name = titolo letto dal player durante la visione.
    # Si chiede solo se nel frattempo non e' partito un altro video e se il titolo non ha gia un voto
    try:
        mode = tt._to_int(config.get_setting('trakt_rate_end'))
        kind, tmdb, season, episode = item
        wanted = (kind == 'movies' and mode in (1, 3)) or (kind == 'shows' and mode in (2, 3))
        logger.info('Trakt: voto a fine visione: %s %s %sx%s, impostazione %s, accesso %s' %
                    (kind, tmdb, season, episode, mode, bool(tt._get_token())))
        if not wanted or not tt._get_token():
            return
        if _already_asked('%s:%s:%s:%s' % item):
            logger.info('Trakt: voto a fine visione gia chiesto per questo titolo')
            return
        monitor = xbmc.Monitor()
        if monitor.waitForAbort(3) or xbmc.Player().isPlaying():
            logger.info('Trakt: voto a fine visione non chiesto, sta partendo un altro video')
            return
        if kind == 'movies':
            t = {'type': 'movie', 'tmdb': str(tmdb), 'name': name}
        else:
            t = {'type': 'episode', 'tmdb': str(tmdb), 'season': int(season), 'episode': int(episode),
                 'name': '%s %dx%02d' % (name, int(season), int(episode))}
        current = _local_rating(tt._load_node(), t)
        if current and not _rate_again():
            logger.info('Trakt: voto a fine visione non chiesto, titolo gia votato')
            return
        rating = ask_rating(t['name'], current)
        if rating is None:
            return
        if current and rating == current:
            rating = 0
        if rating or current:
            set_rating(t, rating, refresh=False)
    except Exception:
        logger.error(traceback.format_exc())


def prompt_for_item(item):
    # Dal controllo della videoteca/lista (platformcode.xbmc_videolibrary): stessa finestra, partendo dall'Item
    try:
        info = item.infoLabels or {}
        tmdb = str(info.get('tmdb_id') or '')
        if not tmdb.isdigit():
            return
        if item.contentType == 'movie':
            start_prompt(('movies', tmdb, None, None), item.contentTitle or item.fulltitle or item.title)
        elif item.contentType == 'episode':
            start_prompt(('shows', tmdb, int(info.get('season')), int(info.get('episode'))),
                         item.contentSerieName or item.fulltitle or item.title)
    except Exception:
        logger.error(traceback.format_exc())


def start_prompt(item, name):
    # Dal servizio: finestra del voto in un thread, senza fermare il resto del controllo di fine visione
    if not item:
        return
    thread = Thread(target=prompt_after_play, args=(item, name))
    thread.daemon = True
    thread.start()


def _parse_ratings(kind, items, data):
    for it in items:
        try:
            rating = int(it['rating'])
            if kind == 'movies':
                data['movies'][str(it['movie']['ids']['tmdb'])] = rating
                continue
            tmdb = str(it['show']['ids']['tmdb'])
            if kind == 'shows':
                data['shows'][tmdb] = rating
            elif kind == 'seasons':
                data['seasons'].setdefault(tmdb, {})[str(it['season']['number'])] = rating
            else:
                data['episodes'].setdefault(tmdb, {})['%dx%d' % (int(it['episode']['season']),
                                                                  int(it['episode']['number']))] = rating
        except (KeyError, TypeError, ValueError):
            continue


def sync_ratings(force=False):
    # Voti dell'utente da Trakt nella cache locale. Si riscarica solo se Trakt segnala voti nuovi.
    # Ritorna True se i dati sono cambiati
    if not tt._get_token():
        return False
    res = tt._api_get('/sync/last_activities')
    if not (res and res[0] == 200 and isinstance(res[1], dict)):
        return False
    stamp = '|'.join(str((res[1].get(k) or {}).get('rated_at')) for k in RATING_KINDS)
    node = tt._load_node()
    if not force and node.get('ratings_stamp') == stamp and 'ratings' in node:
        return False
    data = dict((k, {}) for k in RATING_KINDS)
    for kind in RATING_KINDS:
        items = tt._fetch_all('/sync/ratings/%s' % kind, {}, COLLECTION_LIMIT)
        if items is None:
            return False
        _parse_ratings(kind, items, data)
    locked = False
    try:
        locked = tt._sync_lock.acquire(True, 5)
        if not locked:
            return False
        node = tt._load_node()
        node['ratings'] = data
        node['ratings_stamp'] = stamp
        tt._save_node(node)
        return True
    finally:
        if locked:
            tt._sync_lock.release()


def sync_ratings_later():
    # Dalle liste: un controllo ogni RATING_CHECK secondi, in un thread, senza far aspettare la lista
    global _ratings_checked, _ratings_busy
    if _ratings_busy or time.time() - _ratings_checked < RATING_CHECK or not tt._get_token():
        return
    _ratings_busy = True
    _ratings_checked = time.time()

    def run():
        global _ratings_busy
        try:
            sync_ratings()
        except Exception:
            logger.error(traceback.format_exc())
        finally:
            _ratings_busy = False
    thread = Thread(target=run)
    thread.daemon = True
    thread.start()


def rating_for_info(info, ratings):
    # Voto dell'utente per un elemento di lista (infoLabels), 0 se non c'e'
    try:
        tmdb = str(info.get('tmdb_id') or '')
        mediatype = info.get('mediatype')
        if not tmdb or not ratings:
            return 0
        if mediatype == 'movie':
            return (ratings.get('movies') or {}).get(tmdb) or 0
        if tt._is_season(info):
            return ((ratings.get('seasons') or {}).get(tmdb) or {}).get(str(info.get('season'))) or 0
        if mediatype == 'tvshow':
            return (ratings.get('shows') or {}).get(tmdb) or 0
        if mediatype == 'episode':
            key = '%dx%d' % (int(info.get('season')), int(info.get('episode')))
            return ((ratings.get('episodes') or {}).get(tmdb) or {}).get(key) or 0
    except Exception:
        pass
    return 0


# ---------- Watchlist e collezione ----------

def _list_action(t, path, field, done_text, same_text, fail_text, same_fields=()):
    res = tt._api_post(path, _body(t))
    count = _total(res, (200, 201), field)
    if count:
        _notify('%s: %s' % (done_text, t['name']))
        return True
    if any(_total(res, (200, 201), f) for f in same_fields):
        _notify('%s: %s' % (same_text, t['name']))
        return True
    logger.error('Trakt: %s non riuscito (HTTP %s)' % (path, res[0] if res else None))
    _notify(fail_text)
    return False


def watchlist_add(t):
    _list_action(t, '/sync/watchlist', 'added', 'Aggiunto alla watchlist', 'Gia nella watchlist',
                 'Non aggiunto: titolo non trovato o Trakt non risponde', ('existing',))


def watchlist_remove(t):
    _list_action(t, '/sync/watchlist/remove', 'deleted', 'Tolto dalla watchlist', '',
                 'Non tolto: titolo non presente nella watchlist o Trakt non risponde')


def collection_add(t):
    _list_action(t, '/sync/collection', 'added', 'Aggiunto alla collezione', 'Gia nella collezione',
                 'Non aggiunto: titolo non trovato o Trakt non risponde', ('existing', 'updated'))


def collection_remove(t):
    _list_action(t, '/sync/collection/remove', 'deleted', 'Tolto dalla collezione', '',
                 'Non tolto: titolo non presente nella collezione o Trakt non risponde')


# ---------- Collezione automatica dalla videoteca ----------

def _library_titles():
    # (film {tmdb}, serie {tmdb: {stagione: {episodi}}}) presenti nella videoteca di S4Me
    from core import filetools, videolibrarytools
    movies, shows = set(), {}
    for folder in filetools.listdir(videolibrarytools.MOVIES_PATH) or []:
        path = filetools.join(videolibrarytools.MOVIES_PATH, folder)
        for name in filetools.listdir(path) or []:
            if name.endswith('.nfo'):
                try:
                    tmdb = str(videolibrarytools.read_nfo(filetools.join(path, name))[1].infoLabels.get('tmdb_id') or '')
                except Exception:
                    tmdb = ''
                if tmdb.isdigit():
                    movies.add(tmdb)
                break
    for folder in filetools.listdir(videolibrarytools.TVSHOWS_PATH) or []:
        path = filetools.join(videolibrarytools.TVSHOWS_PATH, folder)
        nfo = filetools.join(path, 'tvshow.nfo')
        if not filetools.isfile(nfo):
            continue
        try:
            tmdb = str(videolibrarytools.read_nfo(nfo)[1].infoLabels.get('tmdb_id') or '')
        except Exception:
            tmdb = ''
        if not tmdb.isdigit():
            continue
        seasons = shows.setdefault(tmdb, {})
        for name in filetools.listdir(path) or []:
            m = re.match(r'^(\d+)x(\d+)', name) if name.endswith('.strm') else None
            if m:
                seasons.setdefault(int(m.group(1)), set()).add(int(m.group(2)))
    return movies, shows


def _collection_ids():
    # Cosa c'e' nella collezione di Trakt: (film {tmdb}, serie {tmdb}). None se Trakt non risponde
    movies = tt._fetch_all('/sync/collection/movies', {}, COLLECTION_LIMIT)
    shows = tt._fetch_all('/sync/collection/shows', {}, COLLECTION_LIMIT)
    if movies is None or shows is None:
        return None
    m = set(str(it['movie']['ids']['tmdb']) for it in movies if (it.get('movie') or {}).get('ids', {}).get('tmdb'))
    s = set(str(it['show']['ids']['tmdb']) for it in shows if (it.get('show') or {}).get('ids', {}).get('tmdb'))
    return m, s


def _batches(items, size=100):
    items = list(items)
    for i in range(0, len(items), size):
        yield items[i:i + size]


def sync_collection(clean=None):
    # Titoli della videoteca nella collezione di Trakt. clean=True toglie anche quelli non piu in videoteca.
    # Ritorna (aggiunti, tolti) oppure None se non e' stato possibile
    if clean is None:
        clean = bool(config.get_setting('trakt_collection_clean'))
    library_movies, library_shows = _library_titles()
    online = _collection_ids()
    if online is None:
        return None
    online_movies, online_shows = online
    added = removed = 0

    new_movies = sorted(library_movies - online_movies)
    for chunk in _batches(new_movies):
        res = tt._api_post('/sync/collection', {'movies': [{'ids': {'tmdb': int(x)}} for x in chunk]})
        added += _total(res, (200, 201), 'added') or 0
    for chunk in _batches(sorted(library_shows)):
        body = {'shows': [{'ids': {'tmdb': int(x)},
                           'seasons': [{'number': s, 'episodes': [{'number': e} for e in sorted(library_shows[x][s])]}
                                       for s in sorted(library_shows[x])]} for x in chunk if library_shows[x]]}
        if body['shows']:
            res = tt._api_post('/sync/collection', body)
            added += _total(res, (200, 201), 'added') or 0

    if clean:
        gone_movies = sorted(online_movies - library_movies)
        for chunk in _batches(gone_movies):
            res = tt._api_post('/sync/collection/remove', {'movies': [{'ids': {'tmdb': int(x)}} for x in chunk]})
            removed += _total(res, (200, 201), 'deleted') or 0
        gone_shows = sorted(online_shows - set(library_shows))
        for chunk in _batches(gone_shows):
            res = tt._api_post('/sync/collection/remove', {'shows': [{'ids': {'tmdb': int(x)}} for x in chunk]})
            removed += _total(res, (200, 201), 'deleted') or 0
    logger.info('Trakt: collezione allineata, aggiunti %d, tolti %d' % (added, removed))
    return added, removed


# ---------- Sincronizzazione manuale ----------

def sync_now(silent=False):
    # Come "Sincronizza" di script.trakt: visti, punti di ripresa, voti, e se attiva la collezione
    from platformcode import platformtools
    if not tt._get_token():
        if not silent:
            platformtools.dialog_notification('Trakt', 'Accesso a Trakt non eseguito')
        return False
    if not silent:
        _notify('Sincronizzazione con Trakt in corso')
    try:
        tt.sync_if_changed(force=True, full=True)
        try:
            from platformcode import xbmc_videolibrary
            xbmc_videolibrary.visti_da_trakt_senza_script()
        except Exception:
            logger.error(traceback.format_exc())
        sync_ratings(force=True)
        _safe(kodi_ratings)
        from core import trakt_kodisync
        trakt_kodisync.run(manual=not silent)
    except Exception:
        logger.error(traceback.format_exc())
        if not silent:
            _notify('Sincronizzazione non riuscita')
        return False
    if not silent:
        _notify('Sincronizzazione completata')
        _refresh_list()
    return True


# ---------- Voti nella libreria di Kodi ----------

def kodi_ratings(cleared=None):
    # Come script.trakt: i voti di Trakt diventano il voto utente di film, serie ed episodi della libreria di Kodi,
    # solo per i titoli della videoteca di S4Me e solo senza script.trakt (che lo fa da solo).
    # cleared: titolo a cui e' stato tolto il voto, da azzerare. Ritorna quanti titoli ha cambiato
    from core import filetools
    from platformcode import xbmc_videolibrary as xv
    if xv.script_trakt_attivo():
        return 0
    box = tt._load_node().get('ratings') or {}
    folder = filetools.join(config.get_videolibrary_path(), '').replace('\\', '/').lower()

    def mine(path):
        path = xbmc.translatePath(path or '').replace('\\', '/').lower()
        return bool(folder) and path.startswith(folder)

    def rpc(method, params):
        return (xv.get_data({'jsonrpc': '2.0', 'method': method, 'id': 1, 'params': params}) or {}).get('result') or {}

    def wanted(kind, tmdb, key=None):
        if cleared and cleared['type'] == kind and cleared['tmdb'] == tmdb \
                and (key is None or key == '%dx%d' % (cleared.get('season', -1), cleared.get('episode', -1))):
            return 0
        values = box.get(kind + 's') or {}
        if key is None:
            return values.get(tmdb)
        return (values.get(tmdb) or {}).get(key)

    changed = 0
    for film in rpc('VideoLibrary.GetMovies', {'properties': ['uniqueid', 'file', 'userrating']}).get('movies') or []:
        tmdb = str((film.get('uniqueid') or {}).get('tmdb') or '')
        want = wanted('movie', tmdb)
        if want is not None and mine(film.get('file')) and tt._to_int(film.get('userrating')) != want:
            rpc('VideoLibrary.SetMovieDetails', {'movieid': film['movieid'], 'userrating': want})
            changed += 1
    for serie in rpc('VideoLibrary.GetTVShows', {'properties': ['uniqueid', 'file', 'userrating']}).get('tvshows') or []:
        tmdb = str((serie.get('uniqueid') or {}).get('tmdb') or '')
        if not mine(serie.get('file')):
            continue
        want = wanted('show', tmdb)
        if want is not None and tt._to_int(serie.get('userrating')) != want:
            rpc('VideoLibrary.SetTVShowDetails', {'tvshowid': serie['tvshowid'], 'userrating': want})
            changed += 1
        if not (box.get('episodes') or {}).get(tmdb) and not (cleared and cleared['type'] == 'episode'
                                                              and cleared['tmdb'] == tmdb):
            continue
        episodes = rpc('VideoLibrary.GetEpisodes', {'tvshowid': serie['tvshowid'],
                                                    'properties': ['season', 'episode', 'userrating']})
        for ep in episodes.get('episodes') or []:
            want = wanted('episode', tmdb, '%dx%d' % (tt._to_int(ep.get('season')), tt._to_int(ep.get('episode'))))
            if want is not None and tt._to_int(ep.get('userrating')) != want:
                rpc('VideoLibrary.SetEpisodeDetails', {'episodeid': ep['episodeid'], 'userrating': want})
                changed += 1
    logger.info('Trakt: %d voti scritti nella libreria di Kodi' % changed)
    return changed


def kodi_ratings_later(cleared=None):
    thread = Thread(target=lambda: _safe(kodi_ratings, cleared))
    thread.daemon = True
    thread.start()


def _safe(func, *args):
    try:
        return func(*args)
    except Exception:
        logger.error(traceback.format_exc())


def startup_delay():
    # "Ritardo di avvio" in secondi, come in script.trakt
    return max(0, tt._to_int(config.get_setting('trakt_startup_delay')))


# ---------- Menu contestuale ----------

def _entries(t, watched, library=False):
    # Voci del menu: voti, visto, watchlist, collezione, sincronizzazione. watched = [(etichetta, funzione)]
    voci = []
    current = _local_rating(tt._load_node(), t)
    voci.append(('Vota' if not current else 'Cambia il voto (attuale %d)' % current, lambda: rate_menu(t)))
    if current:
        voci.append(('Togli il voto', lambda: set_rating(t, 0)))
    if not library:
        voci.extend(watched)
    voci.append(('Aggiungi alla watchlist', lambda: watchlist_add(t)))
    voci.append(('Togli dalla watchlist', lambda: watchlist_remove(t)))
    voci.append(('Aggiungi alla collezione', lambda: collection_add(t)))
    voci.append(('Togli dalla collezione', lambda: collection_remove(t)))
    voci.append(('Sincronizza ora', lambda: sync_now()))
    return voci


def _choose(voci):
    from platformcode import platformtools
    choice = platformtools.dialog_select('Opzioni Trakt S4Me', [v[0] for v in voci])
    if choice >= 0:
        voci[choice][1]()


def menu(item):
    # Voce "Opzioni Trakt S4Me" del menu contestuale
    t = _target(item)
    if not t:
        return
    watched = []
    if t['type'] in ('movie', 'episode'):
        target = tt._trakt_target(item)
        if target:
            watched = [('Segna come visto', lambda: tt._segna_visto(target)),
                       ('Segna come non visto', lambda: tt._segna_non_visto(target))]
    else:
        group = tt._trakt_group(item)
        if group:
            watched = [('Segna come visto', lambda: tt._segna_gruppo_visto(group)),
                       ('Segna come non visto', lambda: tt._segna_gruppo_non_visto(group))]
    _choose(_entries(t, watched, library=item.channel == 'videolibrary'))


# ---------- Menu nella libreria di Kodi ----------

def _resolve_tmdb(kind, ids):
    # Id TMDb di un titolo della libreria di Kodi che ha solo imdb o tvdb: lo dice la ricerca di Trakt
    if ids.get('tmdb'):
        return str(ids['tmdb'])
    for name in ('imdb', 'tvdb'):
        if ids.get(name):
            res = tt._api_get('/search/%s/%s' % (name, ids[name]), {'type': kind})
            if res and res[0] == 200 and isinstance(res[1], list):
                for found in res[1]:
                    tmdb = ((found.get(kind) or {}).get('ids') or {}).get('tmdb')
                    if tmdb:
                        return str(tmdb)
    return None


def _kodi_target(dbtype, dbid):
    # Titolo scelto nella libreria di Kodi: (t, tvshowid, season) oppure None
    from core import trakt_kodisync as ks
    props = ['title', 'uniqueid', 'imdbnumber', 'year']
    dbid = int(dbid)
    tvshowid, season, number = None, None, None
    if dbtype == 'movie':
        d = ks._rpc('VideoLibrary.GetMovieDetails', {'movieid': dbid, 'properties': props}).get('moviedetails') or {}
        ids, name, kind = ks._kodi_ids(d), d.get('title') or '', 'movie'
    else:
        if dbtype == 'tvshow':
            tvshowid = dbid
        elif dbtype == 'season':
            d = ks._rpc('VideoLibrary.GetSeasonDetails', {'seasonid': dbid, 'properties': ['season', 'tvshowid']})
            d = d.get('seasondetails') or {}
            tvshowid, season = d.get('tvshowid'), d.get('season')
        else:
            d = ks._rpc('VideoLibrary.GetEpisodeDetails', {'episodeid': dbid,
                                                           'properties': ['season', 'episode', 'tvshowid']})
            d = d.get('episodedetails') or {}
            tvshowid, season, number = d.get('tvshowid'), d.get('season'), d.get('episode')
        if tvshowid is None:
            return None
        d = ks._rpc('VideoLibrary.GetTVShowDetails', {'tvshowid': tvshowid, 'properties': props}).get('tvshowdetails') or {}
        ids, name, kind = ks._kodi_ids(d), d.get('title') or '', 'show'
    tmdb = _resolve_tmdb(kind, ids)
    if not tmdb:
        return None
    if dbtype == 'movie':
        t = {'type': 'movie', 'tmdb': tmdb, 'name': name}
    elif dbtype == 'tvshow':
        t = {'type': 'show', 'tmdb': tmdb, 'name': name}
    elif dbtype == 'season':
        t = {'type': 'season', 'tmdb': tmdb, 'season': season, 'name': '%s - Stagione %d' % (name, season)}
    else:
        t = {'type': 'episode', 'tmdb': tmdb, 'season': season, 'episode': number,
             'name': '%s %dx%02d' % (name, season, number)}
    return t, tvshowid, ids


def _kodi_watched(dbtype, dbid, tvshowid, season, watched):
    # Segna anche nella libreria di Kodi: il comando di Trakt vale per Kodi e per Trakt, come in script.trakt
    from core import trakt_kodisync as ks
    count = 1 if watched else 0
    if dbtype == 'movie':
        ks._batch([{'method': 'VideoLibrary.SetMovieDetails', 'params': {'movieid': int(dbid), 'playcount': count}}])
    elif dbtype == 'episode':
        ks._batch([{'method': 'VideoLibrary.SetEpisodeDetails', 'params': {'episodeid': int(dbid), 'playcount': count}}])
    else:
        params = {'tvshowid': tvshowid, 'properties': ['season']}
        if dbtype == 'season':
            params['season'] = season
        eps = ks._rpc('VideoLibrary.GetEpisodes', params).get('episodes') or []
        ks._batch([{'method': 'VideoLibrary.SetEpisodeDetails',
                    'params': {'episodeid': e['episodeid'], 'playcount': count}} for e in eps])


def menu_kodi(dbtype, dbid):
    # Voce "Opzioni Trakt S4Me" nel menu contestuale della libreria nativa di Kodi
    found = _kodi_target(dbtype, dbid)
    if not found:
        _notify('Titolo non trovato su Trakt')
        return
    t, tvshowid, ids = found
    season = t.get('season')

    def mark(watched):
        if t['type'] in ('movie', 'episode'):
            target = (('movies', t['tmdb'], None, None, {'movies': [{'ids': {'tmdb': int(t['tmdb'])}}]}, t['name'])
                      if t['type'] == 'movie' else
                      ('shows', t['tmdb'], t['season'], t['episode'], _body(t), t['name']))
            (tt._segna_visto if watched else tt._segna_non_visto)(target)
            done = tt._is_marked(tt._load_node(), target[0], t['tmdb'], t.get('season'), t.get('episode')) == watched
        else:
            group = (t['tmdb'], season if t['type'] == 'season' else None, ids.get('imdb') or '', t['name'])
            (tt._segna_gruppo_visto if watched else tt._segna_gruppo_non_visto)(group)
            done = True
        if done:
            _kodi_watched(dbtype, dbid, tvshowid, season, watched)

    watched = [('Segna come visto', lambda: mark(True)), ('Segna come non visto', lambda: mark(False))]
    _choose(_entries(t, watched))


