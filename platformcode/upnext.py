# -*- coding: utf-8 -*-
# UpNext per i canali che ricavano gli episodi dall'elenco del sito (casacinema, cineblog001, altadefinizione01,
# guardaseriecam). Come nel canale tmdb: quando un episodio parte si manda a UpNext l'episodio successivo, e quando
# UpNext lo avvia il server parte da solo, senza finestre.
# L'episodio successivo si prende dall'elenco del canale (la numerazione del sito puo essere diversa da TMDB:
# es. Dragon Ball Z tutto in stagione 1), il video dal findvideos del canale con stagione ed episodio.

import base64
import json
import re
import threading
import time

import xbmc
import xbmcgui

from platformcode import logger, platformtools

PROPRIETA = 'tmdb_upnext'        # la stessa del canale tmdb: una nuova richiesta, da qualunque canale, ferma le altre


def da_upnext(item):
    # da chiamare all'inizio del findvideos del canale. Richiesta arrivata da UpNext: Kodi aspetta che il plugin
    # risolva l'indirizzo, altrimenti a fine avvio mostra 'riproduzione fallita' (come fa il canale tmdb)
    if item.da_upnext:
        try:
            platformtools.fakeVideo()
        except Exception:
            logger.error('upnext: fakeVideo non riuscito')


def avvia(item):
    # da chiamare nel findvideos del canale per gli episodi: segnale a UpNext in un thread, il findvideos non aspetta
    if item.contentType != 'episode' or item.per_download or not item.url:
        return
    if not (item.contentSeason or item.season) or not (item.contentEpisodeNumber or item.episode):
        return
    threading.Thread(target=_invia, args=[item.clone()]).start()


def _pulisci(testo):
    return re.sub(r'\[/?(?:COLOR|B|I)[^\]]*\]', '', testo or '').strip()


def _numeri(item):
    return int(item.contentSeason or item.season), int(item.contentEpisodeNumber or item.episode)


def _successivo(item):
    # elenco degli episodi del canale (stessa serie, stessa pagina): l'episodio dopo quello in riproduzione
    from platformcode.launcher import importChannel
    canale = importChannel(item)
    # solo_elenco: il canale non chiede a TMDB nomi e immagini dei 200-300 episodi (serve solo l'ordine)
    serie = item.clone(action='episodios', contentType='tvshow', da_upnext=False, solo_elenco=True)
    episodi = [e for e in (canale.episodios(serie) or []) if e.action == 'findvideos' and e.contentType == 'episode']
    corrente = _numeri(item)
    for n, episodio in enumerate(episodi):
        try:
            if _numeri(episodio) == corrente:
                return episodi[n + 1] if n + 1 < len(episodi) else None
        except (TypeError, ValueError):
            continue
    return None


def _prepara(item, prossimo):
    # l'episodio successivo si costruisce da quello in riproduzione (stessi dati della serie, stesse fonti del sito)
    # cambiando stagione ed episodio; i dati dell'episodio (titolo, trama, immagine) si chiedono a TMDB solo per lui.
    # Stagione ed episodio servono anche a Trakt e al punto di ripresa
    stagione, numero = _numeri(prossimo)
    info = dict((k, v) for k, v in item.infoLabels.items()
                if k not in ('title', 'plot', 'episode_id', 'aired', 'premiered', 'rating', 'votes', 'duration',
                             'thumbnail', 'poster_path', 'playcount', 'overlay'))
    info.update({'season': stagione, 'episode': numero, 'mediatype': 'episode'})
    successivo = item.clone(da_upnext=True, solo_elenco=False, no_return=False, global_search=False,
                            per_download=False, contentSeason=stagione, contentEpisodeNumber=numero,
                            season=stagione, episode=numero, title=prossimo.title,
                            thumbnail=prossimo.thumbnail or item.thumbnail, infoLabels=info)
    try:
        from core import tmdb
        tmdb.set_infoLabels_item(successivo, seekTmdb=True)
        if successivo.infoLabels.get('poster_path'):
            # come nei canali: l'immagine dell'episodio resta copertina, non 'path' per Kodi
            successivo.thumbnail = successivo.infoLabels['poster_path']
            del successivo.infoLabels['poster_path']
    except Exception:
        logger.debug('upnext: dati TMDB del prossimo episodio non letti')
    successivo.infoLabels['season'], successivo.infoLabels['episode'] = stagione, numero
    return successivo


def _descrizione(item, episodio, nome):
    stagione, numero = _numeri(episodio)
    info = episodio.infoLabels
    titolo = re.sub(r'^\d+x\d+\s*-?\s*', '', _pulisci(episodio.title))
    if not titolo and info.get('title') and _pulisci(info.get('title')) != _pulisci(nome):
        titolo = _pulisci(info.get('title'))
    titolo = titolo or 'Episodio %d' % numero
    return {'type': 'episode', 'episodeid': -1, 'tvshowid': -1, 'showtitle': nome,
            'season': stagione, 'episode': numero, 'title': titolo, 'plot': info.get('plot') or '',
            'firstaired': info.get('aired') or info.get('premiered') or '',
            'runtime': int(info.get('duration') or 0), 'rating': round(float(info.get('rating') or 0), 1),
            'playcount': 0,
            'art': {'thumb': episodio.thumbnail or item.thumbnail or '', 'tvshow.fanart': item.fanart or '',
                    'tvshow.poster': item.contentThumbnail or item.thumbnail or ''}}


