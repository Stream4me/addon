# -*- coding: utf-8 -*-
# -*- Sincronizzazione della libreria di Kodi con Trakt, come fa script.trakt -*-
# Collezione, visti e punti di ripresa nelle due direzioni, voti. Ogni parte si attiva da sola nelle impostazioni
# (sezione "Trakt libreria di Kodi"). Con script.trakt attivo non si fa niente: la sincronizzazione la fa lui.
# Crediti: comportamento, voci e valori di serie ripresi da script.trakt di Trakt.tv e Razzeee
# (https://github.com/trakt/script.trakt). Le API sono quelle di Trakt: https://trakt.tv

import json
import re
import time
import traceback
from threading import Thread, Lock

import xbmc

from core import trakt_tools as tt
from platformcode import config, logger

BATCH = 50
_lock = Lock()
_scan_timer = [0.0]

OPTIONS = ('on_update', 'add_movies', 'clean_movies', 'to_trakt_movies', 'to_kodi_movies', 'resume_movies',
           'add_episodes', 'clean_episodes', 'to_trakt_episodes', 'to_kodi_episodes', 'resume_episodes', 'ratings')


def opt(name):
    # con l'interruttore generale spento ogni voce vale spenta, anche se era stata accesa
    # spenta anche con "Abilita Trakt S4Me" spento
    return bool(config.get_setting('trakt_sync')) and bool(config.get_setting('trakt_ks_enabled')) \
        and bool(config.get_setting('trakt_ks_' + name))


def any_enabled():
    return any(opt(n) for n in OPTIONS if n != 'on_update')


# ---------- Kodi ----------

def _rpc(method, params=None):
    payload = {'jsonrpc': '2.0', 'method': method, 'id': 1}
    if params:
        payload['params'] = params
    try:
        return (json.loads(xbmc.executeJSONRPC(json.dumps(payload))) or {}).get('result') or {}
    except Exception:
        logger.error(traceback.format_exc())
        return {}


def _batch(requests):
    # Scritture JSON-RPC a gruppi di 50. Ritorna quante sono andate a buon fine
    done = 0
    for i in range(0, len(requests), BATCH):
        chunk = requests[i:i + BATCH]
        for n, request in enumerate(chunk):
            request['jsonrpc'] = '2.0'
            request['id'] = n
        try:
            answers = json.loads(xbmc.executeJSONRPC(json.dumps(chunk)))
            if isinstance(answers, dict):
                answers = [answers]
            done += sum(1 for a in answers if isinstance(a, dict) and 'result' in a)
        except Exception:
            logger.error(traceback.format_exc())
    return done


def _kodi_ids(entry):
    ids = {}
    unique = entry.get('uniqueid') or {}
    for name in ('imdb', 'tmdb', 'tvdb'):
        if unique.get(name):
            ids[name] = str(unique[name]).lower()
    number = str(entry.get('imdbnumber') or '').lower()
    if number.startswith('tt'):
        ids.setdefault('imdb', number)
    return ids


def _trakt_ids(obj):
    ids = {}
    for name, value in ((obj or {}).get('ids') or {}).items():
        if value and name in ('imdb', 'tmdb', 'tvdb', 'trakt'):
            ids[name] = str(value).lower()
    return ids


def _norm(title):
    return re.sub(r'\W+', '', (title or '').lower(), flags=re.UNICODE)


class Index(object):
    # Cerca un titolo per id (imdb, tmdb, tvdb, trakt) e, se richiesto, per titolo e anno
    def __init__(self, fallback):
        self.by_id = {}
        self.by_title = {}
        self.fallback = fallback

    def add(self, ids, title, year, payload):
        for name, value in ids.items():
            self.by_id[(name, value)] = payload
        if title:
            self.by_title[(_norm(title), str(year or ''))] = payload

    def find(self, ids, title, year):
        for name, value in ids.items():
            hit = self.by_id.get((name, value))
            if hit is not None:
                return hit
        if self.fallback and title:
            return self.by_title.get((_norm(title), str(year or '')))
        return None


