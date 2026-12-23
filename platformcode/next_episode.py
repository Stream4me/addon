# -*- coding: utf-8 -*-
# Episodio successivo fuori dalla videoteca, con la finestra di S4Me (impostazione "Vai all'episodio successivo").
# Il findvideos del canale chiama registra(item). Quando il video parte, xbmc_videolibrary.mark_auto_as_watched chiede
# qui l'episodio successivo: se il canale ha una funzione episodio_successivo(item) lo decide lui (canale tmdb),
# altrimenti si prende dall'elenco del canale, perche la numerazione del sito puo essere diversa da TMDB
# (es. Dragon Ball Z tutto in stagione 1).

import re
import threading

from platformcode import config, logger

_in_visione = None        # come _registrato, film compresi: serve a "Continua a guardare"
_film = None              # il film aperto dal canale tmdb: la collezione, se non si sa, si cerca quando il video parte
_registrato = None        # l'episodio scelto nel canale: da qui alla riproduzione si resta nello stesso processo


def registra(item):
    # da chiamare nel findvideos del canale: ricorda l'episodio, il successivo si cerca solo se il video parte davvero
    global _registrato, _in_visione, _film
    if item.per_download:
        return
    _in_visione = item.clone()
    _film = item.clone() if item.contentType == 'movie' and item.channel == 'tmdb' and _film_ammesso(item) else None
    # si guardano i numeri: al click contentType puo essere ancora quello della serie
    _registrato = item.clone() if item.contentType != 'movie' and all(numeri(item)) else None


def _film_ammesso(item):
    # "Dove" nel canale tmdb: 0 solo i film aperti da una collezione, 1 tutti
    return bool(item.collezione_aperta or config.get_setting('film_successivo_dove', 'tmdb'))


def numeri(item):
    return int(item.contentSeason or item.season or 0), int(item.contentEpisodeNumber or item.episode or 0)


class Ricerca(object):
    # ricerca in un thread, per non ritardare il controllo della riproduzione.
    # episodio: Item pronto da avviare, None se non c'e o finche in_corso e vero
    def __init__(self, video, film=False):
        self.episodio = None
        self.in_corso = False
        corrente = _film if film else _registrato
        if corrente and (_stesso_film if film else _stesso_episodio)(corrente, video):
            self.in_corso = True
            threading.Thread(target=self._cerca, args=[corrente]).start()

    def _cerca(self, corrente):
        try:
            from platformcode.launcher import importChannel
            canale = importChannel(corrente)
            if corrente.contentType == 'movie':
                trovato = canale.film_successivo(corrente)
            elif hasattr(canale, 'episodio_successivo'):
                trovato = canale.episodio_successivo(corrente)
            else:
                trovato = _dal_canale(corrente, canale)
            if trovato:
                trovato.next_ep = False     # lo mette a vero la finestra: copiato dall'episodio prima, non si annullerebbe
            self.episodio = trovato
            if corrente.contentType == 'movie':
                logger.info('film successivo a %s: %s' % (corrente.fulltitle, trovato.fulltitle if trovato else 'nessuno'))
                self.in_corso = False
                return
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


def _stesso_film(corrente, video):
    uno, due = corrente.infoLabels.get('tmdb_id') or corrente.tmdb, video.infoLabels.get('tmdb_id')
    return video.contentType == 'movie' and bool(uno) and str(uno) == str(due)


def minuti_film():
    # quanto prima della fine compare la finestra del film successivo: 0 se l'impostazione del canale tmdb e spenta
    try:
        if config.get_setting('film_successivo_modo', 'tmdb'):
            return int(config.get_setting('film_successivo_minuti', 'tmdb') or 0) + 1
    except (TypeError, ValueError):
        pass
    return 0


def con_film_successivo(video):
    # il video in corso e' un film del canale tmdb, con l'impostazione accesa
    return bool(_film and minuti_film() and _stesso_film(_film, video))


def film_automatico():
    # "Vai al film successivo nelle collezioni" nel canale tmdb, con le voci dell'episodio successivo: 0 disabilitato, 1 automatico
    # (parte da solo a fine film), 2 manuale (solo con "Guarda ora")
    return config.get_setting('film_successivo_modo', 'tmdb') == 1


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
    if episodio.contentType == 'movie':
        info = episodio.infoLabels
        fanart = episodio.fanart or episodio.thumbnail or config.get_fanart()
        return {'film': True, 'tvshowtitle': _pulisci(episodio.nome_collezione), 'season': '', 'episode': '',
                'title': _pulisci(episodio.fulltitle), 'duration': info.get('duration') or 0,
                'plot': info.get('plot') or '', 'rating': info.get('rating') or 0,
                'aired': info.get('premiered') or '', 'thumbnail': fanart, 'fanart': fanart}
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


