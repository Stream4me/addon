# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per Bitsearch
# ------------------------------------------------------------
# Il sito si legge dalla sua API (https://bitsearch.eu/api), che risponde in JSON.
# Limiti dell'API: 200 richieste al giorno per connessione, 1000 con la chiave personale messa in Configurazione canale.
# I seed dell'API sono vecchi e gonfiati: quelli veri si chiedono ai tracker
# I nomi dei torrent si leggono come in The Pirate Bay

import binascii
import random
import re
import socket
import struct
import sys

if sys.version_info[0] >= 3:
    from concurrent import futures
else:
    from concurrent_py2 import futures

from channels import thepiratebay
from core import httptools, jsontools, support, tmdb
from platformcode import config, logger, platformtools

host = 'https://bitsearch.eu'

# categorie dell'API. I torrent nuovi restano per settimane in "Altro - Video"
ALTRO, FILM, SERIE, ANIME = 1, 2, 3, 4
ALTRO_VIDEO = 2
# qualita dei film: sottocategoria dell'API e parola da cercare quando si vogliono tutte le lingue (l'API ne vuole almeno una)
QUALITA = {'4k': (2, '2160p'), 'bluray': (3, '1080p'), 'webdl': (4, '1080p'), 'dvd': (5, 'dvdrip'), 'remux': (9, 'remux')}
PER_PAGINA = 50
MASSIMO = 100

_ADULTI = re.compile(r'(?<![a-z])(?:xxx|porn[oa]?|hentai|troi[ae]|cazz[oi]|scopa(?:ta|re|te)|milf|anal|blowjob|onlyfans|brazzers|creampie|gangbang|sborra(?:ta|te)?|pompin[oi]|puttan[ae]|culo|figa|jav|uncensored)(?![a-z])', re.I)
_NON_4K = re.compile(r'(?!.*(?:2160|4k|uhd)).*(?:1080|720)[pi]', re.I)


@support.menu
def mainlist(item):
    film = ['', ('Aggiunti di recente', ['', 'peliculas', 'recenti']),
            ('4K', ['', 'peliculas', '4k']),
            ('BluRay', ['', 'peliculas', 'bluray']),
            ('WEB-DL', ['', 'peliculas', 'webdl']),
            ('DVD', ['', 'peliculas', 'dvd']),
            ('Remux', ['', 'peliculas', 'remux'])]
    tvshow = ['', ('Aggiunti di recente', ['', 'peliculas', 'recenti'])]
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

    qualita = QUALITA.get(str(item.args))

    if item.args == 'search':
        # senza apostrofi: nei nomi dei torrent di solito non ci sono (L.istituto)
        testo = item.search.replace("'", ' ')
        # senza categoria, altrimenti mancano i torrent nuovi
        torrents, altri = _cerca(testo + (' ita' if solo_ita else ''), page, MASSIMO)
        # "ita" non trova i nomi che hanno solo "italian"
        if solo_ita and page == 1 and torrents is not None:
            torrents += _cerca(testo + ' italian', 1, MASSIMO)[0] or []
    elif item.args == 'recenti':
        torrents, altri = _cerca('ita' if solo_ita else '1080p', page, MASSIMO, sort='date')
    elif qualita:
        torrents, altri = _cerca('ita' if solo_ita else qualita[1], page, PER_PAGINA, category=FILM, subcategory=qualita[0])
        # il sito mette nel 4K anche qualche 1080p
        if item.args == '4k' and torrents: torrents = [t for t in torrents if not _NON_4K.match(t['name'])]
    else:
        torrents, altri = _cerca('ita' if solo_ita else '1080p', page, PER_PAGINA, category=FILM if item.contentType == 'movie' else SERIE)

    if torrents is None:    # richieste finite o API non raggiungibile: avviso gia mostrato
        return []

    visti = set()
    scelti = []
    for torrent in torrents:
        if torrent['info_hash'] in visti or not _video(torrent):
            continue
        visti.add(torrent['info_hash'])
        lang = thepiratebay._lingua(torrent['name'])
        if solo_ita and not lang:
            continue
        scelti.append((torrent, lang))

    _seed_veri([t[0] for t in scelti])

    if item.args != 'recenti':
        # prima quelli con l'audio italiano, poi i sottotitolati se si cerca solo in italiano
        scelti.sort(key=lambda t: (solo_ita and t[1] != 'ITA', -t[0]['seeders']))

    itemlist = [thepiratebay._elemento(item, torrent, lang) for torrent, lang in scelti]
    if item.contentType in ['movie', 'tvshow']:
        itemlist = [it for it in itemlist if (it.contentType == 'movie') == (item.contentType == 'movie')]

    tmdb.set_infoLabels_itemlist(itemlist, seekTmdb=True)
    for it in itemlist:
        # platformtools passa poster_path a Kodi come 'path': per episodi e stagioni sarebbe l'immagine al posto del torrent
        if it.infoLabels.get('poster_path'): del it.infoLabels['poster_path']
        # il nome completo del torrent resta leggibile nella trama
        it.plot = it.nome_torrent + ('\n\n' + it.plot if it.plot else '')

    if altri:
        support.nextPage(itemlist, item, function_or_level='peliculas').page = page + 1

    if not itemlist and solo_ita and item.args == 'search' and not _ricerca_globale():
        itemlist.append(item.clone(title=support.typo(config.get_localized_string(60432) % ('ITA', ''), 'bold'), action='peliculas', tutte_le_lingue=True))

    return itemlist


def _ricerca_globale():
    return support.stackCheck(['get_channel_results'])


