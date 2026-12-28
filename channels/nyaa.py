# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per Nyaa, torrent di anime
# ------------------------------------------------------------
# I nomi dei torrent si leggono come in The Pirate Bay

import re
import sys
import time

from channels import thepiratebay
from core import httptools, scrapertools, support, tmdb
from platformcode import config, logger, platformtools

host = 'https://nyaa.si'

# nella ricerca del sito "|" vuol dire oppure, "-" esclude
ITALIANO = '(ita|italian)'
AUDIO = 'ita -"multiple subtitle" -"multi-subs" -"sub ita" -subita -"subs ita"'

# il sito non ha categorie per qualita: si cercano le parole nel nome
QUALITA = {'4k': '(2160p|4k|uhd)', 'bluray': '(bluray|bdrip|bdmux|bd)', 'webdl': '(web-dl|webrip|web)', 'remux': 'remux'}

# in giapponese "ita" e' una parola comune (Natte Ita): vale come lingua solo se maiuscola, tra parentesi accanto a un'altra lingua o dopo "sub"
_ITA_MAIUSCOLO = re.compile(r'(?<![A-Za-z])ITA(?![A-Za-z])')
_ITA_SICURO = re.compile(r'(?<![a-z])italian[oa]?(?![a-z])|sub[a-z]*[\s._-]*ita(?![a-z])|(?<![a-z])(?:eng|jap|jpn|jp|spa|fra|ger)[\s._/+-]+ita(?![a-z])|(?<![a-z])ita[\s._/+-]+(?:eng|jap|jpn|jp|sub|ac3|aac|flac)|\[[^\]]*(?<![a-z])ita(?![a-z])[^\]]*\]|\([^)]*(?<![a-z])ita(?![a-z])[^)]*\)', re.I)
# ...ni Kawaii Ko ga Ita node: tra due parole minuscole e' giapponese
_ITA_GIAPPONESE = re.compile(r'(?<=[a-z] )(?<!ub )(?<!ubs )[Ii]ta(?=\s+(?!eng|jap|jpn|sub|by|e\b|ac3|aac|multi)[a-z])')

_RIGA = re.compile(r'<tr class="\w+">(.*?)</tr>', re.S)
_NOME = re.compile(r'<a href="/view/\d+" title="([^"]+)"')
_MAGNET = re.compile(r'href="(magnet:\?xt=urn:btih:([^&"]+)[^"]*)"')
_PESO = re.compile(r'<td class="text-center">([\d.]+) (Bytes|KiB|MiB|GiB|TiB)</td>')
_SEEDS = re.compile(r'data-timestamp="(\d+)".*?<td class="text-center">(\d+)</td>', re.S)
_UNITA = {'Bytes': 1, 'KiB': 1024, 'MiB': 1024 ** 2, 'GiB': 1024 ** 3, 'TiB': 1024 ** 4}


@support.menu
def mainlist(item):
    anime = ['', ('Aggiunti di recente', ['', 'peliculas', 'recenti']),
             ('ITA', ['', 'peliculas', 'audio']),
             ('SUB-ITA', ['', 'peliculas', 'sub']),
             ('4K', ['', 'peliculas', '4k']),
             ('BluRay', ['', 'peliculas', 'bluray']),
             ('WEB-DL', ['', 'peliculas', 'webdl']),
             ('Remux', ['', 'peliculas', 'remux'])]
    search = ''
    return locals()


def search(item, text):
    logger.info('text=' + text)
    item.args = 'search'
    item.search = text
    try:
        return peliculas(item)
    except:
        for line in sys.exc_info():
            logger.error(line)
        return []


