# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# platformtools
# ------------------------------------------------------------
# Tools responsible for adapting the different dialog boxes to a specific platform.
# version 2.0
# ------------------------------------------------------------

import time
import sys
if sys.version_info[0] >= 3:
    PY3 = True
    import urllib.parse as urllib
    from concurrent import futures
else:
    PY3 = False
    import urllib
    from concurrent_py2 import futures


import os, xbmc, xbmcgui, xbmcplugin
from past.utils import old_div
from channelselector import get_thumb
from core import scrapertools
from core.item import Item
from platformcode import logger, config

addon = config.__settings__
addon_icon = os.path.join( addon.getAddonInfo( "path" ),'resources', 'media', "logo.png" )

# class XBMCPlayer(xbmc.Player):

#     def __init__(self, *args):
#         pass


xbmc_player = xbmc.Player()

play_canceled = False


def dialog_ok(heading, message):
    dialog = xbmcgui.Dialog()
    return dialog.ok(heading, message)


def dialog_notification(heading, message, icon=3, time=5000, sound=True):
    dialog = xbmcgui.Dialog()
    try:
        l_icono = [xbmcgui.NOTIFICATION_INFO, xbmcgui.NOTIFICATION_WARNING, xbmcgui.NOTIFICATION_ERROR, addon_icon]
        dialog.notification(heading, message, l_icono[icon], time, sound)
    except:
        dialog_ok(heading, message)


def dialog_yesno(heading, message, nolabel=config.get_localized_string(70170), yeslabel=config.get_localized_string(30022), autoclose=0, customlabel=None):
    dialog = xbmcgui.Dialog()
    # customlabel only work on kodi 19
    if PY3 and customlabel:
        return dialog.yesnocustom(heading, message, customlabel=customlabel, nolabel=nolabel, yeslabel=yeslabel, autoclose=autoclose)
    else:
        return dialog.yesno(heading, message, nolabel=nolabel, yeslabel=yeslabel, autoclose=autoclose)


def dialog_select(heading, _list, preselect=0, useDetails=False):
    return xbmcgui.Dialog().select(heading, _list, preselect=preselect, useDetails=useDetails)


def dialog_multiselect(heading, _list, autoclose=0, preselect=[], useDetails=False):
    return xbmcgui.Dialog().multiselect(heading, _list, autoclose=autoclose, preselect=preselect, useDetails=useDetails)


def dialog_progress(heading, message):
    if get_window() in ('WINDOW_HOME', 'WINDOW_SETTINGS_MENU', 'WINDOW_SETTINGS_INTERFACE', 'WINDOW_SKIN_SETTINGS', 'SKIN'):
        # in widget, hide any progress
        class Dummy(object):
            def __getattr__(self, name):
                def _missing(*args, **kwargs):
                    pass
                return _missing
        return Dummy()
    else:
        dialog = xbmcgui.DialogProgress()
        dialog.create(heading, message)
        return dialog


def dialog_progress_bg(heading, message=""):
    try:
        dialog = xbmcgui.DialogProgressBG()
        dialog.create(heading, message)
        return dialog
    except:
        return dialog_progress(heading, message)


def dialog_input(default="", heading="", hidden=False):
    keyboard = xbmc.Keyboard(default, heading, hidden)
    keyboard.doModal()
    if keyboard.isConfirmed():
        return keyboard.getText()
    else:
        return None


def dialog_search(default="", heading=""):
    """Testo da cercare. Sulla Fire, se attivato nelle impostazioni, usa la tastiera di sistema con la dettatura."""
    if config.get_setting('ricerca_voce_fire'):
        try:
            from platformcode import cerca_subito, tastiera_android
            if tastiera_android.disponibile():
                return cerca_subito.chiedi(default or '')
        except Exception as e:
            logger.error('tastiera di sistema: %s' % e)
    return dialog_input(default, heading)


def dialog_numeric(_type, heading, default=""):
    dialog = xbmcgui.Dialog()
    d = dialog.numeric(_type, heading, default)
    return d


def dialog_textviewer(heading, text):  # available from kodi 16
    return xbmcgui.Dialog().textviewer(heading, text)


def dialog_browse(_type, heading, shares="files", mask="", useThumbs=False, treatAsFolder=False, defaultt="", enableMultiple=False):
    dialog = xbmcgui.Dialog()
    d = dialog.browse(_type, heading, shares, mask, useThumbs, treatAsFolder, defaultt, enableMultiple)
    return d


def dialog_register(heading, user=False, email=False, password=False, user_default='', email_default='', password_default='', captcha_img=''):
    class Register(xbmcgui.WindowXMLDialog):
        def Start(self, heading, user, email, password, user_default, email_default, password_default, captcha_img):
            self.result = {}
            self.heading = heading
            self.user = user
            self.email = email
            self.password = password
            self.user_default = user_default
            self.email_default = email_default
            self.password_default = password_default
            self.captcha_img = captcha_img
            self.doModal()

            return self.result

        def __init__(self, *args, **kwargs):
            self.mensaje = kwargs.get("mensaje")
            self.imagen = kwargs.get("imagen")

        def onInit(self):
            #### Kodi 18 compatibility ####
            if config.get_platform(True)['num_version'] < 18:
                self.setCoordinateResolution(2)
            height = 90
            self.getControl(10002).setText(self.heading)
            if self.user:
                self.getControl(10003).setText(self.user_default)
                height += 70
            else:
                self.getControl(10003).setVisible(False)

            if self.email:
                self.getControl(10004).setText(self.email_default)
                height += 70
            else:
                self.getControl(10004).setVisible(False)

            if self.password:
                self.getControl(10005).setText(self.password_default)
                height += 70
            else:
                self.getControl(10005).setVisible(False)

            if self.captcha_img:
                self.getControl(10007).setImage(self.captcha_img)
                height += 240
            else:
                self.getControl(10006).setVisible(False)
                self.getControl(10007).setVisible(False)
            height += 40
            if height < 250: height = 250
            self.getControl(10000).setHeight(height)
            self.getControl(10001).setHeight(height)
            self.getControl(10000).setPosition(255, old_div(720 - height, 2))
            self.setFocusId(30000)

        def onClick(self, control):
            if control in [10010]:
                self.close()

            elif control in [10009]:
                if self.user: self.result['user'] = self.getControl(10003).getText()
                if self.email: self.result['email'] = self.getControl(10004).getText()
                if self.password: self.result['password'] = self.getControl(10005).getText()
                if self.captcha_img: self.result['captcha'] = self.getControl(10006).getText()
                self.close()

    dialog = Register('Register.xml', config.get_runtime_path()).Start(heading, user, email, password, user_default, email_default, password_default, captcha_img)
    return dialog


def dialog_info(item, scraper):
    class TitleOrIDWindow(xbmcgui.WindowXMLDialog):
        def Start(self, item, scraper):
            self.item = item
            self.item.exit = False
            self.title = item.show if item.show else item.fulltitle
            self.id = item.infoLabels.get('tmdb_id', '') if scraper == 'tmdb' else item.infoLabels.get('tvdb_id', '')
            self.scraper = scraper
            self.idtitle = 'TMDB ID' if scraper == 'tmdb' else 'TVDB ID'
            self.doModal()
            return self.item

        def onInit(self):
            #### Kodi 18 compatibility ####
            if config.get_platform(True)['num_version'] < 18:
                self.setCoordinateResolution(2)
            self.HEADER = self.getControl(100)
            self.TITLE = self.getControl(101)
            self.ID = self.getControl(102)
            self.EXIT = self.getControl(103)
            self.EXIT2 = self.getControl(104)

            self.HEADER.setText(config.get_localized_string(60228) % self.title)
            self.TITLE.setLabel('[UPPERCASE]' + config.get_localized_string(60230).replace(':','') + '[/UPPERCASE]')
            self.ID.setLabel(self.idtitle)
            self.setFocusId(101)

        def onClick(self, control):
            if control in [101]:
                result = dialog_input(self.title)
                if result:
                    if self.item.contentType == 'movie': self.item.contentTitle = result
                    else: self.item.contentSerieName = result
                    self.close()
            elif control in [102]:
                result = dialog_numeric(0, self.idtitle, self.id)
                if result:
                    if self.scraper == 'tmdb': self.item.infoLabels['tmdb_id'] = result
                    elif self.scraper == 'tvdb': self.item.infoLabels['tvdb_id'] = result
                    self.close()

            elif control in [103, 104]:
                self.item.exit = True
                self.close()

        def onAction(self, action):
            action = action.getId()
            if action in [92, 10]:
                self.item.exit = True
                self.close()

    dialog = TitleOrIDWindow('TitleOrIDWindow.xml', config.get_runtime_path()).Start(item, scraper)
    return dialog


def dialog_select_group(heading, _list, preselect=0):
    class SelectGroup(xbmcgui.WindowXMLDialog):
        def start(self, heading, _list, preselect):
            self.selected = preselect
            self.heading = heading
            self.list = _list
            self.doModal()

            return self.selected

        def onInit(self):
            self.getControl(1).setText(self.heading)
            itemlist = []
            for n, it in enumerate(self.list):
                logger.debug(it)
                item = xbmcgui.ListItem(str(n))
                item.setProperty('title', it[0])
                item.setProperty('seasons', str(it[1]))
                item.setProperty('episodes', str(it[2]))
                item.setProperty('description', '\n' + it[3])
                item.setProperty('thumb', it[4])
                itemlist.append(item)

            self.getControl(2).addItems(itemlist)
            self.setFocusId(2)
            self.getControl(2).selectItem(self.selected)

        def onClick(self, control):
            if control in [100]:
                self.selected = -1
                self.close()
            elif control in [2]:
                self.selected = self.getControl(2).getSelectedPosition()
                self.close()

        def onAction(self, action):
            action = action.getId()
            if action in [10, 92]:
                self.selected = -1
                self.close()

    dialog = SelectGroup('SelectGroup.xml', config.get_runtime_path()).start(heading, _list, preselect)
    return dialog


def itemlist_refresh():
    # pos = Item().fromurl(xbmc.getInfoLabel('ListItem.FileNameAndPath')).itemlistPosition
    # logger.info('Current position: ' + str(pos))
    xbmc.executebuiltin("Container.Refresh")

    # while Item().fromurl(xbmc.getInfoLabel('ListItem.FileNameAndPath')).itemlistPosition != pos:
    #     win = xbmcgui.Window(xbmcgui.getCurrentWindowId())
    #     cid = win.getFocusId()
    #     ctl = win.getControl(cid)
    #     ctl.selectItem(pos)


def itemlist_update(item, replace=False):
    if replace:  # reset the path history
        xbmc.executebuiltin("Container.Update(" + sys.argv[0] + "?" + item.tourl() + ", replace)")
    else:
        xbmc.executebuiltin("Container.Update(" + sys.argv[0] + "?" + item.tourl() + ")")