# "Continua a guardare" nel menu dei canali anime, senza Trakt: l'ultimo episodio avviato di ogni serie, salvato sul
# dispositivo (tabella continua_canale di db.sqlite: canale -> serie -> episodio, finito, data)
# Si accende dalla configurazione del canale (impostazione continua_guardare nel json del canale), di base e spento
MAX_CONTINUA = 30


def ricorda(video, finito=False):
    # dal controllo della riproduzione: il video e partito (finito falso) o e stato segnato come visto (finito vero)
    corrente = _in_visione
    if not corrente or not ha_continua(corrente.channel) or corrente.channel != video.channel:
        return
    if corrente.resume_id != video.resume_id or not _stesso_episodio(corrente, video):
        return
    from core import db
    import time
    try:
        serie = _pulisci(corrente.contentSerieName or corrente.contentTitle or corrente.fulltitle).lower()
        tabella = db['continua_canale']
        voci = dict(tabella.get(corrente.channel) or {})
        # una voce per titolo: via quelle salvate con una chiave diversa dalle versioni precedenti
        from core.item import Item
        for altra in list(voci):
            vecchio = Item().fromurl(voci[altra]['episodio'])
            if _pulisci(vecchio.contentSerieName or vecchio.contentTitle or vecchio.fulltitle).lower() == serie:
                del voci[altra]
        voci[serie] = {'episodio': corrente.clone(auto_next=False, no_return=False, next_ep=False).tourl(),
                       'finito': bool(finito), 'data': time.time()}
        if finito and corrente.contentType == 'movie':
            del voci[serie]             # film finito: non c'e niente da continuare
        for vecchia in sorted(voci, key=lambda k: voci[k]['data'])[:-MAX_CONTINUA]:
            del voci[vecchia]
        tabella[corrente.channel] = voci
    except Exception:
        import traceback
        logger.error('continua a guardare: episodio non salvato\n%s' % traceback.format_exc())
    db.close()


def _voci_continua(canale):
    from core import db
    try:
        voci = dict(db['continua_canale'].get(canale) or {})
    except Exception:
        voci = {}
    db.close()
    return voci


def ha_continua(canale):
    return bool(config.get_setting('continua_guardare', canale))


def elenco(item):
    from core.item import Item
    from core import support
    itemlist = []
    voci = _voci_continua(item.channel)
    for serie in sorted(voci, key=lambda k: voci[k]['data'], reverse=True):
        episodio = Item().fromurl(voci[serie]['episodio'])
        stagione, numero = numeri(episodio)
        nome = _pulisci(episodio.contentSerieName or episodio.fulltitle)
        stato = 'successivo' if voci[serie]['finito'] else 'riprendi'
        film = episodio.contentType == 'movie'
        nome = nome or _pulisci(episodio.contentTitle)
        # il numero e quello del sito, quello di TMDB (Trakt) puo essere diverso
        sul_sito = 'Episodio %s' % episodio.number if episodio.number else '%dx%02d' % (stagione, numero)
        titolo = (nome if film else '%s - %s' % (nome, sul_sito)) + support.typo(stato, '_ [] color std')
        # davanti al titolo Kodi mette il punto di visione (da iniziare, da finire, visto), non la copertina
        info = dict((k, v) for k, v in episodio.infoLabels.items() if k not in ('duration', 'playcount', 'overlay'))
        voce = Item(channel=item.channel, action='continua_riprendi', title=titolo, serie=serie, folder=False,
                    contentType='movie' if film else 'episode', contentSerieName='' if film else nome,
                    resume_id=episodio.resume_id, thumbnail=episodio.thumbnail, fanart=episodio.fanart)
        if film:
            info.update({'mediatype': 'movie', 'title': nome})
        else:
            info.update({'mediatype': 'episode', 'season': stagione, 'episode': numero})
        if voci[serie]['finito']:
            info['playcount'] = 1
        voce.infoLabels = info
        itemlist.append(voce)
    return itemlist


def riprendi(item):
    # episodio fermato a meta: riparte lui (con la solita richiesta di ripresa); finito: parte il successivo
    from core.item import Item
    from platformcode import platformtools
    from platformcode.launcher import run, importChannel
    voce = _voci_continua(item.channel).get(item.serie)
    if not voce:
        return
    episodio = Item().fromurl(voce['episodio'])
    if voce['finito']:
        canale = importChannel(episodio)
        try:
            if hasattr(canale, 'episodio_successivo'):
                episodio = canale.episodio_successivo(episodio)
            else:
                episodio = _dal_canale(episodio, canale)
        except Exception:
            import traceback
            logger.error('continua a guardare: successivo non trovato\n%s' % traceback.format_exc())
            episodio = None
        if not episodio:
            platformtools.dialog_notification(_pulisci(item.contentSerieName), 'Nessun episodio successivo')
            return
        episodio.next_ep = False
    logger.info('continua a guardare: %s' % _pulisci(item.title))
    run(episodio.clone(action='findvideos', auto_next=False))
