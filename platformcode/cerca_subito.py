# -*- coding: utf-8 -*-
# --------------------------------------------------------------------------------
# Fire TV: fermandosi su una voce "Cerca" di S4Me la tastiera di sistema si apre da
# sola, senza premere OK (impostazione
# ricerca_voce_fire, spenta di base). La dettatura di Amazon funziona solo a tastiera visibile.
# --------------------------------------------------------------------------------

import json
import time

import xbmc
import xbmcaddon
import xbmcgui

from core import channeltools
from core.item import Item
from platformcode import config, logger, tastiera_android

PROPRIETA = 's4me_testo_cercato'
SOSTA = 0.8
# la tastiera puo aprirla il servizio (da sola) o la ricerca (con OK): mai due insieme, la seconda resterebbe
# aperta sotto la prima. Chi la tiene aperta aggiorna di continuo il suo segno con l'ora
AUTOMATICA, RICHIESTA = 's4me_tastiera_automatica', 's4me_tastiera_richiesta'


def _segna(nome):
    xbmcgui.Window(10000).setProperty(nome, str(time.time()))


def _togli(nome):
    xbmcgui.Window(10000).clearProperty(nome)


def _viva(nome):
    try:
        return 0 <= time.time() - float(xbmcgui.Window(10000).getProperty(nome)) < 3
    except ValueError:
        return False


def _tastiera(nome, ultima, abort):
    def interrotto():
        _segna(nome)
        return abort()
    _segna(nome)
    return tastiera_android.chiedi(ultima, interrotto=interrotto)


def chiedi(ultima):
    """Usata dalla ricerca: testo gia dettato, oppure quello della tastiera. None se annullata."""
    abort = xbmc.Monitor().abortRequested
    testo = testo_pronto()
    if testo:
        return testo
    try:
        if not _viva(AUTOMATICA):
            return _tastiera(RICHIESTA, ultima, abort)
        # OK premuto mentre si apriva da sola: si aspetta il testo di quella
        while _viva(AUTOMATICA) and not abort():
            _segna(RICHIESTA)
            time.sleep(0.1)
        return testo_pronto()
    finally:
        _togli(RICHIESTA)


def testo_pronto():
    """Testo gia dettato aprendo la tastiera da soli: lo usa la ricerca che parte subito dopo."""
    finestra = xbmcgui.Window(10000)
    salvato = finestra.getProperty(PROPRIETA)
    if not salvato:
        return None
    finestra.clearProperty(PROPRIETA)
    try:
        dati = json.loads(salvato)
        return dati['testo'] if 0 <= time.time() - dati['ora'] < 20 else None
    except Exception:
        return None


def _accesa():
    # riletta da Kodi ogni volta: il servizio resta aperto e la sua copia delle impostazioni puo essere vecchia
    return xbmcaddon.Addon('plugin.video.s4me').getSetting('ricerca_voce_fire') == 'true'


def _nei_menu():
    return xbmc.getInfoLabel('Container.PluginName') == 'plugin.video.s4me' and xbmc.getCondVisibility(
        'Window.IsActive(videos) + !System.HasActiveModalDialog + !Container.IsUpdating + !Player.HasVideo')


def _e_cerca(indirizzo):
    if not indirizzo.startswith('plugin://plugin.video.s4me/?'):
        return False
    try:
        voce = Item().fromurl(indirizzo, silent=True)
        if voce.action == 'search':
            return voce.channel != 'url'
        if voce.action in ('Search', 'new_search'):
            # con il titolo gia scelto la ricerca parte senza chiedere nulla
            return not (voce.text or voce.search_text or voce.contentTitle or voce.contentSerieName)
        if voce.args == 'cerca_cartella':
            # TMDB: se ci sono ricerche passate si apre il loro elenco, e la tastiera su "Nuova ricerca"
            chiave = 'persone' if voce.args_ricerca == 'persone' else voce.tipo_ricerca or 'undefined'
            storia = channeltools.get_channel_setting('cronologia_ricerche', 'tmdb', {}) or {}
            return not storia.get(chiave)
        return voce.action == 'search_' or voce.args == 'cerca_collezioni'
    except Exception as e:
        logger.error('Cerca subito: voce non letta, %s' % e)
        return False


def _apri(indirizzo, abort):
    if _viva(RICHIESTA):
        return
    ultima = channeltools.get_channel_setting('Last_searched', 'search', '') if config.get_setting('last_search') else ''
    try:
        testo = _tastiera(AUTOMATICA, ultima, abort)
        aspettata = _viva(RICHIESTA)
        if not testo or not (aspettata or xbmc.getInfoLabel('ListItem.FileNameAndPath') == indirizzo):
            return
        xbmcgui.Window(10000).setProperty(PROPRIETA, json.dumps({'testo': testo, 'ora': time.time()}))
        if not aspettata:
            xbmc.executebuiltin('Action(Select)')
    finally:
        _togli(AUTOMATICA)


def controlla():
    """Gira nel servizio di S4Me. Tornando in un menu gia fermi su Cerca la tastiera non si apre."""
    if not tastiera_android.disponibile():
        return
    logger.info('Cerca subito: attivo')
    monitor = xbmc.Monitor()
    accesa = cartella = voce = None
    dal = 0
    pronta = False
    errori = 0
    while not monitor.abortRequested() and errori < 3:
        attesa = 1
        try:
            stato = _accesa()
            if stato != accesa:
                accesa = stato
                logger.info('Cerca subito: opzione %s' % ('accesa' if accesa else 'spenta'))
            if not accesa:
                pronta = False
            elif _viva(RICHIESTA) or not _nei_menu():
                # la ricerca e gia partita con OK, o si e usciti dal menu: qui non si apre piu nulla
                attesa = 0.2 if pronta or _viva(RICHIESTA) else 1
                pronta = False
            else:
                attesa = 0.2
                qui, ora = xbmc.getInfoLabel('Container.FolderPath'), xbmc.getInfoLabel('ListItem.FileNameAndPath')
                if qui != cartella:
                    cartella, voce, pronta = qui, ora, False
                elif ora != voce:
                    voce, dal = ora, time.time()
                    pronta = _e_cerca(ora)
                elif pronta and time.time() - dal >= SOSTA:
                    pronta = False
                    _apri(voce, monitor.abortRequested)
        except Exception as e:
            errori += 1
            pronta = False
            logger.error('Cerca subito: %s' % e)
        if monitor.waitForAbort(attesa):
            break
