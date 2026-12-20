# -*- coding: utf-8 -*-
# Voce "Elimina lista" sulle cartelle che le liste di TMDB creano nella libreria di Kodi: la saga (Film) o il tag
# (Serie TV). Come "Elimina serie TV" la esegue il canale videolibrary
import xbmc
from core.item import Item
from platformcode import config

TYPES = ('set', 'tag')


def get_menu_items():
    if xbmc.getInfoLabel('ListItem.DBTYPE') not in TYPES or not config.get_setting('videolibrary_kodi'):
        return []
    return [(config.get_localized_string(707540), execute)]


def execute():
    item = Item(channel='videolibrary', action='delete_list', dbtype=xbmc.getInfoLabel('ListItem.DBTYPE'),
                dbid=xbmc.getInfoLabel('ListItem.DBID'), contentTitle=xbmc.getInfoLabel('ListItem.Label'))
    xbmc.executebuiltin('RunPlugin(plugin://plugin.video.s4me/?%s)' % item.tourl())