def _sta_andando(player, nome, stagione, episodio):
    # il video in riproduzione e proprio questo episodio di questa serie?
    try:
        if not player.isPlayingVideo():
            return False
        tag = player.getVideoInfoTag()
        if int(tag.getSeason()) != int(stagione) or int(tag.getEpisode()) != int(episodio):
            return False
        serie = (tag.getTVShowTitle() or '').lower().strip()
        atteso = _pulisci(nome).lower()
        return not serie or not atteso or serie in atteso or atteso in serie
    except Exception:
        return player.isPlayingVideo()


def _invia(item):
    try:
        if not xbmc.getCondVisibility('System.AddonIsEnabled(service.upnext)'):
            return
        finestra = xbmcgui.Window(10000)
        stagione, numero = _numeri(item)
        contrassegno = '%s-%s-%s-%s' % (item.channel, item.url, stagione, numero) + str(time.time())
        finestra.setProperty(PROPRIETA, contrassegno)
        nome = item.contentSerieName or item.fulltitle
        prossimo = _successivo(item)
        if not prossimo:
            logger.info('upnext %s: nessun episodio dopo il %dx%02d' % (item.channel, stagione, numero))
            return
        successivo = _prepara(item, prossimo)
        dati = {'current_video': _descrizione(item, item, nome),
                'next_video': _descrizione(item, successivo, nome),
                'play_url': 'plugin://plugin.video.s4me/?' + successivo.tourl()}
        manda(dati, nome, stagione, numero, contrassegno, item.channel, '%dx%02d' % _numeri(prossimo))
    except Exception:
        import traceback
        logger.error('upnext: non riuscito\n%s' % traceback.format_exc())


def manda(dati, nome, stagione, numero, contrassegno, canale, prossimo):
    # attesa dell'avvio dell'episodio stagione x numero e invii ripetuti a UpNext. Usata anche dal canale tmdb.
    # contrassegno: valore gia scritto in PROPRIETA; se un'altra richiesta lo cambia, questa si ferma.
    # L'attesa dura fino a 10 minuti: se il primo server non parte, la finestra dei server si riapre e la scelta
    # dell'utente puo arrivare dopo parecchio; il controllo su stagione ed episodio evita segnali per un altro video
    try:
        monitor = xbmc.Monitor()
        player = xbmc.Player()
        finestra = xbmcgui.Window(10000)
        # il segnale va dopo l'avvio del video: se arrivasse prima, gli eventi del player lo cancellerebbero
        limite = time.time() + 600
        while not monitor.abortRequested() and time.time() < limite:
            if finestra.getProperty(PROPRIETA) != contrassegno:
                return
            try:
                if player.isPlayingVideo() and player.getTime() > 3 and _sta_andando(player, nome, stagione, numero):
                    break
            except Exception:
                pass
            monitor.waitForAbort(1)
        else:
            logger.info('upnext %s: riproduzione non partita, segnale non inviato' % canale)
            return
        for _ in range(2):
            if monitor.waitForAbort(3):
                return
            if finestra.getProperty(PROPRIETA) != contrassegno or not _sta_andando(player, nome, stagione, numero):
                return
        codificato = base64.b64encode(json.dumps(dati).encode('utf-8')).decode('ascii')
        messaggio = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'JSONRPC.NotifyAll',
                                'params': {'sender': 'plugin.video.s4me.SIGNAL', 'message': 'upnext_data',
                                           'data': [codificato]}})
        # UpNext all'avvio del video cerca da solo l'episodio successivo su TMDB (dati senza indirizzo da avviare):
        # se quei dati arrivano dopo i nostri li sostituiscono, e alla fine compare l'avviso ma non parte nulla.
        # Il segnale si ripete finche' va lo stesso episodio, cosi gli ultimi dati sono i nostri
        # Lo stesso succede dopo ogni salto nel video (UpNext rifa' la ricerca): il salto si riconosce dal tempo del
        # video che non segue l'orologio, e il segnale si rimanda subito dopo
        prossimi_invii = [0, 20, 40]
        inizio = time.time()
        precedente = None
        while finestra.getProperty(PROPRIETA) == contrassegno and _sta_andando(player, nome, stagione, numero):
            adesso = time.time()
            try:
                tempo = player.getTime()
            except Exception:
                tempo = None
            if precedente and tempo is not None and abs((tempo - precedente[1]) - (adesso - precedente[0])) > 8:
                prossimi_invii.append(adesso - inizio + 4)          # salto: nuovo invio fra 4 secondi
            precedente = (adesso, tempo) if tempo is not None else precedente
            if prossimi_invii and adesso - inizio >= min(prossimi_invii):
                prossimi_invii = [t for t in prossimi_invii if t > adesso - inizio]
                xbmc.executeJSONRPC(messaggio)
                logger.info('upnext %s: inviato il segnale per %s' % (canale, prossimo))
            if monitor.waitForAbort(2):
                return
    except Exception:
        import traceback
        logger.error('upnext: non riuscito\n%s' % traceback.format_exc())
