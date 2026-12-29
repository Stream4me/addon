# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per Nyaa, torrent di anime
# ------------------------------------------------------------
# I nomi dei torrent si leggono come in The Pirate Bay

import re
import sys
import time

if sys.version_info[0] >= 3:
    from concurrent import futures
else:
    from concurrent_py2 import futures

from channels import thepiratebay
from core import httptools, scrapertools, support, tmdb
from lib.fuzzy_match import algorithims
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

_FILM = re.compile(r'(?<![a-z])(?:movie|film)(?![a-z])', re.I)
# [Gruppo] Titolo - Movie [1080p]
_SOLO_FILM = re.compile(r'\s-\s(?:the\s)?movie\s*(?=[\[(]|$)', re.I)
# solo i titoli di animazione: la categoria del sito e' Anime
ANIMAZIONE = {'genre_ids': '16'}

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
        it.peso = torrent['size']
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
        film = (thepiratebay._ANNO.search(nome) or _SOLO_FILM.search(nome)) and not thepiratebay._titolo(nome)[5]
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


def _somiglianza(tipo, titolo, anno=''):
    # quanto il titolo e' uguale a quello dell'anime trovato su TMDB, da 0 a 1
    trovato = tmdb.Tmdb(searched_text=titolo, search_type=tipo, filtro=ANIMAZIONE, year=anno).result
    data = trovato.get('first_air_date') or trovato.get('release_date') or ''
    if 16 not in (trovato.get('genre_ids') or []) or (anno and data[:4] != anno):
        return 0
    nome = 'name' if tipo == 'tv' else 'title'
    return max(algorithims.trigram(titolo.lower(), (trovato.get(k) or '').lower()) for k in (nome, 'original_' + nome))


def _film_o_serie(it):
    # Frieren (2023), Dandadan (2024): con il solo anno puo essere anche una serie, vale il titolo piu simile
    film, serie = [_somiglianza(tipo, it.contentTitle, str(it.infoLabels['year'])) for tipo in ('movie', 'tv')]
    if serie > film or (serie and serie == film and it.peso > 20 * 1024 ** 3):
        it.contentType = 'tvshow'
        it.contentSerieName = it.fulltitle
    elif not film and _somiglianza('movie', it.contentTitle) > 0.8:
        # su TMDB il film ha un altro anno
        it.infoLabels['year'] = ''


def _altro_nome(it):
    # [Gruppo] Titolo - S01 (1080p) | altro titolo | ...
    for nome in it.nome_torrent.split('|')[1:3]:
        nome = re.sub(r'\s*[\[(].*', '', nome).strip()
        if len(nome) < 4 or thepiratebay._EPISODI.search(nome): continue
        for tipo in ('movie', 'tv') if it.contentType == 'movie' else ('tv',):
            if _somiglianza(tipo, nome) > 0.8:
                prova = it.clone(fulltitle=nome)
                if tipo == 'movie': prova.contentTitle = nome
                else: prova.contentSerieName = nome
                if tipo == 'tv' and it.contentType == 'movie': prova.contentType = 'tvshow'
                return it, prova


def _tmdb(itemlist):
    for it in itemlist: it.infoLabels['filtro'] = ANIMAZIONE
    dubbi = [it for it in itemlist if it.contentType == 'movie' and it.infoLabels.get('year') and not _FILM.search(it.nome_torrent)]
    with futures.ThreadPoolExecutor(max_workers=5) as executor:
        list(executor.map(_film_o_serie, dubbi))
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
    thepiratebay._riprova(itemlist)

    senza = [it for it in itemlist if not it.infoLabels.get('tmdb_id') and '|' in it.nome_torrent]
    if senza:
        with futures.ThreadPoolExecutor(max_workers=5) as executor:
            prove = [p for p in executor.map(_altro_nome, senza) if p]
        if prove: tmdb.set_infoLabels_itemlist([p[1] for p in prove], seekTmdb=True)
        for it, prova in prove:
            if prova.infoLabels.get('tmdb_id'):
                it.contentType = prova.contentType
                it.infoLabels = prova.infoLabels
                it.thumbnail = prova.thumbnail
                it.fanart = prova.fanart

    for it in itemlist:
        thepiratebay._locandina(it)
        if 'filtro' in it.infoLabels: del it.infoLabels['filtro']
        # il nome completo del torrent resta leggibile nella trama
        it.plot = it.nome_torrent + ('\n\n' + it.plot if it.plot else '')


def findvideos(item):
    return support.server(item, item.url)
