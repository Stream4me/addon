# -*- coding: utf-8 -*-
# Elenco degli episodi di una serie vidxgo letto da AltadefinizioneX, senza richieste al server vidxgo.
#
# Casacinema, CB01 e Altadefinizione01 non hanno piu' l'elenco degli episodi nella pagina: per costruirlo si
# aprivano le pagine del player vidxgo, una per stagione, e dopo poche aperture vidxgo smette di dare i video.
# AltadefinizioneX (stessa rete di siti) ha nella pagina della serie stagioni, episodi, titoli, trame e
# immagini, con lo stesso codice vidxgo e la stessa numerazione: bastano due richieste a quel sito.
# Stessa logica del canale casacinema del ramo master ("TIER ADX").

import json
import re
import urllib.parse

from core import httptools
from platformcode import logger

HOST = 'https://altadefinizionex.live'      # il sito rimanda da solo al dominio attuale
MAX_RISULTATI = 6

_RE_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)
_RE_SERIE = re.compile(r'href="(/serie-tv/\d+-[^"]+\.html)"')
_RE_TOKEN = re.compile(r'"token":"(\d+)"')
_RE_STAGIONI = re.compile(r'"seasons":(\[.*?\])\s*,\s*"turnstileSiteKey"', re.S)


def _testo(url):
    dati = httptools.downloadpage(url).data or ''
    if isinstance(dati, bytes):
        dati = dati.decode('utf-8', 'replace')
    pezzi = []
    for pezzo in _RE_CHUNK.findall(dati):
        try:
            pezzi.append(json.loads('"' + pezzo + '"'))
        except Exception:
            pass
    return dati + ''.join(pezzi)


def episodi(titolo, token):
    """[(stagione, episodio, {'nome', 'trama', 'immagine'})] della serie con il codice vidxgo token,
    oppure [] se AltadefinizioneX non la ha (si usa allora il metodo di prima)."""
    if not titolo or not token:
        return []
    try:
        ricerca = _testo(HOST + '/archivio?search=%s&f=tvshow&page=1' % urllib.parse.quote(titolo))
        visti = []
        for percorso in _RE_SERIE.findall(ricerca):
            if percorso not in visti:
                visti.append(percorso)
        for percorso in visti[:MAX_RISULTATI]:
            pagina = _testo(HOST + percorso)
            trovato = _RE_TOKEN.search(pagina)
            if not trovato or trovato.group(1) != token:
                continue
            stagioni = _RE_STAGIONI.search(pagina)
            if not stagioni:
                return []
            elenco = []
            for stagione in json.loads(stagioni.group(1)):
                for ep in stagione.get('episodes') or []:
                    elenco.append((int(stagione['number']), int(ep['number']),
                                   {'nome': ep.get('title') or '', 'trama': ep.get('plot') or '',
                                    'immagine': ep.get('still') or ''}))
            logger.info('elenco_adx: %d episodi di %s (vidxgo %s)' % (len(elenco), titolo, token))
            return sorted(elenco, key=lambda x: (x[0], x[1]))
        logger.info('elenco_adx: %s (vidxgo %s) non trovato' % (titolo, token))
    except Exception as e:
        logger.error('elenco_adx: %s' % e)
    return []
