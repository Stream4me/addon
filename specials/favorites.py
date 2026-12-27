# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Elenco dei video preferiti
# ------------------------------------------------------------

import os, time

import xbmc

from core import filetools, jsontools, scrapertools
from core.item import Item
from platformcode import config, logger, platformtools

try:
    # Percorso del file favourites.xml
    if config.is_xbmc():
        FAVOURITES_PATH = xbmc.translatePath("special://profile/favourites.xml")
    else:
        FAVOURITES_PATH = os.path.join(config.get_data_path(), "favourites.xml")
except:
    import traceback

    logger.error(traceback.format_exc())


PLUGIN_URL = "plugin://plugin.video.%s/?" % config.PLUGIN_NAME


# Kodi tiene i preferiti in memoria: quello che si scrive in favourites.xml mentre è aperto non viene visto e si perde alla prima modifica.
# Per questo si leggono e si modificano chiedendolo a Kodi
def kodi_rpc(method, params):
    answer = jsontools.load(xbmc.executeJSONRPC(jsontools.dump({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})))
    if 'error' in answer: logger.error('%s: %s' % (method, answer['error']))
    return answer.get('result')


def kodi_favourites():
    result = kodi_rpc('Favourites.GetFavourites', {'properties': ['window', 'windowparameter', 'path', 'thumbnail']}) or {}
    return result.get('favourites') or []


def favourite_url(fav):
    return fav.get('windowparameter') or fav.get('path') or ''


# Kodi ha un solo comando: aggiunge il preferito, oppure lo toglie se esiste già
def toggle_favourite(fav):
    params = dict((k, fav[k]) for k in ('title', 'type', 'thumbnail', 'window', 'windowparameter', 'path') if fav.get(k))
    return kodi_rpc('Favourites.AddFavourite', params) == 'OK'


def find_favourite(title):
    for fav in kodi_favourites():
        if fav['title'] == title and favourite_url(fav).startswith(PLUGIN_URL):
            return fav


def mainlist(item):
    logger.debug()
    itemlist = []

    for fav in kodi_favourites():
        name, thumb, url = fav['title'], fav.get('thumbnail', ''), favourite_url(fav)
        if url.startswith(PLUGIN_URL):
            item = Item().fromurl(url[len(PLUGIN_URL):])
            item.title = name
            item.thumbnail = thumb
            item.isFavourite = True

            if type(item.context) == str:
                item.context = item.context.split("|")
            elif type(item.context) != list:
                item.context = []

            item.context.extend([{"title": config.get_localized_string(30154),  # Rimuovi dai preferiti
                                  "action": "delFavourite",
                                  "channel": "favorites",
                                  "from_title": item.title},
                                 {"title": config.get_localized_string(70278), # Rinomina
                                  "action": "renameFavourite",
                                  "channel": "favorites",
                                  "from_title": item.title}
                                 ])
            # logger.debug(item.tostring('\n'))
            itemlist.append(item)

    return itemlist


def read_favourites():
    favourites_list = []
    if filetools.exists(FAVOURITES_PATH):
        data = filetools.read(FAVOURITES_PATH)

        matches = scrapertools.find_multiple_matches(data, "<favourite([^<]*)</favourite>")
        for match in matches:
            name = scrapertools.find_single_match(match, 'name="([^"]*)')
            thumb = scrapertools.find_single_match(match, 'thumb="([^"]*)')
            data = scrapertools.find_single_match(match, '[^>]*>([^<]*)')
            favourites_list.append((name, thumb, data))

    return favourites_list


def save_favourites(favourites_list):
    raw = '<favourites>' + chr(10)
    for name, thumb, data in favourites_list:
        raw += '    <favourite name="%s" thumb="%s">%s</favourite>' % (name, thumb, data) + chr(10)
    raw += '</favourites>' + chr(10)

    return filetools.write(FAVOURITES_PATH, raw)


def addFavourite(item):
    logger.debug()
    # logger.debug(item.tostring('\n'))

    # Se si arriva dal menu contestuale, vanno recuperati i parametri action e channel
    if item.from_action:
        item.__dict__["action"] = item.__dict__.pop("from_action")
    if item.from_channel:
        item.__dict__["channel"] = item.__dict__.pop("from_channel")

    titulo = item.title.replace('"', "'")
    fav = {'title': titulo, 'type': 'window', 'thumbnail': item.thumbnail, 'window': 'videos', 'windowparameter': PLUGIN_URL + item.tourl()}

    if any(favourite_url(f) == fav['windowparameter'] for f in kodi_favourites()) or toggle_favourite(fav):
        platformtools.dialog_ok(config.get_localized_string(30102), titulo + '\n' + config.get_localized_string(30108))  # aggiunto ai preferiti


