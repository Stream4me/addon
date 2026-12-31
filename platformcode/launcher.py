# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# XBMC Launcher (xbmc / kodi)
# ------------------------------------------------------------

import sys, xbmc
from core.item import Item
from core import filetools
from platformcode import config, logger, platformtools
from platformcode.logger import WebErrorException
from six.moves import urllib

SEARCH_PROP = 's4me.ricerca'      # ultima ricerca aperta: indirizzo della pagina e testo

def start():
    '''
    First function that is executed when entering the plugin.
    Within this function all calls should go to
    functions that we want to execute as soon as we open the plugin.
    '''
    logger.debug()

    if not config.dev_mode():
        try:
            with open(config.changelogFile, 'r') as fileC:
                changelog = fileC.read()
                if changelog.strip() and config.get_setting("addon_update_message"):
                    platformtools.dialog_ok(config.get_localized_string(20000), 'Aggiornamenti applicati:\n' + changelog)
            filetools.remove(config.changelogFile)
        except:
            pass


def run(item=None):
    logger.debug()
    # Extract item from sys.argv
    if not item: item = makeItem()

    # Load or Repare Settings, first configuration
    from platformcode import first_setup
    first_setup.check(item)
    if first_setup.pending_scan and not (item.channel == 'channelselector' and item.action == 'getmainlist'):
        first_setup.pending_scan = False
        from platformcode import xbmc_videolibrary
        xbmc_videolibrary.scan_after_setup()

    # Acrions
    logger.debug(item.tostring())

    try:
        # Active tmdb
        if not config.get_setting('tmdb_active'):
            config.set_setting('tmdb_active', True)

        # If item has no action, stops here
        if item.action == '':
            logger.debug('Item without action')
            return

        # Channel Selector
        if item.channel == 'channelselector':
            itemlist = []
            import channelselector
            if item.action == 'getmainlist': # Action for main menu in channelselector
                itemlist = channelselector.getmainlist()
            elif item.action == 'getchanneltypes': # Action for channel types on channelselector: movies, series, etc.
                itemlist = channelselector.getchanneltypes()
            elif item.action == 'filterchannels': # Action for channel listing on channelselector
                itemlist = channelselector.filterchannels(item.channel_type)
            platformtools.render_items(itemlist, item)
            if first_setup.pending_scan:
                # la scansione rimandata dalla prima configurazione parte solo ora che il menu e mostrato
                first_setup.pending_scan = False
                from platformcode import xbmc_videolibrary
                xbmc_videolibrary.scan_after_setup()


        # Special action for playing a video from the library
        elif item.action == 'play_from_library':
            return playFromLibrary(item)

        # Special play action
        elif item.action == 'play': play(item)

        # Special findvideos Action
        elif item.action == 'findvideos': findvideos(item)

        # Special action for searching, first asks for the words then call the "search" function
        elif item.action == 'search': search(item)

        ######## Following shares must be improved ########

        # Special itemInfo Action
        elif item.action == "itemInfo":
            platformtools.dialog_textviewer('Item info', item.parent)

        # Special action for open item.url in browser
        elif item.action == "open_browser":
            import webbrowser, xbmc
            if not webbrowser.open(item.url):
                if xbmc.getCondVisibility('system.platform.linux') and xbmc.getCondVisibility('system.platform.android'):  # android
                    xbmc.executebuiltin('StartAndroidActivity("", "android.intent.action.VIEW", "", "%s")' % item.url)
                else:
                    platformtools.dialog_ok(config.get_localized_string(20000), config.get_localized_string(70740) % "\n".join([item.url[j:j+57] for j in range(0, len(item.url), 57)]))

        # Special gotopage Action
        elif item.action == "gotopage":
            page = platformtools.dialog_numeric(0, config.get_localized_string(70513))
            if page:
                item.action = item.real_action
                if item.page:
                    item.page = int(page)
                else:
                    import re
                    item.url = re.sub('([=/])[0-9]+(/?)$', r'\g<1>' + page + r'\g<2>', item.url)
                xbmc.executebuiltin("Container.Update(%s?%s)" % (sys.argv[0], item.tourl()))

        # Special action for adding a movie to the library
        elif item.action == "add_pelicula_to_library":
            from core import videolibrarytools
            videolibrarytools.add_movie(item)

        # Special action for adding a serie to the library
        elif item.action == "add_serie_to_library":
            channel = importChannel(item)
            from core import videolibrarytools
            videolibrarytools.add_tvshow(item, channel)

        # Special action for adding a undefined to the library
        elif item.action == "add_to_library":
            channel = importChannel(item)
            from core import videolibrarytools
            videolibrarytools.add_to_videolibrary(item, channel)

        # Special action for downloading all episodes from a serie
        elif item.action == "download_all_episodes":
            from specials import downloads
            item.action = item.extra
            del item.extra
            downloads.save_download(item)

        # keymaptools special actions
        elif item.action == "keymap":
            from platformcode import keymaptools
            if item.open:
                return keymaptools.open_shortcut_menu()
            else:
                return keymaptools.set_key()
        elif item.action == "delete_key":
            from platformcode import keymaptools
            return keymaptools.delete_key()

        # delete tmdb cache
        elif item.action == "script":
            from core import tmdb
            tmdb.clean_cache()
            platformtools.dialog_notification(config.get_localized_string(20000), config.get_localized_string(60011), time=2000, sound=False)

        # S4Me Assistant: apri l'app
        # (qui e nelle due voci sotto le impostazioni si chiudono con OK: con Annulla il bypass appena attivato tornerebbe spento)
        elif item.action == "s4me_open_app":
            import xbmc
            from core import trakt_tools
            trakt_tools._close_settings_dialog()
            try:
                xbmc.executebuiltin('StartAndroidActivity("com.s4me.assistant","","","com.s4me.assistant.MainActivity")')
                platformtools.dialog_notification("S4Me Assistant", "Apertura app...", time=2000, sound=False)
            except Exception:
                platformtools.dialog_notification("S4Me Assistant", "Impossibile aprire l'app", time=3000, sound=False)

        # S4Me Assistant: elimina tutti i cookie, di Kodi e dell'app (una sola voce nelle impostazioni)
        elif item.action in ("s4me_clear_cookies", "s4me_clear_all_cookies"):
            import xbmc
            xbmc.executebuiltin('Dialog.Close(addonsettings)')
            if platformtools.dialog_yesno("S4Me Assistant", "Eliminare tutti i cookie salvati da S4Me e quelli dell'app?\nAlla prossima apertura i siti protetti rifaranno la verifica."):
                try:
                    from core import s4me_assistant
                    removed, msg = s4me_assistant.clear_all_cookies(all_sites=True)
                    platformtools.dialog_notification("S4Me Assistant", msg, time=4000, sound=False)
                except Exception as e:
                    platformtools.dialog_notification("S4Me Assistant", "Errore: " + str(e), time=4000, sound=False)

        # S4Me Assistant: test connessione
        elif item.action == "s4me_test":
            from core import s4me_assistant, trakt_tools
            trakt_tools._close_settings_dialog()
            platformtools.dialog_notification("Test connessione", "Prova in corso...", time=3000, sound=False)
            success, message, complete = s4me_assistant.test_connection()
            if complete:
                platformtools.dialog_notification("Test connessione", message, time=5000, sound=False)
            else:
                # resta aperto: puo contenere i percorsi dei file da consentire nell'antivirus
                platformtools.dialog_textviewer("Test connessione" if success else "Test connessione fallito", message)

        # S4Me Assistant: QR code dell'APK
        elif item.action == "s4me_show_qr":
            try:
                from core import s4me_assistant
                s4me_assistant.show_apk_qr()
            except Exception as e:
                platformtools.dialog_notification("S4Me Assistant", "Errore: " + str(e), time=4000, sound=False)

        # FlareSolverr sullo stesso PC di Kodi (Windows, Linux, Docker)
        elif item.action in ("s4me_download_flaresolverr", "s4me_remove_flaresolverr"):
            import xbmc
            xbmc.executebuiltin('Dialog.Close(addonsettings)')
            try:
                from core import flaresolverr_pc
                if item.action == "s4me_remove_flaresolverr":
                    flaresolverr_pc.remove_from_settings()
                else:
                    flaresolverr_pc.download_from_settings()
            except Exception as e:
                platformtools.dialog_notification("FlareSolverr", "Errore: " + str(e), time=4000, sound=False)

        # FlareSolverr: controllo degli aggiornamenti. Le impostazioni si chiudono con OK (con Annulla si perderebbero
        # le scelte appena fatte): aperte, Kodi ignorerebbe la scrittura della versione a destra della riga
        elif item.action == "s4me_update_flaresolverr":
            try:
                from core import flaresolverr_pc, trakt_tools
                trakt_tools._close_settings_dialog()
                flaresolverr_pc.update_from_settings()
            except Exception as e:
                platformtools.dialog_notification("FlareSolverr", "Errore: " + str(e), time=4000, sound=False)

        # "Visto e ripresa S4Me" del menu contestuale: segna visto o non visto, azzera il punto di ripresa
        elif item.action == "menu_visione":
            platformtools.menu_visione(item)

        # S4Me Assistant: scarica e installa l'APK
        elif item.action == "s4me_download_apk":
            try:
                from core import s4me_assistant, trakt_tools
                trakt_tools._close_settings_dialog()
                s4me_assistant.download_apk()
            except Exception as e:
                platformtools.dialog_notification("S4Me Assistant", "Errore: " + str(e), time=4000, sound=False)

        elif item.action == "migrate":
            from platformcode import xbmc_videolibrary
            import os

            sel = platformtools.dialog_select("Sono stati rilevati dati di KoD, che vuoi fare?", [
                "Migra (sovrascriverà impostazioni e videoteca di S4Me",
                "Elimina (rimuove le ultime tracce di KoD, inizierai da capo)"
            ])
            kodpath = os.path.abspath(os.path.join(config.get_data_path(), "../plugin.video.kod"))
            s4mepath = os.path.abspath(os.path.join(config.get_data_path(), "../plugin.video.s4me"))

            if sel == 0:
                progress = platformtools.dialog_progress('Migrazione KoD -> S4Me','')
                # chiudo db.sqlite
                from core import db
                db.close()
                xbmc.executeJSONRPC(
                    '{"jsonrpc": "2.0", "id":1, "method": "Addons.SetAddonEnabled", "params": { "addonid": "plugin.video.s4me", "enabled": false }}')
                empty = True
                for root, folders, files in filetools.walk(kodpath):
                    for f in files:
                        empty = False
                        progress.update(0,f)
                        path_f = filetools.join(root, f)
                        if f.endswith('.xml') or f.endswith('.json') or f.endswith('.strm') or f.endswith('.nfo'):
                            content = filetools.read(path_f)
                            filetools.write(path_f, content.replace('plugin.video.kod', 'plugin.video.s4me'))
                if empty:
                    filetools.rmdir(kodpath)
                else:
                    if os.path.basename(os.path.dirname(config.get_data_path())) == 'plugin.video.s4me': # solo se l'addon si trova veramente in .s4me
                        filetools.rmdirtree(config.get_data_path())
                    else: #altrimenti devo rinominare in addons/
                        filetools.rename(config.get_runtime_path(), 'plugin.video.s4me')
                    filetools.rename(kodpath, 'plugin.video.s4me')

                progress.update(0, 'videoteca')
                xbmc_videolibrary.update_sources(old=config.get_setting('videolibrarypath').replace('plugin.video.s4me', 'plugin.video.kod'))
                # rimuovo sorgenti
                xbmc_videolibrary.update_db(kodpath, s4mepath, config.get_setting('folder_movies'),config.get_setting('folder_movies'),
                                            config.get_setting('folder_tvshows'),config.get_setting('folder_tvshows'), progress)
                # progress.close() non necessario
                xbmc.executeJSONRPC(
                    '{"jsonrpc": "2.0", "id":1, "method": "Addons.SetAddonEnabled", "params": { "addonid": "plugin.video.s4me", "enabled": true }}')
                platformtools.dialog_ok('Migrazione completata', "Riavvia kodi per sicurezza, se dovessi avere problemi è consigliato di reinstallare eliminando i dati in modo da partire puliti")
            elif sel == 1:
                if os.path.basename(os.path.dirname(config.get_data_path())) == 'plugin.video.s4me': # solo se l'addon si trova veramente in .s4me
                    filetools.rmdirtree(kodpath)
                else:
                    filetools.rename(config.get_runtime_path(), 'plugin.video.s4me')
                xbmc_videolibrary.update_sources(old=config.get_setting('videolibrarypath'))

            platformtools.itemlist_refresh()

        ################################################

        # For all other actions
        else: actions(item)



    except WebErrorException as e:
        import traceback
        from core import scrapertools

        logger.error(traceback.format_exc())

        platformtools.dialog_ok(
            config.get_localized_string(59985) % e.channel,
            config.get_localized_string(60013) % e.url)

    except Exception as e:
        import traceback
        from core import scrapertools

        logger.error(traceback.format_exc())

        patron = r'File "{}([^.]+)\.py"'.format(filetools.join(config.get_runtime_path(), 'channels', '').replace('\\', '\\\\'))
        Channel = scrapertools.find_single_match(traceback.format_exc(), patron)

        if Channel or e.__class__ == logger.ChannelScraperException:
            if item.url:
                if platformtools.dialog_yesno(config.get_localized_string(60087) % Channel, config.get_localized_string(60014), nolabel='ok', yeslabel=config.get_localized_string(70739)):
                    run(Item(action='open_browser', url=item.url))
            else:
                platformtools.dialog_ok(config.get_localized_string(60087) % Channel, config.get_localized_string(60014))
        else:
            if platformtools.dialog_yesno(config.get_localized_string(60038), config.get_localized_string(60015)):
                platformtools.itemlist_update(Item(channel='setting', action='report_menu'), True)
    finally:
        # db need to be closed when not used, it will cause freezes
        from core import db
        db.close()
        import threading
        logger.debug(threading.enumerate())


