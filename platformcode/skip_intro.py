# -*- coding: utf-8 -*-
# Salta sigla, riepilogo, titoli di coda e anteprima con i tempi di TheIntroDB (https://theintrodb.org).
# Il pulsante e quello di Up Next.
# Crediti: i tempi sono quelli di TheIntroDB (https://theintrodb.org, di Pas: https://github.com/Pasithea0).
# I tipi di segmento e le voci delle impostazioni (abilita e salta automaticamente per ogni tipo) sono ripresi
# dall'addon TheIntroDB per Kodi: https://github.com/TheIntroDB/kodi-addon (autore originale JZOnTheGit).
# Lo guida il ciclo di xbmc_videolibrary.mark_auto_as_watched, che conosce tempo e durata del video in corso:
# qui non si segue la riproduzione da soli (dopo lo stop, con i proxy locali, il player non va piu chiamato).
# Si spegne da solo se e attivo l'addon TheIntroDB, per non avere due pulsanti.
import threading

import xbmc
import xbmcgui

from core import httptools
from platformcode import config, logger

API = 'https://api.theintrodb.org/v4/media'
DURATA_MINIMA = 300      # sotto i 5 minuti TheIntroDB non ha tempi
MARGINE = 1.0            # nell'ultimo secondo il salto porterebbe dove si e gia
PULSANTE = 3010
TIPI = ('intro', 'recap', 'credits', 'preview')
TESTI = {'intro': 707462, 'recap': 707463, 'credits': 707538, 'preview': 707539}
FINE_FILM = 12           # con il film successivo: il tempo di vedere il conto alla rovescia e di scegliere
FINE_VIDEO = 3           # titoli di coda e anteprima fino alla fine: ci si ferma qualche secondo prima


def crea(item):
    # None se non c'e niente da fare per questo video
    if not config.get_setting('tidb_on'):
        logger.info('Salta intro: disattivato nelle impostazioni')
        return None
    tipi = [t for t in TIPI if config.get_setting('tidb_' + t)]
    if not tipi:
        logger.info('Salta intro: nessun tipo di segmento attivo')
        return None
    da_solo = [t for t in tipi if config.get_setting('tidb_%s_auto' % t)]
    if item.contentType not in ('movie', 'episode', 'tvshow'):
        logger.info('Salta intro: non e un film o un episodio (%s)' % item.contentType)
        return None
    if xbmc.getCondVisibility('System.AddonIsEnabled(plugin.video.tidb)'):
        logger.info('Salta intro: attivo l\'addon TheIntroDB, ci pensa lui')
        return None
    info = item.infoLabels
    tmdb_id = str(info.get('tmdb_id') or '')
    if not tmdb_id.isdigit():
        logger.info('Salta intro: il video non ha l\'id TMDB')
        return None
    ricerca = 'tmdb_id=' + tmdb_id
    # con la finestra dell'episodio successivo il salto verso la fine si ferma dove la finestra compare
    coda = FINE_VIDEO
    if item.contentType != 'movie':
        if 0 < (config.get_setting('next_ep') or 0) < 3:
            coda = max(coda, (config.get_setting('next_ep_seconds') or 0) + 2)
        try:
            stagione = int(item.contentSeason)
            episodio = int(item.contentEpisodeNumber)
        except (TypeError, ValueError):
            logger.info('Salta intro: stagione o episodio non noti')
            return None
        if episodio < 1:
            return None
        ricerca += '&season=%d&episode=%d' % (stagione, episodio)
    else:
        from platformcode import next_episode
        if next_episode.con_film_successivo(item):
            coda = FINE_FILM
    logger.info('Salta intro: attivo per %s (da solo: %s), cerco i tempi di %s' % (','.join(tipi), ','.join(da_solo) or '-', ricerca))
    return Salto(ricerca, tipi, da_solo, coda)


def leggi_segmenti(dati, tipi=TIPI, durata=0, coda=FINE_VIDEO):
    # [(tipo, inizio, fine)] in secondi. Inizio vuoto: dall'inizio del video (sigla e riepilogo).
    # Fine vuota: fino alla fine del video (titoli di coda e anteprima), cioe 'coda' secondi prima della fine
    segmenti = []
    for tipo in tipi:
        for voce in (dati or {}).get(tipo) or []:
            try:
                inizio = float(voce.get('start_ms') or 0) / 1000
                fine = voce.get('end_ms')
                if fine is None:
                    if tipo not in ('credits', 'preview') or not durata:
                        continue
                    fine = durata - coda
                else:
                    fine = float(fine) / 1000
                    if durata:
                        fine = min(fine, durata - coda)
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
            if 0 <= inizio < fine:
                segmenti.append((tipo, inizio, fine))
    return sorted(segmenti, key=lambda s: s[1])


