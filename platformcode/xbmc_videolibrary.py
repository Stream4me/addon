# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# XBMC Library Tools
# ------------------------------------------------------------
# from future import standard_library
# standard_library.install_aliases()
#from builtins import str
import sys, os, threading, time, re, math, traceback, xbmc, xbmcgui
PY3 = False
if sys.version_info[0] >= 3: PY3 = True; unicode = str; unichr = chr; long = int

if PY3:
    import urllib.request as urllib2                                # Es muy lento en PY2.  En PY3 es nativo
else:
    import urllib2                                                  # Usamos el nativo de PY2 que es más rápido

from core import filetools, jsontools, support
from platformcode import config, logger, platformtools
from core import scrapertools
from xml.dom import minidom


SALVA_PUNTO = 30        # secondi tra un salvataggio e l'altro del punto di ripresa durante la visione


def mark_auto_as_watched(item):
    # Allo stop Kodi interroga ancora l'indirizzo del video: con i proxy locali di S4Me (vidxgo, vixsrc), che girano in
    # questo interprete Python, una chiamata al player fatta in quel momento resta ferma e tiene occupato l'interprete,
    # il proxy non risponde e Kodi aspetta 20 s per ogni interrogazione (schermo nero). La fine della riproduzione
    # si sa quindi dagli avvisi di Kodi, che arrivano durante xbmc.sleep, e dopo non si chiama piu' il player.
    class Fine(xbmc.Player):
        def __init__(self):
            xbmc.Player.__init__(self)
            self.arrivata = False
            self.errore = False

        def onPlayBackStopped(self):
            self.arrivata = True

        def onPlayBackEnded(self):
            self.arrivata = True

        def onPlayBackError(self):
            self.arrivata = self.errore = True

    class Chiusura(xbmc.Monitor):
        # L'avviso di stop arriva quando Kodi inizia a chiudere il video, Player.OnStop quando ha finito. Una finestra
        # aperta nel mezzo aspetta Kodi tenendo fermo tutto il Python, mentre Kodi aspetta il proxy: 20-40 secondi
        # di blocco, anche 3 minuti se lo stop arriva dopo un salto nel video
        finita = False

        def onNotification(self, sender, method, data):
            if method == 'Player.OnStop':
                self.finita = True

    def mark_as_watched_subThread(item):
        logger.debug()
        fine = Fine()       # creato qui: gli avvisi arrivano al thread che lo crea
        chiusura = Chiusura()

        def in_riproduzione():
            return not fine.arrivata and platformtools.is_playing()

        actual_time = 0
        total_time = 0

        time_limit = time.time() + 10
        while not in_riproduzione() and time.time() < time_limit:
            time.sleep(1)
        partito = in_riproduzione()
        if partito:
            from platformcode import next_episode as continua
            continua.ricorda(item)          # "Continua a guardare" nei canali anime, anche senza Trakt
        # con il database locale, a fine visione si ridisegna la lista da cui e' partito il video: spunta e icona si vedono
        # subito. Se Trakt segue il titolo ci pensa gia il suo controllo
        from core import trakt_tools
        ridisegna = partito and trakt_tools.resume_mode() == 1 \
            and (not config.get_setting('trakt_sync') or bool(platformtools.local_resume_key(item)))
        if ridisegna:
            trakt_tools._arm_refresh()      # se allo stop Kodi ricarica la lista da solo, usa quella salvata
        salvato = 0
        chiusura.finita = False     # un avviso arrivato prima riguarda il video precedente

        marked = False
        sync = False
        next_episode = None
        search_next = None      # ricerca dell'episodio successivo per i video fuori dalla videoteca
        film_proposto = False   # film successivo in automatico: la prima finestra e' gia' stata mostrata
        mark_time = 0
        mark_hits = 0
        mark_from = 0
        last_read = None
        ultimo_punto = time.time()      # ultimo salvataggio del punto durante la visione
        from platformcode import skip_intro
        salto = skip_intro.crea(item) if partito else None

        percentage = float(config.get_setting("watched_setting")) / 100
        time_from_end = config.get_setting('next_ep_seconds')

        if item.contentType != 'movie' and 0 < config.get_setting('next_ep') < 3:
            next_ep_type = config.get_setting('next_ep_type')
            if item.strm_path:
                try:
                    next_episode = next_ep(item)
                except:
                    next_episode = False
            elif partito and config.get_setting('next_ep_where') == 1:
                # fuori dalla videoteca solo se l'utente sceglie "Videoteca e canali"
                from platformcode import next_episode as outside_library
                search_next = outside_library.Ricerca(item)
            logger.debug(next_episode)
        elif partito and item.contentType == 'movie' and not item.strm_path:
            # film del canale tmdb che fa parte di una collezione, se l'impostazione del canale e accesa
            from platformcode import next_episode as outside_library
            if outside_library.minuti_film():
                next_ep_type = config.get_setting('next_ep_type')
                time_from_end = outside_library.minuti_film() * 60
                search_next = outside_library.Ricerca(item, film=True)

        while not xbmc.Monitor().abortRequested():
            if not in_riproduzione(): break
            try: actual_time = xbmc.Player().getTime() if in_riproduzione() else actual_time
            except: pass
            try: total_time = xbmc.Player().getTotalTime() if in_riproduzione() else total_time
            except: pass

            if search_next and search_next.episodio and not next_episode:
                next_episode = search_next.episodio

            mark_time = total_time * percentage
            difference = total_time - actual_time

            # Mark as Watched
            # all'avvio e nei salti Kodi da per un attimo tempi assurdi: servono tre letture di fila, coerenti tra loro e
            # per almeno un secondo (come in trakt_tools)
            now = time.time()
            steady = last_read and abs(total_time - last_read[2]) <= 2 and -1 <= actual_time - last_read[1] <= now - last_read[0] + 3
            last_read = (now, actual_time, total_time)
            if salto and steady and in_riproduzione():
                salto.passo(actual_time, total_time)
            if steady and mark_time and total_time > actual_time > mark_time:
                mark_hits += 1
                mark_from = mark_from or now
            else:
                mark_hits = mark_from = 0
            # il punto si salva anche durante la visione: se Kodi si chiude di colpo l'avviso di stop non arriva
            if steady and not marked and not mark_hits and actual_time > 30 and now - ultimo_punto >= SALVA_PUNTO:
                ultimo_punto = now
                platformtools.set_played_time(item.clone(played_time=actual_time, total_time=total_time))
            if mark_hits > 2 and now - mark_from >= 1 and not marked:
                logger.info("Marked as Watched: posizione %d secondi su %d, soglia %d%%" % (actual_time, total_time, round(percentage * 100)))
                item.playcount = 1
                marked = True
                item.played_time = 0
                item.total_time = total_time
                platformtools.set_played_time(item)
                ripresa_su_kodi(item, 0, total_time)
                if item.options['strm'] : sync = True
                from specials import videolibrary
                videolibrary.mark_content_as_watched2(item)
                from platformcode import next_episode as continua
                continua.ricorda(item, finito=True)

            if marked and not next_episode and not (search_next and (search_next.in_corso or search_next.episodio)) \
                    and not (salto and salto.resta(actual_time)):
                break

            # check for next Episode
            if next_episode and marked and (sync or search_next) and time_from_end >= difference:
                if search_next:
                    global INFO
                    INFO = outside_library.dati_finestra(next_episode)
                if next_episode.contentType == 'movie' and outside_library.film_automatico():
                    # due finestre, per non coprire le scene durante i titoli di coda: ai minuti scelti e a fine film
                    if film_proposto and difference > DURATA_FINESTRA_FILM:
                        xbmc.sleep(400)
                        continue
                    INFO['automatico'] = True
                    film_proposto = True
                    scelta = _film_automatico(next_ep_type, in_riproduzione, difference, salto)
                    if scelta is None:
                        continue
                    if scelta:
                        next_episode.next_ep = True
                        if in_riproduzione():
                            xbmc.executebuiltin('PlayerControl(Stop)')
                        break
                    next_episode = search_next = None   # resta da seguire solo "Salta titoli di coda"
                    continue
                if next_episode.contentType == 'movie':
                    if _chiedi_film(next_ep_type, in_riproduzione, salto):
                        next_episode.next_ep = True
                        xbmc.executebuiltin('PlayerControl(Stop)')
                        break
                    next_episode = search_next = None
                    continue
                # "Ancora qui?": dopo tanti episodi partiti da soli si chiede se continuare; senza risposta ci si ferma
                fila = _di_fila(item)
                limite = config.get_setting('next_ep_still') or 0
                global ANCORA_QUI
                manuale = config.get_setting('next_ep') == 2    # parte solo con "Guarda ora": senza risposta ci si ferma
                ANCORA_QUI = bool(limite) and fila + 1 >= limite and not manuale
                nextdialog = finestra_successivo(next_ep_type, ANCORA_QUI)
                if manuale:
                    _senza_conto(nextdialog, next_ep_type)
                countdown = max(difference, 1)
                while in_riproduzione() and not nextdialog.is_exit():
                    nextdialog.countdown(countdown)
                    xbmc.sleep(100)
                if (ANCORA_QUI or manuale) and not nextdialog.is_exit():
                    nextdialog.set_continue_watching(False)
                if nextdialog.continuewatching:
                    next_episode.next_ep = True
                    # si conta solo se e partito da solo: un tasto premuto vuol dire che l'utente c'e
                    _di_fila(next_episode, 0 if nextdialog.is_exit() else fila + 1)
                    # stop senza attesa: xbmc.Player().stop() aspetta che Kodi chiuda il video tenendo fermo tutto il
                    # Python, mentre Kodi chiede ancora il video al proxy locale (StreamingCommunityWS): 40 secondi di
                    # blocco dopo "Guarda ora". La fine del video si aspetta piu' sotto con xbmc.sleep
                    xbmc.executebuiltin('PlayerControl(Stop)')
                else:
                    _di_fila(None)
                if not nextdialog.is_exit():
                    # con un tasto la finestra si e' gia' chiusa da sola (onClick, onAction)
                    nextdialog.close()
                break

            xbmc.sleep(400)


        if salto and salto.finestra:
            # stop con il pulsante a schermo: si chiude solo dopo che Kodi ha finito di fermare il video
            # con "Guarda ora" lo stop e' appena stato chiesto e il video risulta ancora in corso: si aspetta lo stesso, o
            # Kodi resta bloccato 40 secondi
            limite_chiusura = time.time() + 30
            stop_chiesto = bool(next_episode and next_episode.next_ep)
            while (stop_chiesto or not in_riproduzione()) and not chiusura.finita and time.time() < limite_chiusura:
                xbmc.sleep(100)
            salto.chiudi()

        # Silent sync with Trakt
        if sync and config.get_setting("trakt_sync"): sync_trakt_kodi()

        while in_riproduzione():
            xbmc.sleep(100)

        # un video che non si apre puo' non mandare Player.OnStop: attesa breve
        fermato = time.time()
        while partito and not chiusura.finita and time.time() - fermato < (3 if fine.errore else 30) \
                and not chiusura.abortRequested():
            xbmc.sleep(100)

        # video di meno di 20 secondi (contenuti finti di alcuni server): la scelta dei server si ripropone sempre.
        # altrimenti si ripropone solo se lo stop arriva entro i secondi di visione scelti nelle impostazioni (Riproduzione, 0 = sempre fino al visto),
        # cosi si valuta la qualita e si cambia server; dopo, lo stop torna al canale
        prima_del_visto = (marked and total_time < 20) or not marked
        riproponi = prima_del_visto
        if riproponi and not (total_time and total_time < 20):
            try:
                secondi = int(config.get_setting('server_dopo_stop_secondi', default=0))
            except Exception:
                secondi = 0
            # 0: fino alla soglia di visto, come prima
            if secondi > 0 and actual_time > secondi:
                riproponi = False
                logger.info('stop a %d secondi, oltre %d: niente scelta dei server' % (actual_time, secondi))
        if prima_del_visto:
            # un video non partito, o fermato nei primi secondi, non deve cancellare il punto gia salvato
            if actual_time > 5:
                platformtools.set_played_time(item.clone(played_time=actual_time, total_time=total_time))
                salvato = time.time()
            if not marked:
                ripresa_su_kodi(item, actual_time, total_time)
            elif config.get_setting('trakt_sync') and not (next_episode and next_episode.next_ep):
                try:
                    # voto a fine visione (impostazione di Trakt), se non parte un altro episodio
                    from core import trakt_extra
                    trakt_extra.prompt_for_item(item)
                except Exception:
                    logger.error(traceback.format_exc())
            if riproponi:
                item.disableAutoplay=True
                platformtools.serverWindow(item, itemlist)

        if next_episode and next_episode.next_ep and (next_episode.contentType == 'movie' or config.get_setting('next_ep') < 3):
            from platformcode.launcher import run
            xbmc.sleep(1000)
            run(next_episode)
        elif ridisegna:
            trakt_tools.ask_refresh_after_stop(elenco, fermato - 1, salvato)

        db.close()

    # If it is configured to mark as seen
    from core import db
    if config.get_setting("mark_as_watched", "videolibrary"):
        itemlist = db['player'].get('itemlist', [])
        db['player']['itemlist'] = []
        db.close()
        elenco = xbmc.getInfoLabel('Container.FolderPath')
        elenco = elenco if 'plugin.video.s4me' in elenco else None      # lista da cui parte la visione
        threading.Thread(target=mark_as_watched_subThread, args=[item]).start()
        logger.debug('EXIT MONITOR')