def new_search(item, channel=None):
    itemlist=[]
    if 'search' in dir(channel):
        itemlist = channel.search(item, item.text)
    else:
        from core import support
        itemlist = support.search(channel, item, item.text)

    writelist = item.channel
    for it in itemlist:
        writelist += ',' + it.tourl()
    # filetools.write(temp_search_file, writelist)
    return itemlist


def limitItemlist(itemlist):
    logger.debug()
    try:
        value = config.get_setting('max_links', 'videolibrary')
        if value == 0:
            new_list = itemlist
        else:
            new_list = itemlist[:value]
        return new_list
    except:
        return itemlist


def makeItem():
    logger.debug()
    if sys.argv[2]:
        sp = sys.argv[2].split('&')
        url = sp[0]
        item = Item().fromurl(url)
        if len(sp) > 1:
            for e in sp[1:]:
                key, val = e.split('=')
                if val.lower() == 'false': val = False
                elif val.lower() == 'true': val = True
                item.__setattr__(key, urllib.parse.unquote(val) if isinstance(val,str) else val)
    # If no item, this is mainlist
    else:
        item = Item(channel='channelselector', action='getmainlist', viewmode='movie')

    return item


def play(item):
    channel = importChannel(item)

    # define info for trakt
    try:
        from core import trakt_tools
        trakt_tools.set_trakt_info(item)
    except:
        pass
    logger.debug('item.action=', item.action.upper())

    # First checks if channel has a "play" function
    if hasattr(channel, 'play'):
        logger.debug('Executing channel "play" method')
        itemlist = channel.play(item)
        # Play should return a list of playable URLS
        if len(itemlist) > 0 and isinstance(itemlist[0], Item):
            item = itemlist[0]
            platformtools.play_video(item)

        # Allow several qualities from Play in El Channel
        elif len(itemlist) > 0 and isinstance(itemlist[0], list):
            item.video_urls = itemlist
            platformtools.play_video(item)

        # If not, shows user an error message
        else:
            platformtools.dialog_ok(config.get_localized_string(20000), config.get_localized_string(60339))

    # If player don't have a "play" function, not uses the standard play from platformtools
    else:
        logger.debug('Executing core "play" method')
        platformtools.play_video(item)


