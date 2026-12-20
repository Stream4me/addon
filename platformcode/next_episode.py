# -*- coding: utf-8 -*-
# Episodio successivo fuori dalla videoteca, con la finestra di S4Me (impostazione "Vai all'episodio successivo").
# Il findvideos del canale chiama registra(item). Quando il video parte, xbmc_videolibrary.mark_auto_as_watched chiede
# qui l'episodio successivo: se il canale ha una funzione episodio_successivo(item) lo decide lui (canale tmdb),
# altrimenti si prende dall'elenco del canale, perche la numerazione del sito puo essere diversa da TMDB
# (es. Dragon Ball Z tutto in stagione 1).

import re
import threading

from platformcode import config, logger

_registrato = None        # l'episodio scelto nel canale: da qui alla riproduzione si resta nello stesso processo


def registra(item):
    # da chiamare nel findvideos del canale: ricorda l'episodio, il successivo si cerca solo se il video parte davvero
    global _registrato
    if item.per_download:
        return
    # si guardano i numeri: al click contentType puo essere ancora quello della serie
    _registrato = item.clone() if item.contentType != 'movie' and all(numeri(item)) else None


def numeri(item):
    return int(item.contentSeason or item.season or 0), int(item.contentEpisodeNumber or item.episode or 0)


class Ricerca(object):
    # ricerca in un thread, per non ritardare il controllo della riproduzione.
    # episodio: Item pronto da avviare, None se non c'e o finche in_corso e vero
    def __init__(self, video):
        self.episodio = None
        self.in_corso = False
        corrente = _registrato
        if corrente and _stesso_episodio(corrente, video):
            self.in_corso = True
            threading.Thread(target=self._cerca, args=[corrente]).start()

    def _cerca(self, corrente):
        try:
            from platformcode.launcher import importChannel
            canale = importChannel(corrente)
            if hasattr(canale, 'episodio_successivo'):
                trovato = canale.episodio_successivo(corrente)
            else:
                trovato = _dal_canale(corrente, canale)
            if trovato:
                trovato.next_ep = False     # lo mette a vero la finestra: copiato dall'episodio prima, non si annullerebbe
            self.episodio = trovato
            logger.info('episodio successivo a %dx%02d: %s' % (
                numeri(corrente) + ('%dx%02d' % numeri(self.episodio) if self.episodio else 'nessuno',)))
        except Exception:
            import traceback
            logger.error('episodio successivo non trovato\n%s' % traceback.format_exc())
        self.in_corso = False


def _stesso_episodio(corrente, video):
    # il video avviato viene dall'episodio registrato? Il server puo essere di un altro canale, la serie no
    try:
        if numeri(corrente) != numeri(video):
            return False
    except (TypeError, ValueError):
        return False
    uno, due = corrente.infoLabels.get('tmdb_id'), video.infoLabels.get('tmdb_id')
    if uno and due:
        return str(uno) == str(due)
    return _pulisci(corrente.contentSerieName) == _pulisci(video.contentSerieName)


def _pulisci(testo):
    return re.sub(r'\[/?(?:COLOR|B|I)[^\]]*\]', '', testo or '').strip()


def _dal_canale(item, canale):
    # solo_elenco: il canale non chiede a TMDB nomi e immagini dei 200-300 episodi (serve solo l'ordine)
    serie = item.clone(action='episodios', contentType='tvshow', auto_next=False, solo_elenco=True)
    episodi = [e for e in (canale.episodios(serie) or []) if e.action == 'findvideos' and e.contentType == 'episode']
    for n, episodio in enumerate(episodi[:-1]):
        try:
            if numeri(episodio) == numeri(item):
                return _prepara(item, episodi[n + 1])
        except (TypeError, ValueError):
            continue
    return None


def _prepara(item, prossimo):
    # si parte dall'episodio in riproduzione (stessi dati della serie, stesse fonti del sito) cambiando stagione ed
    # episodio; titolo, trama e immagine si chiedono a TMDB solo per lui
    stagione, numero = numeri(prossimo)
    info = dict((k, v) for k, v in item.infoLabels.items()
                if k not in ('title', 'plot', 'episode_id', 'aired', 'premiered', 'rating', 'votes', 'duration',
                             'thumbnail', 'poster_path', 'playcount', 'overlay'))
    info.update({'season': stagione, 'episode': numero, 'mediatype': 'episode'})
    successivo = item.clone(auto_next=True, solo_elenco=False, no_return=False, global_search=False,
                            contentSeason=stagione, contentEpisodeNumber=numero, season=stagione, episode=numero,
                            title=prossimo.title, thumbnail=prossimo.thumbnail or item.thumbnail, infoLabels=info)
    try:
        from core import tmdb
        tmdb.set_infoLabels_item(successivo, seekTmdb=True)
        if successivo.infoLabels.get('poster_path'):
            # come nei canali: l'immagine dell'episodio resta copertina, non 'path' per Kodi
            successivo.thumbnail = successivo.infoLabels['poster_path']
            del successivo.infoLabels['poster_path']
    except Exception:
        logger.debug('episodio successivo: dati TMDB non letti')
    successivo.infoLabels['season'], successivo.infoLabels['episode'] = stagione, numero
    successivo.immagine_episodio = successivo.thumbnail
    return successivo


def dati_finestra(episodio):
    # gli stessi campi che la finestra legge dal file .nfo quando l'episodio e nella videoteca
    stagione, numero = numeri(episodio)
    serie = _pulisci(episodio.contentSerieName or episodio.fulltitle)
    titolo = _pulisci(episodio.infoLabels.get('title'))
    if titolo == serie:
        titolo = ''
    info = episodio.infoLabels
    return {'tvshowtitle': serie, 'season': stagione, 'episode': numero, 'title': titolo,
            'duration': info.get('duration') or 0, 'plot': info.get('plot') or '', 'rating': info.get('rating') or 0,
            'aired': info.get('aired') or info.get('premiered') or '',
            'thumbnail': episodio.immagine_episodio or episodio.thumbnail or '',
            'fanart': episodio.immagine_episodio or episodio.fanart or episodio.thumbnail or config.get_fanart()}