def sync_trakt_addon(path_folder):
    """
       Updates the values of episodes seen if
    """
    logger.debug()
    if not script_trakt_attivo():
        visti_videoteca_da_s4me(path_folder)
        return
    # if the addon exists we do the search
    if xbmc.getCondVisibility('System.HasAddon("script.trakt")'):
        # we import dependencies
        paths = ["special://home/addons/script.module.dateutil/lib/", "special://home/addons/script.module.six/lib/",
                 "special://home/addons/script.module.arrow/lib/", "special://home/addons/script.module.trakt/lib/",
                 "special://home/addons/script.trakt/"]

        for path in paths:
            sys.path.append(xbmc.translatePath(path))

        # the series seen is obtained
        try:
            from resources.lib.traktapi import traktAPI
            traktapi = traktAPI()
        except:
            return

        shows = traktapi.getShowsWatched({})
        shows = list(shows.items())

        # we get the series id to compare
        _id = re.findall(r"\[(.*?)\]", path_folder, flags=re.DOTALL)[0]
        logger.debug("the id is %s" % _id)

        if "tt" in _id:
            type_id = "imdb"
        elif "tvdb_" in _id:
            _id = _id.strip("tvdb_")
            type_id = "tvdb"
        elif "tmdb_" in _id:
            type_id = "tmdb"
            _id = _id.strip("tmdb_")
        else:
            logger.error("There is no _id of the series")
            return

        # we obtain the values ​​of the series
        from core import videolibrarytools
        tvshow_file = filetools.join(path_folder, "tvshow.nfo")
        head_nfo, serie = videolibrarytools.read_nfo(tvshow_file)

        # we look in the trakt series
        for show in shows:
            show_aux = show[1].to_dict()

            try:
                _id_trakt = show_aux['ids'].get(type_id, None)
                # logger.debug("ID ES %s" % _id_trakt)
                if _id_trakt:
                    if _id == _id_trakt:
                        logger.debug("FOUND! %s" % show_aux)

                        # we create the trakt dictionary for the found series with the value that has "seen"
                        dict_trakt_show = {}

                        for idx_season, season in enumerate(show_aux['seasons']):
                            for idx_episode, episode in enumerate(show_aux['seasons'][idx_season]['episodes']):
                                sea_epi = "%sx%s" % (show_aux['seasons'][idx_season]['number'], str(show_aux['seasons'][idx_season]['episodes'][idx_episode]['number']).zfill(2))

                                dict_trakt_show[sea_epi] = show_aux['seasons'][idx_season]['episodes'][idx_episode]['watched']
                        logger.debug("dict_trakt_show %s " % dict_trakt_show)

                        # we get the keys that are episodes
                        regex_epi = re.compile(r'\d+x\d+')
                        keys_episodes = [key for key in serie.library_playcounts if regex_epi.match(key)]
                        # we get the keys that are seasons
                        keys_seasons = [key for key in serie.library_playcounts if 'season ' in key]
                        # we get the numbers of the seasons keys
                        seasons = [key.strip('season ') for key in keys_seasons]

                        # we mark the episodes watched
                        for k in keys_episodes:
                            serie.library_playcounts[k] = dict_trakt_show.get(k, 0)

                        for season in seasons:
                            episodios_temporada = 0
                            episodios_vistos_temporada = 0

                            # we obtain the keys of the episodes of a certain season
                            keys_season_episodes = [key for key in keys_episodes if key.startswith("%sx" % season)]

                            for k in keys_season_episodes:
                                episodios_temporada += 1
                                if serie.library_playcounts[k] > 0:
                                    episodios_vistos_temporada += 1

                            # it is verified that if all the episodes are watched, the season is marked as watched
                            if episodios_temporada == episodios_vistos_temporada:
                                serie.library_playcounts.update({"season %s" % season: 1})

                        temporada = 0
                        temporada_vista = 0

                        for k in keys_seasons:
                            temporada += 1
                            if serie.library_playcounts[k] > 0:
                                temporada_vista += 1

                        # sCheck that if all seasons are viewed, the series is marked as view
                        if temporada == temporada_vista:
                            serie.library_playcounts.update({serie.title: 1})

                        logger.debug("the new values %s " % serie.library_playcounts)
                        filetools.write(tvshow_file, head_nfo + serie.tojson())

                        break
                    else:
                        continue

                else:
                    logger.error("could not get id, trakt has: %s" % show_aux['ids'])

            except:
                import traceback
                logger.error(traceback.format_exc())


def script_trakt_attivo():
    # con script.trakt attivo la sincronizzazione dei visti la fa lui; senza, S4Me usa il suo collegamento a Trakt
    return xbmc.getCondVisibility('System.AddonIsEnabled(script.trakt)')


def _visti_trakt_s4me():
    # (serie, film) visti su Trakt dal collegamento di S4Me: {tmdb: {stagione: [episodi]}} e [tmdb]. None senza login
    from core import trakt_tools
    if not trakt_tools.is_logged_in():
        return None
    return trakt_tools.get_trakt_watched('tmdb', 'shows') or {}, set(trakt_tools.get_trakt_watched('tmdb', 'movies') or [])


def visti_videoteca_da_s4me(path_folder):
    # come sync_trakt_addon con script.trakt: segna in tvshow.nfo gli episodi visti su Trakt, poi stagioni e serie
    # complete. Si aggiungono solo visti: quello segnato a mano in S4Me non si toglie
    visti = _visti_trakt_s4me()
    if not visti:
        return
    from core import videolibrarytools
    tvshow_file = filetools.join(path_folder, "tvshow.nfo")
    head_nfo, serie = videolibrarytools.read_nfo(tvshow_file)
    if not serie:
        return
    stagioni = visti[0].get(str(serie.infoLabels.get('tmdb_id') or ''))
    if not stagioni:
        return
    conteggi = serie.library_playcounts
    cambiati = 0
    for chiave in [k for k in conteggi if re.match(r'^\d+x\d+$', k)]:
        stagione, episodio = chiave.split('x')
        if not conteggi[chiave] and str(int(episodio)) in stagioni.get(str(int(stagione)), []):
            conteggi[chiave] = 1
            cambiati += 1
    if not cambiati:
        return
    episodi = [k for k in conteggi if re.match(r'^\d+x\d+$', k)]
    chiavi_stagioni = [k for k in conteggi if k.startswith('season ')]
    for chiave in chiavi_stagioni:
        della_stagione = [k for k in episodi if k.startswith('%sx' % chiave[len('season '):])]
        if della_stagione and all(conteggi[k] > 0 for k in della_stagione):
            conteggi[chiave] = 1
    if chiavi_stagioni and all(conteggi[k] > 0 for k in chiavi_stagioni):
        conteggi[serie.title] = 1
    filetools.write(tvshow_file, head_nfo + serie.tojson())
    logger.info('Trakt: %d episodi segnati visti nella videoteca di S4Me (%s)' % (cambiati, serie.title))


def visto_film_da_s4me(path_folder):
    # come visti_videoteca_da_s4me per un film: se e visto su Trakt si segna visto nel suo .nfo. Torna True se segnato
    visti = _visti_trakt_s4me()
    if not visti:
        return False
    from core import videolibrarytools
    for nome in filetools.listdir(path_folder) or []:
        if not nome.endswith('].nfo'):          # l'altro .nfo (solo il link a TMDB) e' quello per Kodi
            continue
        nfo = filetools.join(path_folder, nome)
        head_nfo, film = videolibrarytools.read_nfo(nfo)
        if not film or str(film.infoLabels.get('tmdb_id') or '') not in visti[1]:
            continue
        conteggi = film.library_playcounts or {}
        if conteggi and all(conteggi.values()):
            return False
        for chiave in conteggi or [nome[:-4]]:
            conteggi[chiave] = 1
        film.library_playcounts = conteggi
        filetools.write(nfo, head_nfo + film.tojson())
        logger.info('Trakt: film segnato visto nella videoteca di S4Me (%s)' % film.contentTitle)
        return True
    return False


def visti_dopo_scansione():
    # dopo un'aggiunta alla videoteca: finita la scansione di Kodi, i visti di Trakt passano subito anche alla
    # libreria di Kodi (prima arrivavano solo alla fine di un video). Solo senza script.trakt
    if not config.get_setting('trakt_sync') or script_trakt_attivo() or not config.get_setting('videolibrary_kodi'):
        return
    if not _attendi_scansione():
        return
    try:
        visti_kodi_da_s4me()
    except Exception:
        logger.error('Trakt: visti non passati alla libreria di Kodi')


def _attendi_scansione(avvio=10):
    # aspetta la fine della scansione della libreria di Kodi, per quanto duri: con una lista grande e lo scraper online
    # puo durare molti minuti. avvio = mezzi secondi di attesa perche parta. False se Kodi si sta chiudendo
    monitor = xbmc.Monitor()
    _attendi_scansione.partita = False
    for _ in range(avvio):  # la scansione puo partire con un attimo di ritardo
        if xbmc.getCondVisibility('Library.IsScanningVideo'):
            break
        if monitor.waitForAbort(0.5):
            return False
    while xbmc.getCondVisibility('Library.IsScanningVideo'):
        _attendi_scansione.partita = True
        if monitor.waitForAbort(0.5):
            return False
    return not monitor.abortRequested()


def _metti_in_cartelle(cartelle, cartella):
    # un giro di cartelle_kodi: (titoli trovati nella libreria di Kodi, titoli cambiati, una cartella da scansionare)
    trovati, cambiati, una_cartella = 0, 0, ''
    for tipo, metodo, chiave, modifica, id_voce in (
            ('movie', 'VideoLibrary.GetMovies', 'movies', 'VideoLibrary.SetMovieDetails', 'movieid'),
            ('tvshow', 'VideoLibrary.GetTVShows', 'tvshows', 'VideoLibrary.SetTVShowDetails', 'tvshowid')):
        if not any(k[0] == tipo for k in cartelle):
            continue
        risposta = get_data({"jsonrpc": "2.0", "method": metodo, "id": 1,
                             "params": {"properties": ["uniqueid", "file", "tag"] + (["set"] if tipo == 'movie' else [])}})
        for voce in (risposta.get('result') or {}).get(chiave) or []:
            nomi = cartelle.get((tipo, str((voce.get('uniqueid') or {}).get('tmdb') or '')))
            percorso = xbmc.translatePath(voce.get('file') or '').replace('\\', '/').lower()
            if not nomi or not percorso.startswith(cartella):
                continue
            trovati += 1
            una_cartella = una_cartella or (voce.get('file') or '').rsplit('/', 1)[0] + '/'
            if tipo == 'movie':
                saga = sorted(nomi)[0]
                if voce.get('set') != saga:
                    get_data({"jsonrpc": "2.0", "method": modifica, "id": 1, "params": {id_voce: voce[id_voce], "set": saga}})
                    cambiati += 1
            else:
                tag = voce.get('tag') or []
                nuovi = [n for n in sorted(nomi) if n not in tag]
                if nuovi:
                    get_data({"jsonrpc": "2.0", "method": modifica, "id": 1, "params": {id_voce: voce[id_voce], "tag": tag + nuovi}})
                    cambiati += 1
    return trovati, cambiati, una_cartella


def _chiedi_raggruppa_saghe():
    # con "Raggruppa film in saghe" spento Kodi mostra in Film i titoli della lista sparsi: si chiede se accenderlo
    risposta = get_data({"jsonrpc": "2.0", "method": "Settings.GetSettingValue", "id": 1,
                         "params": {"setting": "videolibrary.groupmoviesets"}})
    if (risposta.get('result') or {}).get('value') is not False:
        return
    if platformtools.dialog_yesno('Videoteca', 'In Kodi "Raggruppa film in saghe" è spento: i film della lista '
                                  'compariranno sparsi in Film invece che nella loro cartella.\nAccenderlo?'):
        get_data({"jsonrpc": "2.0", "method": "Settings.SetSettingValue", "id": 1,
                  "params": {"setting": "videolibrary.groupmoviesets", "value": True}})


def cartelle_kodi(cartelle, arte=None):
    # liste messe in videoteca: in Kodi diventano una cartella. I film vanno nella saga col nome della lista (in Film,
    # con "Raggruppa film in saghe" attivo, la saga e una cartella come le saghe di TMDB; un film sta in una sola saga,
    # quindi lascia quella di TMDB). Le serie, che in Kodi non hanno saghe, ricevono il tag (Serie TV > Tag).
    # cartelle = {(tipo, tmdb_id): {nomi}}; arte = {nome della saga: {'poster', 'fanart', ...}} per la sua copertina
    if not cartelle or not config.get_setting('videolibrary_kodi'):
        return 0
    if any(k[0] == 'movie' for k in cartelle):
        _chiedi_raggruppa_saghe()
    if not _attendi_scansione():
        return 0
    cartella = filetools.join(config.get_videolibrary_path(), '').replace('\\', '/').lower()
    cambiati = 0
    una_cartella = ''
    for _ in range(4):
        trovati, cambiati_ora, una = _metti_in_cartelle(cartelle, cartella)
        cambiati += cambiati_ora
        una_cartella = una_cartella or una
        mancanti = len(cartelle) - trovati
        if mancanti <= 0:
            break
        # titoli non ancora nella libreria di Kodi (la scansione li sta ancora aggiungendo): si riprova dopo la fine
        # della prossima scansione, se ne parte una entro un minuto
        logger.info('Videoteca: %d titoli della lista non ancora nella libreria di Kodi' % mancanti)
        if not _attendi_scansione(120) or not _attendi_scansione.partita:
            break
    if arte:
        risposta = get_data({"jsonrpc": "2.0", "method": "VideoLibrary.GetMovieSets", "id": 1, "params": {}})
        for saga in (risposta.get('result') or {}).get('sets') or []:
            if arte.get(saga.get('label')):
                get_data({"jsonrpc": "2.0", "method": "VideoLibrary.SetMovieSetDetails", "id": 1,
                          "params": {"setid": saga['setid'], "art": arte[saga['label']]}})
    if (cambiati or arte) and una_cartella:
        # la Home di Kodi non vede i cambi di saga e copertina (mostrava ancora le saghe di TMDB, ormai vuote): si
        # aggiorna alla fine di una scansione, quindi se ne fa una di una sola cartella
        get_data({"jsonrpc": "2.0", "method": "VideoLibrary.Scan", "id": 1, "params": {"directory": una_cartella, "showdialogs": False}})
    logger.info('Videoteca: %d titoli messi nelle cartelle %s di Kodi' % (cambiati, sorted(set(n for v in cartelle.values() for n in v))))
    return cambiati


def rimuovi_cartella(dbtype, dbid, nome):
    # "Elimina lista" (videolibrary.delete_list) su una saga (Film) o un tag (Serie TV) della libreria di Kodi: toglie dalla libreria
    # e dalla videoteca di S4Me i titoli della videoteca in quella cartella. Quelli di altre fonti restano
    cartella = filetools.join(config.get_videolibrary_path(), '').replace('\\', '/').lower()
    voci = []
    if dbtype == 'set' and str(dbid).isdigit():
        risposta = get_data({"jsonrpc": "2.0", "method": "VideoLibrary.GetMovieSetDetails", "id": 1,
                             "params": {"setid": int(dbid), "movies": {"properties": ["file", "title"]}}})
        for film in ((risposta.get('result') or {}).get('setdetails') or {}).get('movies') or []:
            voci.append(('movie', film['movieid'], film.get('file') or ''))
    elif dbtype == 'tag' and nome:
        risposta = get_data({"jsonrpc": "2.0", "method": "VideoLibrary.GetTVShows", "id": 1,
                             "params": {"properties": ["file", "title"],
                                        "filter": {"field": "tag", "operator": "is", "value": nome}}})
        for serie in (risposta.get('result') or {}).get('tvshows') or []:
            voci.append(('tvshow', serie['tvshowid'], serie.get('file') or ''))
    nostre = [v for v in voci if xbmc.translatePath(v[2]).replace('\\', '/').lower().startswith(cartella)]
    if not nostre:
        platformtools.dialog_ok(config.get_localized_string(707540), config.get_localized_string(707543) % nome)
        return 0
    altri = len(voci) - len(nostre)
    testo = config.get_localized_string(707541) % (len(nostre), nome)
    if altri:
        testo += '\n' + config.get_localized_string(707542) % altri
    if not platformtools.dialog_yesno(config.get_localized_string(707540), testo):
        return 0
    tolti = 0
    for tipo, voce_id, file in nostre:
        percorso = xbmc.translatePath(file)
        if tipo == 'movie':
            percorso = filetools.dirname(percorso)
            get_data({"jsonrpc": "2.0", "method": "VideoLibrary.RemoveMovie", "id": 1, "params": {"movieid": voce_id}})
        else:
            get_data({"jsonrpc": "2.0", "method": "VideoLibrary.RemoveTVShow", "id": 1, "params": {"tvshowid": voce_id}})
        # solo cartelle dentro la videoteca di S4Me, mai la videoteca intera
        if percorso.replace('\\', '/').lower().rstrip('/') + '/' != cartella and filetools.isdir(percorso):
            filetools.rmdirtree(percorso)
        tolti += 1
    logger.info('Videoteca: lista %s tolta, %d titoli' % (nome, tolti))
    platformtools.dialog_notification(config.get_localized_string(707540), config.get_localized_string(707544) % (tolti, nome))
    platformtools.itemlist_refresh()
    return tolti


