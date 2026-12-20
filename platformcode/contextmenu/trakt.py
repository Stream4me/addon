# -*- coding: utf-8 -*-
# Voce "Opzioni Trakt S4Me" nel menu contestuale della libreria nativa di Kodi, come fa script.trakt
import xbmc
from platformcode import config

TYPES = ('movie', 'tvshow', 'season', 'episode')


def get_menu_items():
    if not config.get_setting('trakt_sync'):
        return []
    if xbmc.getInfoLabel('ListItem.DBTYPE') not in TYPES or not xbmc.getInfoLabel('ListItem.DBID').isdigit():
        return []
    return [('Opzioni Trakt S4Me', execute)]


def execute():
    from core import trakt_extra
    trakt_extra.menu_kodi(xbmc.getInfoLabel('ListItem.DBTYPE'), xbmc.getInfoLabel('ListItem.DBID'))