def _iso(stamp):
    # "2026-12-18 13:00:00" (ora locale di Kodi) in UTC per Trakt
    try:
        d, c = stamp.split(' ')
        y, mo, da = [int(x) for x in d.split('-')]
        h, mi, s = [int(x) for x in c.split(':')]
        return time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(time.mktime((y, mo, da, h, mi, s, 0, 0, -1))))
    except (ValueError, AttributeError, TypeError, OverflowError):
        return None


def _local(stamp):
    # Data UTC di Trakt in ora locale per Kodi
    epoch = tt._epoch(stamp)
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(epoch)) if epoch else ''


def _media(entry, with_title=True):
    ids = _kodi_ids(entry)
    body = {}
    if ids:
        body['ids'] = dict((k, int(v) if v.isdigit() else v) for k, v in ids.items())
    if with_title and entry.get('title'):
        body['title'] = entry['title']
        if entry.get('year'):
            body['year'] = entry['year']
    return body


def _trakt_media(obj):
    body = {}
    ids = dict((k, v) for k, v in ((obj or {}).get('ids') or {}).items() if v)
    if ids:
        body['ids'] = ids
    elif obj and obj.get('title'):
        body['title'] = obj['title']
        if obj.get('year'):
            body['year'] = obj['year']
    return body


def _post(path, body, field, ok=(200, 201)):
    res = tt._api_post(path, body)
    if not res or res[0] not in ok or not isinstance(res[1], dict):
        logger.error('Trakt: %s non riuscito (HTTP %s)' % (path, res[0] if res else None))
        if res and res[0] == 420:
            # limite dell'account Trakt (per esempio collezione piena senza VIP)
            _notify('Limite dell\'account Trakt raggiunto: alcuni titoli non sono stati inviati', force=True)
        return 0
    return sum(tt._to_int(v) for v in (res[1].get(field) or {}).values())


_runtime_cache = {}


def _trakt_runtime(kind, ids, season=None, episode=None):
    # Durata in secondi secondo Trakt, quando Kodi non la conosce
    ref = ids.get('trakt') or ids.get('imdb') or ids.get('tmdb')
    if not ref:
        return 0
    key = (kind, ref, season, episode)
    if key not in _runtime_cache:
        if kind == 'movie':
            path = '/movies/%s' % ref
        else:
            path = '/shows/%s/seasons/%s/episodes/%s' % (ref, season, episode)
        res = tt._api_get(path, {'extended': 'full'})
        minutes = tt._to_int(res[1].get('runtime')) if res and res[0] == 200 and isinstance(res[1], dict) else 0
        _runtime_cache[key] = minutes * 60
    return _runtime_cache[key]


def _resume_request(method, key, kodi_id, entry, progress, runtime_seconds):
    total = tt._to_int(entry.get('runtime')) or runtime_seconds
    if not total:
        return None
    return {'method': method, 'params': {key: kodi_id, 'resume': {'position': total / 100.0 * progress,
                                                                  'total': total}}}


def _no_resume(entry):
    return not ((entry.get('resume') or {}).get('position'))


# ---------- Film ----------