def findvideos(item, itemlist=[]):
    if not itemlist:
        logger.debug('Executing channel', item.channel, 'method', item.action)
        channel = importChannel(item)
        from core import servertools

        p_dialog = platformtools.dialog_progress_bg(config.get_localized_string(20000), config.get_localized_string(60683))
        p_dialog.update(0)

        try:
            # First checks if channel has a "findvideos" function
            if hasattr(channel, 'findvideos'):
                itemlist = getattr(channel, item.action)(item)

            # If not, uses the generic findvideos function
            else:
                logger.debug('No channel "findvideos" method, executing core method')
                itemlist = servertools.find_video_items(item)

            itemlist = limitItemlist(itemlist)
        except Exception as ex:
            import traceback
            logger.error(traceback.format_exc())

        p_dialog.update(100)
        p_dialog.close()

    serverlist = [s for s in itemlist if s.server or s.contentChannel == 'local']

    if itemlist and not serverlist:
        platformtools.render_items(itemlist, item)
    if not serverlist:
        platformtools.dialog_notification(config.get_localized_string(20000), config.get_localized_string(60347))
    elif len(serverlist) == 1:
        # If there is only one server play it immediately
        from core import db
        db['player']['itemlist'] = []
        db.close()
        # auto_next: l'episodio successivo parte da solo anche con un solo server (l'autoplay ne richiede almeno due)
        play(itemlist[0].clone(no_return=True, auto_next=item.auto_next))
    else:
        platformtools.serverWindow(item, itemlist)