def delFavourite(item):
    logger.debug()
    # logger.debug(item.tostring('\n'))

    if item.from_title:
        item.title = item.from_title

    fav = find_favourite(item.title)
    if fav and toggle_favourite(fav):
        platformtools.dialog_ok(config.get_localized_string(30102), item.title + '\n' + config.get_localized_string(30105).lower())  # rimosso dai preferiti
        platformtools.itemlist_refresh()


def renameFavourite(item):
    logger.debug()
    # logger.debug(item.tostring('\n'))

    fav = find_favourite(item.from_title)
    if fav:
        # apre la tastiera
        new_title = platformtools.dialog_input(item.from_title, item.title)
        if new_title and new_title != fav['title'] and toggle_favourite(fav):
            toggle_favourite(dict(fav, title=new_title))
            platformtools.dialog_ok(config.get_localized_string(30102), item.from_title + '\n' + config.get_localized_string(60086) + '\n' + new_title)  # rinominato
            platformtools.itemlist_refresh()


##################################################
# Funzioni per convertire i vecchi preferiti (.txt)
def readbookmark(filepath):
    logger.debug()
    try:
        import urllib.parse as urllib
    except ImportError:
        import urllib

    bookmarkfile = filetools.file_open(filepath)

    lines = bookmarkfile.readlines()

    try:
        titulo = urllib.unquote_plus(lines[0].strip())
    except:
        titulo = lines[0].strip()

    try:
        url = urllib.unquote_plus(lines[1].strip())
    except:
        url = lines[1].strip()

    try:
        thumbnail = urllib.unquote_plus(lines[2].strip())
    except:
        thumbnail = lines[2].strip()

    try:
        server = urllib.unquote_plus(lines[3].strip())
    except:
        server = lines[3].strip()

    try:
        plot = urllib.unquote_plus(lines[4].strip())
    except:
        plot = lines[4].strip()

    # Aggiunti i campi contentTitle e channel
    if len(lines) >= 6:
        try:
            contentTitle = urllib.unquote_plus(lines[5].strip())
        except:
            contentTitle = lines[5].strip()
    else:
        contentTitle = titulo

    if len(lines) >= 7:
        try:
            canal = urllib.unquote_plus(lines[6].strip())
        except:
            canal = lines[6].strip()
    else:
        canal = ""

    bookmarkfile.close()

    return canal, titulo, thumbnail, plot, server, url, contentTitle


def check_bookmark(readpath):
    # Crea un elenco con i preferiti trovati
    itemlist = []

    if readpath.startswith("special://") and config.is_xbmc():
        import xbmc
        readpath = xbmc.translatePath(readpath)

    for fichero in sorted(filetools.listdir(readpath)):
        # Vecchi file (".txt")
        if fichero.endswith(".txt"):
            # Attesa di 0,1 secondi tra un file e l'altro, per non sovrapporre i nomi dei file
            time.sleep(0.1)

            # Ricava l'item dal file .txt
            canal, titulo, thumbnail, plot, server, url, contentTitle = readbookmark(filetools.join(readpath, fichero))
            if canal == "":
                canal = "favorites"
            item = Item(channel=canal, action="play", url=url, server=server, title=contentTitle, thumbnail=thumbnail,
                        plot=plot, fanart=thumbnail, contentTitle=contentTitle, folder=False)

            filetools.rename(filetools.join(readpath, fichero), fichero[:-4] + ".old")
            itemlist.append(item)

    # Se ci sono preferiti da salvare
    if itemlist:
        favourites_list = read_favourites()
        for item in itemlist:
            data = "ActivateWindow(10025,&quot;plugin://plugin.video.s4me/?" + item.tourl() + "&quot;,return)"
            favourites_list.append((item.title, item.thumbnail, data))
        if save_favourites(favourites_list):
            logger.debug("Correct txt to xml conversion")


# Serve solo a chi arriva da versioni precedenti: "bookmarkpath" non esiste più
try:
    if config.get_setting("bookmarkpath") != "":
        check_bookmark(config.get_setting("bookmarkpath"))
    else:
        logger.debug("No path to old version favorites")
except:
    pass