def render_items(itemlist, parent_item):
    """
    Function used to render itemlist on kodi
    """

    # if it's not a list, do nothing
    if not isinstance(itemlist, list):
        return

    logger.debug('START renderItems')
    inizio = time.time()
    thumb_type = config.get_setting('video_thumbnail_type')
    from platformcode import shortcuts
    _handle = int(sys.argv[1])
    default_fanart = config.get_fanart()
    def_context_commands = shortcuts.context()

    # if there's no item, add "no elements" item
    if not len(itemlist):
        from core.support import thumb
        itemlist.append(Item(title=config.get_localized_string(60347), thumbnail=thumb('nofolder')))

    mode, Type = get_view_mode(itemlist[0], parent_item)
    # from core.support import dbg;dbg()
    if mode:
        set_view_mode(sys.argv[2], mode)

    dirItems = []

    def setItem(n, item, parent_item):
        item.itemlistPosition = n
        item_url = item.tourl()
        if item.thumbnail == parent_item.thumbnail and parent_item.action in ['peliculas', 'search']:
            if item.contentType in ['movie', 'undefined']:
                item.thumbnail = 'https://raw.githubusercontent.com/Stream4me/media/master/null/movie.png'
            else:
                item.thumbnail = 'https://raw.githubusercontent.com/Stream4me/media/master/null/tv.png'
        if item.category == "":
            item.category = parent_item.category
        # If there is no action or it is findvideos / play, folder = False because no listing will be returned
        if item.action in ['play', 'findvideos', 'avvia', '']:
            item.folder = False
        if item.fanart == "":
            item.fanart = parent_item.fanart

        icon_image = "DefaultFolder.png" if item.folder else "DefaultVideo.png"

        title = item.title


        listitem = xbmcgui.ListItem(title)
        art = {'icon': icon_image, 'thumb': item.thumbnail, 'poster': item.thumbnail, 'fanart': item.fanart if item.fanart else default_fanart}
        if item.infoLabels.get('landscape'): art['landscape'] = item.infoLabels['landscape']
        if item.infoLabels.get('clearlogo'): art['clearlogo'] = item.infoLabels['clearlogo']
        if item.infoLabels.get('clearart'): art['clearart'] = item.infoLabels['clearart']
        if item.infoLabels.get('banner'): art['banner'] = item.infoLabels['banner']
        if item.infoLabels.get('disc'): art['disc'] = item.infoLabels['disc']
        # icone da finire: solo con il database locale o con la ripresa da Trakt
        if (not item.folder or item.infoLabels.get('mediatype') == 'movie') and is_watched_local(item):
            item.infoLabels['playcount'] = 1                 # visto salvato su questo dispositivo: la spunta di Kodi
        if not item.folder:
            if resume_status_icons() or item.trakt_pausa:
                set_resume_point(listitem, item)
        elif resume_status_icons():
            if item.infoLabels.get('mediatype') == 'movie':
                set_film_progress(listitem, item)
            else:
                set_show_progress(listitem, item)

        listitem.setArt(art)

        if config.get_setting("player_mode") == 1 and item.action == "play" and not item.nfo:
            listitem.setProperty('IsPlayable', 'true')

        if item.infoLabels.get('castandrole'):
            try:
                cast = [{'name':c[0], 'role':c[1], 'thumbnail':c[2], 'order':c[3]} for c in item.infoLabels.get("castandrole", [])]
                cast.sort(key=lambda c: c['order'])
                listitem.setCast(cast)
                del item.infoLabels['castandrole']
            except:
                pass

        set_infolabels(listitem, item)

        # il tasto "Successivo" senza tipo (ricerca) Kodi lo disegna con la cartella
        if (item.nextPage or config.get_localized_string(30992) in item.title) \
                and item.infoLabels.get('mediatype') not in ['movie', 'tvshow', 'season', 'episode']:
            listitem.setInfo('video', {'mediatype': 'movie'})

        # context menu
        if parent_item.channel != 'special':
            context_commands = def_context_commands + set_context_commands(item, item_url, parent_item)
        else:
            context_commands = def_context_commands
        listitem.addContextMenuItems(context_commands)
        return item, item_url, listitem

    # For Debug
    # from core.support import dbg;dbg()
    # r_list = [setItem(i, item, parent_item) for i, item in enumerate(itemlist)]

    r_list = []

    with futures.ThreadPoolExecutor() as executor:
        searchList = [executor.submit(setItem, i, item, parent_item) for i, item in enumerate(itemlist)]
        for res in futures.as_completed(searchList):
            r_list.append(res.result())
    r_list.sort(key=lambda it: it[0].itemlistPosition)


    for item, item_url, listitem in r_list:
        dirItems.append(('{}?{}'.format(sys.argv[0], item_url), listitem, item.folder, len(r_list)))
    xbmcplugin.addDirectoryItems(_handle, dirItems)

    if Type: xbmcplugin.setContent(handle=int(sys.argv[1]), content=Type)

    if parent_item.sorted:
        if parent_item.sorted == 'year': xbmcplugin.addSortMethod(int(sys.argv[1]), xbmcplugin.SORT_METHOD_DATE)
        elif parent_item.sorted == 'name':xbmcplugin.addSortMethod(int(sys.argv[1]), xbmcplugin.SORT_METHOD_TITLE_IGNORE_THE)

    if parent_item.list_type == '':
        breadcrumb = parent_item.category #.capitalize()
    else:
        if 'similar' in parent_item.list_type:
            if parent_item.contentTitle != '':
                breadcrumb = config.get_localized_string(70693) + parent_item.contentTitle
            else:
                breadcrumb = config.get_localized_string(70693) + parent_item.contentSerieName
        else:
            breadcrumb = config.get_localized_string(70693)

    xbmcplugin.setPluginCategory(handle=_handle, category=breadcrumb)

    xbmcplugin.endOfDirectory(_handle, succeeded=True, updateListing=False, cacheToDisc= True) # if parent_item.action in ['news', 'search', 'new_search', 'now_on_tv'] else False)

    # if mode:
    #     xbmc.sleep(50)
    #     xbmc.executebuiltin('Container.SetViewMode(%s)' % mode)

    from core import db; db.close()
    # quando sono stati letti i punti di visione di questa lista (trakt_tools.refresh_after_stop)
    xbmcgui.Window(10000).setProperty('s4me.lista_disegnata', str(inizio))
    logger.debug('END renderItems')


def end_loading(item):
    """
    Una voce cartella fa partire un video invece di un elenco (i film degli elenchi anime): si chiude subito il
    caricamento, altrimenti Kodi lo tiene aperto per tutto il video, allo stop scarta le ricariche della lista e a volte
    riapre il film da solo.
    """
    if len(sys.argv) > 1 and int(sys.argv[1]) >= 0 and not item.strm_path:
        xbmcplugin.endOfDirectory(int(sys.argv[1]), succeeded=False, updateListing=False, cacheToDisc=False)


def viewmodeMonitor():
    # logger.debug('WINDOW:',get_window(), xbmcgui.getCurrentWindowId())
    if get_window() == 'WINDOW_VIDEO_NAV':
        try:
            parent_info = xbmc.getInfoLabel('Container.FolderPath')
            if 'plugin.video.s4me' in parent_info:
                parent = Item().fromurl(parent_info, silent=True)
                item = Item().fromurl(xbmc.getInfoLabel('Container.ListItemPosition(2).FileNameAndPath'), silent=True)
                currentModeName = xbmc.getInfoLabel('Container.Viewmode')
                currentMode = int(xbmcgui.Window(10025).getFocusId())
                # logger.debug('SAVE VIEW 1', currentMode, parent.action, item.action)
                if 50 <= currentMode < 599 and parent and parent.action != item.action:
                    content, Type = getCurrentView(item, parent)
                    view_mode_type = config.get_setting('view_mode_%s' % content)
                    # logger.debug('VIEW MODE TYPE')
                    if view_mode_type:
                        defaultMode = int(view_mode_type.split(',')[-1])
                        if content and currentMode != defaultMode:
                            config.set_setting('view_mode_%s' % content, currentModeName + ', ' + str(currentMode))
                            # logger.debug('SAVE VIEW 2', defaultMode, '->', currentMode)
                            if config.get_setting('viewchange_notify'):
                                dialog_notification(config.get_localized_string(70153),
                                                            config.get_localized_string(70187) % (content, currentModeName),
                                                            sound=False)

        except:
            import traceback
            logger.error(traceback.print_exc())


def getCurrentView(item=None, parent_item=None):

    if not item:
        item = Item()
    if not parent_item:
        # logger.debug('ESCO')
        return None, None

    parent_actions = ['peliculas', 'novedades', 'search', 'get_from_temp', 'newest', 'discover_list', 'new_search', 'channel_search',
                      'peliculas_genere']

    addons = 'addons' if config.get_setting('touch_view') else ''

    if parent_item.action == 'continua_guardare':
        # film ed episodi insieme: "videos". Senza un tipo Kodi mette la copertina al posto dello stato di visione
        return 'episode', 'videos'

    elif parent_item.action == 'findvideos' or (parent_item.action in ['channel_search', 'new_search'] and parent_item.infoLabels['tmdb_id']):
        return 'server', addons

    elif parent_item.action == 'mainlist':
        return 'channel', addons

    elif item.contentType == 'music':
        return 'musicvideo', 'musicvideos'

    elif (item.contentType in ['movie', 'undefined'] and parent_item.action in parent_actions) \
            or (item.channel in ['videolibrary'] and parent_item.action in ['list_movies']) \
            or (parent_item.channel in ['favorites'] and parent_item.action in ['mainlist']) \
            or parent_item.action in ['now_on_tv', 'now_on_misc', 'now_on_misc_film', 'mostrar_perfil', 'live', 'replay', 'restart', 'news']:
        return 'movie', 'movies'

    elif (item.contentType in ['tvshow', 'season'] and parent_item.action in parent_actions) \
            or (item.channel in ['videolibrary'] and parent_item.action in ['list_tvshows']):
        return 'tvshow', 'tvshows'

    elif parent_item.action in ['episodios', 'get_episodes'] or item.contentType == 'episode':
        return 'episode', 'tvshows'

    elif parent_item.action in ['get_seasons', 'seasons']:
        return 'season', 'tvshows'

    elif parent_item.action in ['getmainlist', '', 'getchanneltypes']:
        return None, None

    elif parent_item.action in ['filterchannels']:
        return 'channels', addons

    elif item.action:
        return 'menu', addons

    else:
        return None, None


def get_view_mode(item, parent_item):
    def reset_view_mode():
        for mode in ['home','menu','channels','channel','movie','tvshow','season','episode','server']:
            config.set_setting('skin_name', xbmc.getSkinDir())
            config.set_setting('view_mode_%s' % mode, config.get_localized_string(70003) + ' , 0')

    content, Type = getCurrentView(item, parent_item)

    if xbmc.getSkinDir() != config.get_setting('skin_name') or not config.get_setting('skin_name'):
        reset_view_mode()
        return 55, Type

    if content:
        mode = int(config.get_setting('view_mode_%s' % content).split(',')[-1])
        if mode == 0:
            logger.debug('default mode')
            mode = 55
        return mode, Type

    return None, None


def set_view_mode(url, mode):
    import re
    find = re.findall(r'(%\d\w)', url, flags=re.DOTALL)
    for f in find:
        url = url.replace(f, f.lower())

    def get_connection():
        from core import filetools

        file_db = ""

        # We look for the archive of the video database according to the version of kodi
        view_db = config.get_platform(True)['view_db']
        if view_db:
            file_db = filetools.join(xbmc.translatePath("special://userdata/Database"), view_db)

        # alternative method to locate the database
        if not file_db or not filetools.exists(file_db):
            file_db = ""
            for f in filetools.listdir(xbmc.translatePath("special://userdata/Database")):
                path_f = filetools.join(xbmc.translatePath("special://userdata/Database"), f)

                if filetools.isfile(path_f) and f.lower().startswith('viewmodes') and f.lower().endswith('.db'):
                    file_db = path_f
                    break
        try:
            import sqlite3
            return sqlite3.connect(file_db)
        except:
            return None

    def execute_sql(conn, sql):
        cursor = conn.cursor()
        cursor.execute(sql)
        conn.commit()

        return cursor.fetchall()

    conn = get_connection()
    if conn:
        skin_name = config.get_skin()
        try:
            sql = 'select idView from view where (path="{}{}" and skin="{}")'.format(sys.argv[0], url, skin_name)
            records = execute_sql(conn, sql)
            if records:
                # from core.support import dbg;dbg()
                sql = 'update view set viewMode={} where idView={}'.format(mode, records[0][0])
                records = execute_sql(conn, sql)
            else:
                # from core.support import dbg;dbg()
                sql = 'INSERT INTO view (window, path, viewMode, sortMethod, sortOrder, sortAttributes, skin) VALUES ' \
                    '(10025, "{}{}", {}, 0, 1, 0, "{}")'.format(sys.argv[0], url, mode, skin_name)
                records = execute_sql(conn, sql)
        except:
            pass
        conn.close()