def _ricerca_da_ridisegnare():
    # Testo della ricerca se Kodi ricarica i risultati gia aperti (dopo una visione o tornando indietro), None se l'utente
    # ha scelto la voce di ricerca: solo in quel caso e' la voce selezionata, e solo allora si apre la tastiera
    try:
        import json, xbmcgui
        chiave, testo = json.loads(xbmcgui.Window(10000).getProperty(SEARCH_PROP) or '["", ""]')
        if chiave != sys.argv[2] or 'plugin.video.s4me' not in xbmc.getInfoLabel('Container.FolderPath') \
                or sys.argv[2] in xbmc.getInfoLabel('ListItem.FileNameAndPath'):
            return None
        return testo
    except Exception:
        logger.debug('ricerca aperta non riconosciuta')
        return None


def _ricorda_ricerca(testo):
    import json, xbmcgui
    xbmcgui.Window(10000).setProperty(SEARCH_PROP, json.dumps([sys.argv[2], testo]))


def search(item):
    channel = importChannel(item)
    from core import channeltools, trakt_tools

    trakt_on = config.get_setting('trakt_sync')
    ridisegna = trakt_on or trakt_tools.resume_mode() == 1
    itemlist = None
    search_text = _ricerca_da_ridisegnare()

    if search_text is not None:
        # come in actions: dopo una visione si usa la lista salvata, senza cercare di nuovo
        if ridisegna:
            itemlist = trakt_tools.load_listing()
        if itemlist is not None and hasattr(channel, 'ridisegno'):
            channel.ridisegno(item)
    else:
        if config.get_setting('last_search'):
            last_search = channeltools.get_channel_setting('Last_searched', 'search', '')
        else:
            last_search = ''

        if item.channel == 'url':
            # qui si scrive un indirizzo, non un titolo
            search_text = platformtools.dialog_input(last_search)
        else:
            search_text = platformtools.dialog_search(last_search)
        if search_text is None:
            return
        channeltools.set_channel_setting('Last_searched', search_text, 'search')
        _ricorda_ricerca(search_text)

    cached = itemlist is not None
    if not cached:
        itemlist = new_search(item.clone(text=search_text), channel)
    if trakt_on:
        itemlist = trakt_tools.trakt_check(itemlist, sync_trakt=not cached)

    platformtools.render_items(itemlist, item)
    if trakt_on:
        trakt_tools.note_drawn()
    if ridisegna and not cached:
        trakt_tools.save_listing(itemlist)