def _video(torrent):
    # in "Altro" c'e' di tutto: si tengono solo i video che hanno anno, qualita o episodio nel nome
    if _ADULTI.search(torrent['name']):
        return False
    if torrent['categoria'] != ALTRO:
        return torrent['categoria'] in [FILM, SERIE, ANIME]
    if torrent['sottocategoria'] != ALTRO_VIDEO:
        return False
    dati = thepiratebay._titolo(torrent['name'])
    return bool(dati[1] or dati[5] or thepiratebay._qualita(torrent['name']))


def _cerca(testo, page, limit, sort='seeders', category=None, subcategory=None):
    # restituisce i torrent (None se l'API non risponde) e se c'e' un'altra pagina
    params = {'q': testo, 'sort': sort, 'order': 'desc', 'page': page, 'limit': limit}
    if category: params['category'] = category
    if subcategory: params['subCategory'] = subcategory
    chiave = (config.get_setting('apiKey', channel='bitsearch', default='') or '').strip()
    headers = {'x-api-key': chiave} if chiave else {}

    # CF: un 429 qui vuol dire richieste finite, non un controllo di Cloudflare da far risolvere a S4Me Assistant
    # alfa_s: niente intestazioni nel log, dentro c'e' la chiave personale
    for tentativo in range(2):      # ogni tanto il sito non risponde in tempo, subito dopo si
        risposta = httptools.downloadpage(host + '/api/v1/search?' + support.urlencode(params), headers=headers, CF=True, alfa_s=True)
        if isinstance(risposta.code, int): break
    dati = jsontools.load(risposta.data) if risposta.code == 200 else None
    if not isinstance(dati, dict) or not isinstance(dati.get('results'), list):
        logger.error('Bitsearch, risposta non valida: %s' % (risposta.code if isinstance(risposta.code, int) else 'errore di rete'))
        if not _ricerca_globale():
            _avviso(risposta.code, chiave)
        return None, False

    return [_torrent(t) for t in dati['results'] if t.get('title') and t.get('infohash')], bool((dati.get('pagination') or {}).get('hasNext'))


def _avviso(codice, chiave):
    if codice == 429:
        testo = 'Richieste di oggi finite, riprova domani' + ('' if chiave else ' o aggiungi la tua chiave API')
    elif codice in [401, 403] and chiave:
        testo = 'Chiave API non valida, controllala in Configurazione canale'
    else:
        testo = 'Il sito non risponde (%s)' % (codice if isinstance(codice, int) else 'errore di rete')
    platformtools.dialog_notification('Bitsearch', testo, time=6000)


def _torrent(t):
    # l'API scrive alcuni numeri negativi come 4294967295
    seeds = int(t.get('seeders') or 0) & 0xffffffff
    if seeds > 0x7fffffff: seeds = 0
    categoria = int(t.get('category') or 0)
    anno = thepiratebay._ANNO.search(t['title'])
    # le categorie che _elemento conosce sono quelle di The Pirate Bay. Un anime con l'anno di solito e' un film
    serie = categoria == SERIE or (categoria == ANIME and not anno)
    return {'name': t['title'],
            'info_hash': t['infohash'].lower(),
            'seeders': seeds,
            'size': t.get('size') or 0,
            'category': thepiratebay.SERIE[0] if serie else thepiratebay.FILM[0],
            'categoria': categoria,
            'sottocategoria': int(t.get('subCategory') or 0)}


def _seed_veri(torrents):
    # si tiene il numero piu alto tra i tracker. Se non risponde nessuno restano i seed dell'API
    torrents = [t for t in torrents if re.match('[0-9a-f]{40}$', t['info_hash'])]
    gruppi = [torrents[n:n + 70] for n in range(0, len(torrents), 70)]     # un pacchetto ne porta al massimo 74
    richieste = [(tracker, gruppo) for gruppo in gruppi for tracker in thepiratebay.TRACKER[:4]]
    if not richieste: return
    seeds = {}
    with futures.ThreadPoolExecutor(max_workers=len(richieste)) as executor:
        for (tracker, gruppo), numeri in zip(richieste, executor.map(lambda r: _scrape(*r), richieste)):
            for torrent, numero in zip(gruppo, numeri):
                seeds[torrent['info_hash']] = max(numero, seeds.get(torrent['info_hash'], 0))
    for torrent in torrents:
        torrent['seeders'] = seeds.get(torrent['info_hash'], torrent['seeders'])


def _scrape(tracker, torrents):
    # protocollo UDP dei tracker (BEP 15): connessione, poi seed di tutti i torrent insieme
    host_tracker, porta = re.match(r'udp://([^:/]+):(\d+)', tracker).groups()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(1.5)
    try:
        numero = random.getrandbits(31)
        sock.connect((host_tracker, int(porta)))
        sock.send(struct.pack('!QII', 0x41727101980, 0, numero))
        azione, ricevuto, connessione = struct.unpack('!IIQ', sock.recv(64)[:16])
        if azione != 0 or ricevuto != numero: return []
        sock.send(struct.pack('!QII', connessione, 2, numero) + b''.join(binascii.unhexlify(t['info_hash']) for t in torrents))
        risposta = sock.recv(4096)
        if struct.unpack('!II', risposta[:8]) != (2, numero): return []
        return [struct.unpack('!I', risposta[n:n + 4])[0] for n in range(8, len(risposta) - 11, 12)]
    except Exception as e:
        logger.debug('tracker %s: %s' % (host_tracker, e))
        return []
    finally:
        sock.close()


def findvideos(item):
    return support.server(item, item.url)