def visti_kodi_da_s4me():
    # come la sincronizzazione di script.trakt per la libreria di Kodi, solo per film ed episodi della videoteca di
    # S4Me: quelli visti su Trakt diventano visti in Kodi. Si aggiungono solo visti, non se ne tolgono
    visti = _visti_trakt_s4me()
    if not visti:
        return 0
    serie_viste, film_visti = visti
    cartella = filetools.join(config.get_videolibrary_path(), '').replace('\\', '/').lower()

    def della_videoteca(percorso):
        percorso = xbmc.translatePath(percorso or '').replace('\\', '/').lower()
        return bool(cartella) and percorso.startswith(cartella)

    cambiati = 0
    risposta = get_data({"jsonrpc": "2.0", "method": "VideoLibrary.GetTVShows", "id": 1,
                         "params": {"properties": ["uniqueid", "file"]}})
    serie_kodi = {}
    for serie in (risposta.get('result') or {}).get('tvshows') or []:
        tmdb = str((serie.get('uniqueid') or {}).get('tmdb') or '')
        if tmdb in serie_viste and della_videoteca(serie.get('file')):
            serie_kodi[serie['tvshowid']] = serie_viste[tmdb]
    for tvshowid, stagioni in serie_kodi.items():
        risposta = get_data({"jsonrpc": "2.0", "method": "VideoLibrary.GetEpisodes", "id": 1,
                             "params": {"tvshowid": tvshowid, "properties": ["season", "episode", "playcount"]}})
        for episodio in (risposta.get('result') or {}).get('episodes') or []:
            if not episodio.get('playcount') and str(episodio.get('episode')) in stagioni.get(str(episodio.get('season')), []):
                get_data({"jsonrpc": "2.0", "method": "VideoLibrary.SetEpisodeDetails", "id": 1,
                          "params": {"episodeid": episodio['episodeid'], "playcount": 1}})
                cambiati += 1
    risposta = get_data({"jsonrpc": "2.0", "method": "VideoLibrary.GetMovies", "id": 1,
                         "params": {"properties": ["uniqueid", "file", "playcount"]}})
    for film in (risposta.get('result') or {}).get('movies') or []:
        tmdb = str((film.get('uniqueid') or {}).get('tmdb') or '')
        if not film.get('playcount') and tmdb in film_visti and della_videoteca(film.get('file')):
            get_data({"jsonrpc": "2.0", "method": "VideoLibrary.SetMovieDetails", "id": 1,
                      "params": {"movieid": film['movieid'], "playcount": 1}})
            cambiati += 1
    logger.info('Trakt: %d film ed episodi segnati visti nella libreria di Kodi' % cambiati)
    pause_kodi_da_trakt(della_videoteca)
    return cambiati


def pause_kodi_da_trakt(della_videoteca):
    # come "Sync playback progress to Kodi" di script.trakt: le pause di Trakt (anche fatte su altri dispositivi)
    # diventano punti di ripresa nella libreria di Kodi, cosi compaiono in "In corso" nella Home. Solo con "Riprendi la
    # visione da Trakt" attiva, perche con la voce spenta vale il punto locale. Si aggiungono o aggiornano, non si tolgono
    from core import trakt_tools
    if not trakt_tools._resume_on() or not trakt_tools.is_logged_in():
        return 0
    voci = trakt_tools._fetch_all('/sync/playback', {}, 100)
    if not voci:
        return 0
    serie_pause = trakt_tools._parse_playback([x for x in voci if x.get('show')], 'shows')
    film_pause = trakt_tools._parse_playback([x for x in voci if x.get('movie')], 'movies')
    limite = trakt_tools._watched_ratio() * 100
    cambiati = 0

    def aggiorna(metodo, chiave, voce, pausa):
        durata = float(voce.get('runtime') or (voce.get('resume') or {}).get('total') or 0)
        if voce.get('playcount') or not durata or not 0 < pausa[0] < limite:
            return 0
        posizione = round(pausa[0] / 100.0 * durata)
        if abs(posizione - float((voce.get('resume') or {}).get('position') or 0)) <= 30:
            return 0
        get_data({"jsonrpc": "2.0", "method": metodo, "id": 1,
                  "params": {chiave: voce[chiave], "resume": {"position": float(posizione), "total": durata}}})
        return 1

    if serie_pause:
        risposta = get_data({"jsonrpc": "2.0", "method": "VideoLibrary.GetTVShows", "id": 1,
                             "params": {"properties": ["uniqueid", "file"]}})
        for serie in (risposta.get('result') or {}).get('tvshows') or []:
            pause = serie_pause.get(str((serie.get('uniqueid') or {}).get('tmdb') or ''))
            if not pause or not della_videoteca(serie.get('file')):
                continue
            risposta = get_data({"jsonrpc": "2.0", "method": "VideoLibrary.GetEpisodes", "id": 1,
                                 "params": {"tvshowid": serie['tvshowid'],
                                            "properties": ["season", "episode", "playcount", "runtime", "resume"]}})
            for episodio in (risposta.get('result') or {}).get('episodes') or []:
                pausa = pause.get('%dx%d' % (episodio.get('season', 0), episodio.get('episode', 0)))
                if pausa:
                    cambiati += aggiorna('VideoLibrary.SetEpisodeDetails', 'episodeid', episodio, pausa)
    if film_pause:
        risposta = get_data({"jsonrpc": "2.0", "method": "VideoLibrary.GetMovies", "id": 1,
                             "params": {"properties": ["uniqueid", "file", "playcount", "runtime", "resume"]}})
        for film in (risposta.get('result') or {}).get('movies') or []:
            pausa = film_pause.get(str((film.get('uniqueid') or {}).get('tmdb') or ''))
            if pausa and della_videoteca(film.get('file')):
                cambiati += aggiorna('VideoLibrary.SetMovieDetails', 'movieid', film, pausa)
    logger.info('Trakt: %d punti di ripresa portati nella libreria di Kodi' % cambiati)
    return cambiati


def visti_da_trakt_senza_script():
    # all'avvio, senza script.trakt: visti di Trakt in tutta la videoteca di S4Me e nella libreria di Kodi
    if script_trakt_attivo():
        return
    from core import videolibrarytools
    for nome in filetools.listdir(videolibrarytools.TVSHOWS_PATH) or []:
        cartella = filetools.join(videolibrarytools.TVSHOWS_PATH, nome)
        if filetools.isfile(filetools.join(cartella, 'tvshow.nfo')):
            try:
                visti_videoteca_da_s4me(cartella)
            except Exception:
                logger.error('Trakt: videoteca di S4Me non aggiornata per %s' % nome)
    visti_kodi_da_s4me()


def sync_trakt_kodi(silent=True):
    # So that the synchronization is not silent it is worth with silent = False
    if not script_trakt_attivo():
        # senza script.trakt: lo fa S4Me, in un thread per non fermare chi lo chiama (fine video, menu)
        threading.Thread(target=visti_kodi_da_s4me).start()
        return
    if xbmc.getCondVisibility('System.HasAddon("script.trakt")'):
        # La notifica compare solo se il flag e attivo e non si sta riproducendo un video
        notificacion = bool(config.get_setting("sync_trakt_notification", "videolibrary"))
        if platformtools.is_playing():
            notificacion = False

        xbmc.executebuiltin('RunScript(script.trakt,action=sync,silent=%s)' % silent)
        logger.debug("Synchronization with Trakt started")

        if notificacion:
            platformtools.dialog_notification(config.get_localized_string(20000), config.get_localized_string(60045), sound=False, time=2000)


def mark_content_as_watched_on_kodi(item, value=1):
    """
    mark the content as seen or not seen in the Kodi library
    @type item: item
    @param item: element to mark
    @type value: int
    @param value: > 0 for seen, 0 for not seen
    """
    logger.debug()
    # logger.debug("item:\n" + item.tostring('\n'))
    payload_f = ''

    if item.contentType == "movie":
        movieid = 0
        payload = {"jsonrpc": "2.0", "method": "VideoLibrary.GetMovies",
                   "params": {"properties": ["title", "playcount", "originaltitle", "file"]},
                   "id": 1}

        data = get_data(payload)
        if 'result' in data and "movies" in data['result']:

            if item.strm_path:              # If Item is from an episode
                filename = filetools.basename(item.strm_path)
                head, tail = filetools.split(filetools.split(item.strm_path)[0])
            else:                           # If Item is from the Series
                filename = filetools.basename(item.path)
                head, tail = filetools.split(filetools.split(item.path)[0])
            path = filetools.join(tail, filename)

            for d in data['result']['movies']:
                if d['file'].replace("/", "\\").endswith(path.replace("/", "\\")):
                    # logger.debug("I mark the movie as a view")
                    movieid = d['movieid']
                    break

        if movieid != 0:
            payload_f = {"jsonrpc": "2.0", "method": "VideoLibrary.SetMovieDetails", "params": {"movieid": movieid, "playcount": value}, "id": 1}

    else:  # item.contentType != 'movie'
        episodeid = 0
        payload = {"jsonrpc": "2.0", "method": "VideoLibrary.GetEpisodes",
                   "params": {"properties": ["title", "playcount", "showtitle", "file", "tvshowid"]},
                   "id": 1}

        data = get_data(payload)
        if 'result' in data and "episodes" in data['result']:

            if item.strm_path:              # If Item is from an episode
                filename = filetools.basename(item.strm_path)
                head, tail = filetools.split(filetools.split(item.strm_path)[0])
            else:                           # If Item is from the Series
                filename = filetools.basename(item.path)
                head, tail = filetools.split(filetools.split(item.path)[0])
            path = filetools.join(tail, filename)

            for d in data['result']['episodes']:
                if d['file'].replace("/", "\\").endswith(path.replace("/", "\\")):
                    # logger.debug("I mark the episode as seen")
                    episodeid = d['episodeid']
                    break

        if episodeid != 0:
            payload_f = {"jsonrpc": "2.0", "method": "VideoLibrary.SetEpisodeDetails", "params": {"episodeid": episodeid, "playcount": value}, "id": 1}

    if payload_f:
        # Mark as seen
        data = get_data(payload_f)
        # logger.debug(str(data))
        if data['result'] != 'OK':
            logger.error("ERROR putting content as viewed")


def mark_season_as_watched_on_kodi(item, value=1):
    """
        mark the entire season as seen or unseen in the Kodi library
        @type item: item
        @param item: element to mark
        @type value: int
        @param value: > 0 for seen, 0 for not seen
        """
    logger.debug()
    # logger.debug("item:\n" + item.tostring('\n'))

    # We can only mark the season as seen in the Kodi database if the database is local, in case of sharing database this functionality will not work
    if config.get_setting("db_mode", "videolibrary"):
        return

    if value == 0:
        value = 'Null'

    request_season = ''
    if item.contentSeason > -1:
        request_season = ' and c12= %s' % item.contentSeason

    tvshows_path = filetools.join(config.get_videolibrary_path(), config.get_setting("folder_tvshows"))
    item_path1 = "%" + item.path.replace("\\\\", "\\").replace(tvshows_path, "")
    if item_path1[:-1] != "\\":
        item_path1 += "\\"
    item_path2 = item_path1.replace("\\", "/")

    sql = 'update files set playCount= %s where idFile in (select idfile from episode_view where (strPath like "%s" or strPath like "%s")%s)' % (value, item_path1, item_path2, request_season)

    execute_sql_kodi(sql)

def set_watched_on_addon(data):
    from specials import videolibrary
    from core import videolibrarytools
    data = jsontools.load(data)
    Type = data.get('item', {}).get('type','')
    ID = data.get('item', {}).get('id','')
    if not Type or not ID:
        return
    if 'playcount' not in data:
        # avviso senza cambio di visto (episodio appena aggiunto dalla scansione, punto di ripresa, dati):
        # con playcount 0 di base si cancellavano i visti appena copiati da Trakt nella videoteca
        return
    playcount = data.get('playcount',0)
    for Type in ['movie', 'episode']:
        sql = 'select strFileName, strPath, uniqueid_value from %s_view where (id%s like "%s")' % (Type, Type.capitalize(), ID)
        n, records = execute_sql_kodi(sql)
        if records:
            for filename, path, uniqueid_value in records:
                if Type in ['movie']:
                    title = filename.replace('.strm', ' [' + uniqueid_value + ']')
                    filename = title +'.nfo'
                else:
                    title = filename.replace('.strm', '')
                    filename = 'tvshow.nfo'

                path = filetools.join(path, filename)
                if filetools.exists(path):
                    head_nfo, item = videolibrarytools.read_nfo(path)
                    if item.library_playcounts:
                        item.library_playcounts.update({title: playcount})
                    else:
                        item.library_playcounts = {title: playcount}
                    filetools.write(path, head_nfo + item.tojson())

                    if item.infoLabels['mediatype'] == "tvshow":
                        for season in item.library_playcounts:
                            if "season" in season:
                                season_num = int(scrapertools.find_single_match(season, r'season (\d+)'))
                                item = videolibrary.check_season_playcount(item, season_num)
                                filetools.write(path, head_nfo + item.tojson())