class Pulsante(xbmcgui.WindowXMLDialog):
    def __init__(self, *args, **kwargs):
        self.premuto = False
        self.chiuso = False

    def onClick(self, controlId):
        if controlId == PULSANTE:
            self.premuto = self.chiuso = True
            self.close()

    def onAction(self, action):
        # il pulsante usa solo OK e Indietro: gli altri comandi li riceverebbe lui, quindi si passano al player
        azione = action.getId()
        if azione in (xbmcgui.ACTION_NAV_BACK, xbmcgui.ACTION_PREVIOUS_MENU):
            self.chiuso = True
            self.close()
        elif azione == xbmcgui.ACTION_MOVE_LEFT:
            xbmc.executebuiltin('Action(StepBack)')
        elif azione == xbmcgui.ACTION_MOVE_RIGHT:
            xbmc.executebuiltin('Action(StepForward)')
        elif azione in (xbmcgui.ACTION_MOVE_UP, xbmcgui.ACTION_MOVE_DOWN) or \
                azione in (xbmcgui.ACTION_MOUSE_LEFT_CLICK, xbmcgui.ACTION_TOUCH_TAP) and self._fuori(action):
            xbmc.executebuiltin('ActivateWindow(videoosd)')

    def _fuori(self, action):
        # clic o tocco fuori dal pulsante: la sua posizione e' quella di SkipButton.xml, su uno schermo di 1920x1080
        try:
            x = action.getAmount1() * 1920.0 / xbmcgui.getScreenWidth()
            y = action.getAmount2() * 1080.0 / xbmcgui.getScreenHeight()
        except Exception:
            return False
        return not (1510 <= x <= 1870 and 916 <= y <= 1000)


class Salto(object):
    def __init__(self, ricerca, tipi, da_solo, coda):
        self.ricerca = ricerca
        self.tipi = tipi
        self.da_solo = da_solo
        self.coda = coda
        self.segmenti = []
        self.chiesto = False
        self.risposto = False
        self.fatti = []          # gia saltati o rifiutati: tornando indietro non si ripropongono
        self.finestra = None
        self.per = None          # segmento del pulsante a schermo

    def _chiedi(self, durata):
        try:
            risposta = httptools.downloadpage('%s?%s&duration_ms=%d' % (API, self.ricerca, durata * 1000),
                                              timeout=8, ignore_response_code=True, alfa_s=True)
            if risposta.code == 200:
                self.segmenti = leggi_segmenti(risposta.json, self.tipi, durata, self.coda)
            logger.info('Salta intro: %s, risposta %s, %d tempi' % (self.ricerca, risposta.code, len(self.segmenti)))
        except Exception as e:
            logger.error('Salta intro: TheIntroDB non letto: %s' % e)
        self.risposto = True

    def _adesso(self, tempo):
        for segmento in self.segmenti:
            if segmento[1] <= tempo < segmento[2] - MARGINE:
                return segmento
        return None

    def resta(self, tempo):
        # c'e' ancora qualcosa da proporre? Il controllo della riproduzione non smette prima
        return bool(self.finestra) or not self.risposto or any(
            s not in self.fatti and tempo < s[2] - MARGINE for s in self.segmenti)

    def in_finestra(self, finestra, tempo):
        # con la finestra del film successivo aperta il pulsante sta li dentro: Kodi da i comandi a una finestra sola
        self.chiudi()
        ora = self._adesso(tempo)
        if ora in self.fatti:
            ora = None
        if ora and (finestra.salta or ora[0] in self.da_solo):
            self._salta(ora)
            ora = None
        finestra.salta = False
        finestra.setProperty('salta', config.get_localized_string(TESTI[ora[0]]) if ora else '')

    def passo(self, tempo, durata):
        if not self.chiesto and durata >= DURATA_MINIMA:
            self.chiesto = True
            threading.Thread(target=self._chiedi, args=[int(durata)]).start()
        ora = self._adesso(tempo)
        if self.finestra:
            if self.finestra.premuto:
                self._salta(self.per)
                self._togli()
            elif self.finestra.chiuso:
                self.fatti.append(self.per)
                self._togli()
            elif ora != self.per:
                self.chiudi()
        if ora and ora not in self.fatti and not self.finestra:
            if ora[0] in self.da_solo:
                self._salta(ora)
            else:
                self.per = ora
                self.finestra = Pulsante('SkipButton.xml', config.get_runtime_path(), 'UpNext', '1080i')
                self.finestra.show()
                self.finestra.setProperty('label', config.get_localized_string(TESTI[ora[0]]))

    def _salta(self, segmento):
        self.fatti.append(segmento)
        xbmc.Player().seekTime(segmento[2])

    def _togli(self):
        self.finestra = self.per = None

    def chiudi(self):
        if self.finestra:
            self.finestra.close()
            self._togli()