def addToLibrary(item):
    channel = importChannel(item)
    from core import videolibrarytools
    videolibrarytools.add_to_videolibrary(item, channel)


def importChannel(item):
    channel = platformtools.channelImport(item.channel)
    if not channel:
        logger.debug('Channel', item.channel, 'not exist!')
        return

    logger.debug('Running channel', channel.__name__,  '|', channel.__file__)
    return channel


def actions(item):
    logger.debug('Executing channel', item.channel, 'method', item.action)
    if item.action in ('continua_guardare', 'continua_riprendi'):
        # "Continua a guardare" dei canali anime: dati sul dispositivo, uguale per tutti i canali
        from platformcode import next_episode
        if item.action == 'continua_guardare':
            platformtools.render_items(next_episode.elenco(item), item)
        else:
            next_episode.riprendi(item)
        return
    channel = importChannel(item)
    trakt_on = config.get_setting('trakt_sync')
    itemlist = None
    cached = False
    # con il database locale la lista si salva e si ridisegna come con Trakt, cosi spunte e icone sono subito aggiornate
    from core import trakt_tools
    ridisegna = trakt_on or trakt_tools.resume_mode() == 1
    if ridisegna:
        # dopo una visione il servizio chiede di ridisegnare l'ultima lista salvata: niente scraping del canale
        itemlist = trakt_tools.load_listing()
        cached = itemlist is not None
        if cached and hasattr(channel, 'ridisegno'):
            # la funzione del canale non viene eseguita: si ripete quello che imposta sulla lista di Kodi
            channel.ridisegno(item)
    if not cached:
        itemlist = getattr(channel, item.action)(item)
    if type(itemlist) == list:
        if trakt_on:
            from core import trakt_tools
            if not cached:
                trakt_tools.reset_if_client_changed()
                if trakt_tools.needs_login():
                    trakt_tools.auth_trakt()
                else:
                    if not config.get_setting('trakt_username'):
                        trakt_tools.update_username_async()
            itemlist = trakt_tools.trakt_check(itemlist, sync_trakt=not cached)
        else:
            config.set_setting('install_trakt', True)

        if item.action in ['check'] and len([s for s in itemlist if s.server]) > 0:
            platformtools.end_loading(item)
            findvideos(item, itemlist)
        else:
            platformtools.render_items(itemlist, item)
            if trakt_on:
                trakt_tools.note_drawn()
            if ridisegna and not cached:
                # la lista e' gia visibile: si salva per il prossimo ridisegno
                trakt_tools.save_listing(itemlist)


def playFromLibrary(item):
    if not item.next_ep:
        from platformcode import xbmc_videolibrary
        stato = xbmc_videolibrary.stato_kodi(item)
        platformtools.ripresa_scelta = xbmc_videolibrary.ripresa_chiesta(stato)
        xbmc_videolibrary.prepara_video_finto(stato)
        platformtools.fakeVideo()
        xbmc_videolibrary.rimetti_stato_kodi(stato)
    item.action = item.next_action if item.next_action else 'findvideos'
    logger.debug('Executing channel', item.channel, 'method', item.action)
    return run(item)