def _movies(stats):
    kodi = _rpc('VideoLibrary.GetMovies', {'properties': ['title', 'year', 'imdbnumber', 'uniqueid', 'playcount',
                                                         'lastplayed', 'dateadded', 'runtime', 'resume',
                                                         'userrating']}).get('movies') or []
    if not kodi:
        return
    fallback = bool(config.get_setting('trakt_scrobble_title'))
    kindex = Index(fallback)
    for m in kodi:
        kindex.add(_kodi_ids(m), m.get('title'), m.get('year'), m)

    if opt('add_movies') or opt('clean_movies'):
        collection = tt._fetch_all('/sync/collection/movies', {}, 250)
        if collection is not None:
            tindex = Index(fallback)
            for it in collection:
                movie = it.get('movie') or {}
                tindex.add(_trakt_ids(movie), movie.get('title'), movie.get('year'), it)
            if opt('add_movies'):
                new = []
                for m in kodi:
                    if tindex.find(_kodi_ids(m), m.get('title'), m.get('year')) is None:
                        body = _media(m)
                        if _iso(m.get('dateadded') or ''):
                            body['collected_at'] = _iso(m['dateadded'])
                        new.append(body)
                for i in range(0, len(new), 100):
                    stats['collezione'] += _post('/sync/collection', {'movies': new[i:i + 100]}, 'added')
            if opt('clean_movies'):
                gone = [_trakt_media(it.get('movie')) for it in collection
                        if kindex.find(_trakt_ids(it.get('movie')), (it.get('movie') or {}).get('title'),
                                       (it.get('movie') or {}).get('year')) is None]
                for i in range(0, len(gone), 100):
                    stats['tolti'] += _post('/sync/collection/remove', {'movies': gone[i:i + 100]}, 'deleted')

    if opt('to_trakt_movies') or opt('to_kodi_movies'):
        watched = tt._fetch_all('/sync/watched/movies', {}, 250)
        if watched is not None:
            tindex = Index(fallback)
            for it in watched:
                movie = it.get('movie') or {}
                tindex.add(_trakt_ids(movie), movie.get('title'), movie.get('year'), it)
            if opt('to_kodi_movies'):
                requests = []
                for m in kodi:
                    if not m.get('playcount'):
                        hit = tindex.find(_kodi_ids(m), m.get('title'), m.get('year'))
                        if hit:
                            params = {'movieid': m['movieid'], 'playcount': tt._to_int(hit.get('plays')) or 1}
                            when = _local(hit.get('last_watched_at') or '')
                            if when:
                                params['lastplayed'] = when
                            requests.append({'method': 'VideoLibrary.SetMovieDetails', 'params': params})
                stats['visti Kodi'] += _batch(requests)
            if opt('to_trakt_movies'):
                new = []
                for m in kodi:
                    if m.get('playcount') and tindex.find(_kodi_ids(m), m.get('title'), m.get('year')) is None:
                        body = _media(m)
                        when = _iso(m.get('lastplayed') or '')
                        if when:
                            body['watched_at'] = when
                        new.append(body)
                for i in range(0, len(new), 100):
                    stats['visti Trakt'] += _post('/sync/history', {'movies': new[i:i + 100]}, 'added')

    if opt('resume_movies'):
        progress = tt._fetch_all('/sync/playback/movies', {}, 100)
        requests = []
        for it in progress or []:
            movie = it.get('movie') or {}
            hit = kindex.find(_trakt_ids(movie), movie.get('title'), movie.get('year'))
            if hit and not hit.get('playcount') and _no_resume(hit):
                total = tt._to_int(hit.get('runtime')) or _trakt_runtime('movie', _trakt_ids(movie))
                req = _resume_request('VideoLibrary.SetMovieDetails', 'movieid', hit['movieid'], hit,
                                      float(it.get('progress') or 0), total)
                if req:
                    requests.append(req)
        stats['ripresa'] += _batch(requests)

    if opt('ratings'):
        rated = tt._fetch_all('/sync/ratings/movies', {}, 250)
        if rated is not None:
            tindex = Index(fallback)
            for it in rated:
                movie = it.get('movie') or {}
                tindex.add(_trakt_ids(movie), movie.get('title'), movie.get('year'), it)
            to_trakt, requests = [], []
            for m in kodi:
                hit = tindex.find(_kodi_ids(m), m.get('title'), m.get('year'))
                mine = tt._to_int(m.get('userrating'))
                theirs = tt._to_int(hit.get('rating')) if hit else 0
                if mine and not theirs:
                    body = _media(m)
                    body['rating'] = mine
                    to_trakt.append(body)
                elif theirs and theirs != mine:
                    requests.append({'method': 'VideoLibrary.SetMovieDetails',
                                     'params': {'movieid': m['movieid'], 'userrating': theirs}})
            for i in range(0, len(to_trakt), 100):
                stats['voti Trakt'] += _post('/sync/ratings', {'movies': to_trakt[i:i + 100]}, 'added')
            stats['voti Kodi'] += _batch(requests)