def peliculas(item):
    page = item.page or 1
    solo_ita = config.get_setting('soloIta', channel=item.channel, default=True) and not item.tutte_le_lingue
    lingua = 'ITA' if item.args == 'audio' else 'Sub-ITA' if item.args == 'sub' else ''
    if lingua: solo_ita = True

    testo = [item.search.replace("'", ' ')] if item.args == 'search' else []
    if str(item.args) in QUALITA: testo.append(QUALITA[item.args])
    if item.args == 'audio': testo.append(AUDIO)
    elif item.args == 'sub': testo.append('sub ita')
    elif solo_ita: testo.append(ITALIANO)

    # c=1_0: solo la categoria Anime
    params = [('f', 0), ('c', '1_0'), ('q', ' '.join(testo)), ('s', 'id' if item.args == 'recenti' else 'seeders'), ('o', 'desc'), ('p', page)]
    data = _pagina(host + '/?' + support.urlencode(params))
    if not data:
        return []

    itemlist = []
    for torrent, magnet in _torrents(data):
        lang = _lingua(torrent['name'])
        if (solo_ita and not lang) or (lingua and lang != lingua):
            continue
        it = thepiratebay._elemento(item, torrent, lang)
        it.url = magnet
        itemlist.append(it)

    _tmdb(itemlist)

    if re.search(r'<li class="next">\s*<a href', data):
        support.nextPage(itemlist, item, function_or_level='peliculas').page = page + 1

    if not itemlist and solo_ita and item.args == 'search' and not support.stackCheck(['get_channel_results']):
        itemlist.append(item.clone(title=support.typo(config.get_localized_string(60432) % ('ITA', ''), 'bold'), action='peliculas', tutte_le_lingue=True))

    return itemlist


def _pagina(url):
    # con troppe richieste vicine il sito risponde con un errore: si riprova una volta, poi si avvisa
    for tentativo in range(2):
        if tentativo: time.sleep(1.5)
        risposta = httptools.downloadpage(url)
        if risposta.code == 200:
            return risposta.data
    codice = risposta.code if isinstance(risposta.code, int) else 'errore di rete'
    logger.error('Nyaa, risposta non valida: %s' % codice)
    if not support.stackCheck(['get_channel_results']):
        platformtools.dialog_notification('Nyaa', 'Il sito non risponde (%s)' % codice, time=6000)
    return ''


def _torrents(data):
    for riga in _RIGA.findall(data):
        nome, magnet, peso, seeds = _NOME.search(riga), _MAGNET.search(riga), _PESO.search(riga), _SEEDS.search(riga)
        if not nome or not magnet:
            continue
        nome = scrapertools.decodeHtmlentities(nome.group(1))
        # con l'anno e senza episodi di solito e' un film
        film = thepiratebay._ANNO.search(nome) and not thepiratebay._titolo(nome)[5]
        yield {'name': nome,
               'info_hash': magnet.group(2).lower(),
               'seeders': seeds.group(2) if seeds else 0,
               'added': seeds.group(1) if seeds else 0,
               'size': int(float(peso.group(1)) * _UNITA[peso.group(2)]) if peso else 0,
               'category': thepiratebay.FILM[0] if film else thepiratebay.SERIE[0]}, magnet.group(1).replace('&amp;', '&')


def _lingua(nome):
    nome = _ITA_GIAPPONESE.sub('', nome)
    if not _ITA_MAIUSCOLO.search(nome) and not _ITA_SICURO.search(nome):
        return ''
    return thepiratebay._lingua(nome)


def _tmdb(itemlist):
    tmdb.set_infoLabels_itemlist(itemlist, seekTmdb=True)
    # dal nome non si capisce sempre se e' un film o una serie: chi non si trova si cerca nell'altro modo
    altri = [it for it in itemlist if not it.infoLabels.get('tmdb_id') and it.contentType in ['movie', 'tvshow']]
    prima = [(it.contentType, it.contentTitle, it.contentSerieName) for it in altri]
    for it in altri:
        titolo = it.fulltitle
        if it.contentType == 'movie':
            it.contentType = 'tvshow'
            it.contentSerieName = titolo
        else:
            it.contentType = 'movie'
            it.contentTitle = titolo
    if altri: tmdb.set_infoLabels_itemlist(altri, seekTmdb=True)
    for it, (tipo, titolo, serie) in zip(altri, prima):
        if not it.infoLabels.get('tmdb_id'):
            it.contentType = tipo
            if tipo == 'movie': it.contentTitle = titolo
            else: it.contentSerieName = serie

    for it in itemlist:
        # platformtools passa poster_path a Kodi come 'path': per episodi e stagioni sarebbe l'immagine al posto del torrent
        if it.infoLabels.get('poster_path'): del it.infoLabels['poster_path']
        # il nome completo del torrent resta leggibile nella trama
        it.plot = it.nome_torrent + ('\n\n' + it.plot if it.plot else '')


def findvideos(item):
    return support.server(item, item.url)