def set_infolabels(listitem, item, player=False):
    """
    Method to pass the information to the listitem (see tmdb.set_InfoLabels())
    item.infoLabels is a dictionary with the key / value pairs described in:
    http://mirrors.xbmc.org/docs/python-docs/14.x-helix/xbmcgui.html#ListItem-setInfo
    https://kodi.wiki/view/InfoLabels
    @param listitem: xbmcgui.ListItem object
    @type listitem: xbmcgui.ListItem
    @param item: Item object that represents a movie, series or chapter
    @type item: item
    """

    infoLabels_dict = {'aired': 'aired', 'album': 'album', 'artist': 'artist', 'cast': 'cast', 'castandrole': 'castandrole',
                       'tmdb_id': 'code', 'code': 'code', 'country': 'country', 'credits': 'credits', 'release_date': 'dateadded',
                       'dateadded': 'dateadded', 'dbid': 'dbid', 'director': 'director', 'duration': 'duration', 'episode': 'episode',
                       'episode_plot': 'episodeguide', 'episode_title': 'title', 'episode_vote_average': 'rating', 'episode_vote_count': 'votes',
                       'genre': 'genre', 'imdb_id': 'imdbnumber', 'imdbnumber': 'imdbnumber', 'last_air_date': 'lastplayed', 'mediatype': 'mediatype',
                       'mpaa': 'mpaa', 'originaltitle': 'originaltitle', 'overlay': 'overlay', 'poster_path': 'path', 'playcount': 'playcount',
                       'plot': 'plot', 'plotoutline': 'plotoutline', 'premiered': 'premiered', 'rating': 'rating', 'season': 'season', 'set': 'set',
                       'setid': 'setid', 'setoverview': 'setoverview', 'showlink': 'showlink', 'sortepisode': 'sortepisode', 'sortseason': 'sortseason',
                       'sorttitle': 'sorttitle', 'status': 'status', 'studio': 'studio', 'tag': 'tag', 'tagline': 'tagline', 'title': 'title',
                       'top250': 'top250', 'tracknumber': 'tracknumber', 'trailer': 'trailer', 'tvshowtitle': 'tvshowtitle', 'userrating': 'userrating',
                       'votes': 'votes', 'writer': 'writer', 'year': 'year'}
    # if item.infoLabels:
    try:
        infoLabels_kodi = {infoLabels_dict[label_tag]: label_value for label_tag, label_value in list(item.infoLabels.items()) if label_tag in infoLabels_dict}
        listitem.setInfo("video", infoLabels_kodi)
    except:
        listitem.setInfo("video", item.infoLabels)

    if player:
        set_uniqueids(listitem, item)


def chiave_episodio(item, stagione, episodio):
    """
    Chiave dello stato di visione di un episodio: "SxE". Negli anime il sito conta come voci a se le parti di un
    episodio lungo (parte 1/2 e 2/2 hanno lo stesso episodio TMDB): dalla seconda parte in poi si aggiunge "pN",
    cosi ogni voce del sito tiene il suo stato e il suo punto di ripresa.
    """
    chiave = '{}x{}'.format(stagione, episodio)
    try:
        parte = int(item.anime_parte or 0)
    except (TypeError, ValueError):
        parte = 0
    return '%sp%d' % (chiave, parte) if parte > 1 else chiave


def set_uniqueids(listitem, item):
    """
    Passa al player gli id TMDb, IMDb e TVDB come uniqueid, cosi gli addon di servizio che li leggono dal
    player (per esempio TheIntroDB, plugin.video.tidb) li trovano. Per gli episodi l'id TMDb e quello della
    serie, quindi va in 'tmdbshow'. Serve Kodi 19 o superiore, sulle versioni vecchie non fa nulla.
    """
    try:
        info = item.infoLabels
        ids = {}
        episodio = item.contentType == 'episode' or info.get('mediatype') == 'episode' \
                   or (info.get('season') and info.get('episode'))
        tmdb_id = str(info.get('tmdb_id') or '').strip()
        if tmdb_id.isdigit() and int(tmdb_id) > 0:
            ids['tmdbshow' if episodio else 'tmdb'] = tmdb_id
        imdb_id = str(info.get('imdb_id') or info.get('imdbnumber') or '').strip()
        if imdb_id.startswith('tt'):
            ids['imdb'] = imdb_id
        tvdb_id = str(info.get('tvdb_id') or '').strip()
        if tvdb_id.isdigit() and int(tvdb_id) > 0:
            ids['tvdbshow' if episodio else 'tvdb'] = tvdb_id
        try:
            if 0 < int(item.anime_parte or 0) < int(item.anime_parti or 0):
                # Trakt ha l'episodio intero: si comunica solo alla fine dell'ultima parte
                listitem.setProperty('s4me_no_trakt', '1')
        except (TypeError, ValueError):
            pass
        if ids:
            default = 'tmdbshow' if 'tmdbshow' in ids else 'tmdb' if 'tmdb' in ids else list(ids)[0]
            listitem.getVideoInfoTag().setUniqueIDs(ids, default)
    except Exception:
        logger.debug('uniqueid non impostati')