def mark_content_as_watched_on_addon(path):
    from specials import videolibrary
    from core import videolibrarytools

    """
        mark the entire series or movie as viewed or unseen in the Alpha Video Library based on their status in the Kodi Video Library
        @type str: path
        @param path: content folder to mark
        """
    logger.debug()
    #logger.debug("path: " + path)

    FOLDER_MOVIES = config.get_setting("folder_movies")
    FOLDER_TVSHOWS = config.get_setting("folder_tvshows")
    VIDEOLIBRARY_PATH = config.get_videolibrary_config_path()
    if not VIDEOLIBRARY_PATH:
        return

    # We can only mark the content as a view in the Kodi database if the database is local, in case of sharing database this functionality will not work
    # if config.get_setting("db_mode", "videolibrary"):
    #    return

    path2 = ''
    if "special://" in VIDEOLIBRARY_PATH:
        if FOLDER_TVSHOWS in path:
            path2 = re. sub(r'.*?%s' % FOLDER_TVSHOWS, filetools.join(VIDEOLIBRARY_PATH, FOLDER_TVSHOWS), path).replace("\\", "/")
        if FOLDER_MOVIES in path:
            path2 = re. sub(r'.*?%s' % FOLDER_MOVIES, filetools.join(VIDEOLIBRARY_PATH, FOLDER_MOVIES), path).replace("\\", "/")

    if "\\" in path:
        path = path.replace("/", "\\")
    head_nfo, item = videolibrarytools.read_nfo(path)                   # I read the content .nfo
    old = item.clone()
    if not item:
        logger.error('.NFO not found: ' + path)
        return

    if FOLDER_TVSHOWS in path:                                          # I check if it is CINEMA or SERIES
        contentType = "episode_view"                                    # I mark the Kodi Video BBDD table
        nfo_name = "tvshow.nfo"                                         # I build the name of the .nfo
        path1 = path.replace("\\\\", "\\").replace(nfo_name, '')        # for SQL I just need the folder
        if not path2:
            path2 = path1.replace("\\", "/")                            # Format no Windows
        else:
            path2 = path2.replace(nfo_name, '')

    else:
        contentType = "movie_view"                                      # I mark the Kodi Video BBDD table
        path1 = path.replace("\\\\", "\\")                              # Windows format
        if not path2:
            path2 = path1.replace("\\", "/")                            # Format no Windows
        nfo_name = scrapertools.find_single_match(path2, r'\]\/(.*?)$')  # I build the name of the .nfo
        path1 = path1.replace(nfo_name, '')                             # for SQL I just need the folder
        path2 = path2.replace(nfo_name, '')                             # for SQL I just need the folder
    path2 = filetools.remove_smb_credential(path2)                      # If the file is on an SMB server, we remove the credentials

    # Let's execute the SQL statement
    sql = 'select strFileName, playCount from %s where (strPath like "%s" or strPath like "%s")' % (contentType, path1, path2)
    nun_records = 0
    records = None
    nun_records, records = execute_sql_kodi(sql)                        # SQL execution
    if nun_records == 0:                                                # is there an error?
        logger.error("SQL error: " + sql + ": 0 registros")
        return                                                          # we quit: either it is not cataloged in Kodi, or there is an error in the SQL

    for title, playCount in records:                                    # Now we go through all the records obtained
        if contentType == "episode_view":
            title_plain = title.replace('.strm', '')                    # If it is Serial, we remove the suffix .strm
        else:
            title_plain = scrapertools.find_single_match(item.strm_path, r'.(.*?\s\[.*?\])') # if it's a movie, we remove the title
        if playCount is None or playCount == 0:                         # not yet seen, we set it to 0
            playCount_final = 0
        elif playCount >= 1:
            playCount_final = 1

        elif not PY3 and isinstance(title_plain, (str, unicode)):
            title_plain = title_plain.decode("utf-8").encode("utf-8")   # We do this because if it doesn't generate this: u'title_plain '
        elif PY3 and isinstance(title_plain, bytes):
            title_plain = title_plain.decode('utf-8')
        item.library_playcounts.update({title_plain: playCount_final})  # update the .nfo playCount

    if item.infoLabels['mediatype'] == "tvshow":                        # We update the Season and Series playCounts
        for season in item.library_playcounts:
            if "season" in season:                                      # we look for the tags "season" inside playCounts
                season_num = int(scrapertools.find_single_match(season, r'season (\d+)'))    # we save the season number
                item = videolibrary.check_season_playcount(item, season_num)    # We call the method that updates Temps. and series
    if item.library_playcounts != old.library_playcounts:
        logger.debug('scrivo')
        filetools.write(path, head_nfo + item.tojson())

    #logger.debug(item)


def _voce_kodi(strm_path):
    # (metodo per cambiarla, chiave, voce) dell'episodio o del film della libreria di Kodi con questo .strm, None se manca
    nome = filetools.basename(strm_path.replace('\\', '/'))
    fine = strm_path.replace('\\', '/').strip('/').lower()
    for cerca, lista, chiave, imposta in (('VideoLibrary.GetEpisodes', 'episodes', 'episodeid', 'VideoLibrary.SetEpisodeDetails'),
                                          ('VideoLibrary.GetMovies', 'movies', 'movieid', 'VideoLibrary.SetMovieDetails')):
        dati = get_data({"jsonrpc": "2.0", "method": cerca, "id": 1,
                         "params": {"properties": ["file", "playcount", "resume"],
                                    "filter": {"field": "filename", "operator": "is", "value": nome}}})
        for voce in (dati.get('result') or {}).get(lista) or []:
            if voce['file'].replace('\\', '/').lower().endswith(fine):
                return imposta, chiave, voce
    return None


# Icone dei generi della Home di Kodi: la skin le prende dagli add-on resource.images.moviegenreicons.* con il nome del
# genere, che ci sono solo in inglese ("action.png"). La libreria di S4Me ha i generi di TMDB in italiano: si aggiungono
# i nomi italiani che puntano alle icone inglesi gia presenti (genere italiano: icone inglesi da provare in ordine)
GENERI_ICONE = {'azione': ['action'], 'avventura': ['adventure'], 'animazione': ['animation'], 'commedia': ['comedy'],
                'documentario': ['documentary'], 'dramma': ['drama'], 'famiglia': ['family'], 'storia': ['history'],
                'musica': ['music'], 'mistero': ['mystery'], 'fantascienza': ['science fiction', 'sci-fi'],
                'guerra': ['war'], 'biografia': ['biography'], 'action & adventure': ['action', 'adventure'],
                'sci-fi & fantasy': ['sci-fi', 'science fiction', 'fantasy'], 'war & politics': ['war'],
                'soap': ['romance'], 'televisione film': ['drama']}


def _xbt_con_alias(dati):
    # Textures.xbt: "XBTF", versione, numero di voci, poi per voce nome (256 byte), loop, numero di frame e i frame
    # (larghezza, altezza, formato, dimensioni, durata, posizione dei dati nel file). Le voci nuove usano i frame
    # dell'icona inglese; i dati non cambiano, si spostano solo della lunghezza delle voci aggiunte
    import struct
    if dati[:4] != b'XBTF':
        return None
    pos, voci = 9, []
    for i in range(struct.unpack('<I', dati[5:9])[0]):
        nome = dati[pos:pos + 256].split(b'\0')[0].decode('utf-8')
        loop, quanti = struct.unpack('<II', dati[pos + 256:pos + 264])
        pos += 264
        voci.append((nome, loop, [list(struct.unpack('<IIIQQIQ', dati[pos + 40 * f:pos + 40 * f + 40])) for f in range(quanti)]))
        pos += 40 * quanti
    nomi = dict((v[0].lower(), v) for v in voci)
    nuove = []
    for it, inglesi in GENERI_ICONE.items():
        trovata = [nomi[en + '.png'] for en in inglesi if en + '.png' in nomi]
        if it + '.png' not in nomi and trovata:
            nuove.append((it + '.png', trovata[0][1], trovata[0][2]))
    if not nuove:
        return None
    voci += nuove
    sposta = 9 + sum(264 + 40 * len(v[2]) for v in voci) - pos
    uscita = [dati[:5], struct.pack('<I', len(voci))]
    for nome, loop, frame in voci:
        uscita.append(nome.encode('utf-8').ljust(256, b'\0') + struct.pack('<II', loop, len(frame)))
        for f in frame:
            uscita.append(struct.pack('<IIIQQIQ', *(f[:6] + [f[6] + sposta])))
    uscita.append(dati[pos:])
    return b''.join(uscita), len(nuove)


def icone_generi_italiano():
    # alla chiusura di Kodi, con la libreria di Kodi attiva: una volta sola per add-on (anche dopo un suo aggiornamento,
    # che rimette i nomi solo inglesi). Con Kodi aperto la skin legge il file com'era all'avvio: cambiarlo mentre lo usa
    # sposterebbe le icone gia presenti. Le icone nuove si vedono dall'avvio successivo
    import shutil
    if not config.get_setting("videolibrary_kodi"):
        return
    try:
        cartella = xbmc.translatePath('special://home/addons')
        for addon in os.listdir(cartella):
            if not addon.startswith('resource.images.moviegenreicons.'):
                continue
            risorse = os.path.join(cartella, addon, 'resources')
            xbt = os.path.join(risorse, 'Textures.xbt')
            if os.path.isfile(xbt):
                with open(xbt, 'rb') as f:
                    nuovo = _xbt_con_alias(f.read())
                if nuovo:
                    # Kodi tiene il file aperto: non si puo sostituire, si riscrive nello stesso file
                    with open(xbt, 'r+b') as f:
                        f.write(nuovo[0])
                        f.truncate()
                    logger.info('Icone dei generi: %d nomi italiani aggiunti in %s' % (nuovo[1], addon))
            elif os.path.isdir(risorse):
                file = dict((x.lower(), x) for x in os.listdir(risorse))
                aggiunti = 0
                for it, inglesi in GENERI_ICONE.items():
                    trovata = [file[en + '.png'] for en in inglesi if en + '.png' in file]
                    if it + '.png' not in file and trovata:
                        shutil.copyfile(os.path.join(risorse, trovata[0]), os.path.join(risorse, it + '.png'))
                        aggiunti += 1
                if aggiunti:
                    logger.info('Icone dei generi: %d nomi italiani aggiunti in %s' % (aggiunti, addon))
    except Exception:
        logger.error(traceback.format_exc())


LAVORO_VIDEOTECA = 's4me_lavoro_videoteca'


def lavoro_videoteca(attivo):
    # S4Me sta aggiungendo titoli alla libreria di Kodi (scansione, cartelle): la Home non va ricaricata finche dura
    finestra = xbmcgui.Window(10000)
    if attivo:
        finestra.setProperty(LAVORO_VIDEOTECA, '1')
    else:
        finestra.clearProperty(LAVORO_VIDEOTECA)


def libreria_con_titoli():
    # (film, serie) presenti nella libreria di Kodi, letti dal database e non da Library.HasContent che Kodi tiene in memoria
    esito = []
    for metodo, chiave in (('VideoLibrary.GetMovies', 'movies'), ('VideoLibrary.GetTVShows', 'tvshows')):
        risposta = get_data({"jsonrpc": "2.0", "method": metodo, "id": 1, "params": {"limits": {"start": 0, "end": 1}}})
        esito.append(bool(((risposta.get('result') or {}).get('limits') or {}).get('total')))
    return tuple(esito)


def home_da_ricaricare(prima):
    # la skin sceglie le righe della Home (Film in corso, Generi, Saghe...) quando la costruisce e non lo rifa: se era
    # stata costruita con la libreria vuota, dopo una scansione che aggiunge film o serie resta vuota
    if not prima or not config.get_setting("videolibrary_kodi"):
        return False
    return any(o and not p for p, o in zip(prima, libreria_con_titoli()))


def home_ricaricabile():
    # ricaricare la skin mentre un addon ha finestre aperte o lavora sulla libreria blocca Kodi: si fa solo a lavoro
    # finito, senza finestre, scansioni o video
    return not (xbmcgui.Window(10000).getProperty(LAVORO_VIDEOTECA) or
                xbmc.getCondVisibility('System.HasActiveModalDialog | System.HasModalDialog | '
                                       'Window.IsActive(busydialog) | Window.IsActive(busydialognocancel) | '
                                       'Library.IsScanning | Player.HasMedia'))


def _ricarica_libreria(file):
    # Kodi non ridisegna da solo gli elenchi gia aperti (Home e libreria) quando un addon cambia punto di ripresa o
    # visto: la spunta comparirebbe solo piu tardi. La fine di una scansione li ricarica tutti: se ne fa una della sola
    # cartella del video, che non trova niente di nuovo e dura pochi millisecondi
    cartella = file.replace('\\', '/').rsplit('/', 1)[0] + '/' if '/' in file.replace('\\', '/') else ''
    if not cartella or xbmc.getCondVisibility('Library.IsScanningVideo'):
        return
    get_data({"jsonrpc": "2.0", "method": "VideoLibrary.Scan", "id": 1,
              "params": {"directory": cartella, "showdialogs": False}})


def ripresa_su_kodi(item, posizione, totale):
    # S4Me riproduce i video della videoteca con il suo lettore: Kodi non salva il punto di ripresa sull'episodio o sul
    # film della libreria, che quindi non compare in "In corso" nella Home. Lo si scrive qui, dall'1% come Trakt;
    # posizione 0 lo toglie (video finito)
    if not item.strm_path or not totale or not config.get_setting("videolibrary_kodi"):
        return
    if posizione and posizione < totale * 0.01:
        return
    try:
        trovata = _voce_kodi(item.strm_path)
        if not trovata:
            logger.info('Ripresa nella libreria di Kodi: %s non trovato in libreria' % item.strm_path)
            return
        imposta, chiave, voce = trovata
        get_data({"jsonrpc": "2.0", "method": imposta, "id": 1,
                  "params": {chiave: voce[chiave], "resume": {"position": float(posizione) if posizione else 0.0,
                                                              "total": float(totale) if posizione else 0.0}}})
        logger.info('Ripresa nella libreria di Kodi: %s a %d secondi su %d' % (item.strm_path, posizione, totale))
        _ricarica_libreria(voce.get('file') or '')
    except Exception:
        logger.error(traceback.format_exc())


def stato_kodi(item):
    # visto e punto di ripresa nella libreria di Kodi prima del video finto di playFromLibrary
    if not item.strm_path or not config.get_setting("videolibrary_kodi"):
        return None
    try:
        return _voce_kodi(item.strm_path)
    except Exception:
        logger.error(traceback.format_exc())
        return None


def _di_s4me(file):
    # vero se e' un file della videoteca di S4Me
    file = file.replace('\\', '/').lower()
    return file.endswith('.strm') and file.startswith(tuple(
        x.replace('\\', '/').rstrip('/').lower() + '/'
        for x in (config.get_videolibrary_path(), config.get_videolibrary_config_path())))