# ---------- Serie ed episodi ----------

def _trakt_show_episodes(it):
    # {(stagione, episodio): voce} di una serie di Trakt (visti, collezione)
    result = {}
    for season in it.get('seasons') or []:
        for episode in season.get('episodes') or []:
            if season.get('number') is not None and episode.get('number') is not None:
                result[(season['number'], episode['number'])] = episode
    return result


def _episodes(stats):
    shows = _rpc('VideoLibrary.GetTVShows', {'properties': ['title', 'year', 'imdbnumber', 'uniqueid',
                                                           'userrating']}).get('tvshows') or []
    if not shows:
        return
    episodes = _rpc('VideoLibrary.GetEpisodes', {'properties': ['tvshowid', 'season', 'episode', 'playcount',
                                                               'lastplayed', 'dateadded', 'runtime', 'resume',
                                                               'userrating']}).get('episodes') or []
    fallback = bool(config.get_setting('trakt_scrobble_title'))
    sindex = Index(fallback)
    by_show = {}
    for s in shows:
        sindex.add(_kodi_ids(s), s.get('title'), s.get('year'), s)
        by_show[s['tvshowid']] = {}
    for e in episodes:
        if e.get('tvshowid') in by_show:
            by_show[e['tvshowid']][(tt._to_int(e.get('season')), tt._to_int(e.get('episode')))] = e

    def kodi_episodes(trakt_show):
        show = sindex.find(_trakt_ids(trakt_show), trakt_show.get('title'), trakt_show.get('year'))
        return show, (by_show.get(show['tvshowid']) if show else None)

    if opt('add_episodes') or opt('clean_episodes'):
        collection = tt._fetch_all('/sync/collection/shows', {}, 100)
        if collection is not None:
            tindex = Index(fallback)
            for it in collection:
                show = it.get('show') or {}
                tindex.add(_trakt_ids(show), show.get('title'), show.get('year'), it)
            if opt('add_episodes'):
                body = []
                for s in shows:
                    hit = tindex.find(_kodi_ids(s), s.get('title'), s.get('year'))
                    have = _trakt_show_episodes(hit) if hit else {}
                    seasons = {}
                    for (season, number), e in by_show[s['tvshowid']].items():
                        if (season, number) not in have:
                            extra = {'number': number}
                            if _iso(e.get('dateadded') or ''):
                                extra['collected_at'] = _iso(e['dateadded'])
                            seasons.setdefault(season, []).append(extra)
                    if seasons:
                        item = _media(s)
                        item['seasons'] = [{'number': n, 'episodes': seasons[n]} for n in sorted(seasons)]
                        body.append(item)
                for i in range(0, len(body), 50):
                    stats['collezione'] += _post('/sync/collection', {'shows': body[i:i + 50]}, 'added')
            if opt('clean_episodes'):
                body = []
                for it in collection:
                    show = it.get('show') or {}
                    kshow, keps = kodi_episodes(show)
                    seasons = {}
                    for (season, number) in _trakt_show_episodes(it):
                        if keps is None or (season, number) not in keps:
                            seasons.setdefault(season, []).append({'number': number})
                    if seasons:
                        item = _trakt_media(show)
                        item['seasons'] = [{'number': n, 'episodes': seasons[n]} for n in sorted(seasons)]
                        body.append(item)
                for i in range(0, len(body), 50):
                    stats['tolti'] += _post('/sync/collection/remove', {'shows': body[i:i + 50]}, 'deleted')

    if opt('to_trakt_episodes') or opt('to_kodi_episodes'):
        # senza extended=progress Trakt non manda stagioni ed episodi visti, come in script.trakt
        watched = tt._fetch_all('/sync/watched/shows', {'extended': 'progress'}, 100)
        if watched is not None:
            tindex = Index(fallback)
            for it in watched:
                show = it.get('show') or {}
                tindex.add(_trakt_ids(show), show.get('title'), show.get('year'), it)
            if opt('to_kodi_episodes'):
                requests = []
                for it in watched:
                    kshow, keps = kodi_episodes(it.get('show') or {})
                    if not keps:
                        continue
                    for key, episode in _trakt_show_episodes(it).items():
                        e = keps.get(key)
                        if e and not e.get('playcount'):
                            params = {'episodeid': e['episodeid'], 'playcount': tt._to_int(episode.get('plays')) or 1}
                            when = _local(episode.get('last_watched_at') or '')
                            if when:
                                params['lastplayed'] = when
                            requests.append({'method': 'VideoLibrary.SetEpisodeDetails', 'params': params})
                stats['visti Kodi'] += _batch(requests)
            if opt('to_trakt_episodes'):
                body = []
                for s in shows:
                    hit = tindex.find(_kodi_ids(s), s.get('title'), s.get('year'))
                    have = _trakt_show_episodes(hit) if hit else {}
                    seasons = {}
                    for (season, number), e in by_show[s['tvshowid']].items():
                        if e.get('playcount') and (season, number) not in have:
                            extra = {'number': number}
                            when = _iso(e.get('lastplayed') or '')
                            if when:
                                extra['watched_at'] = when
                            seasons.setdefault(season, []).append(extra)
                    if seasons:
                        item = _media(s)
                        item['seasons'] = [{'number': n, 'episodes': seasons[n]} for n in sorted(seasons)]
                        body.append(item)
                for i in range(0, len(body), 50):
                    stats['visti Trakt'] += _post('/sync/history', {'shows': body[i:i + 50]}, 'added')

    if opt('resume_episodes'):
        progress = tt._fetch_all('/sync/playback/episodes', {}, 100)
        requests = []
        for it in progress or []:
            show, episode = it.get('show') or {}, it.get('episode') or {}
            kshow, keps = kodi_episodes(show)
            e = (keps or {}).get((episode.get('season'), episode.get('number')))
            if e and not e.get('playcount') and _no_resume(e):
                total = tt._to_int(e.get('runtime')) or _trakt_runtime('episode', _trakt_ids(show),
                                                                       episode.get('season'), episode.get('number'))
                req = _resume_request('VideoLibrary.SetEpisodeDetails', 'episodeid', e['episodeid'], e,
                                      float(it.get('progress') or 0), total)
                if req:
                    requests.append(req)
        stats['ripresa'] += _batch(requests)

    if opt('ratings'):
        requests, show_body, ep_body = [], [], []
        rated_shows = tt._fetch_all('/sync/ratings/shows', {}, 250)
        if rated_shows is not None:
            tindex = Index(fallback)
            for it in rated_shows:
                show = it.get('show') or {}
                tindex.add(_trakt_ids(show), show.get('title'), show.get('year'), it)
            for s in shows:
                hit = tindex.find(_kodi_ids(s), s.get('title'), s.get('year'))
                mine = tt._to_int(s.get('userrating'))
                theirs = tt._to_int(hit.get('rating')) if hit else 0
                if mine and not theirs:
                    body = _media(s)
                    body['rating'] = mine
                    show_body.append(body)
                elif theirs and theirs != mine:
                    requests.append({'method': 'VideoLibrary.SetTVShowDetails',
                                     'params': {'tvshowid': s['tvshowid'], 'userrating': theirs}})
        rated_eps = tt._fetch_all('/sync/ratings/episodes', {}, 250)
        if rated_eps is not None:
            theirs_by_show = {}
            for it in rated_eps:
                show = it.get('show') or {}
                kshow = sindex.find(_trakt_ids(show), show.get('title'), show.get('year'))
                episode = it.get('episode') or {}
                if kshow:
                    theirs_by_show.setdefault(kshow['tvshowid'], {})[(episode.get('season'),
                                                                       episode.get('number'))] = tt._to_int(it.get('rating'))
            for s in shows:
                theirs_map = theirs_by_show.get(s['tvshowid'], {})
                seasons = {}
                for key, e in by_show[s['tvshowid']].items():
                    mine = tt._to_int(e.get('userrating'))
                    theirs = theirs_map.get(key, 0)
                    if mine and not theirs:
                        seasons.setdefault(key[0], []).append({'number': key[1], 'rating': mine})
                    elif theirs and theirs != mine:
                        requests.append({'method': 'VideoLibrary.SetEpisodeDetails',
                                         'params': {'episodeid': e['episodeid'], 'userrating': theirs}})
                if seasons:
                    item = _media(s)
                    item['seasons'] = [{'number': n, 'episodes': seasons[n]} for n in sorted(seasons)]
                    ep_body.append(item)
        for i in range(0, len(show_body), 100):
            stats['voti Trakt'] += _post('/sync/ratings', {'shows': show_body[i:i + 100]}, 'added')
        for i in range(0, len(ep_body), 50):
            stats['voti Trakt'] += _post('/sync/ratings', {'shows': ep_body[i:i + 50]}, 'added')
        stats['voti Kodi'] += _batch(requests)