def set_context_commands(item, item_url, parent_item, **kwargs):
    """
    Function to generate context menus.
        1. Based on the data in item.context
            a. Old method item.context type str separating options by "|" (example: item.context = "1 | 2 | 3")
                (only predefined)
            b. List method: item.context is a list with the different menu options:
                - Predefined: A predefined option will be loaded with a name.
                    item.context = ["1", "2", "3"]

                - dict (): The current item will be loaded modifying the fields included in the dict () in case of
                    modify the channel and action fields these will be saved in from_channel and from_action.
                    item.context = [{"title": "Name of the menu", "action": "action of the menu", "channel": "menu channel"}, {...}]

        2. Adding options according to criteria
            Options can be added to the context menu to items that meet certain conditions.

        3. Adding options to all items
            Options can be added to the context menu for all items

        4. You can disable the context menu options by adding a command 'no_context' to the item.context.
            The options that Kodi, the skin or another added add to the contextual menu cannot be disabled.

    @param item: element that contains the contextual menus
    @type item: item
    @param parent_item:
    @type parent_item: item
    """
    context_commands = []
    # num_version_xbmc = config.get_platform(True)['num_version']

    # Create a list with the different options included in item.context
    if isinstance(item.context, str):
        context = item.context.split("|")
    elif isinstance(item.context, list):
        context = item.context
    else:
        context = []

    # Options according to item.context
    for command in context:
        # Predefined
        if isinstance(command, str):
            if command == "no_context":
                return []

        # Dict format
        if isinstance(command, dict):
            # The dict parameters are overwritten to the new context_item in case of overwriting "action" and
            # "channel", the original data is saved in "from_action" and "from_channel"
            if "action" in command:
                command["from_action"] = item.action
            if "channel" in command:
                command["from_channel"] = item.channel

            # If you are not inside Alphavorites and there are the contexts for Alphavorites, discard them.
            # (it happens when going to a link of alfavoritos, if this is cloned in the channel)
            if parent_item.channel != 'addonfavorites' and 'i_perfil' in command and 'i_enlace' in command:
                continue

            if "goto" in command:
                context_commands.append((command["title"], "Container.Refresh (%s?%s)" % (sys.argv[0], item.clone(**command).tourl())))
            else:
                context_commands.append((command["title"], "RunPlugin(%s?%s)" % (sys.argv[0], item.clone(**command).tourl())))
    # Do not add more predefined options if you are inside addonfavoritos
    if parent_item.channel == 'addonfavorites':
        if config.dev_mode():
            context_commands.insert(0, ("item info", "Container.Update (%s?%s)" % (sys.argv[0], Item(action="itemInfo", parent=item.tojson()).tourl())))
        return context_commands
        # Options according to criteria, only if the item is not a tag, nor is it "Add to the video library", etc...
    if item.action and item.action not in ["add_pelicula_to_library", "add_serie_to_library", "buscartrailer", "actualizar_titulos"]:
        # Show information: if the item has a plot, we assume that it is a series, season, chapter or movie
        # if item.infoLabels['plot'] and (num_version_xbmc < 17.0 or item.contentType == 'season'):
        #     context_commands.append((config.get_localized_string(60348), "Action(Info)"))

        # InfoPlus
        if config.get_setting("infoplus"):
            #if item.infoLabels['tmdb_id'] or item.infoLabels['imdb_id'] or item.infoLabels['tvdb_id'] or \
            #        (item.contentTitle and item.infoLabels["year"]) or item.contentSerieName:
            if item.infoLabels['tmdb_id'] or item.infoLabels['imdb_id'] or item.infoLabels['tvdb_id']:
                context_commands.append(("InfoPlus", "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'channel=infoplus&action=Main&from_channel=' + item.channel)))

        if item.channel != "videolibrary" and item.videolibrary != False and not item.disable_videolibrary:
            # Add Series to the video library
            if item.action in ["episodios", "get_episodios", "get_seasons"] and item.contentSerieName:
                context_commands.append((config.get_localized_string(60352), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'action=add_serie_to_library&from_action=' + item.action)))
            # Add Movie to Video Library
            elif item.action in ["detail", "findvideos"] and item.contentType == 'movie' and item.contentTitle:
                context_commands.append((config.get_localized_string(60353), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'action=add_pelicula_to_library&from_action=' + item.action)))
            # Add to Video Library
            elif item.action in ['check'] and item.contentTitle:
                context_commands.append((config.get_localized_string(30161), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'action=add_to_library&from_action=' + item.action)))

        # Search trailer...
        if (item.contentTitle and item.contentType in ['movie', 'tvshow']) or "buscar_trailer" in context:
            context_commands.append((config.get_localized_string(60359), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, urllib.urlencode({ 'channel': "trailertools", 'action': "buscartrailer", 'search_title': item.contentTitle if item.contentTitle else item.fulltitle, 'contextual': True}))))

        # Add to addonfavoritos (My links)
        if item.channel not in ["favorites", "videolibrary", "help", ""] and parent_item.channel != "favorites":
            context_commands.append( (config.get_localized_string(70557), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, urllib.urlencode({'channel': "addonfavorites", 'action': "addFavourite", 'from_channel': item.channel, 'from_action': item.action}))))

        # Add to addonfavoritos
        if parent_item.channel == 'globalsearch':
            context_commands.append( (config.get_localized_string(30155), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, urllib.urlencode({'channel': "favorites", 'action': "addFavourite", 'from_channel': item.channel, 'from_action': item.action}))))

        # Open in browser and previous menu
        if parent_item.channel not in ["news", "channelselector", "downloads", "search"] and item.action != "mainlist":
            context_commands.append((config.get_localized_string(70739), "Container.Update (%s?%s)" % (sys.argv[0], Item(action="open_browser", url=item.url).tourl())))

        # Search in other channels
        if item.contentTitle and item.contentType in ['movie', 'tvshow'] and parent_item.channel not in ['search', 'globalsearch'] and item.action not in ['play'] and parent_item.action != 'mainlist':

            # Search in other channels
            if item.contentSerieName != '':
                item.wanted = item.contentSerieName
            else:
                item.wanted = item.contentTitle

            if item.contentType == 'tvshow':
                mediatype = 'tv'
            else:
                mediatype = item.contentType

            if config.get_setting('new_search'):
                context_commands.append((config.get_localized_string(60350), "RunPlugin (%s?%s&%s)" % (sys.argv[0], item_url, urllib.urlencode({'channel': 'search', 'action': "from_context", 'from_channel': item.channel, 'contextual': True}))))
            else:
                context_commands.append((config.get_localized_string(60350), "Container.Refresh (%s?%s&%s)" % (sys.argv[0], item_url, urllib.urlencode({'channel': 'search', 'action': "from_context", 'from_channel': item.channel, 'contextual': True, 'text': item.wanted}))))
            context_commands.append( (config.get_localized_string(70561), "Container.Update (%s?%s&%s)" % (sys.argv[0], item_url, 'channel=search&action=from_context&search_type=list&page=1&list_type=%s/%s/similar' % (mediatype, item.infoLabels['tmdb_id']))))

        if not item.local and item.channel not in ["downloads", "filmontv", "search"] and item.server != 'torrent' and parent_item.action != 'mainlist' and config.get_setting('downloadenabled') and not item.disable_videolibrary:
            # 'avvia' (canale TMDb) chiede cosa fare: per scaricare servono direttamente i server
            download_action = '&from_action=findvideos&per_download=true' if item.action == 'avvia' else '&from_action=' + item.action
            # Download movie
            if item.contentType == "movie":
                context_commands.append((config.get_localized_string(60354), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'channel=downloads&action=save_download&from_channel=' + item.channel + download_action)))

            elif item.contentSerieName:
                # Download series
                if item.contentType == "tvshow" and item.action not in ['findvideos']:
                    if item.channel == 'videolibrary':
                        context_commands.append((config.get_localized_string(60003), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'channel=downloads&action=save_download&unseen=true&from_channel=' + item.channel + '&from_action=' + item.action)))
                    context_commands.append((config.get_localized_string(60355), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'channel=downloads&action=save_download&from_channel=' + item.channel + '&from_action=' + item.action)))
                    context_commands.append((config.get_localized_string(60357), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'channel=downloads&action=save_download&download=season&from_channel=' + item.channel + '&from_action=' + item.action)))
                # Download episode
                elif item.contentType == "episode" and item.action in ['findvideos', 'avvia']:
                    context_commands.append((config.get_localized_string(60356), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'channel=downloads&action=save_download&from_channel=' + item.channel + download_action)))
                # Download season
                elif item.contentType == "season":
                    context_commands.append((config.get_localized_string(60357), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'channel=downloads&action=save_download&download=season&from_channel=' + item.channel + '&from_action=' + item.action)))
        # Segnare visto o non visto su Trakt (i comandi di Kodi non lo fanno e la spunta non cambierebbe)
        if config.get_setting('trakt_sync') and item.channel not in ['videolibrary', 'downloads'] \
                and item.infoLabels['tmdb_id'] and not item.nextPage \
                and ((item.contentType in ['movie', 'episode'] and item.action in ['findvideos', 'avvia'])
                     or (item.contentType in ['tvshow', 'season'] and item.action in ['seasons', 'get_seasons', 'episodios'])
                     or (item.channel == 'filmontv' and item.action == 'click' and item.contentType in ['movie', 'tvshow'])):
            context_commands.append(('Opzioni Trakt S4Me', "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'channel=trakt_tools&action=opzioni_trakt')))
        elif config.get_setting('trakt_sync') and item.channel == 'videolibrary' and item.infoLabels.get('tmdb_id') \
                and item.contentType in ['movie', 'tvshow', 'season', 'episode']:
            # videoteca: voti, watchlist e collezione (i visti li gestisce la videoteca)
            context_commands.append(('Opzioni Trakt S4Me', "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'channel=trakt_tools&action=opzioni_trakt')))
        if item.contentType in ['movie', 'episode'] and config.get_setting('autoplay'):
            context_commands.append((config.get_localized_string(70192), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'disableAutoplay=true')))
        # spunte e punti di ripresa salvati da S4Me: i comandi di Kodi non li cambiano. Una voce sola, con il nome S4Me,
        # per non confonderla con "Segna come gia visto" e "Reimposta posizione di ripresa" di Kodi
        if (not item.folder or item.infoLabels.get('mediatype') == 'movie') and (chiavi_visto(item) or ripresa_azzerabile(item)):
            context_commands.append(('Visto e ripresa S4Me', "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'action=menu_visione')))
        if item.nextPage:
            context_commands.append((config.get_localized_string(70511), "RunPlugin(%s?%s&%s)" % (sys.argv[0], item_url, 'action=gotopage&real_action='+item.action)))
    if config.dev_mode():
        context_commands.insert(0, ("item info", "Container.Update (%s?%s)" % (sys.argv[0], Item(action="itemInfo", parent=item.tojson()).tourl())))
    return context_commands


def is_playing():
    return xbmc_player.isPlaying()


def get_window():
    """
    Return if addon is used as widget
    For doing so, it check current window ID (https://kodi.wiki/view/Window_IDs)
    """
    winId = xbmcgui.getCurrentWindowId()
    if winId == 9999:
        return 'WINDOW_INVALID'
    elif winId == 10000:
        return 'WINDOW_HOME'
    elif winId == 10001:
        return 'WINDOW_PROGRAMS'
    elif winId == 10002:
        return 'WINDOW_PICTURES'
    elif winId == 10003:
        return 'WINDOW_FILES'
    elif winId == 10004:
        return 'WINDOW_SETTINGS_MENU'
    elif winId == 10007:
        return 'WINDOW_SYSTEM_INFORMATION'
    elif winId == 10011:
        return 'WINDOW_SCREEN_CALIBRATION'

    elif winId == 10016:
        return 'WINDOW_SETTINGS_START'
    elif winId == 10016:
        return 'WINDOW_SETTINGS_SYSTEM'
    elif winId == 10018:
        return 'WINDOW_SETTINGS_SERVICE'

    elif winId == 10021:
        return 'WINDOW_SETTINGS_MYPVR'
    elif winId == 10022:
        return 'WINDOW_SETTINGS_MYGAMES'

    elif winId == 10025:
        return 'WINDOW_VIDEO_NAV'
    elif winId == 10028:
        return 'WINDOW_VIDEO_PLAYLIST'

    elif winId == 10029:
        return 'WINDOW_LOGIN_SCREEN'

    elif winId == 10030:
        return 'WINDOW_SETTINGS_PLAYER'
    elif winId == 10031:
        return 'WINDOW_SETTINGS_MEDIA'
    elif winId == 10032:
        return 'WINDOW_SETTINGS_INTERFACE'

    elif winId == 10034:
        return 'WINDOW_SETTINGS_PROFILES'
    elif winId == 10035:
        return 'WINDOW_SKIN_SETTINGS'

    elif winId == 10040:
        return 'WINDOW_ADDON_BROWSER'

    elif winId == 10050:
        return 'WINDOW_EVENT_LOG'

    elif winId == 97:
        return 'WINDOW_SCREENSAVER_DIM'
    elif winId == 98:
        return 'WINDOW_DEBUG_INFO'
    elif winId == 10099:
        return 'WINDOW_DIALOG_POINTER'
    elif winId == 10100:
        return 'WINDOW_DIALOG_YES_NO'
    elif winId == 10101:
        return 'WINDOW_DIALOG_PROGRESS'
    elif winId == 10103:
        return 'WINDOW_DIALOG_KEYBOARD'
    elif winId == 10104:
        return 'WINDOW_DIALOG_VOLUME_BAR'
    elif winId == 10105:
        return 'WINDOW_DIALOG_SUB_MENU'
    elif winId == 10106:
        return 'WINDOW_DIALOG_CONTEXT_MENU'
    elif winId == 10107:
        return 'WINDOW_DIALOG_KAI_TOAST'
    elif winId == 10109:
        return 'WINDOW_DIALOG_NUMERIC'
    elif winId == 10110:
        return 'WINDOW_DIALOG_GAMEPAD'
    elif winId == 10111:
        return 'WINDOW_DIALOG_BUTTON_MENU'
    elif winId == 10114:
        return 'WINDOW_DIALOG_PLAYER_CONTROLS'
    elif winId == 10115:
        return 'WINDOW_DIALOG_SEEK_BAR'
    elif winId == 10116:
        return 'WINDOW_DIALOG_PLAYER_PROCESS_INFO'
    elif winId == 10120:
        return 'WINDOW_DIALOG_MUSIC_OSD'
    elif winId == 10121:
        return 'WINDOW_DIALOG_VIS_SETTINGS'
    elif winId == 10122:
        return 'WINDOW_DIALOG_VIS_PRESET_LIST'
    elif winId == 10123:
        return 'WINDOW_DIALOG_VIDEO_OSD_SETTINGS'
    elif winId == 10124:
        return 'WINDOW_DIALOG_AUDIO_OSD_SETTINGS'
    elif winId == 10125:
        return 'WINDOW_DIALOG_VIDEO_BOOKMARKS'
    elif winId == 10126:
        return 'WINDOW_DIALOG_FILE_BROWSER'
    elif winId == 10128:
        return 'WINDOW_DIALOG_NETWORK_SETUP'
    elif winId == 10129:
        return 'WINDOW_DIALOG_MEDIA_SOURCE'
    elif winId == 10130:
        return 'WINDOW_DIALOG_PROFILE_SETTINGS'
    elif winId == 10131:
        return 'WINDOW_DIALOG_LOCK_SETTINGS'
    elif winId == 10132:
        return 'WINDOW_DIALOG_CONTENT_SETTINGS'
    elif winId == 10133:
        return 'WINDOW_DIALOG_LIBEXPORT_SETTINGS'
    elif winId == 10134:
        return 'WINDOW_DIALOG_FAVOURITES'
    elif winId == 10135:
        return 'WINDOW_DIALOG_SONG_INFO'
    elif winId == 10136:
        return 'WINDOW_DIALOG_SMART_PLAYLIST_EDITOR'
    elif winId == 10137:
        return 'WINDOW_DIALOG_SMART_PLAYLIST_RULE'
    elif winId == 10138:
        return 'WINDOW_DIALOG_BUSY'
    elif winId == 10139:
        return 'WINDOW_DIALOG_PICTURE_INFO'
    elif winId == 10140:
        return 'WINDOW_DIALOG_ADDON_SETTINGS'
    elif winId == 10142:
        return 'WINDOW_DIALOG_FULLSCREEN_INFO'
    elif winId == 10145:
        return 'WINDOW_DIALOG_SLIDER'
    elif winId == 10146:
        return 'WINDOW_DIALOG_ADDON_INFO'
    elif winId == 10147:
        return 'WINDOW_DIALOG_TEXT_VIEWER'
    elif winId == 10148:
        return 'WINDOW_DIALOG_PLAY_EJECT'
    elif winId == 10149:
        return 'WINDOW_DIALOG_PERIPHERALS'
    elif winId == 10150:
        return 'WINDOW_DIALOG_PERIPHERAL_SETTINGS'
    elif winId == 10151:
        return 'WINDOW_DIALOG_EXT_PROGRESS'
    elif winId == 10152:
        return 'WINDOW_DIALOG_MEDIA_FILTER'
    elif winId == 10153:
        return 'WINDOW_DIALOG_SUBTITLES'
    elif winId == 10156:
        return 'WINDOW_DIALOG_KEYBOARD_TOUCH'
    elif winId == 10157:
        return 'WINDOW_DIALOG_CMS_OSD_SETTINGS'
    elif winId == 10158:
        return 'WINDOW_DIALOG_INFOPROVIDER_SETTINGS'
    elif winId == 10159:
        return 'WINDOW_DIALOG_SUBTITLE_OSD_SETTINGS'
    elif winId == 10160:
        return 'WINDOW_DIALOG_BUSY_NOCANCEL'

    elif winId == 10500:
        return 'WINDOW_MUSIC_PLAYLIST'
    elif winId == 10502:
        return 'WINDOW_MUSIC_NAV'
    elif winId == 10503:
        return 'WINDOW_MUSIC_PLAYLIST_EDITOR'

    elif winId == 10550:
        return 'WINDOW_DIALOG_OSD_TELETEXT'

    # PVR related Window and Dialog ID's

    elif 10600 < winId < 10613:
        return 'WINDOW_DIALOG_PVR'


    elif 10700 < winId < 10711:
        return 'WINDOW_PVR_ID'

    # virtual windows for PVR specific keymap bindings in fullscreen playback
    elif winId == 10800:
        return 'WINDOW_FULLSCREEN_LIVETV'
    elif winId == 10801:
        return 'WINDOW_FULLSCREEN_RADIO'
    elif winId == 10802:
        return 'WINDOW_FULLSCREEN_LIVETV_PREVIEW'
    elif winId == 10803:
        return 'WINDOW_FULLSCREEN_RADIO_PREVIEW'
    elif winId == 10804:
        return 'WINDOW_FULLSCREEN_LIVETV_INPUT'
    elif winId == 10805:
        return 'WINDOW_FULLSCREEN_RADIO_INPUT'

    elif winId == 10820:
        return 'WINDOW_DIALOG_GAME_CONTROLLERS'
    elif winId == 10821:
        return 'WINDOW_GAMES'
    elif winId == 10822:
        return 'WINDOW_DIALOG_GAME_OSD'
    elif winId == 10823:
        return 'WINDOW_DIALOG_GAME_VIDEO_FILTER'
    elif winId == 10824:
        return 'WINDOW_DIALOG_GAME_STRETCH_MODE'
    elif winId == 10825:
        return 'WINDOW_DIALOG_GAME_VOLUME'
    elif winId == 10826:
        return 'WINDOW_DIALOG_GAME_ADVANCED_SETTINGS'
    elif winId == 10827:
        return 'WINDOW_DIALOG_GAME_VIDEO_ROTATION'
    elif 11100 < winId < 11199:
        return 'SKIN'  # WINDOW_ID's from 11100 to 11199 reserved for Skins

    elif winId == 12000:
        return 'WINDOW_DIALOG_SELECT'
    elif winId == 12001:
        return 'WINDOW_DIALOG_MUSIC_INFO'
    elif winId == 12002:
        return 'WINDOW_DIALOG_OK'
    elif winId == 12003:
        return 'WINDOW_DIALOG_VIDEO_INFO'
    elif winId == 12005:
        return 'WINDOW_FULLSCREEN_VIDEO'
    elif winId == 12006:
        return 'WINDOW_VISUALISATION'
    elif winId == 12007:
        return 'WINDOW_SLIDESHOW'
    elif winId == 12600:
        return 'WINDOW_WEATHER'
    elif winId == 12900:
        return 'WINDOW_SCREENSAVER'
    elif winId == 12901:
        return 'WINDOW_DIALOG_VIDEO_OSD'

    elif winId == 12902:
        return 'WINDOW_VIDEO_MENU'
    elif winId == 12905:
        return 'WINDOW_VIDEO_TIME_SEEK'  # virtual window for time seeking during fullscreen video

    elif winId == 12906:
        return 'WINDOW_FULLSCREEN_GAME'

    elif winId == 12997:
        return 'WINDOW_SPLASH'  # splash window
    elif winId == 12998:
        return 'WINDOW_START'  # first window to load
    elif winId == 12999:
        return 'WINDOW_STARTUP_ANIM'  # for startup animations

    elif 13000 < winId < 13099:
        return 'PYTHON'  # WINDOW_ID's from 13000 to 13099 reserved for Python

    elif 14000 < winId < 14099:
        return 'ADDON'  # WINDOW_ID's from 14000 to 14099 reserved for Addons


def play_video(item, strm=False, force_direct=False, autoplay=False):
    from core import httptools
    logger.debug()
    logger.debug(item.tostring('\n'))

    # L'autoplay chiama play_video senza passare da launcher.play: i dati per script.trakt si impostano qui
    try:
        from core import trakt_tools
        trakt_tools.set_trakt_info(item)
    except Exception:
        pass

    def play():
        if item.channel == 'downloads':
            logger.debug("Play local video: %s [%s]" % (item.title, item.url))
            xlistitem = xbmcgui.ListItem(path=item.url)
            xlistitem.setArt({"thumb": item.thumbnail})
            set_infolabels(xlistitem, item, True)
            set_player(item, xlistitem, item.url, True, None) # Fix Play From Download Section
            return

        default_action = config.get_setting("default_action")
        if item.auto_next and default_action == 0:
            default_action = 2      # episodio successivo: niente "Scegli un'opzione", si parte con la qualita migliore
        logger.debug("default_action=%s" % default_action)

        # pass referer
        if item.referer:
            httptools.default_headers['Referer'] = item.referer

        # Open the selection dialog to see the available options
        opciones, video_urls, seleccion, salir = get_dialogo_opciones(item, default_action, strm, autoplay)
        if salir or len(opciones) == 0: return

        # get default option of addon configuration
        seleccion = get_seleccion(default_action, opciones, seleccion, video_urls)
        if seleccion < 0: return # Canceled box

        logger.debug("selection=%d" % seleccion)
        logger.debug("selection=%s" % opciones[seleccion])

        # run the available option, jdwonloader, download, favorites, add to the video library ... IF IT IS NOT PLAY
        salir = set_opcion(item, seleccion, opciones, video_urls)
        if salir:
            return

        # we get the selected video
        mediaurl, view, mpd, hls = get_video_seleccionado(item, seleccion, video_urls, autoplay)
        if not mediaurl: return
        # to better disguise S4Me as a browser
        headers = httptools.default_headers
        headers['Referer'] = item.referer if item.server == 'directo' else item.url
        # Kodi does not seems to allow this, leaving there as may work in the future
        # if config.get_setting('resolver_dns'):
        #     try:
        #         import urllib.parse as urlparse
        #     except ImportError:
        #         import urlparse
        #     from lib import doh
        #     try:
        #         parse = urlparse.urlparse(mediaurl)
        #         if parse.netloc:
        #             domain = parse.netloc
        #             if not scrapertools.find_single_match(domain, '\d+\.\d+\.\d+\.\d+'):
        #                 ip = doh.query(domain)[0]
        #                 logger.info('Query DoH: ' + domain + ' = ' + str(ip))
        #                 parse = list(parse)
        #                 parse[1] = ip
        #                 mediaurl = urlparse.urlunparse(parse)
        #                 headers['Host'] = domain
        #     except:
        #         logger.error('Failed to resolve hostname, fallback to normal dns')
        from core import support
        # support.dbg()
        if '|' not in mediaurl and item.referer != False and 'youtube' not in mediaurl and not 'mpd' in item.manifest and not 'hls' in item.manifest:
            mediaurl = mediaurl + '|' + urllib.urlencode(headers)

        # video information is obtained.
        xlistitem = xbmcgui.ListItem(item.title, path=item.url)
        xlistitem.setArt({"thumb": item.contentThumbnail if item.contentThumbnail else item.thumbnail})
        set_infolabels(xlistitem, item, True)

        # if it is a video in mpd format, the listitem is configured to play it ith the inpustreamaddon addon implemented in Kodi 17
        
        if mpd or item.manifest =='mpd':
            if not install_inputstream():
                return
            xlistitem.setProperty('inputstream' if PY3 else 'inputstreamaddon', 'inputstream.adaptive')
            xlistitem.setProperty('inputstream.adaptive.manifest_type', 'mpd')
            if item.restart:
                # replay di un programma in onda: parte dall'inizio e non dal punto della diretta
                xlistitem.setProperty('inputstream.adaptive.play_timeshift_buffer', 'true')
            if item.drm and item.license:
                install_widevine()
                xlistitem.setProperty("inputstream.adaptive.license_type", item.drm)
                xlistitem.setProperty("inputstream.adaptive.license_key", item.license)
                xlistitem.setMimeType('application/dash+xml')
            if config.get_platform(True)['num_version'] >= 22:
                xlistitem.setProperty('inputstream.adaptive.common_headers', urllib.urlencode(headers))
            else:
                xlistitem.setProperty('inputstream.adaptive.stream_headers', urllib.urlencode(headers))
                xlistitem.setProperty('inputstream.adaptive.manifest_headers', urllib.urlencode(headers))

        elif hls or item.manifest == 'hls':# or (mediaurl.split('|')[0].endswith('m3u8') and mediaurl.startswith('http')):
            if not install_inputstream():
                return
            xlistitem.setProperty('inputstream' if PY3 else 'inputstreamaddon', 'inputstream.adaptive')
            xlistitem.setProperty('inputstream.adaptive.manifest_type', 'hls')
            xlistitem.setMimeType('application/x-mpegURL')
            if config.get_platform(True)['num_version'] >= 22:
                xlistitem.setProperty('inputstream.adaptive.common_headers', urllib.urlencode(headers))
            else:
                xlistitem.setProperty('inputstream.adaptive.stream_headers', urllib.urlencode(headers))
                xlistitem.setProperty('inputstream.adaptive.manifest_headers', urllib.urlencode(headers))
                xlistitem.setProperty('inputstream.adaptive.license_key', '|' + urllib.urlencode(headers) +'|')

        if force_direct: item.play_from = 'window'

        set_player(item, xlistitem, mediaurl, view, strm)
        return True

    if not play():
        # close db to ensure his thread will stop
        from core import db
        db.close()


def stop_video():
    xbmc_player.stop()


def get_seleccion(default_action, opciones, seleccion, video_urls):
    fixpri = False
    # to know what priority you work on
    priority = int(config.get_setting("resolve_priority"))
    # will be used to check for premium or debrider links
    check = []
    # Check if resolve stop is disabled
    if config.get_setting("resolve_stop") == False:
        fixpri = True
    # ask
    if default_action == 0:
        # "Choose an option"
        seleccion = dialog_select(config.get_localized_string(30163), opciones)
    # View in low quality
    elif default_action == 1:
        resolutions = []
        for url in video_urls:
            if "debrid]" in url[0] or "Premium)" in url[0]:
                check.append(True)
            res = calcResolution(url[0])
            if res:
                resolutions.append(res)
        if resolutions:
            if (fixpri == True and
                    check and
                    priority == 2):
                seleccion = 0
            else:
                seleccion = resolutions.index(min(resolutions))
        else:
            seleccion = 0
    # See in high quality
    elif default_action == 2:
        resolutions = []
        for url in video_urls:
            if "debrid]" in url[0] or "Premium)" in url[0]:
                check.append(True)
            res = calcResolution(url[0])
            if res:
                resolutions.append(res)

        if resolutions:
            if (fixpri == True and
                    check and
                    priority == 2):
                seleccion = 0
            else:
                seleccion = resolutions.index(max(resolutions))
        else:
            if fixpri == True and check:
                seleccion = 0
            else:
                seleccion = len(video_urls) - 1
    else:
        seleccion = 0
    return seleccion


def calcResolution(option):
    match = scrapertools.find_single_match(option, '([0-9]{2,4})(?:p|i|x[0-9]{2,4}|)')
    resolution = 0

    if match:
        resolution = int(match)
    elif 'sd' in option.lower():
        resolution = 480
    elif 'hd' in option.lower():
        resolution = 720
        if 'full' in option.lower():
            resolution = 1080
    elif '2k' in option.lower():
        resolution = 1440
    elif '4k' in option.lower():
        resolution = 2160
    elif 'auto' in option.lower():
        resolution = 10000

    return resolution


def show_channel_settings(**kwargs):
    """
    It shows a customized configuration box for each channel and saves the data when closing it.
    The parameters passed to it can be seen in the method that is called

    @return: returns the window with the elements
    @rtype: SettingsWindow
    """
    from platformcode.xbmc_config_menu import SettingsWindow
    return SettingsWindow("ChannelSettings.xml", config.get_runtime_path()).start(**kwargs)


def show_video_info(*args, **kwargs):
    """
    It shows a window with the info of the video.
    The parameters passed to it can be seen in the method that is called

    @return: returns the window with the elements
    @rtype: InfoWindow
    """

    from platformcode.xbmc_info_window import InfoWindow
    return InfoWindow("InfoWindow.xml", config.get_runtime_path()).start(*args, **kwargs)


def show_recaptcha(key, referer):
    from platformcode.recaptcha import Kodi
    return Kodi(key, referer).run()


def alert_no_disponible_server(server):
    # 'The video is no longer in %s', 'Try another server or another channel'
    dialog_ok(config.get_localized_string(30055), (config.get_localized_string(30057) % server) + '\n' + config.get_localized_string(30058))


def alert_unsopported_server():
    # 'Unsupported or unknown server ',' Test on another server or on another channel'
    dialog_ok(config.get_localized_string(30065), config.get_localized_string(30058))


def handle_wait(time_to_wait, title, text):
    logger.debug("handle_wait(time_to_wait=%d)" % time_to_wait)
    espera = dialog_progress(' ' + title, "")

    secs = 0
    increment = int(old_div(100, time_to_wait))

    cancelled = False
    while secs < time_to_wait:
        secs += 1
        percent = increment * secs
        secs_left = str((time_to_wait - secs))
        remaining_display = config.get_localized_string(70176) + secs_left + config.get_localized_string(70177)
        espera.update(percent, ' ' + text, remaining_display)
        xbmc.sleep(1000)
        if espera.iscanceled():
            cancelled = True
            break

    if cancelled:
        logger.debug('Wait canceled')
        return False
    else:
        logger.debug('Wait finished')
        return True


def get_dialogo_opciones(item, default_action, strm, autoplay):
    logger.debug()
    # logger.debug(item.tostring('\n'))
    from core import servertools

    opciones = []
    error = False

    try:
        item.server = item.server.lower()
    except AttributeError:
        item.server = ""

    if item.server == "":
        item.server = "directo"

    # If it is not the normal mode, it does not show the dialog because XBMC hangs
    muestra_dialogo = (config.get_setting("player_mode") == 0 and not strm)

    # Extract the URLs of the videos, and if you can't see it, it tells you the reason
    # Allow multiple qualities for "direct" server

    if item.video_urls:
        video_urls, puedes, motivo = item.video_urls, True, ""
    else:
        video_urls, puedes, motivo = servertools.resolve_video_urls_for_playing(
            item.server, item.url, item.password, muestra_dialogo)

    if play_canceled:
        return opciones, [], 0, True

    seleccion = 0
    # If you can see the video, present the options
    if puedes == True:
        for video_url in video_urls:
            opciones.append(config.get_localized_string(60221) + " " + video_url[0])

        if item.server == "local":
            opciones.append(config.get_localized_string(30164))
        else:
            # "Download"
            downloadenabled = config.get_setting('downloadenabled')
            if downloadenabled != False and item.channel != 'videolibrary':
                opcion = config.get_localized_string(30153)
                opciones.append(opcion)

            if item.isFavourite:
                # "Remove from favorites"
                opciones.append(config.get_localized_string(30154))
            else:
                # "Add to Favorites"
                opciones.append(config.get_localized_string(30155))

        if default_action == 3:
            seleccion = len(opciones) - 1

        # Search for trailers
        if item.channel not in ["trailertools"]:
            # "Search Trailer"
            opciones.append(config.get_localized_string(30162))

    # If you can't see the video it informs you
    elif puedes == False:
        if not autoplay:
            if item.server != "":
                if "<br/>" in motivo:
                    ret = dialog_yesno(config.get_localized_string(60362) % item.server, motivo.split("<br/>")[0] + '\n' + motivo.split("<br/>")[1], nolabel='ok', yeslabel=config.get_localized_string(70739))
                else:
                    ret = dialog_yesno(config.get_localized_string(60362) % item.server, motivo, nolabel='ok', yeslabel=config.get_localized_string(70739))
            else:
                ret = dialog_yesno(config.get_localized_string(60362) % item.server, config.get_localized_string(60363) + '\n' + config.get_localized_string(60364), nolabel='ok', yeslabel=config.get_localized_string(70739))
            if ret:
                xbmc.executebuiltin("Container.Update (%s?%s)" %
                                    (sys.argv[0], Item(action="open_browser", url=item.url).tourl()))
            if item.channel == "favorites":
                # "Remove from favorites"
                opciones.append(config.get_localized_string(30154))

            if len(opciones) == 0:
                error = True

    else:
        dialog_notification(puedes, motivo)

    return opciones, video_urls, seleccion, error


def set_opcion(item, seleccion, opciones, video_urls):
    logger.debug()
    # logger.debug(item.tostring('\n'))
    salir = False
    # You have not chosen anything, most likely because you have given the ESC

    if seleccion == -1:
        # To avoid the error "One or more elements failed" when deselecting from strm file
        listitem = xbmcgui.ListItem(item.title)

        if config.get_platform(True)['num_version'] >= 16.0:
            listitem.setArt({'icon': "DefaultVideo.png", 'thumb': item.thumbnail})
        else:
            listitem.setIconImage("DefaultVideo.png")
            listitem.setThumbnailImage(item.thumbnail)

        xbmcplugin.setResolvedUrl(int(sys.argv[1]), False, listitem)

    # "Download"
    elif opciones[seleccion] == config.get_localized_string(30153):
        from specials import downloads

        if item.contentType == "list" or item.contentType == "tvshow":
            item.contentType = "video"
        item.play_menu = True
        downloads.save_download(item)
        salir = True

    # "Remove from favorites"
    elif opciones[seleccion] == config.get_localized_string(30154):
        from specials import favorites
        favorites.delFavourite(item)
        salir = True

    # "Add to Favorites":
    elif opciones[seleccion] == config.get_localized_string(30155):
        from specials import favorites
        item.from_channel = "favorites"
        favorites.addFavourite(item)
        salir = True

    # "Search Trailer":
    elif opciones[seleccion] == config.get_localized_string(30162):
        config.set_setting("subtitulo", False)
        xbmc.executebuiltin("RunPlugin(%s?%s)" % (sys.argv[0], item.clone(channel="trailertools", action="buscartrailer", contextual=True).tourl()))
        salir = True

    return salir


def get_video_seleccionado(item, seleccion, video_urls, autoplay=False):
    logger.debug()
    mediaurl = ""
    view = False
    wait_time = 0
    mpd = False
    hls = False

    # You have chosen one of the videos
    if seleccion < len(video_urls):
        mediaurl = video_urls[seleccion][1]
        if len(video_urls[seleccion]) > 4:
            wait_time = video_urls[seleccion][2]
            if not item.subtitle:
                item.subtitle = video_urls[seleccion][3]
            mpd = True
        elif len(video_urls[seleccion]) > 3:
            wait_time = video_urls[seleccion][2]
            if not item.subtitle:
                item.subtitle = video_urls[seleccion][3]
        elif len(video_urls[seleccion]) > 2:
            wait_time = video_urls[seleccion][2]
        view = True

    if 'mpd' in video_urls[seleccion][0]:
        mpd = True
    if 'hls' in video_urls[seleccion][0]:
        hls = True

    # If there is no mediaurl it is because the video is not there :)
    logger.debug("mediaurl=" + mediaurl)
    if mediaurl == "" and not autoplay:
        if item.server == "unknown":
            alert_unsopported_server()
        else:
            alert_no_disponible_server(item.server)

    # If there is a timeout (like in megaupload), impose it now
    if wait_time > 0:
        continuar = handle_wait(wait_time, item.server, config.get_localized_string(60365))
        if not continuar:
            mediaurl = ""

    return mediaurl, view, mpd, hls


def set_player(item, xlistitem, mediaurl, view, strm):
    logger.debug()
    item.options = {'strm':False}
    if item.subtitle:
        if type(item.subtitle) != list: item.subtitle = [item.subtitle]
        # item.subtitle.reverse()
        xlistitem.setSubtitles(item.subtitle)

    # Moved del conector "torrent" here
    if item.server == "torrent":
        play_torrent(item, xlistitem, mediaurl)
        return
    # If it is a strm file, play is not necessary
    elif strm:
        xbmcplugin.setResolvedUrl(int(sys.argv[1]), True, xlistitem)

    else:
        if type(item.player_mode) == int:
            player_mode = item.player_mode
        else:
            player_mode = config.get_setting("player_mode")
        if (player_mode == 3 and mediaurl.startswith("rtmp")): player_mode = 0
        elif "megacrypter.com" in mediaurl: player_mode = 3
        logger.info("mediaurl=" + mediaurl)
        prevent_busy()
        if player_mode in [0,1]:
            if player_mode in [1]:
                xlistitem.setProperty('StartOffset','{}'.format(ripresa(item)))

            logger.info('Player Mode:',['Direct', 'Bookmark'][player_mode])
            # Add the listitem to a playlist
            playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
            playlist.clear()
            playlist.add(mediaurl, xlistitem)
            # Reproduce
            xbmc_player.play(playlist, xlistitem)
            add_next_to_playlist(item)

            if config.get_setting('trakt_sync'):
                from core import trakt_tools
                trakt_tools.wait_for_update_trakt()

        elif player_mode == 2:
            logger.info('Player Mode: Built-In')
            xbmc.executebuiltin("PlayMedia(" + mediaurl + ")")

        elif player_mode == 3:
            logger.info('Player Mode: Download and Play')
            from platformcode import download_and_play
            download_and_play.download_and_play(mediaurl, "download_and_play.tmp", config.get_setting("downloadpath"))
            return

    # if it is a video library file send to mark as seen
    if strm or item.strm_path: item.options['strm'] = True

    if not mediaurl.startswith('plugin'):
        from platformcode import xbmc_videolibrary
        xbmc_videolibrary.mark_auto_as_watched(item)


def add_next_to_playlist(item):
    import threading
    from core import filetools, videolibrarytools
    from platformcode import xbmc_videolibrary
    def add_to_playlist(item):
        if item.contentType != 'movie' and item.strm_path:
            next= xbmc_videolibrary.next_ep(item)
            if next:
                next.back = True
                nfo_path = filetools.join(config.get_videolibrary_path(), config.get_setting("folder_tvshows"), next.strm_path.replace('strm','nfo'))
                if nfo_path and filetools.isfile(nfo_path):
                    head_nfo, item_nfo = videolibrarytools.read_nfo(nfo_path)
                nextItem = xbmcgui.ListItem(item_nfo.fulltitle, path=item_nfo.url)
                nextItem.setArt({"thumb": item_nfo.contentThumbnail if item_nfo.contentThumbnail else item_nfo.thumbnail})
                set_infolabels(nextItem, item_nfo, True)
                nexturl = "plugin://plugin.video.s4me/?" + next.tourl()
                playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
                playlist.add(nexturl, nextItem)
                add_to_playlist(next)
    if item.contentType != 'movie' and config.get_setting('next_ep') == 3:
        threading.Thread(target=add_to_playlist, args=[item]).start()


def torrent_client_installed(show_tuple=False):
    # External plugins found in servers / torrent.json node clients
    from core import filetools
    from core import jsontools
    torrent_clients = jsontools.get_node_from_file("torrent.json", "clients", filetools.join(config.get_runtime_path(), "servers"))
    torrent_options = []
    for client in torrent_clients:
        if xbmc.getCondVisibility('System.HasAddon("%s")' % client["id"]):
            if show_tuple:
                torrent_options.append([client["name"], client["url"]])
            else:
                torrent_options.append(client["name"])
    return torrent_options


def play_torrent(item, xlistitem, mediaurl):
    logger.debug()
    from servers import torrent

    torrent_options = torrent_client_installed(show_tuple=True)
    if len(torrent_options) == 0:
        from platformcode import elementum_download
        install = elementum_download.download()
        if install:
            return play_torrent(item, xlistitem, mediaurl)
        else:
            selection = -1
    elif len(torrent_options) > 1:
        selection = dialog_select(config.get_localized_string(70193), [opcion[0] for opcion in torrent_options])
    else:
        selection = 0

    if selection >= 0:
        prevent_busy()

        mediaurl = urllib.quote_plus(item.url)
        torr_client = torrent_options[selection][0]

        if torr_client in ['elementum'] and item.infoLabels['tmdb_id']:
            if item.contentType != 'movie' and item.infoLabels['season'] and item.infoLabels['episode']:
                # cosi in una stagione completa Elementum apre da solo l'episodio giusto
                mediaurl += "&episode=%s&season=%s&show=%s&type=episode" % (item.infoLabels['episode'], item.infoLabels['season'], item.infoLabels['tmdb_id'])
            elif item.contentType == 'movie':
                mediaurl += "&tmdb=%s&type=movie" % (item.infoLabels['tmdb_id'])

        if torr_client in ['elementum'] and item.downloadFilename:
            torrent.elementum_download(item)

        else:
            import xbmcaddon
            addon = xbmcaddon.Addon(id='plugin.video.elementum')
            if addon.getSetting('download_storage') == '0':
                addon.setSetting('download_storage', '1')
                xbmc.sleep(3000)
            xbmc.executebuiltin("PlayMedia(" + torrent_options[selection][1] % mediaurl + ")")



# risposta gia data a Kodi aprendo il video dalla sua libreria: secondi da cui partire, None se non ha chiesto niente
ripresa_scelta = None
punto_kodi = 0


def ripresa(item):
    # per la videoteca Kodi chiede da solo se riprendere: non si chiede due volte
    global ripresa_scelta
    scelta, ripresa_scelta = ripresa_scelta, None
    played_time = get_played_time(item)
    if scelta is None:
        return resume_playback(played_time or punto_kodi)
    if not scelta:
        return 0
    return played_time if played_time and played_time > 30 else scelta


def resume_playback(played_time):
    class ResumePlayback(xbmcgui.WindowXMLDialog):
        Close = False
        Resume = False

        def __init__(self, *args, **kwargs):
            self.action_exitkeys_id = [92, 10]
            self.progress_control = None
            played_time = kwargs.get('played_time')
            m, s = divmod(played_time, 60)
            h, m = divmod(m, 60)
            self.setProperty("time", '%02d:%02d:%02d' % (h, m, s))

        def set_values(self, value):
            self.Resume = value
            self.Close = True

        def is_close(self):
            return self.Close

        def onClick(self, controlId):
            if controlId == 3012:  # Resume
                self.set_values(True)
                self.close()
            elif controlId == 3013:  # Cancel
                self.set_values(False)
                self.close()

        def onAction(self, action):
            if action in self.action_exitkeys_id:
                self.set_values(False)
                self.close()


    if played_time and played_time > 30:
        if config.get_setting('resume_menu') == 0:  # Resume Menu matches Custom Theme
            Dialog = ResumePlayback('ResumePlayback.xml', config.get_runtime_path(), played_time=played_time)
            Dialog.show()
            t = 0
            while not Dialog.is_close() and t < 100:
                t += 1
                xbmc.sleep(100)
            if not Dialog.Resume: played_time = 0
        else:  # Resume Menu matches Skin Theme
            m, s = divmod(played_time, 60)
            h, m = divmod(m, 60)
            finestra = xbmcgui.Window(10000)
            finestra.setProperty('s4me_chiede', 'true')     # non deve rispondere rispondi_a_kodi
            try:
                idx = xbmcgui.Dialog().contextmenu(
                [
                    xbmc.getLocalizedString(12022).format('%02d:%02d:%02d' % (h, m, s)),
                    xbmc.getLocalizedString(12021)
                ])
            finally:
                finestra.clearProperty('s4me_chiede')
            # if the dialog is skipped (idx == -1)
            # or the second item is selected (idx == 1)
            # resume from the beginning
            if idx in [-1, 1]: played_time = 0

    else: played_time = 0
    xbmc.sleep(300)
    return played_time

##### INPUTSTREM #####

def install_inputstream():
    from xbmcaddon import Addon
    if not os.path.exists(os.path.join(xbmc.translatePath('special://home/addons/'),'inputstream.adaptive')) and not os.path.exists(os.path.join(xbmc.translatePath('special://xbmcbinaddons/'),'inputstream.adaptive')):
        try:
            # See if there's an installed repo that has it
            xbmc.executebuiltin('InstallAddon(inputstream.adaptive)', wait=True)

            # Check if InputStream add-on exists!
            Addon('inputstream.adaptive')

            logger.info('InputStream add-on installed from repo.')
        except RuntimeError:
            logger.info('InputStream add-on not installed.')
            dialog_ok(config.get_localized_string(20000), config.get_localized_string(30126))
            return False
    else:
        try:
            Addon('inputstream.adaptive')
            logger.info('InputStream add-on is installed and enabled')
        except:
            logger.info('enabling InputStream add-on')
            xbmc.executebuiltin('UpdateLocalAddons')
            xbmc.executeJSONRPC('{"jsonrpc": "2.0", "id":1, "method": "Addons.SetAddonEnabled", "params": { "addonid": "inputstream.adaptive", "enabled": true }}')
    return True


def install_widevine():
    # Not necessary on Android devices
    if xbmc.getCondVisibility("system.platform.android"):
        return

    # For all other devices use InputSeream Helper to install or update Widevine
    from core import filetools
    from xbmcaddon import Addon
    addonName = 'script.module.inputstreamhelper'

    def isHelper():
        # If InputStream Helper is not installed requires installation
        ret = False
        if filetools.exists(xbmc.translatePath('special://home/addons/{}'.format(addonName))):
            ret = True
        else:
            xbmc.executebuiltin('InstallAddon({})'.format(addonName), wait=True)
            try:
                addon = Addon(id=addonName)
                ret = True
            except:
                pass
        return ret

    # If InputStream Helper is installed, install or update Widevine
    if isHelper():
        addon = Addon(id=addonName)
        path = filetools.join(addon.getAddonInfo('Path'), 'lib')
        sys.path.append(path)
        from inputstreamhelper import Helper
        helper = Helper('mpd', drm='widevine')
        helper.check_inputstream()


def local_resume_key(item):
    """
    Chiave del punto di visione per i video senza TMDB (programmi di RaiPlay, Mediaset Infinity...). La mette il canale
    in item.resume_id, solo sui video on demand: le dirette non ne hanno. Con un tmdb_id vale sempre quello.
    """
    if not item.resume_id or (item.infoLabels and item.infoLabels.get('tmdb_id')):
        return ''
    return str(item.resume_id)


def get_local_resume(key):
    # {'time': secondi, 'total': durata, 'watched': 1, 'date': quando} della tabella resume_local
    from core import db
    try:
        entry = db['resume_local'].get(key)
        return dict(entry) if type(entry) == dict else {}
    except Exception:
        import traceback
        logger.error(traceback.format_exc())
        return {}


def chiave_visto(item):
    """
    Chiave di film ed episodi TMDB visti, nella tabella resume_local: con il database locale la spunta non arriva da
    nessun'altra parte. Vuota se il titolo non ha un id TMDB o un numero.
    """
    info = item.infoLabels or {}
    ID = info.get('tmdb_id')
    if not ID or item.nextPage:
        return ''
    # come set_played_time: conta il numero dell'episodio, il tipo a volte e' quello della serie (canale TMDB)
    if info.get('episode'):
        return 'tmdb:%s:%s' % (ID, chiave_episodio(item, info.get('season', 0), info['episode']))
    if info.get('mediatype') == 'movie' or item.contentType == 'movie':
        return 'tmdb:%s' % ID
    return ''


def chiavi_visto(item):
    # chiavi da guardare per la spunta di un titolo, nessuna se la spunta arriva da altro (Trakt, videoteca)
    from core import trakt_tools
    locale = trakt_tools.resume_mode() == 1
    chiavi = []
    if local_resume_key(item):
        # senza database locale restano solo le spunte dei canali che le avevano gia
        if resume_status_icons() or item.channel in ['raiplay', 'mediasetplay']:
            chiavi.append(local_resume_key(item))
    elif locale and not config.get_setting('trakt_sync') and item.channel != 'videolibrary' and not item.strm_path:
        chiave = chiave_visto(item)
        if chiave:
            chiavi.append(chiave)
            if _ha_copia(item):
                chiavi.append(str(item.resume_id))           # titolo anime salvato con l'indirizzo del sito
    return chiavi


def _ha_copia(item):
    # il punto di un titolo con id TMDB si salva anche con l'indirizzo sul sito. ToonItalia puo averne uno solo per tutta
    # la serie: li vale solo per i film
    return bool(item.resume_id) and (item.contentType == 'movie' or item.channel != 'toonitalia')


def is_watched_local(item):
    return any(get_local_resume(key).get('watched') for key in chiavi_visto(item))


def ripresa_azzerabile(item):
    # c'e' un punto di ripresa salvato da S4Me (icona da finire). Se la ripresa arriva da Trakt il punto non e' qui
    from core import trakt_tools
    if not resume_status_icons() or trakt_tools._resume_on() or item.trakt_pausa:
        return False
    try:
        return punto_film(item) > 30
    except (TypeError, ValueError):
        return False


def menu_visione(item):
    # voce "Visto e ripresa S4Me" del menu contestuale
    voci = []
    chiavi, ripresa = chiavi_visto(item), ripresa_azzerabile(item)
    visto = is_watched_local(item)
    if chiavi and not visto:
        voci.append(('Segna come visto', lambda: set_local_watched(item, True)))
    if chiavi and (visto or ripresa):
        # come in Kodi, segnare non visto toglie anche il punto di ripresa
        voci.append(('Segna come non visto' + (' (azzera la ripresa)' if ripresa else ''), lambda: set_local_watched(item, False)))
    if ripresa and (visto or not chiavi):
        # solo dove "non visto" non basta: titolo gia visto che si sta riguardando, videoteca
        voci.append(('Azzera punto di ripresa', lambda: azzera_ripresa(item)))
    if not voci:
        return
    scelta = dialog_select('Visto e ripresa S4Me', [v[0] for v in voci])
    if scelta >= 0:
        voci[scelta][1]()


def azzera_ripresa(item):
    set_played_time(item.clone(played_time=0, total_time=0, playcount=0))
    if item.strm_path:
        from platformcode import xbmc_videolibrary
        xbmc_videolibrary.ripresa_su_kodi(item, 0, 1)        # posizione 0: toglie il punto anche nella libreria di Kodi
    itemlist_refresh()


def set_local_watched(item, watched):
    # scelta "Segna come visto / non visto" di menu_visione, per le spunte salvate su questo dispositivo
    chiavi = chiavi_visto(item)
    if not chiavi:
        return
    from core import db
    try:
        if watched:
            # niente punto di ripresa, come a fine visione
            set_played_time(item.clone(played_time=0, playcount=1))
        else:
            if ripresa_azzerabile(item):
                set_played_time(item.clone(played_time=0, total_time=0, playcount=0))
            for key in chiavi:
                entry = get_local_resume(key)
                if entry.pop('watched', None):
                    entry['date'] = time.time()
                    db['resume_local'][key] = entry
    except Exception:
        import traceback
        logger.error(traceback.format_exc())
    db.close()
    itemlist_refresh()


def get_played_time(item):
    logger.debug()
    from core import db

    key = local_resume_key(item)
    if key:
        try:
            return float(get_local_resume(key).get('time') or 0)
        except (TypeError, ValueError):
            return 0

    played_time = 0
    if not item.infoLabels:
        return 0
    ID = item.infoLabels.get('tmdb_id', '')
    if not ID:
        return 0

    s = item.infoLabels.get('season', 0)
    e = item.infoLabels.get('episode')

    result = None

    try:
        result = db['viewed'].get(ID)
        if type(result) == dict:
            result = db['viewed'].get(ID, {}).get(chiave_episodio(item, s, e), 0)
        elif e:
            result = 0      # punto di un film con lo stesso id TMDB della serie
        played_time = result
    except:
        import traceback
        logger.error(traceback.format_exc())
        del db['viewed'][ID]
    # db.close()

    def local_time():
        try:
            times = db['viewed_time'].get(ID)
            return float((times.get(chiave_episodio(item, s, e), 0) if type(times) == dict else times) or 0)
        except:
            return 0

    from core import trakt_tools
    trakt_time = trakt_tools.get_resume(item, local_time, float(played_time or 0))
    return played_time if trakt_time is None else trakt_time


_durations = {}


def get_duration(item):
    """
    Durata in secondi del film o dell'episodio, 0 se non si conosce. Molti canali non la danno: si chiede a TMDB
    (con la sua cache), quindi va chiamata solo per i titoli che hanno un punto di ripresa.
    """
    info = item.infoLabels or {}
    try:
        duration = float(info.get('duration') or 0)
    except (TypeError, ValueError):
        duration = 0
    key = local_resume_key(item)
    if duration <= 0 and key:                                # senza TMDB: la durata letta dal player all'ultima visione
        try:
            return float(get_local_resume(key).get('total') or 0)
        except (TypeError, ValueError):
            return 0
    ID = info.get('tmdb_id')
    if duration > 0 or not ID:
        return duration

    try:
        # letta dal player all'ultima visione, con il database locale: nessuna richiesta a TMDB
        duration = float(get_local_resume(chiave_visto(item)).get('total') or 0)
    except (TypeError, ValueError):
        duration = 0
    if duration > 0:
        return duration

    movie = info.get('mediatype') == 'movie'
    key = (ID, None if movie else info.get('season'), None if movie else info.get('episode'))
    if key not in _durations:
        minutes = 0
        try:
            from core import tmdb
            if movie:
                minutes = tmdb.Tmdb(id_Tmdb=ID, search_type='movie').result.get('runtime')
            elif info.get('episode'):
                season = tmdb.Tmdb(id_Tmdb=ID, search_type='tv').get_season(info.get('season')) or {}
                for e in season.get('episodes') or []:
                    if int(e.get('episode_number') or 0) == int(info['episode']):
                        minutes = e.get('runtime')
                        break
            _durations[key] = float(minutes or 0) * 60
        except Exception:
            import traceback
            logger.error(traceback.format_exc())
            _durations[key] = 0
    return _durations[key]


def resume_status_icons():
    # "Senza database locale" (impostazione resume_store) e' come la stable: il punto si salva e si chiede se riprendere,
    # ma negli elenchi non c'e' nessuna icona
    from core import trakt_tools
    return trakt_tools.status_icons()


def set_show_progress(listitem, item):
    """
    Serie e stagioni in corso: con questi dati Kodi mostra l'icona da finire, come nella videoteca.
    """
    info = item.infoLabels or {}
    if item.channel == 'videolibrary' or item.action in ['add_serie_to_library', 'aggiungi_serie']:
        return

    def local_points():
        from core import db
        try:
            points = db['viewed'].get(info.get('tmdb_id'), {})
            return [p for p in points if float(points[p] or 0) > 30] if type(points) == dict else []
        except Exception:
            return []

    from core import trakt_tools
    progress = trakt_tools.show_progress(info, local_points)
    if progress:
        for name, value in zip(('watchedepisodes', 'inprogressepisodes', 'totalepisodes'), progress):
            listitem.setProperty(name, str(value))


def punto_film(item):
    # secondi del punto di ripresa. Un titolo degli elenchi anime (film, "Ultimi Episodi") puo avere un id TMDB che, aperta
    # la pagina, non risulta sicuro: se con quell'id non c'e niente vale il punto salvato con l'indirizzo del sito (resume_id)
    from core import db
    punto = float(get_played_time(item) or 0)
    if punto <= 30 and _ha_copia(item):
        info = item.infoLabels
        salvato = db['viewed'].get(info.get('tmdb_id'))
        if info.get('episode'):
            salvato = salvato.get(chiave_episodio(item, info.get('season', 0), info['episode'])) if isinstance(salvato, dict) else None
        if salvato is None:
            punto = float(get_local_resume(str(item.resume_id)).get('time') or 0)
    return punto


def set_film_progress(listitem, item):
    """
    Film che negli elenchi e' una cartella (canali anime: si apre prima la pagina). Per le cartelle Kodi non guarda il
    punto di ripresa ma questi numeri, gli stessi delle serie in corso.
    """
    try:
        if item.infoLabels.get('playcount') or punto_film(item) <= 30:
            return
    except (TypeError, ValueError):
        return
    for name, value in (('watchedepisodes', '0'), ('inprogressepisodes', '1'), ('totalepisodes', '1')):
        listitem.setProperty(name, value)


def set_resume_point(listitem, item):
    """
    Passa a Kodi il punto di ripresa. Serve anche la durata: senza, Kodi non considera il video iniziato
    e non mostra l'icona da finire. La durata e' quella dei dati del titolo, puo' differire dal video reale.
    """
    try:
        played_time = punto_film(item)
    except (TypeError, ValueError):
        return
    if played_time <= 30:                                    # stessa soglia di resume_playback
        return
    duration = get_duration(item)
    if duration <= 0:                                        # durata sconosciuta: ne basta una indicativa per l'icona
        duration = 4800 if item.infoLabels.get('mediatype') == 'movie' else 1200
    listitem.setProperty('ResumeTime', str(played_time))
    listitem.setProperty('TotalTime', str(max(duration, played_time + 60)))


def set_played_time(item):
    logger.debug()
    from core import db

    played_time = item.played_time

    key = local_resume_key(item)
    # film e "Ultimi Episodi" degli elenchi anime: l'id TMDB puo arrivare solo aprendo la pagina, quindi il punto si salva
    # anche con l'indirizzo del sito, l'unico che l'elenco conosce
    copia = not key and _ha_copia(item)
    if key or copia:
        key = key or str(item.resume_id)
        # tabella a parte: viewed e viewed_time sono per id TMDB e li usa anche la sincronizzazione con Trakt
        try:
            entry = get_local_resume(key)
            entry['time'] = float(played_time or 0)
            if item.total_time:
                entry['total'] = float(item.total_time)
            if item.playcount:
                entry['watched'] = 1                         # resta visto anche se lo si riguarda a meta
            if copia:
                entry['copia'] = 1                           # gia contato in viewed
            entry['date'] = time.time()
            db['resume_local'][key] = entry
        except Exception:
            import traceback
            logger.error(traceback.format_exc())
        if not copia:
            db.close()
            return

    if not item.infoLabels:
        return

    ID = item.infoLabels.get('tmdb_id', '')
    if not ID:
        return

    s = item.infoLabels.get('season', 0)
    e = item.infoLabels.get('episode')

    from core import trakt_tools
    visto = chiave_visto(item) if trakt_tools.resume_mode() == 1 else ''
    if visto and (item.playcount or item.total_time):
        try:
            entry = get_local_resume(visto)
            if item.total_time:
                entry['total'] = float(item.total_time)      # durata vera: l'icona da finire non la chiede a TMDB
            if item.playcount:
                entry['watched'] = 1
            entry['date'] = time.time()
            db['resume_local'][visto] = entry
        except Exception:
            import traceback
            logger.error(traceback.format_exc())

    try:
        if e:
            # film e serie possono avere lo stesso id TMDB: al posto degli episodi puo esserci il punto di un film
            newDict = db['viewed'].get(ID, {})
            if not isinstance(newDict, dict):
                newDict = {}
            newDict[chiave_episodio(item, s, e)] = played_time
            db['viewed'][ID] = newDict
            times = db['viewed_time'].get(ID, {})
            if not isinstance(times, dict):
                times = {}
            times[chiave_episodio(item, s, e)] = time.time()
            db['viewed_time'][ID] = times
        else:
            db['viewed'][ID] = played_time
            db['viewed_time'][ID] = time.time()
    except:
        import traceback
        logger.error(traceback.format_exc())
        del db['viewed'][ID]
    db.close()

def prevent_busy():
    xbmc.executebuiltin('Dialog.Close(all,true)')


def fakeVideo(sleep = False):
    if len(sys.argv) > 1:
        mediaurl = os.path.join(config.get_runtime_path(), "resources", "fakevideo.mp4")
        xbmcplugin.setResolvedUrl(int(sys.argv[1]), True, xbmcgui.ListItem(path=mediaurl))
        while not is_playing():
            xbmc.sleep(200)
        xbmc.Player().stop()


def channelImport(channelId):
    from core import filetools
    ch = ''
    path = filetools.join(config.get_runtime_path(), '{}', channelId + ".py")
    if filetools.exists(path.format('channels')): ch = 'channels.{}'.format(channelId)
    elif filetools.exists(path.format('specials')): ch = 'specials.{}'.format(channelId)
    elif filetools.exists(path.format('platformcode')): ch = 'platformcode.{}'.format(channelId)
    elif filetools.exists(path.format('core')): ch = 'core.{}'.format(channelId)
    if ch:
        channel = __import__(ch, None, None, [ch])
    else:
        logger.info('Channel {} not Exist'.format(channelId))
        channel = None
    return channel

def serverWindow(item, itemlist, runDirectly=True):
    from core import db
    LEFT = 1
    RIGHT = 2
    UP = 3
    DOWN = 4
    ENTER = 7
    EXIT = 10
    BACKSPACE = 92

    CONTEXT = 117

    class ServerWindow(xbmcgui.WindowXMLDialog):
        def start(self, item, itemlist):
            prevent_busy()
            self.itemlist = itemlist
            self.item = item
            self.servers = []
            items = []
            self.selection = -1
            self.actions = {}
            for videoitem in self.itemlist:
                videoitem.thumbnail = config.get_online_server_thumb(videoitem.server)
                quality = ' [' + videoitem.quality + ']' if videoitem.quality else ''
                info = ' [' + videoitem.extraInfo + ']' if videoitem.extraInfo else ''
                if videoitem.server:
                    color = scrapertools.find_single_match(videoitem.alive, r'(FF[^\]]+)')
                    it = xbmcgui.ListItem('{}{}{}'.format(videoitem.serverName, quality, info))

                    # format Title
                    if videoitem.contentSeason and videoitem.contentEpisodeNumber:
                        title = '{}x{:02d}. {}'.format(videoitem.contentSeason, videoitem.contentEpisodeNumber, videoitem.contentTitle)
                    elif videoitem.contentEpisodeNumber:
                        title = '{:02d}. {}'.format(videoitem.contentEpisodeNumber, videoitem.contentTitle)
                    else:
                        title = videoitem.title

                    it.setProperties({'name': title, 'channel': videoitem.ch_name, 'color': color if color else 'FF0082C2'})
                    it.setArt({'poster':videoitem.contentThumbnail, 'thumb':videoitem.thumbnail, 'fanart':videoitem.contentFanart})
                    self.servers.append(it)
                    items.append(videoitem)
                else:
                    it = xbmcgui.ListItem(videoitem.title)
                    if 'library' in videoitem.action:
                        self.actions['videolibrary'] = videoitem
                    if 'download' in videoitem.action:
                        self.actions['download'] = videoitem

            self.itemlist = items
            self.doModal()
            return self.selection

        def onInit(self):
            self.SERVERS = self.getControl(100)
            self.VIDEOLIBRARY = self.getControl(103)
            self.DOWNLOAD = self.getControl(104)
            if 'videolibrary' not in self.actions.keys():
                self.VIDEOLIBRARY.setVisible(False)
            if 'download' not in self.actions.keys():
                self.DOWNLOAD.setVisible(False)
            self.SERVERS.reset()
            self.SERVERS.addItems(self.servers)
            self.setFocusId(100)
            # from core.support import dbg;dbg()

        # def onFocus(self, control):
        #     if is_playing() and db['controls'].get('reopen', False):
        #         self.close()
        #         serverWindow(self.item, self.itemlist)

        def onAction(self, action):
            action = action.getId()
            focus = self.getFocusId()
            if action in [UP, DOWN, LEFT, RIGHT] and focus not in [100, 101, 102, 103, 104]:
                self.setFocusId(100)
            elif action in [EXIT, BACKSPACE]:
                self.close()
            if action in [CONTEXT]:
                context(self)

        def onClick(self, control):
            if control == 100:
                self.selection = self.itemlist[self.SERVERS.getSelectedPosition()].clone(window=True)
                self.close()
            elif control in [101]:
                self.close()
            elif control in [102]:
                context(self)
            elif control in [103]:
                self.run(self.actions['videolibrary'])
            elif control in [104]:
                self.run(self.actions['download'])

        def run(self, action):
            from platformcode.launcher import run
            run(action)

    class ServerSkinWindow(xbmcgui.WindowXMLDialog):
        def start(self, item, itemlist):
            prevent_busy()
            self.item = item
            self.itemlist = itemlist
            self.selection = -1
            self.actions = []
            self.doModal()
            return self.selection

        def onInit(self):
            try:
                self.SERVERS = self.getControl(6)
                self.exit = self.getControl(5)
                self.exit.setNavigation(self.exit, self.exit, self.SERVERS, self.SERVERS)
            except:
                pass

            try: self.getControl(7).setVisible(False)
            except: pass
            try: self.getControl(8).setVisible(False)
            except: pass

            self.exit.setLabel(config.get_localized_string(60396))

            for item in itemlist:
                if item.server: break
            if item.contentSeason and item.contentEpisodeNumber:
                title = '{}x{:02d}. {}'.format(item.contentSeason, item.contentEpisodeNumber, item.contentTitle)
            elif item.contentEpisodeNumber:
                title = '{:02d}. {}'.format(item.contentEpisodeNumber, item.contentTitle)
            else:
                title = item.fulltitle

            self.getControl(1).setLabel(title)

            items = []

            from core.support import typo
            for videoitem in self.itemlist:
                if videoitem.server:
                    logger.debug(videoitem)
                    videoitem.thumbnail = config.get_online_server_thumb(videoitem.server)
                    quality = ' [' + videoitem.quality + ']' if videoitem.quality else ''
                    color = scrapertools.find_single_match(videoitem.alive, r'(FF[^\]]+)')
                    color = typo(' •', 'bold color 0x{}'.format(color)) if color else ''
                    info = ' [' + videoitem.extraInfo + ']' if videoitem.extraInfo else ''
                    title = '{}{}{}{}'.format(videoitem.serverName, quality, info, color)
                else:
                    title = videoitem.title
                it = xbmcgui.ListItem(title)
                if videoitem.ch_name:
                    it.setLabel2(videoitem.ch_name)
                elif not videoitem.action:
                    it.setLabel2(videoitem.plot)
                else:
                    it.setLabel2(videoitem.fulltitle)
                it.setArt({'thumb': videoitem.thumbnail})

                items.append(it)
            self.SERVERS.reset()
            self.SERVERS.addItems(items)
            self.setFocus(self.SERVERS)

        # def onFocus(self, control):
        #     if is_playing() and db['controls'].get('reopen', False):
        #         self.close()
        #         serverWindow(self.item, self.itemlist)

        def onAction(self, action):
            action = action.getId()
            if action in [CONTEXT]:
                context(self)
            if action in [EXIT, BACKSPACE]:
                self.close()

        def onClick(self, control):
            if control == 6:
                self.selection = self.itemlist[self.SERVERS.getSelectedPosition()]
                if not self.selection.action:
                    it = self.selection
                    self.selection = -1
                    dialog_textviewer(it.title, it.plot)
                else:
                    self.close()
            if control == 5:
                self.close()
            elif control == 7:
                from platformcode.launcher import run
                run(self.actions[1])
            elif control == 8:
                from platformcode.launcher import run
                run(self.actions[0])


    def context(self):
        pos = self.SERVERS.getSelectedPosition()
        parent = self.item
        item = self.itemlist[pos]
        if not item.server:
            return
        commands = set_context_commands(item, item.tourl(), parent)
        context = [c[0] for c in commands]
        context_commands = [c[1].replace('Container.Refresh', 'RunPlugin').replace('Container.Update', 'RunPlugin') for c in commands]
        index = xbmcgui.Dialog().contextmenu(context)
        if index > 0: xbmc.executebuiltin(context_commands[index])


    if itemlist:
        db['player']['itemlist'] = itemlist
        db.close()

        if (config.get_setting('autoplay') or item.auto_next) and not item.disableAutoplay:
            # auto_next (vedi next_episode.py): il passaggio all'episodio successivo e' automatico, niente finestra dei server
            from core import autoplay
            autoplay.start(itemlist, item.clone(autoplay=True) if item.auto_next else item)
        else:
            if config.get_setting('window_type') == 0:
                selection = ServerSkinWindow("DialogSelect.xml", config.get_runtime_path()).start(item, itemlist)
            else:
                selection = ServerWindow('Servers.xml', config.get_runtime_path()).start(item, itemlist)
            if selection != -1 and runDirectly:
                from platformcode.launcher import run
                run(selection)
            else:
                return selection