def _domanda_ripresa_s4me():
    # vero se la finestra aperta e' la domanda di Kodi "Riprendi" / "Riproduci dall'inizio" (due voci, il menu contestuale
    # ne ha sempre di piu) e il titolo e' della videoteca di S4Me
    if xbmcgui.Window(10000).getProperty('s4me_chiede'):    # la stessa finestra aperta da S4Me (menu come la skin)
        return False
    prima, seconda, terza = [xbmc.getInfoLabel('Control.GetLabel(%d)' % x) for x in (1001, 1002, 1003)]
    if terza or not seconda or seconda != xbmc.getLocalizedString(12021):
        return False
    file = xbmc.getInfoLabel('ListItem.FileNameAndPath')
    if file:
        return _di_s4me(file)
    # dalla Home il titolo non si legge: si cerca nella libreria quello con il punto scritto nella domanda
    trovati = []
    for cerca, lista in (('VideoLibrary.GetMovies', 'movies'), ('VideoLibrary.GetEpisodes', 'episodes')):
        dati = get_data({"jsonrpc": "2.0", "method": cerca, "id": 1,
                         "params": {"properties": ["file", "resume"],
                                    "filter": {"field": "inprogress", "operator": "true", "value": ""}}})
        for voce in (dati.get('result') or {}).get(lista) or []:
            punto = int((voce.get('resume') or {}).get('position') or 0)
            if '%02d:%02d:%02d' % (punto // 3600, punto // 60 % 60, punto % 60) in prima:
                trovati.append(voce['file'])
    return bool(trovati) and all(_di_s4me(x) for x in trovati)


class _AzioneKodi(object):
    # azioni predefinite di Kodi per la selezione e per la riproduzione: con "Riprendi" Kodi non fa la sua domanda.
    # Valgono per tutti i video, quindi si tengono cosi solo mentre e' selezionato un titolo della videoteca di S4Me con un
    # punto di ripresa. Si cambiano solo se l'utente ha lasciato "Riproduci"
    AZIONI = ('myvideos.selectaction', 'myvideos.playaction')      # la seconda c'e' da Kodi 21
    RIPRODUCI, RIPRENDI = 1, 2

    def __init__(self):
        self.finestra = xbmcgui.Window(10000)
        self.cambiate = []
        self.attiva = False
        self.annotate = ''
        self.nota = os.path.join(config.get_data_path(), 'azione_kodi.txt')
        self.finestra.clearProperty('s4me_azione')
        if filetools.exists(self.nota):          # Kodi ha salvato le azioni mentre erano cambiate
            for azione in filetools.read(self.nota).split():
                if azione in self.AZIONI and self._leggi(azione) == self.RIPRENDI:
                    self._scrivi(azione, self.RIPRODUCI)
                    logger.info('Azione predefinita di Kodi rimessa a posto: ' + azione)
            filetools.remove(self.nota)

    def _leggi(self, azione):
        dati = get_data({"jsonrpc": "2.0", "method": "Settings.GetSettingValue", "id": 1, "params": {"setting": azione}})
        return (dati.get('result') or {}).get('value')

    def _scrivi(self, azione, valore):
        get_data({"jsonrpc": "2.0", "method": "Settings.SetSettingValue", "id": 1,
                  "params": {"setting": azione, "value": valore}})

    def _annota(self, azioni):
        # azioni da rimettere a posto al prossimo avvio, se Kodi le salva cambiate
        testo = ' '.join(azioni)
        if testo == self.annotate:
            return
        self.annotate = testo
        if testo:
            filetools.write(self.nota, testo)
        elif filetools.exists(self.nota):
            filetools.remove(self.nota)

    def tieni(self):
        if self.attiva:
            return
        self.attiva = True
        self.cambiate = [x for x in self.AZIONI if self._leggi(x) == self.RIPRODUCI]
        self._annota(self.cambiate)
        if not self.cambiate:
            return
        for azione in self.cambiate:
            self._scrivi(azione, self.RIPRENDI)
        self.finestra.setProperty('s4me_azione', 'attiva')

    def lascia(self, scelta_utente=False):
        # scelta_utente: si e' aperto il menu contestuale, "Riprendi" e "Riproduci dall'inizio" vanno rispettati
        self.attiva = False
        if self.cambiate:
            for azione in self.cambiate:
                self._scrivi(azione, self.RIPRODUCI)
            self.cambiate = []
            self.finestra.setProperty('s4me_azione', str(time.time()))
        if scelta_utente:
            self.finestra.clearProperty('s4me_azione')

    def chiudi(self):
        # Kodi salva le impostazioni prima di fermare il servizio: la nota resta, tranne per cio che ha scelto l'utente
        self.lascia()
        self._annota([x for x in self.annotate.split() if self._leggi(x) != self.RIPRENDI])


def rispondi_a_kodi():
    # il punto di ripresa nella libreria di Kodi serve per "In corso" e per la percentuale vista, ma fa comparire anche la
    # domanda di Kodi. Per la videoteca di S4Me chiede S4Me, con la finestra che dopo 10 secondi parte dall'inizio: qui si
    # evita quella di Kodi e, se si apre lo stesso, si risponde da soli. Gira nel servizio
    monitor = xbmc.Monitor()
    finestra = xbmcgui.Window(10000)
    azione = _AzioneKodi()
    menu = 0
    while not monitor.waitForAbort(0.1):
        try:
            if xbmc.getCondVisibility('Window.IsActive(contextmenu)'):
                domanda = config.get_setting('videolibrary_kodi') and _domanda_ripresa_s4me()
                if domanda:
                    logger.info('Domanda di Kodi sulla ripresa chiusa da S4Me')
                    finestra.setProperty('s4me_ripresa', str(time.time()))
                    xbmc.executebuiltin('SendClick(10106,1002)')
                else:
                    azione.lascia(scelta_utente=True)
                while xbmc.getCondVisibility('Window.IsActive(contextmenu)') and not monitor.waitForAbort(0.1):
                    pass
                if not domanda:
                    menu = time.time()
            elif time.time() - menu < 10:        # la scelta del menu contestuale deve arrivare a S4Me
                continue
            elif xbmc.getCondVisibility('System.HasActiveModalDialog'):
                # con una finestra sopra l'elenco (es. la lista dei server) la selezione non si legge: le azioni restano
                # come sono, altrimenti chi preme appena la chiude si ritrova la domanda di Kodi
                continue
            elif xbmc.getCondVisibility('ListItem.IsResumable') and _di_s4me(xbmc.getInfoLabel('ListItem.FileNameAndPath')) \
                    and config.get_setting('videolibrary_kodi'):
                azione.tieni()
            else:
                azione.lascia()
        except Exception:
            logger.error(traceback.format_exc())
    azione.chiudi()


def ripresa_chiesta(stato):
    # con un punto di ripresa Kodi chiede "Riprendi" o "Riproduci dall'inizio" prima di avviare S4Me, e passa la risposta
    # come quarto argomento. Ritorna i secondi scelti (0 dall'inizio), None se deve chiedere S4Me
    finestra = xbmcgui.Window(10000)
    risposto = float(finestra.getProperty('s4me_ripresa') or 0)
    finestra.clearProperty('s4me_ripresa')
    azione = finestra.getProperty('s4me_azione')
    punto = float(((stato[2].get('resume') or {}).get('position') if stato else 0) or 0)
    platformtools.punto_kodi = punto
    if not punto or len(sys.argv) < 4 or not sys.argv[3].startswith('resume:'):
        return None
    if time.time() - risposto < 60:              # ha risposto rispondi_a_kodi, non l'utente
        return None
    if sys.argv[3] == 'resume:true' and azione and (azione == 'attiva' or time.time() - float(azione) < 60):
        return None                              # Kodi non ha chiesto nulla, vedi _AzioneKodi
    logger.info('Ripresa scelta in Kodi: %s, punto %d' % (sys.argv[3], punto))
    return punto if sys.argv[3] == 'resume:true' else 0


def prepara_video_finto(stato):
    # Kodi apre il video finto dal punto di ripresa del suo database: e' piu corto, lo crede finito e per un attimo mostra la
    # spunta di visto. Con un punto minimo il video parte dall'inizio, Kodi non cambia nulla e l'icona resta "in corso";
    # il punto vero lo rimette rimetti_stato_kodi
    resume = (stato[2].get('resume') if stato else None) or {}
    if not resume.get('position') or len(sys.argv) < 4 or sys.argv[3] != 'resume:true':
        return
    try:
        # SetEpisodeDetails/SetMovieDetails: con Files.SetFileDetails la voce perde per qualche secondo copertina e info
        imposta, chiave, voce = stato
        get_data({"jsonrpc": "2.0", "method": imposta, "id": 1,
                  "params": {chiave: voce[chiave],
                             "resume": {"position": 1.0, "total": float(resume.get('total') or 0)}}})
    except Exception:
        logger.error(traceback.format_exc())


def rimetti_stato_kodi(stato):
    # dopo il video finto rimette visto e punto di ripresa com'erano, cambiati da prepara_video_finto o da Kodi (il punto
    # nuovo lo scrive ripresa_su_kodi allo stop)
    if not stato:
        return
    imposta, chiave, voce = stato
    if not (voce.get('resume') or {}).get('position'):
        return                                   # senza punto di ripresa Kodi non cambia nulla

    leggi, dettagli = imposta.replace('.Set', '.Get'), chiave[:-2] + 'details'
    punto, totale = float(voce['resume']['position']), float(voce['resume'].get('total') or 0)
    visto = int(voce.get('playcount') or 0)

    def adesso():
        dati = get_data({"jsonrpc": "2.0", "method": leggi, "id": 1,
                         "params": {chiave: voce[chiave], "properties": ["playcount", "resume"]}})
        ora = (dati.get('result') or {}).get(dettagli)
        if not ora:
            return visto, punto
        return int(ora.get('playcount') or 0), float((ora.get('resume') or {}).get('position') or 0)

    def lavoro():
        # il punto minimo si toglie dopo mezzo secondo, quando Kodi ha finito con il video finto. Se invece Kodi ha segnato
        # visto o tolto il punto si rimette subito, e si guarda per 3 secondi perche' puo scriverli in due momenti
        try:
            inizio = time.time()
            while time.time() - inizio < 3:
                xbmc.sleep(50)
                visto_ora, punto_ora = adesso()
                if visto_ora == visto and abs(punto_ora - punto) <= 1:
                    continue
                if visto_ora == visto and punto_ora > 0 and time.time() - inizio < 0.5:
                    continue
                # due volte perche' ogni chiamata passa all'elenco il punto che c'era prima
                for _ in range(2):
                    get_data({"jsonrpc": "2.0", "method": imposta, "id": 1,
                              "params": {chiave: voce[chiave], "playcount": visto,
                                         "resume": {"position": punto, "total": totale}}})
                logger.info('Libreria di Kodi: stato di %s rimesso com\'era dopo il video finto' % voce.get('file', '')[-40:])
        except Exception:
            logger.error(traceback.format_exc())
    threading.Thread(target=lavoro).start()


def get_data(payload):
    """
    get the information of the JSON-RPC call with the information passed in payload
    @type payload: dict
    @param payload: data
    :return:
    """
    try:
        import urllib.request as urllib
    except ImportError:
        import urllib
    logger.debug("payload: %s" % payload)
    # Required header for XBMC JSON-RPC calls, otherwise you'll get a 415 HTTP response code - Unsupported media type
    headers = {'content-type': 'application/json'}

    if config.get_setting("db_mode", "videolibrary"):
        try:
            try:
                xbmc_port = config.get_setting("xbmc_puerto", "videolibrary")
            except:
                xbmc_port = 0

            xbmc_json_rpc_url = "http://" + config.get_setting("xbmc_host", "videolibrary") + ":" + str(xbmc_port) + "/jsonrpc"
            req = urllib2.Request(xbmc_json_rpc_url, data=jsontools.dump(payload), headers=headers)
            f = urllib.urlopen(req)
            response = f.read()
            f.close()

            logger.debug("get_data: response %s" % response)
            data = jsontools.load(response)
        except Exception as ex:
            template = "An exception of type %s occured. Arguments:\n%r"
            message = template % (type(ex).__name__, ex.args)
            logger.error("error en xbmc_json_rpc_url: %s" % message)
            data = ["error"]
    else:
        try:
            data = jsontools.load(xbmc.executeJSONRPC(jsontools.dump(payload)))
        except Exception as ex:
            template = "An exception of type %s occured. Arguments:\n%r"
            message = template % (type(ex).__name__, ex.args)
            logger.error("error en xbmc.executeJSONRPC: %s" % message)
            data = ["error"]

    logger.debug("data: %s" % data)

    return data


def update(folder_content=config.get_setting("folder_tvshows"), folder=""):
    """
    Update the library depending on the type of content and the path passed to it.

    @type folder_content: str
    @param folder_content: type of content to update, series or movies
    @type folder: str
    @param folder: name of the folder to scan.
    """
    logger.debug(folder)

    payload = {
        "jsonrpc": "2.0",
        "method": "VideoLibrary.Scan",
        "id": 1
    }

    if folder:
        folder = str(folder)
        videolibrarypath = config.get_videolibrary_config_path()

        if folder.endswith('/') or folder.endswith('\\'):
            folder = folder[:-1]

        update_path = None

        if videolibrarypath.startswith("special:"):
            if videolibrarypath.endswith('/'):
                videolibrarypath = videolibrarypath[:-1]
            update_path = videolibrarypath + "/" + folder_content + "/" + folder + "/"
        else:
            # update_path = filetools.join(videolibrarypath, folder_content, folder) + "/"   # Encoder problems in "folder"
            update_path = filetools.join(videolibrarypath, folder_content, ' ').rstrip()

        if videolibrarypath.startswith("special:") or not scrapertools.find_single_match(update_path, r'(^\w+:\/\/)'):
            payload["params"] = {"directory": update_path}

    while xbmc.getCondVisibility('Library.IsScanningVideo()'):
        xbmc.sleep(500)

    data = get_data(payload)


def search_library_path():
    sql = 'SELECT strPath FROM path WHERE strPath LIKE "special://%/plugin.video.s4me/library/" AND idParentPath ISNULL'
    nun_records, records = execute_sql_kodi(sql)
    if nun_records >= 1:
        logger.debug(records[0][0])
        return records[0][0]
    return None


def search_local_path(item):
    ids = [item.infoLabels['imdb_id'], item.infoLabels['tmdb_id'], item.infoLabels['tvdb_id']]
    for Id in ids:
        nun_ids, ids = execute_sql_kodi('SELECT idShow FROM tvshow_view WHERE uniqueid_value LIKE "%s"' % Id)
        if nun_ids >= 1:
            nun_records, records = execute_sql_kodi('SELECT idPath FROM tvshowlinkpath WHERE idShow LIKE "%s"' % ids[0][0])
            if nun_records >= 1:
                for record in records:
                    num_path, path_records = execute_sql_kodi('SELECT strPath FROM path WHERE idPath LIKE "%s"' % record[0])
                    for path in path_records:
                        if config.get_setting('videolibrarypath') not in path[0]:
                            return path[0]
    return ''


def set_content(content_type, silent=False, custom=False):
    """
    Procedure to auto-configure the kodi video library with the default values
    @type content_type: str ('movie' o 'tvshow')
    @param content_type: content type to configure, series or movies
    """
    logger.debug()
    continuar = True
    msg_text = ""
    videolibrarypath = config.get_setting("videolibrarypath")

    scraper = []
    values = []
    # from core.support import dbg;dbg()
    rpc = '{ "jsonrpc": "2.0", "method": "Addons.GetAddons","params":{"type":"xbmc.metadata.scraper.' + content_type + 's", "properties":["name"]}, "id": "1"}'
    response = jsontools.load(xbmc.executeJSONRPC(rpc))['result']['addons']
    for r in response:
        scraper.append(r['name'])
        values.append(r['addonid'])
    if not custom:
        if content_type == 'movie':
            if PY3:
                seleccion = values.index('metadata.themoviedb.org.python')
            else:
                seleccion = values.index('metadata.themoviedb.org')
        else:
            seleccion = values.index('metadata.tvshows.themoviedb.org.python')
    else:
        seleccion = platformtools.dialog_select(config.get_localized_string(70094 if content_type == 'movie' else 70107), scraper)

    # Configure scraper
    if seleccion != -1:
        inizio = time.time()
        xbmc.executebuiltin('Addon.OpenSettings({})'.format(values[seleccion]), True)
        if time.time() - inizio < 1:
            # su Android Kodi non aspetta la chiusura delle impostazioni: senza attesa il settings.xml dello scraper
            # non c'e ancora e le finestre successive si aprono sopra quella delle impostazioni
            monitor = xbmc.Monitor()
            for _ in range(20):
                if xbmc.getCondVisibility('Window.IsActive(addonsettings)') or monitor.waitForAbort(0.25):
                    break
            while xbmc.getCondVisibility('Window.IsActive(addonsettings)') and not monitor.waitForAbort(0.5):
                pass
    else:
        continuar = False



    idPath = 0
    idParentPath = 0
    if continuar:
        continuar = False

        # We look for the idPath
        sql = 'SELECT MAX(idPath) FROM path'
        nun_records, records = execute_sql_kodi(sql)
        if nun_records == 1:
            idPath = records[0][0] + 1

        sql_videolibrarypath = videolibrarypath
        if sql_videolibrarypath.startswith("special://"):
            sql_videolibrarypath = sql_videolibrarypath.replace('/profile/', '/%/').replace('/home/userdata/', '/%/')
            sep = '/'
        elif scrapertools.find_single_match(sql_videolibrarypath, r'(^\w+:\/\/)'):
            sep = '/'
        else:
            sep = os.sep

        if not sql_videolibrarypath.endswith(sep):
            sql_videolibrarypath += sep

        # We are looking for the idParentPath
        sql = 'SELECT idPath, strPath FROM path where strPath LIKE "%s"' % sql_videolibrarypath
        nun_records, records = execute_sql_kodi(sql)
        if nun_records == 1:
            idParentPath = records[0][0]
            videolibrarypath = records[0][1][:-1]
            continuar = True
        else:
            # There is no videolibrarypath in the DB: we insert it
            sql_videolibrarypath = videolibrarypath
            if not sql_videolibrarypath.endswith(sep):
                sql_videolibrarypath += sep

            sql = 'INSERT INTO path (idPath, strPath,  scanRecursive, useFolderNames, noUpdate, exclude) VALUES ' \
                  '(%s, "%s", 0, 0, 0, 0)' % (idPath, sql_videolibrarypath)
            nun_records, records = execute_sql_kodi(sql)
            if nun_records == 1:
                continuar = True
                idParentPath = idPath
                idPath += 1
            else:
                msg_text = config.get_localized_string(70101)

    if continuar:
        continuar = False

        # We set strContent, strScraper, scanRecursive and strSettings
        if content_type == 'movie':
            strContent = 'movies'
            scanRecursive = 2147483647
            strScraper = values[seleccion]
            path_settings = xbmc.translatePath("special://profile/addon_data/{}/settings.xml".format(strScraper))
            if not os.path.exists(path_settings):
                logger.debug("%s: %s" % (content_type, path_settings + " doesn't exist"))
                return continuar
            settings_data = filetools.read(path_settings)
            strSettings = ' '.join(settings_data.split()).replace("> <", "><")
            strSettings = strSettings.replace("\"","\'")
            strActualizar = "Do you want to set this Scraper in Spanish as the default option for movies?"
            if not videolibrarypath.endswith(sep):
                videolibrarypath += sep
            strPath = videolibrarypath + config.get_setting("folder_movies") + sep
        else:
            strContent = 'tvshows'
            scanRecursive = 0
            strScraper = values[seleccion]
            path_settings = xbmc.translatePath("special://profile/addon_data/{}/settings.xml".format(strScraper))
            if not os.path.exists(path_settings):
                logger.debug("%s: %s" % (content_type, path_settings + " doesn't exist"))
                return continuar
            settings_data = filetools.read(path_settings)
            strSettings = ' '.join(settings_data.split()).replace("> <", "><")
            strSettings = strSettings.replace("\"","\'")
            strActualizar = "Do you want to configure this Scraper in Spanish as a default option for series?"
            if not videolibrarypath.endswith(sep):
                videolibrarypath += sep
            strPath = videolibrarypath + config.get_setting("folder_tvshows") + sep

        logger.debug("%s: %s" % (content_type, strPath))
        # We check if strPath already exists in the DB to avoid duplicates
        sql = 'SELECT idPath FROM path where strPath="%s"' % strPath
        nun_records, records = execute_sql_kodi(sql)
        sql = ""
        if nun_records == 0:
            # Insertamos el scraper
            sql = 'INSERT INTO path (idPath, strPath, strContent, strScraper, scanRecursive, useFolderNames, ' \
                  'strSettings, noUpdate, exclude, idParentPath) VALUES (%s, "%s", "%s", "%s", %s, 0, ' \
                  '"%s", 0, 0, %s)' % (
                      idPath, strPath, strContent, strScraper, scanRecursive, strSettings, idParentPath)
        else:
            if not silent:
                # Preguntar si queremos configurar themoviedb.org como opcion por defecto
                actualizar = platformtools.dialog_yesno(config.get_localized_string(70098), strActualizar)
            else:
                actualizar = True

            if actualizar:
                # Actualizamos el scraper
                idPath = records[0][0]
                sql = 'UPDATE path SET strContent="%s", strScraper="%s", scanRecursive=%s, strSettings="%s" ' \
                      'WHERE idPath=%s' % (strContent, strScraper, scanRecursive, strSettings, idPath)

        if sql:
            nun_records, records = execute_sql_kodi(sql)
            if nun_records == 1:
                continuar = True

        if not continuar:
            msg_text = config.get_localized_string(60055)

    if not continuar:
        heading = config.get_localized_string(70102) % content_type
    elif content_type == 'tvshow' and not xbmc.getCondVisibility(
            'System.HasAddon(metadata.tvshows.themoviedb.org)'):
        heading = config.get_localized_string(70103) % content_type
        msg_text = config.get_localized_string(60058)
    else:
        heading = config.get_localized_string(70103) % content_type
        msg_text = config.get_localized_string(70104)

    logger.debug("%s: %s" % (heading, msg_text))
    return continuar


def update_db(old_path, new_path, old_movies_folder, new_movies_folder, old_tvshows_folder, new_tvshows_folder, progress):
    def path_replace(path, old, new):

        logger.debug()
        logger.debug('path: ' + path + ', old: ' + old + ', new: ' + new)

        if new.startswith("special://") or '://' in new: sep = '/'
        else: sep = os.sep

        path = path.replace(old,new)
        if sep == '/': path = path.replace('\\','/')
        else: path = path.replace('/','\\')

        return path

    logger.debug()

    sql_old_path = old_path
    if sql_old_path.startswith("special://"):
        sql_old_path = sql_old_path.replace('/profile/', '/%/').replace('/home/userdata/', '/%/')
        sep = '/'
    elif '://' in sql_old_path:
        sep = '/'
    else: sep = os.sep
    if not sql_old_path.endswith(sep):
        sql_old_path += sep

    logger.debug('sql_old_path: ' + sql_old_path)
    # search MAIN path in the DB
    sql = 'SELECT idPath, strPath FROM path where strPath LIKE "%s"' % sql_old_path
    logger.debug('sql: ' + sql)
    nun_records, records = execute_sql_kodi(sql)

    # change main path
    if records:
        idPath = records[0][0]
        strPath = path_replace(records[0][1], old_path, new_path)
        sql = 'UPDATE path SET strPath="%s" WHERE idPath=%s' % (strPath, idPath)
        logger.debug('sql: ' + sql)
        nun_records, records = execute_sql_kodi(sql)
    else:
        progress.update(100)
        xbmc.sleep(1000)
        progress.close()
        return

    p = 80
    progress.update(p, config.get_localized_string(20000), config.get_localized_string(80013))

    for OldFolder, NewFolder in [[old_movies_folder, new_movies_folder], [old_tvshows_folder, new_tvshows_folder]]:
        sql_old_folder = sql_old_path + OldFolder
        if not sql_old_folder.endswith(sep): sql_old_folder += sep

        # Search Main Sub Folder
        sql = 'SELECT idPath, strPath FROM path where strPath LIKE "%s"' % sql_old_folder
        logger.debug('sql: ' + sql)
        nun_records, records = execute_sql_kodi(sql)

        # Change Main Sub Folder
        if records:
            for record in records:
                idPath = record[0]
                strPath = path_replace(record[1], filetools.join(old_path, OldFolder), filetools.join(new_path, NewFolder))
                sql = 'UPDATE path SET strPath="%s" WHERE idPath=%s' % (strPath, idPath)
                logger.debug('sql: ' + sql)
                nun_records, records = execute_sql_kodi(sql)

        # Search if Sub Folder exixt in all paths
        sql_old_folder += '%'
        sql = 'SELECT idPath, strPath FROM path where strPath LIKE "%s"' % sql_old_folder
        logger.debug('sql: ' + sql)
        nun_records, records = execute_sql_kodi(sql)

        #Change Sub Folder in all paths
        if records:
            for record in records:
                idPath = record[0]
                strPath = path_replace(record[1], filetools.join(old_path, OldFolder), filetools.join(new_path, NewFolder))
                sql = 'UPDATE path SET strPath="%s" WHERE idPath=%s' % (strPath, idPath)
                logger.debug('sql: ' + sql)
                nun_records, records = execute_sql_kodi(sql)


        if OldFolder == old_movies_folder:
            # if is Movie Folder
            # search and modify in "movie"
            sql = 'SELECT idMovie, c22 FROM movie where c22 LIKE "%s"' % sql_old_folder
            logger.debug('sql: ' + sql)
            nun_records, records = execute_sql_kodi(sql)
            if records:
                for record in records:
                    idMovie = record[0]
                    strPath = path_replace(record[1], filetools.join(old_path, OldFolder), filetools.join(new_path, NewFolder))
                    sql = 'UPDATE movie SET c22="%s" WHERE idMovie=%s' % (strPath, idMovie)
                    logger.debug('sql: ' + sql)
                    nun_records, records = execute_sql_kodi(sql)
        else:
            # if is TV Show Folder
            # search and modify in "episode"
            sql = 'SELECT idEpisode, c18 FROM episode where c18 LIKE "%s"' % sql_old_folder
            logger.debug('sql: ' + sql)
            nun_records, records = execute_sql_kodi(sql)
            if records:
                for record in records:
                    idEpisode = record[0]
                    strPath = path_replace(record[1], filetools.join(old_path, OldFolder), filetools.join(new_path, NewFolder))
                    sql = 'UPDATE episode SET c18="%s" WHERE idEpisode=%s' % (strPath, idEpisode)
                    logger.debug('sql: ' + sql)
                    nun_records, records = execute_sql_kodi(sql)
        p += 5
        progress.update(p, config.get_localized_string(20000), config.get_localized_string(80013))

    progress.update(100)
    xbmc.sleep(1000)
    progress.close()
    xbmc.executebuiltin('ReloadSkin()')


def clean(path_list=[]):
    def sql_format(path):
        if path.startswith("special://"):
            path = path.replace('/profile/', '/%/').replace('/home/userdata/', '/%/')
            sep = '/'
        elif '://' in path or path.startswith('/') or path.startswith('%/'):
            sep = '/'
        else: sep = os.sep

        if sep == '/': path = path.replace('\\','/')
        else: path = path.replace('/','\\')

        return path, sep

    logger.debug()

    progress = platformtools.dialog_progress_bg(config.get_localized_string(20000), config.get_localized_string(80025))
    progress.update(0)

    # if the path list is empty, clean the entire video library
    if not path_list:
        logger.debug('the path list is empty, clean the entire video library')
        if not config.get_setting("videolibrary_kodi"):
            sql_path, sep = sql_format(config.get_setting("videolibrarypath"))
            if not sql_path.endswith(sep): sql_path += sep
            sql = 'SELECT idPath FROM path where strPath LIKE "%s"' % sql_path
            logger.debug('sql: ' + sql)
            nun_records, records = execute_sql_kodi(sql)
            if records:
                idPath = records[0][0]
                sql = 'DELETE from path WHERE idPath=%s' % idPath
                logger.debug('sql: ' + sql)
                nun_records, records = execute_sql_kodi(sql)
                sql = 'DELETE from path WHERE idParentPath=%s' % idPath
                logger.debug('sql: ' + sql)
                nun_records, records = execute_sql_kodi(sql)

        from core import videolibrarytools
        for path, folders, files in filetools.walk(videolibrarytools.MOVIES_PATH):
            for folder in folders:
                path_list.append(filetools.join(config.get_setting("videolibrarypath"), videolibrarytools.FOLDER_MOVIES, folder))

        for path, folders, files in filetools.walk(videolibrarytools.TVSHOWS_PATH):
            for folder in folders:
                tvshow_nfo = filetools.join(path, folder, "tvshow.nfo")
                if filetools.exists(tvshow_nfo):
                    path_list.append(filetools.join(config.get_setting("videolibrarypath"), videolibrarytools.FOLDER_TVSHOWS, folder))

    logger.debug('path_list: ' + str(path_list))
    if path_list: t = float(100) / len(path_list)
    for i, path in enumerate(path_list):
        progress.update(int(math.ceil((i + 1) * t)))

        if not path:
            continue

        sql_path, sep = sql_format(path)
        if filetools.isdir(path) and not sql_path.endswith(sep): sql_path += sep
        logger.debug('path: ' + path)
        logger.debug('sql_path: ' + sql_path)

        if filetools.isdir(path):
            # search movie in the DB
            sql = 'SELECT idMovie FROM movie where c22 LIKE "%s"' % (sql_path + '%')
            logger.debug('sql: ' + sql)
            nun_records, records = execute_sql_kodi(sql)
            # delete movie
            if records:
                payload = {"jsonrpc": "2.0", "method": "VideoLibrary.RemoveMovie", "id": 1, "params": {"movieid": records[0][0]}}
                data = get_data(payload)
                continue
            # search TV show in the DB
            sql = 'SELECT idShow FROM tvshow_view where strPath LIKE "%s"' % sql_path
            logger.debug('sql: ' + sql)
            nun_records, records = execute_sql_kodi(sql)
            # delete TV show
            if records:
                payload = {"jsonrpc": "2.0", "method": "VideoLibrary.RemoveTVShow", "id": 1, "params": {"tvshowid": records[0][0]}}
                data = get_data(payload)
        elif config.get_setting("folder_movies") in sql_path:
            # search movie in the DB
            sql = 'SELECT idMovie FROM movie where c22 LIKE "%s"' % sql_path
            logger.debug('sql: ' + sql)
            nun_records, records = execute_sql_kodi(sql)
            # delete movie
            if records:
                payload = {"jsonrpc": "2.0", "method": "VideoLibrary.RemoveMovie", "id": 1, "params": {"movieid": records[0][0]}}
                data = get_data(payload)
        else:
            # search episode in the DB
            sql = 'SELECT idEpisode FROM episode where c18 LIKE "%s"' % sql_path
            logger.debug('sql: ' + sql)
            nun_records, records = execute_sql_kodi(sql)
            # delete episode
            if records:
                payload = {"jsonrpc": "2.0", "method": "VideoLibrary.RemoveEpisode", "id": 1, "params": {"episodeid": records[0][0]}}
                data = get_data(payload)

    progress.update(100)
    xbmc.sleep(1000)
    progress.close()


def check_db(code):
    path_list = []
    for _id in code:
        sql = 'SELECT strPath FROM tvshow_view where uniqueid_value = "%s"' % _id.replace('tmdb_','').replace('tvdb_','')
        logger.debug('sql: ' + sql)
        nun_records, records = execute_sql_kodi(sql)
        if records:
            path_list += [xbmc.translatePath(r[0]) for r in records]
    return path_list


def execute_sql_kodi(sql):
    """
    Run sql query against kodi database
    @param sql: Valid sql query
    @type sql: str
    @return: Number of records modified or returned by the query
    @rtype nun_records: int
    @return: list with the query result
    @rtype records: list of tuples
    """
    logger.debug()
    file_db = ""
    nun_records = 0
    records = None

    # We look for the archive of the video database according to the version of kodi
    video_db = config.get_platform(True)['video_db']
    if video_db:
        file_db = filetools.join(xbmc.translatePath("special://userdata/Database"), video_db)

    # alternative method to locate the database
    if not file_db or not filetools.exists(file_db):
        file_db = ""
        for f in filetools.listdir(xbmc.translatePath("special://userdata/Database")):
            path_f = filetools.join(xbmc.translatePath("special://userdata/Database"), f)

            if filetools.isfile(path_f) and f.lower().startswith('myvideos') and f.lower().endswith('.db'):
                file_db = path_f
                break

    if file_db:
        logger.debug("DB file: %s" % file_db)
        conn = None
        try:
            import sqlite3
            conn = sqlite3.connect(file_db)
            cursor = conn.cursor()

            logger.debug("Running sql: %s" % sql)
            cursor.execute(sql)
            conn.commit()

            records = cursor.fetchall()
            if sql.lower().startswith("select"):
                nun_records = len(records)
                if nun_records == 1 and records[0][0] is None:
                    nun_records = 0
                    records = []
            else:
                nun_records = conn.total_changes

            conn.close()
            logger.debug("Query executed. Records: %s" % nun_records)

        except:
            logger.error("Error executing sql query")
            if conn:
                conn.close()

    else:
        logger.debug("Database not found")

    return nun_records, records


def check_sources(new_movies_path='', new_tvshows_path=''):
    def format_path(path):
        if path.startswith("special://") or '://' in path: sep = '/'
        else: sep = os.sep
        if not path.endswith(sep): path += sep
        return path

    logger.debug()

    new_movies_path = format_path(new_movies_path)
    new_tvshows_path = format_path(new_tvshows_path)

    SOURCES_PATH = xbmc.translatePath("special://userdata/sources.xml")
    if filetools.isfile(SOURCES_PATH):
        xmldoc = minidom.parse(SOURCES_PATH)

        video_node = xmldoc.childNodes[0].getElementsByTagName("video")[0]
        paths_node = video_node.getElementsByTagName("path")
        list_path = [p.firstChild.data for p in paths_node]

        return new_movies_path in list_path, new_tvshows_path in list_path
    else:
        xmldoc = minidom.Document()
        source_nodes = xmldoc.createElement("sources")

        for type in ['programs', 'video', 'music', 'picture', 'files']:
            nodo_type = xmldoc.createElement(type)
            element_default = xmldoc.createElement("default")
            element_default.setAttribute("pathversion", "1")
            nodo_type.appendChild(element_default)
            source_nodes.appendChild(nodo_type)
        xmldoc.appendChild(source_nodes)

        return False, False


def _stessa_cartella(percorso):
    # forma uniforme di un percorso, per riconoscere la stessa cartella scritta in modi diversi: special:// o
    # percorso del sistema, con o senza barra finale, barre diverse, maiuscole e minuscole su Windows
    if not percorso:
        return ''
    forma = xbmc.translatePath(percorso.strip()).replace('\\', '/').rstrip('/')
    if sys.platform.startswith('win'):
        forma = forma.lower()
    return forma


def update_sources(new='', old=''):
    # aggiunge new alle sorgenti video di sources.xml e toglie old. Le cartelle si confrontano in forma uniforme
    # (_stessa_cartella): prima bastava scriverla in un altro modo (barra finale, special://home/userdata invece di
    # special://profile, percorso di Windows) per aggiungerla di nuovo a ogni avvio, a ogni cambio di versione
    # dell'addon. Toglie anche i doppioni gia creati, solo tra le sorgenti di S4Me (nome che finisce in -s4me)
    if new == old: return

    SOURCES_PATH = xbmc.translatePath("special://userdata/sources.xml")
    if filetools.isfile(SOURCES_PATH):
        xmldoc = minidom.parse(SOURCES_PATH)
    else:
        xmldoc = minidom.Document()
        source_nodes = xmldoc.createElement("sources")

        for type in ['programs', 'video', 'music', 'picture', 'files']:
            nodo_type = xmldoc.createElement(type)
            element_default = xmldoc.createElement("default")
            element_default.setAttribute("pathversion", "1")
            nodo_type.appendChild(element_default)
            source_nodes.appendChild(nodo_type)
        xmldoc.appendChild(source_nodes)

    video_node = xmldoc.childNodes[0].getElementsByTagName("video")[0]
    nuova, vecchia = _stessa_cartella(new), _stessa_cartella(old)
    finale = '-' + config.PLUGIN_NAME
    presenti = set()
    cambiato = False

    for source in list(video_node.getElementsByTagName("source")):
        paths = source.getElementsByTagName("path")
        if not paths or not paths[0].firstChild:
            continue
        forma = _stessa_cartella(paths[0].firstChild.data)
        names = source.getElementsByTagName("name")
        nome = names[0].firstChild.data if names and names[0].firstChild else ''
        if vecchia and forma == vecchia and forma != nuova:
            source.parentNode.removeChild(source)
            cambiato = True
            logger.debug("The path %s has been removed from sources.xml" % paths[0].firstChild.data)
        elif forma in presenti and nome.endswith(finale):
            source.parentNode.removeChild(source)
            cambiato = True
            logger.info("Sorgente doppia tolta da sources.xml: %s (%s)" % (nome, paths[0].firstChild.data))
        else:
            presenti.add(forma)

    if new and nuova not in presenti:
        logger.debug("The path %s does not exist in sources.xml" % new)

        # if the path does not exist we create one
        source_node = xmldoc.createElement("source")

        # <name> Node
        name_node = xmldoc.createElement("name")
        sep = os.sep
        if new.startswith("special://") or scrapertools.find_single_match(new, r'(^\w+:\/\/)'):
            sep = "/"
        name = new
        if new.endswith(sep):
            name = new[:-1]
        name_node.appendChild(xmldoc.createTextNode(name.rsplit(sep)[-1]+ '-' + config.PLUGIN_NAME))
        source_node.appendChild(name_node)

        # <path> Node
        path_node = xmldoc.createElement("path")
        path_node.setAttribute("pathversion", "1")
        path_node.appendChild(xmldoc.createTextNode(new))
        source_node.appendChild(path_node)

        # <allowsharing> Node
        allowsharing_node = xmldoc.createElement("allowsharing")
        allowsharing_node.appendChild(xmldoc.createTextNode('true'))
        source_node.appendChild(allowsharing_node)

        # Añadimos <source>  a <video>
        video_node.appendChild(source_node)
        cambiato = True
        logger.debug("The path %s has been added to sources.xml" % new)
    elif new:
        logger.debug("The path %s already exists in sources.xml" % new)

    if cambiato:
        if sys.version_info[0] >= 3: #PY3
            filetools.write(SOURCES_PATH, '\n'.join([x for x in xmldoc.toprettyxml().splitlines() if x.strip()]))
        else:
            filetools.write(SOURCES_PATH, '\n'.join([x for x in xmldoc.toprettyxml().splitlines() if x.strip()]), vfs=False)


# Contrassegno per il servizio: l'opzione "videoteca di Kodi" l'ha cambiata la configurazione stessa, non l'utente.
# Senza, il servizio vedeva il cambio e ripartiva con un'altra configurazione, e cosi via all'infinito
AUTO_PROP = 's4me.videolibrary_kodi_auto'
AUTO_VALID = 600


def _set_videolibrary_kodi(value):
    xbmcgui.Window(10000).setProperty(AUTO_PROP, '%s|%d' % (value, time.time()))
    config.set_setting("videolibrary_kodi", value)


def changed_by_setup(value):
    # per il servizio: True se il cambio a value l'ha fatto la configurazione. Il contrassegno vale una volta sola
    window = xbmcgui.Window(10000)
    mark = window.getProperty(AUTO_PROP)
    window.clearProperty(AUTO_PROP)
    try:
        saved, when = mark.split('|')
        return saved == str(value) and 0 <= time.time() - int(when) <= AUTO_VALID
    except ValueError:
        return False


def scan_videolibrary():
    from specials import videolibrary
    videolibrary.update_videolibrary()
    update()


def scan_after_setup():
    """Scansione rimandata dalla prima configurazione: solo se la videoteca di S4Me contiene gia qualcosa."""
    path = config.get_setting("videolibrarypath")
    for folder in (config.get_setting("folder_movies"), config.get_setting("folder_tvshows")):
        if filetools.listdir(filetools.join(path, folder)):
            scan_videolibrary()
            return


def ask_set_content(silent=False, defer_scan=False):
    """defer_scan: la scansione non parte qui e la funzione restituisce True se resta da fare.
    Finita la scansione Kodi ricarica la pagina: durante la prima configurazione disegnerebbe S4Me sotto le domande."""
    # from core.support import dbg;dbg()
    logger.debug("videolibrary_kodi %s" % config.get_setting("videolibrary_kodi"))
    scan = []
    def do_config(custom=True):
        if set_content("movie", True, custom) and set_content("tvshow", True, custom):
            platformtools.dialog_ok(config.get_localized_string(80026), config.get_localized_string(70104))
            _set_videolibrary_kodi(True)
            if defer_scan:
                scan.append(True)
            else:
                scan_videolibrary()
        else:
            platformtools.dialog_ok(config.get_localized_string(80026), config.get_localized_string(80024))
            _set_videolibrary_kodi(False)

    # configuration during installation
    if not silent:
        # ask to configure Kodi video library
        configure = platformtools.dialog_yesno(config.get_localized_string(20000), config.get_localized_string(80015))
        # saved now: closing S4Me during the configuration must not ask again
        from platformcode import first_setup
        first_setup.answered(first_setup.VIDEOLIBRARY)
        if configure:
            # ask for custom or default settings
            if not platformtools.dialog_yesno(config.get_localized_string(80026), config.get_localized_string(80016), config.get_localized_string(80017), config.get_localized_string(80018)):
                # input path and folders
                path = platformtools.dialog_browse(3, config.get_localized_string(80019), config.get_setting("videolibrarypath"))
                movies_folder = platformtools.dialog_input(config.get_setting("folder_movies"), config.get_localized_string(80020))
                tvshows_folder = platformtools.dialog_input(config.get_setting("folder_tvshows"), config.get_localized_string(80021))

                if path != "" and movies_folder != "" and tvshows_folder != "":
                    movies_path, tvshows_path = check_sources(filetools.join(path, movies_folder), filetools.join(path, tvshows_folder))
                    # configure later
                    if movies_path or tvshows_path:
                        platformtools.dialog_ok(config.get_localized_string(80026), config.get_localized_string(80029))
                    # set path and folders
                    else:
                        update_sources(path, config.get_setting("videolibrarypath"))
                        config.set_setting("videolibrarypath", path)
                        config.set_setting("folder_movies", movies_folder)
                        config.set_setting("folder_tvshows", tvshows_folder)
                        config.verify_directories_created()
                        do_config(False)
                # default path and folders
                else:
                    platformtools.dialog_ok(config.get_localized_string(80026), config.get_localized_string(80030))
                    do_config(False)
            # default settings
            else:
                platformtools.dialog_ok(config.get_localized_string(80026), config.get_localized_string(80027))
                do_config(False)
        # configure later
        else:
            platformtools.dialog_ok(config.get_localized_string(20000), config.get_localized_string(80022))
    # configuration from the settings menu
    else:
        platformtools.dialog_ok(config.get_localized_string(80026), config.get_localized_string(80023))
        do_config(True)
    return bool(scan)


ANCORA_QUI = False
DURATA_FINESTRA_FILM = 30

# nell'ordine dell'impostazione next_ep_type: le tre viste di S4Me e poi le tre di Up Next
VISTE = ['NextDialog', 'NextDialogExtended', 'NextDialogCompact', 'NextDialogUpNextClassic', 'NextDialogUpNextSimple',
         'NextDialogUpNextFancy']
# "Ancora qui?": stessi nomi e stesso ordine di VISTE, le tre di S4Me e poi le tre di Up Next
ANCORA = ['NextDialogStill', 'NextDialogStillExtended', 'NextDialogStillCompact', 'NextDialogStillClassic',
          'NextDialogStillSimple', 'NextDialogStillFancy']


def nomi_finestre(ancora_qui=False):
    # nomi delle scelte di "Tipi di vista" (next_ep_type) o di "Finestra di Ancora qui?" (next_ep_still_type)
    # le due liste hanno gli stessi nomi e lo stesso ordine
    return [config.get_localized_string(i) for i in (70755, 70756, 70757, 707384, 707460, 707461)]


def aggiorna_nomi_finestre():
    # le due voci delle impostazioni sono pulsanti: il nome della scelta attuale si salva accanto, per vederlo
    for valore, nome, ancora in (('next_ep_type', 'next_ep_type_nome', False), ('next_ep_still_type', 'next_ep_still_nome', True)):
        nomi = nomi_finestre(ancora)
        scelta = config.get_setting(valore) or 0
        testo = nomi[scelta] if 0 <= scelta < len(nomi) else nomi[0]
        if config.get_setting(nome) != testo:
            config.set_setting(nome, testo)


def finestra_successivo(stile, ancora_qui=False, anteprima=False):
    # "Ancora qui?": la finestra scelta nell'impostazione next_ep_still_type (vedi ANCORA).
    # L'anteprima mostra quella chiesta: stile 3-8
    if ancora_qui:
        scelta = max(stile - 3, 0) if anteprima else (config.get_setting('next_ep_still_type') or 0)
        scelta = scelta if 0 <= scelta < len(ANCORA) else 0
        nome = ANCORA[scelta]
        upnext = scelta >= 3
    else:
        nome = VISTE[stile if 0 <= stile < len(VISTE) else 0]
        upnext = 'UpNext' in nome
    if upnext:
        return NextDialog(nome + '.xml', config.get_runtime_path(), 'UpNext', '1080i', upnext=True)
    return NextDialog(nome + '.xml', config.get_runtime_path())


def _visti_senza_spoiler():
    # impostazione di Kodi "Mostra informazioni per gli elementi non visti", rispettata come fa Up Next:
    # (mostra la trama, mostra l'immagine dell'episodio)
    try:
        risposta = jsontools.load(xbmc.executeJSONRPC(jsontools.dump({'jsonrpc': '2.0', 'id': 1,
            'method': 'Settings.GetSettingValue', 'params': {'setting': 'videolibrary.showunwatchedplots'}})))
        mostrati = risposta['result']['value']
        if isinstance(mostrati, list):
            return 1 in mostrati, 2 in mostrati
    except Exception:
        pass
    return True, True


def next_dialog_preview(stile):
    # finestra dell'episodio successivo con un episodio di esempio, per vederne l'aspetto dalle impostazioni.
    # stile: 0-5 come next_ep_type, 6-11 le finestre "Ancora qui?" nell'ordine di ANCORA.
    # Resta aperta 10 secondi o fino a un tasto
    global INFO, ANCORA_QUI
    INFO = {'tvshowtitle': 'Stream4Me', 'season': 1, 'episode': 2, 'title': config.get_localized_string(707394), 'duration': 45 * 60,
            'fanart': filetools.join(config.get_runtime_path(), 'resources', 'media', 'fanart.jpg'),
            'plot': config.get_localized_string(707394), 'rating': 8.2, 'aired': '2026-01-01', 'anteprima': True}
    ANCORA_QUI = stile >= 6
    try:
        finestra = finestra_successivo(stile - 3 if stile >= 6 else stile, ANCORA_QUI, anteprima=True)
        durata = 10
        for resto in range(durata * 10, 0, -1):
            if finestra.is_exit():
                break
            finestra.set_remaining((resto + 9) // 10)
            finestra.set_endtime((resto + 9) // 10)
            finestra.set_progress(resto * 10.0 / durata)
            xbmc.sleep(100)
        finestra.close()
    finally:
        ANCORA_QUI = False


def _salta_in_finestra(finestra, salto):
    if salto:
        try:
            salto.in_finestra(finestra, xbmc.Player().getTime())
        except Exception:
            logger.debug('film successivo: tempo del video non letto')


def _senza_conto(finestra, stile):
    # episodio successivo in "Manuale": non parte da solo, quindi al posto del conto alla rovescia c'e una scritta
    finestra.setProperty('film', 'Episodio successivo')
    if not finestra.upnext and stile != 1:
        try:
            finestra.getControl(3012).setLabel(finestra.getProperty('ep_title') if stile != 2 else '')
        except Exception:
            logger.debug('episodio successivo: testo del pulsante non cambiato')


def _chiedi_film(stile, in_riproduzione, salto=None):
    # finestra del film successivo: a differenza degli episodi parte solo se si sceglie "Guarda ora". Senza risposta si
    # chiude dopo DURATA_FINESTRA_FILM secondi e il film continua, cosi non si perdono le scene dopo i titoli di coda
    global ANCORA_QUI
    ANCORA_QUI = False
    finestra = finestra_successivo(stile)
    if not finestra.upnext and stile != 1:
        # le viste di S4Me mettono sul pulsante i secondi alla fine: qui il titolo, o niente nella vista compatta
        try:
            finestra.getControl(3012).setLabel(INFO['title'] if stile != 2 else '')
        except Exception:
            logger.debug('film successivo: testo del pulsante non cambiato')
    fine = time.time() + DURATA_FINESTRA_FILM
    while in_riproduzione() and not finestra.is_exit() and time.time() < fine:
        resto = fine - time.time()
        finestra.set_remaining(resto)
        finestra.set_endtime(0)
        finestra.set_progress(resto * 100.0 / DURATA_FINESTRA_FILM)
        _salta_in_finestra(finestra, salto)
        xbmc.sleep(100)
    if finestra.is_exit():
        return finestra.continuewatching
    finestra.close()
    return False


def _film_automatico(stile, in_riproduzione, mancano, salto=None):
    # film successivo in automatico, con il conto alla rovescia fino alla fine del film. True: si avvia (Guarda ora, o
    # film finito). False: Annulla, o film fermato. None: la prima finestra si e' chiusa senza risposta
    global ANCORA_QUI
    ANCORA_QUI = False
    finestra = finestra_successivo(stile)
    # se dopo la prima finestra resterebbe poco, si tiene aperta fino alla fine invece di chiuderla e riaprirla
    ultima = mancano <= DURATA_FINESTRA_FILM * 2
    chiudi = time.time() + DURATA_FINESTRA_FILM
    inizio = max(mancano, 1)
    while in_riproduzione() and not finestra.is_exit() and (ultima or time.time() < chiudi):
        try:
            mancano = xbmc.Player().getTotalTime() - xbmc.Player().getTime()
        except Exception:
            pass
        ultima = ultima or mancano <= DURATA_FINESTRA_FILM      # anche dopo "Salta titoli di coda"
        finestra.countdown(inizio)
        _salta_in_finestra(finestra, salto)
        xbmc.sleep(100)
    if finestra.is_exit():
        return finestra.continuewatching
    finestra.close()
    if in_riproduzione():
        return None
    # fermato da un telecomando o da un'app prima della fine: non e' una conferma
    return mancano <= 5


def _di_fila(item, numero=None):
    # episodi partiti da soli di fila, per "Ancora qui?". Senza numero: quanti ne ha l'episodio in corso (0 se non viene
    # dalla fila). Con numero: lo segna per l'episodio che sta per partire. item None: azzera
    from platformcode.next_episode import numeri
    finestra = xbmcgui.Window(10000)
    if item is None:
        finestra.clearProperty('s4me_di_fila')
        return 0
    chiave = '%dx%02d' % numeri(item)
    if numero is not None:
        finestra.setProperty('s4me_di_fila', jsontools.dump({'ep': chiave, 'n': numero, 'ora': time.time()}))
        return numero
    try:
        fila = jsontools.load(finestra.getProperty('s4me_di_fila') or '{}')
        if fila.get('ep') == chiave and time.time() - fila.get('ora', 0) < 6 * 3600:
            return int(fila.get('n', 0))
    except Exception:
        pass
    return 0


def next_ep(item):
    from core.item import Item
    logger.debug()
    item.next_ep = False

    # check if next file exist
    current_filename = filetools.basename(item.strm_path).replace('.strm', '')
    base_path = filetools.basename(filetools.dirname(item.strm_path))
    path = filetools.join(config.get_videolibrary_path(), config.get_setting("folder_tvshows"),base_path)
    fileList = []
    for file in filetools.listdir(path):
        if file.endswith('.strm'):
            fileList.append(file.replace('.strm', ''))

    fileList.sort(key=lambda ep: (int(ep.split('x')[0]), int(ep.split('x')[1])))

    nextIndex = fileList.index(current_filename) + 1
    if nextIndex == 0 or nextIndex == len(fileList): next_file = None
    else: next_file = fileList[nextIndex] 
    logger.debug('Next File:' + str(next_file))

    # start next episode window afther x time
    if next_file:
        season = int(next_file.split('x')[0])
        episode = int(next_file.split('x')[1])
        # next_ep = '%sx%s' % (season, episode)
        item = Item(
            action= 'play_from_library',
            channel= 'videolibrary',
            contentEpisodeNumber= episode,
            contentSeason= season,
            contentTitle= next_file,
            contentType= 'episode',
            infoLabels= {'episode': episode, 'mediatype': 'episode', 'season': season, 'title': next_file},
            strm_path= filetools.join(base_path, next_file + '.strm'),
            play_from = item.play_from)

        global INFO
        INFO = filetools.join(path, next_file + '.nfo')
    else:
        item=None

    return item

class NextDialog(xbmcgui.WindowXMLDialog):
    item = None
    cancel = False
    EXIT = False
    continuewatching = True
    salta = False       # premuto "Salta titoli di coda", che la finestra ha solo per i film

    def __init__(self, *args, **kwargs):
        self.upnext = kwargs.get('upnext', False)
        self.tempo_totale = None
        self.action_exitkeys_id = [xbmcgui.ACTION_STOP, xbmcgui.ACTION_BACKSPACE, xbmcgui.ACTION_PREVIOUS_MENU, xbmcgui.ACTION_NAV_BACK]
        self.progress_control = None

        # set info
        if isinstance(INFO, dict):      # episodio fuori dalla videoteca: vedi next_episode.py
            info = INFO
        else:
            f = filetools.file_open(INFO, 'r')
            full_info = f.read().split('\n')
            full_info = full_info[1:]
            f.close()
            full_info = "".join(full_info)
            info = jsontools.load(full_info)
            info = info["infoLabels"]
        if "fanart" in info: img = info["fanart"]
        elif "thumbnail" in info: img = info["thumbnail"]
        else: img = filetools.join(config.get_runtime_path(), "resources", "noimage.png")
        self.setProperty("next_img", img)
        self.setProperty("title", info["tvshowtitle"])
        if info.get('film'):
            if info.get('automatico'):
                self.setProperty('prossimo_film', 'Prossimo film tra')
            else:
                # le finestre lo mostrano al posto del conto alla rovescia: il film non parte da solo
                self.setProperty('film', 'Film successivo')
            ep_title = info['title']
        else:
            ep_title = '{}x{:02d}'.format(info['season'], info["episode"])
            if info.get("title",''):
                ep_title += ' - ' + info["title"]
        self.setProperty("ep_title", ep_title)
        self.durata = info.get('duration') or 0
        if self.upnext:
            self.dati_upnext(info)
        if ANCORA_QUI:
            self.setProperty('ancora_qui', '1')
        self.setProperty('pulsante', config.get_localized_string(707392 if ANCORA_QUI else 707385))
        self.show()

    def countdown(self, start):
        # secondi alla fine e barra del tempo, per le viste che li mostrano (Stile Up Next)
        try:
            remaining = max(xbmc.Player().getTotalTime() - xbmc.Player().getTime(), 0)
        except Exception:
            return
        self.set_remaining(remaining)
        self.set_endtime(remaining)
        self.set_progress(min(remaining / start * 100, 100))

    def set_progress(self, percento):
        # la barra c'e solo nelle finestre di Up Next: nelle altre non si cerca, o Kodi scrive un errore nel log
        if self.progress_control is None and not self.upnext:
            self.progress_control = False
        if self.progress_control is None:
            try:
                self.progress_control = self.getControl(3014)
            except Exception:
                self.progress_control = False
        if self.progress_control:
            self.progress_control.setPercent(percento)

    def dati_upnext(self, info):
        # le proprieta che leggono le finestre di Up Next
        mostra_trama, mostra_immagine = (True, True) if info.get('playcount') or info.get('anteprima') \
            else _visti_senza_spoiler()
        fanart = info.get('fanart') or ''
        episodio = info.get('thumbnail') or fanart
        try:
            voto = float(info.get('rating') or 0)
        except (TypeError, ValueError):
            voto = 0
        data = str(info.get('aired') or info.get('premiered') or '')[:10]
        try:
            anno, mese, giorno = data.split('-')
            data = xbmc.getRegion('dateshort').replace('%d', giorno).replace('%m', mese).replace('%Y', anno)
        except ValueError:
            data = ''
        for nome, valore in (('tvshowtitle', info['tvshowtitle']), ('title', info.get('title') or ''),
                             ('season', str(info['season'])), ('episode', str(info['episode'])),
                             ('plot', info.get('plot') if mostra_trama else ''),
                             ('rating', str(round(voto, 1)) if voto > 0 else ''), ('year', data),
                             ('clearlogo', info.get('clearlogo') or ''), ('landscape', fanart), ('fanart', fanart),
                             ('thumb', episodio if mostra_immagine else fanart)):
            self.setProperty(nome, valore or '')
        if info.get('anteprima'):
            # nell'anteprima non c'e un video in corso: anche l'episodio "in conclusione" e di esempio
            for nome, valore in (('title', info.get('title')), ('season', '1'), ('episode', '1'), ('art', fanart)):
                self.setProperty('preview_finishing_' + nome, valore or '')

    def set_remaining(self, remaining):
        # secondi e, per le viste di Up Next, anche m:ss e l'icona con il conto alla rovescia (da 00 a 30)
        remaining = max(int(remaining), 0)
        if self.tempo_totale is None:
            self.tempo_totale = remaining
        self.setProperty('remaining', '%02d' % remaining if self.upnext else str(remaining))
        if self.upnext:
            minuti, secondi = divmod(remaining, 60)
            self.setProperty('remaining_time', '%d:%02d' % (minuti, secondi))
            icona = remaining if self.tempo_totale <= 30 else int(math.ceil(30.0 * remaining / self.tempo_totale))
            self.setProperty('remaining_icon', '%02d' % min(icona, 30))

    def set_endtime(self, remaining):
        # "Termina alle", come Up Next: ora in cui finira l'episodio successivo se parte alla fine di questo.
        # Senza la durata dell'episodio non si mostra
        try:
            durata = int(self.durata or 0)
        except (TypeError, ValueError):
            durata = 0
        if durata <= 0:
            return
        import datetime
        fine = datetime.datetime.now() + datetime.timedelta(seconds=int(remaining) + durata)
        formato = xbmc.getRegion('time').replace(':%S', '').replace('%H%H', '%H')
        self.setProperty('endtime', fine.strftime(formato))

    def set_exit(self, EXIT):
        self.EXIT = EXIT

    def set_continue_watching(self, continuewatching):
        self.continuewatching = continuewatching

    def is_exit(self):
        return self.EXIT

    def onFocus(self, controlId):
        pass

    def doAction(self):
        pass

    def closeDialog(self):
        self.close()

    def onClick(self, controlId):
        if controlId == 3012:  # Still watching
            self.set_exit(True)
            self.set_continue_watching(True)
            self.close()
        elif controlId == 3016:
            self.salta = True
            # il pulsante sparisce: si torna su "Guarda ora"
            xbmc.executebuiltin('Action(Down)')
        elif controlId == 3013:  # Cancel
            self.set_exit(True)
            self.set_continue_watching(False)
            self.close()

    def onAction(self, action):
        if action in self.action_exitkeys_id:
            self.set_exit(True)
            self.set_continue_watching(False)
            self.close()