# ---------- Avvio ----------

def _notify(text, force=False):
    # "Mostra le notifiche di sincronizzazione", ridotte durante la riproduzione se non si vogliono
    try:
        if not (force or opt('notify')):
            return
        if xbmc.Player().isPlayingVideo() and not opt('notify_play'):
            return
        from platformcode import platformtools
        platformtools.dialog_notification('Trakt', text, sound=False)
    except Exception:
        logger.error(traceback.format_exc())


def run(manual=False):
    # Una sincronizzazione completa con le parti attive. Ritorna True se e' stata fatta
    if not tt._get_token():
        return False
    try:
        from platformcode import xbmc_videolibrary as xv
        if xv.script_trakt_attivo():
            logger.info('Trakt: libreria di Kodi, script.trakt attivo: la sincronizzazione la fa lui')
            if manual:
                _notify('script.trakt e attivo: sincronizza lui la libreria di Kodi', force=True)
            return False
    except Exception:
        pass
    if not any_enabled():
        if manual:
            _notify('Nessuna opzione della libreria di Kodi attiva nelle impostazioni', force=True)
        return False
    if not manual and xbmc.Player().isPlayingVideo():
        return False
    if not _lock.acquire(False):
        return False
    try:
        stats = dict((k, 0) for k in ('collezione', 'tolti', 'visti Kodi', 'visti Trakt', 'ripresa',
                                      'voti Kodi', 'voti Trakt'))
        _notify('Sincronizzazione della libreria con Trakt in corso', force=manual)
        if any(opt(n) for n in ('add_movies', 'clean_movies', 'to_trakt_movies', 'to_kodi_movies',
                                'resume_movies', 'ratings')):
            _movies(stats)
        if any(opt(n) for n in ('add_episodes', 'clean_episodes', 'to_trakt_episodes', 'to_kodi_episodes',
                                'resume_episodes', 'ratings')):
            _episodes(stats)
        summary = ', '.join('%s %d' % (k, v) for k, v in stats.items() if v)
        logger.info('Trakt: libreria di Kodi sincronizzata: %s' % (summary or 'niente da cambiare'))
        _notify('Libreria sincronizzata: %s' % (summary or 'niente da cambiare'), force=manual)
        if stats['visti Trakt']:
            tt.sync_if_changed(force=True, full=False)
        if stats['voti Trakt'] or stats['voti Kodi']:
            from core import trakt_extra
            trakt_extra.sync_ratings(force=True)
        return True
    except Exception:
        logger.error(traceback.format_exc())
        return False
    finally:
        _lock.release()


def after_scan():
    # Dopo ogni scansione della libreria (se "Sincronizza dopo gli aggiornamenti della libreria" e attivo).
    # Piu scansioni ravvicinate valgono una sola sincronizzazione
    if not opt('on_update'):
        return
    _scan_timer[0] = time.time()

    def go():
        monitor = xbmc.Monitor()
        if monitor.waitForAbort(30):
            return
        if time.time() - _scan_timer[0] < 29:
            return
        run()
    thread = Thread(target=go)
    thread.daemon = True
    thread.start()
