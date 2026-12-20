# -*- coding: utf-8 -*-
# Anime per il canale TMDb: trova l'episodio (o il film) nei siti anime partendo dall'id TMDB, senza confrontare i titoli.
#
# Come funziona:
#  1. una tabella (https://github.com/aandroide/Anime-ids, aggiornata ogni giorno) dice a quali schede AniList e
#     MyAnimeList corrisponde una stagione TMDB, e da quale episodio parte ogni scheda (scarto);
#  2. si cerca il titolo su AnimeUnity e tra i risultati si prende la scheda con lo stesso id AniList o MyAnimeList
#     (se esistono, sia quella doppiata in italiano sia quella sottotitolata);
#  3. dall'elenco episodi della scheda si prende l'episodio giusto e si chiedono i server al canale animeunity.
# Il canale chiede prima la versione doppiata in italiano; solo se non c'e (o non ha l'episodio) chiede la sottotitolata.
#
# Il canale TMDb chiama server(item) per ogni titolo e mette questi server dopo i player diretti (VixSrc, vidxgo).

import datetime
import json
import os
import re
import threading
import time
import traceback
from urllib.parse import urlencode
from concurrent import futures
from html import unescape

from core import filetools, httptools, scrapertools, support, tmdb
from platformcode import config, logger, platformtools

TABELLA_URL = 'https://raw.githubusercontent.com/aandroide/Anime-ids/master/anime_ids.json'
TABELLA_FILE = 'tmdb_anime_ids.json'
TABELLA_DURATA = 3 * 24 * 3600    # secondi prima di riscaricare la tabella
RICERCHE_MAX = 3                  # titoli diversi da provare nella ricerca del sito
TIPI_SERIE = ('TV', 'ONA')               # schede che contengono gli episodi normali di una serie
TIPI_FUORI_STAGIONE = ('OVA', 'MOVIE')   # schede che la tabella lega a una stagione ma non sono episodi della serie

IMMAGINI = 'https://image.tmdb.org/t/p/original'

_MEMORIA = {}


# Tabella

def _percorso():
    return filetools.join(config.get_data_path(), TABELLA_FILE)


def _tabella():
    # la tabella in memoria; dal file se e recente, altrimenti riscaricata. Se lo scaricamento non riesce si usa
    # quella vecchia: meglio una tabella di qualche giorno fa che nessuna.
    if 'tabella' in _MEMORIA:
        return _MEMORIA['tabella']
    vecchia = {}
    try:
        if filetools.isfile(_percorso()):
            vecchia = json.loads(filetools.read(_percorso()) or '{}')
    except Exception:
        vecchia = {}
    valida = isinstance(vecchia, dict) and isinstance(vecchia.get('tv'), dict)
    if valida and time.time() - (vecchia.get('scaricata') or 0) < TABELLA_DURATA:
        _MEMORIA['tabella'] = vecchia
        return vecchia
    try:
        nuova = json.loads(httptools.downloadpage(TABELLA_URL).data)
        if isinstance(nuova.get('tv'), dict) and len(nuova['tv']) > 1000:
            nuova['scaricata'] = time.time()
            filetools.write(_percorso(), json.dumps(nuova, separators=(',', ':')))
            _MEMORIA['tabella'] = nuova
            logger.info('tmdb anime: tabella scaricata, %d serie' % len(nuova['tv']))
            return nuova
    except Exception:
        logger.error('tmdb anime: tabella non scaricata')
    _MEMORIA['tabella'] = vecchia if valida else {}
    return _MEMORIA['tabella']


def scheda(tmdb_id, stagione=None, episodio=None):
    # dall'id TMDB alla scheda del sito: restituisce (id AniList, id MyAnimeList, episodio nella scheda) oppure None.
    # Per i film episodio e None.
    tabella = _tabella()
    if not tabella or not tmdb_id:
        return None
    if not (stagione and episodio):
        voci = (tabella.get('film') or {}).get(str(tmdb_id)) or []
        return (voci[0][0], voci[0][1], None) if voci else None
    voci = [v for v in (tabella.get('tv') or {}).get(str(tmdb_id)) or []
            if v[0] == stagione and v[4] not in TIPI_FUORI_STAGIONE]
    # una stagione TMDB puo essere divisa in piu schede: vale quella con lo scarto piu alto sotto l'episodio cercato
    adatte = [v for v in voci if (v[3] or 0) < episodio]
    if adatte:
        scelta = max(adatte, key=lambda v: v[3] or 0)
        return scelta[1], scelta[2], episodio - (scelta[3] or 0)
    # serie lunghe (Detective Conan, One Piece, Naruto...): TMDB le divide in stagioni, AniList e i siti hanno una scheda
    # sola con gli episodi numerati di fila. Nella tabella quella scheda non ha stagione: si usa il numero assoluto.
    intere = [v for v in (tabella.get('tv') or {}).get(str(tmdb_id)) or [] if v[0] is None and v[4] in TIPI_SERIE]
    if len(intere) == 1:
        assoluto = _numero_assoluto(tmdb_id, stagione, episodio, intere[0][2])
        if assoluto:
            return intere[0][1], intere[0][2], assoluto
    return None


def da_id(anilist=None, mal=None):
    # al contrario di scheda: dalla scheda AniList o MyAnimeList all'id TMDB. Restituisce ('tvshow' o 'movie', id TMDB)
    # oppure None. Serve ai canali anime quando TMDB non trova il titolo scritto dal sito (special, stagioni con numero).
    tabella = _tabella()
    if not tabella:
        return None
    if 'indice' not in _MEMORIA:
        indice = {}
        for tmdb_id, voci in (tabella.get('film') or {}).items():
            for v in voci:
                indice.setdefault(('a', v[0]), ('movie', tmdb_id))
                indice.setdefault(('m', v[1]), ('movie', tmdb_id))
        for tmdb_id, voci in (tabella.get('tv') or {}).items():
            for v in voci:
                indice.setdefault(('a', v[1]), ('tvshow', tmdb_id))
                indice.setdefault(('m', v[2]), ('tvshow', tmdb_id))
        indice.pop(('a', None), None)
        indice.pop(('m', None), None)
        _MEMORIA['indice'] = indice
    indice = _MEMORIA['indice']
    for chiave in (('a', anilist), ('m', mal)):
        try:
            trovato = indice.get((chiave[0], int(chiave[1])))
        except (TypeError, ValueError):
            trovato = None
        if trovato:
            return trovato
    return None


def _numero_assoluto(tmdb_id, stagione, episodio, mal=None):
    # numero dell'episodio contando di fila le stagioni TMDB precedenti (senza la stagione 0 degli speciali).
    # La posizione nella stagione si legge dall'elenco degli episodi: cosi funziona sia se TMDB riparte da 1 a ogni
    # stagione, sia se continua la numerazione. Due richieste a TMDB, tenute in cache da core/tmdb.
    try:
        base = '%s/tv/%s' % (tmdb.host, tmdb_id)
        serie = tmdb.Tmdb.get_json('%s?api_key=%s' % (base, tmdb.api)) or {}
        precedenti = sum(s.get('episode_count') or 0 for s in serie.get('seasons') or []
                         if 0 < (s.get('season_number') or 0) < stagione)
        dati = tmdb.Tmdb.get_json('%s/season/%s?api_key=%s' % (base, stagione, tmdb.api)) or {}
        numeri = [e.get('episode_number') for e in dati.get('episodes') or []]
        posizione = numeri.index(episodio) + 1 if episodio in numeri else episodio
        for e in dati.get('episodes') or []:
            if e.get('episode_number') == episodio:
                logger.info('tmdb anime: TMDB %dx%d si intitola "%s", andato in onda il %s' % (
                    stagione, episodio, e.get('name'), e.get('air_date')))
        logger.info('tmdb anime: scheda unica, %dx%02d e l\'episodio %d contando di fila' % (stagione, episodio, precedenti + posizione))
        giapponese = _numero_mal(tmdb_id, mal, stagione, episodio, precedenti + posizione)
        if giapponese:
            logger.info('tmdb anime: per data di messa in onda e l\'episodio %d' % giapponese)
            return giapponese
        return precedenti + posizione
    except Exception:
        logger.error('tmdb anime: numero assoluto non calcolato')
        return None


def e_anime(tmdb_id, serie=True):
    tabella = _tabella()
    return str(tmdb_id) in ((tabella.get('tv') if serie else tabella.get('film')) or {})


# AnimeUnity

def _titoli(item, tipo, tmdb_id):
    # titoli con cui cercare nel sito: quello mostrato, poi quello inglese di TMDB, poi senza sottotitolo
    nomi = [item.contentSerieName or item.contentTitle or item.fulltitle or '']
    try:
        dati = tmdb.Tmdb.get_json('%s/%s/%s?api_key=%s&language=en-US' % (tmdb.host, tipo, tmdb_id, tmdb.api)) or {}
        nomi += [dati.get('name') or dati.get('title') or '', dati.get('original_name') or dati.get('original_title') or '']
    except Exception:
        logger.error('tmdb anime: titolo inglese non letto')
    nomi += [n.split(':')[0] for n in list(nomi) if ':' in n]
    puliti = []
    for n in nomi:
        n = (n or '').strip()
        latino = all(ord(c) < 0x250 or not c.isalpha() for c in n)
        if n and latino and n.lower() not in [p.lower() for p in puliti]:
            puliti.append(n)
    return puliti[:RICERCHE_MAX]


def _versioni(record):
    # AnimeUnity (sito nuovo): una scheda sola con le lingue disponibili in 'variants'
    codici = [v.get('language') for v in record.get('variants') or [] if v.get('language')]
    versioni = []
    if 'ita' in codici:
        versioni.append('ITA')
    if any(c != 'ita' for c in codici) or not codici:
        versioni.append('Sub-ITA')
    return versioni


def _cerca(canale, testo):
    url = '%s/api/archive?%s' % (canale.host, urlencode([('query', testo)]))
    risposta = httptools.downloadpage(url, headers=canale.headers)
    return json.loads(risposta.data).get('data') or []


def _schede_sito(canale, titoli, anilist, mal):
    # le schede di AnimeUnity con lo stesso id (di solito una sottotitolata e, se esiste, una doppiata)
    for testo in titoli:
        try:
            trovate = [r for r in _cerca(canale, testo)
                       if (anilist and r.get('anilist_id') == anilist) or (mal and r.get('mal_id') == mal)]
        except Exception:
            logger.error('tmdb anime: ricerca "%s" non riuscita' % testo)
            continue
        logger.info('tmdb anime: ricerca "%s", %d schede con lo stesso id' % (testo, len(trovate)))
        if trovate:
            return trovate
    return []


def _api(canale, percorso, parametri=None):
    url = canale.host + percorso + (('?' + urlencode(parametri)) if parametri else '')
    try:
        return json.loads(httptools.downloadpage(url, headers=canale.headers).data) or {}
    except Exception:
        logger.error('tmdb anime: richiesta %s non riuscita' % url)
        return {}


def _tutti_episodi(canale, anime_id):
    # l'API da 120 puntate per volta; il nome del parametro di partenza si riconosce da solo
    percorso = '/api/anime/%s/episodes' % anime_id
    prima = _api(canale, percorso)
    episodi = list(prima.get('episodes') or [])
    totale = prima.get('total') or len(episodi)
    if totale <= len(episodi) or not episodi:
        return episodi
    primo_id = episodi[0].get('id')
    nome_ok = None
    while len(episodi) < totale:
        altri = []
        for nome in ([nome_ok] if nome_ok else ['start', 'start_range', 'offset', 'from']):
            altri = _api(canale, percorso, [(nome, len(episodi) + 1)]).get('episodes') or []
            if altri and altri[0].get('id') != primo_id:
                nome_ok = nome
                break
            altri = []
        if not altri:
            break
        episodi += altri
    return episodi


def _video(episodio, versione):
    # il video della puntata nella versione voluta: 'ITA' oppure 'Sub-ITA' (qualsiasi lingua diversa da ita)
    for v in episodio.get('videos') or []:
        if v.get('scws_id') and not v.get('is_hidden') and (v.get('language') == 'ita') == (versione == 'ITA'):
            return v
    return None


def _id_episodio(canale, record, numero):
    # episodio del sito (con i video ita/jpn): l'API da 120 puntate per volta, quindi per i numeri bassi
    # basta la prima richiesta, per gli altri si scaricano tutte.
    # Nel log restano numero e video dell'episodio scelto, per controllare l'abbinamento.
    if numero <= 120:
        elenco = _api(canale, '/api/anime/%s/episodes' % record['id']).get('episodes') or []
    else:
        elenco = _tutti_episodi(canale, record['id'])
    for e in elenco:
        if str(e.get('number')) == str(numero):
            logger.info('tmdb anime: animeunity scheda %s, episodio %s id %s video %s' % (
                record.get('slug'), e.get('number'), e.get('id'),
                ', '.join('%s=%s' % (v.get('language'), v.get('id')) for v in e.get('videos') or [])))
            return e
    return None


def _canale(nome):
    try:
        canale = platformtools.channelImport(nome)
    except Exception:
        canale = None
    if not canale or not hasattr(canale, 'findvideos'):
        logger.info('tmdb anime: canale %s non disponibile' % nome)
        return None
    return canale


def _marca(elenco, lingua, nome):
    # solo i server veri, con lingua e nome del sito da mostrare nella finestra dei server di S4Me
    buoni = []
    for s in elenco or []:
        if not s.server:
            continue
        s.extraInfo = lingua
        s.ch_name = s.ch_name or nome
        s.serverName = s.serverName or re.sub(r'\[[^\]]*\]', '', s.title or '').strip() or nome
        buoni.append(s)
    return buoni


def _da_animeunity(item, anilist, mal, numero, titoli, serie, lingua=None):
    # lingua: 'ITA' solo la versione doppiata, 'Sub-ITA' solo quella sottotitolata, None tutte e due
    canale = _canale('animeunity')
    if not canale:
        return []
    chiave = ('schede', anilist, mal)
    if chiave not in _MEMORIA:  # la ricerca nel sito si fa una volta sola, anche se poi si chiede l'altra lingua
        _MEMORIA[chiave] = _schede_sito(canale, titoli, anilist, mal)
    risultato = []
    for record in _MEMORIA[chiave]:
        try:
            base = '%s/anime/%s-%s' % (canale.host, record.get('id'), record.get('slug'))
            episodio_sito = _id_episodio(canale, record, numero) if serie else None
            if serie and not episodio_sito:
                logger.info('tmdb anime: animeunity, la scheda %s non ha l\'episodio %d' % (record.get('slug'), numero))
                continue
            for versione in _versioni(record):
                if lingua and versione != lingua:
                    continue
                # la puntata (o la prima, per i film) nella versione voluta
                scelto = episodio_sito or (_tutti_episodi(canale, record['id']) or [{}])[0]
                video = _video(scelto, versione)
                if not video:
                    logger.info('tmdb anime: animeunity, %s senza la versione %s' % (
                        ('episodio %d' % numero) if serie else 'film', versione))
                    continue
                url = '%s/%s' % (base, video.get('id'))
                voce = item.clone(channel='animeunity', action='findvideos', url=url, global_search=True,
                                  contentLanguage=versione, scws_id=video.get('scws_id'))
                nome_sito = 'AnimeUnity' + (' ep. %s' % episodio_sito.get('number') if serie else '')
                risultato += _marca(canale.findvideos(voce), versione, nome_sito)
        except Exception:
            import traceback
            logger.error('tmdb anime: animeunity, scheda %s non letta\n%s' % (record.get('slug'), traceback.format_exc()))
    return risultato


def _numeri_divisi(tmdb_id, stagione, episodio, anilist, mal):
    # i numeri di AnimeUnity dell'episodio TMDB quando la scheda unica divide gli speciali; lista vuota altrimenti
    try:
        trovata = _scheda_tmdb(anilist, mal)
        if not trovata or trovata[1][0] is not None:
            return []
        elenco = _elenco_parti(tmdb_id)[0]
        numeri = [n for n, voce in enumerate(elenco, 1) if voce[:2] == (stagione, episodio)]
        if not numeri or not _speciali_divisi(tmdb_id, 'animeunity', mal, numeri[-1]):
            return []
        _prova('canale TMDb: %sx%s con gli speciali divisi = puntata %s di AnimeUnity', stagione, episodio,
               ', '.join(str(n) for n in numeri))
        return numeri
    except Exception:
        logger.error('anime: speciali non contati\n%s' % traceback.format_exc())
        return []


def server(item, lingua=None):
    # i server di AnimeUnity per l'episodio o il film dell'item TMDb; lista vuota se non e un anime o non si trova.
    # lingua: 'ITA' o 'Sub-ITA' per avere solo quella versione (il canale chiede prima ITA, poi Sub-ITA)
    inizio = time.time()
    tmdb_id = item.tmdb or item.infoLabels.get('tmdb_id') or item.infoLabels.get('tmdb_id_show')
    serie = bool(item.season and item.episode)
    stagione = int(item.season) if serie else None
    episodio = int(item.episode) if serie else None
    trovata = scheda(tmdb_id, stagione, episodio)
    if not trovata:
        if e_anime(tmdb_id, serie):
            logger.info('tmdb anime: id TMDB %s e nella tabella ma senza una scheda per %s' % (
                tmdb_id, ('%sx%s' % (stagione, episodio)) if serie else 'il film'))
        return []
    anilist, mal, numero = trovata
    logger.info('tmdb anime: id TMDB %s%s corrisponde a AniList %s, MyAnimeList %s%s' % (
        tmdb_id, (' %dx%02d' % (stagione, episodio)) if serie else '', anilist, mal,
        (', episodio %d della scheda' % numero) if serie else ''))
    titoli = _titoli(item, 'tv' if serie else 'movie', tmdb_id)
    # prima il doppiato in italiano, poi il sottotitolato
    numeri = _numeri_divisi(tmdb_id, stagione, episodio, anilist, mal) if serie else []
    risultato = []
    for parte, n in enumerate(numeri or [numero], 1):
        trovati = _da_animeunity(item, anilist, mal, n, titoli, serie, lingua)
        if len(numeri) > 1:            # speciale che il sito ha in piu video
            for s in trovati:
                s.serverName = '%s parte %d/%d' % (s.serverName, parte, len(numeri))
        risultato += trovati
    risultato = sorted(risultato, key=lambda s: 0 if s.extraInfo == 'ITA' else 1)
    logger.info('tmdb anime: %s%d server (%s) in %.1f secondi' % (
        ('richiesto %s, ' % lingua) if lingua else '', len(risultato),
        ', '.join(s.extraInfo for s in risultato) or 'nessuno', time.time() - inizio))
    return risultato

# Numerazione giapponese e internazionale: i siti di solito contano come in Giappone (quella di MyAnimeList), dove uno
# speciale da un'ora e un episodio solo; TMDB lo divide in due (numerazione internazionale, usata anche in Italia).
# Contando di fila, da quel punto in poi i titoli sarebbero spostati. Si abbina allora per data di prima messa in onda.

MAL_EPISODI = 'https://myanimelist.net/anime/%s/_/episode?offset=%d'    # elenco episodi con le date, 100 per pagina
MAL_DURATA = 24 * 3600          # secondi prima di rileggere l'ultima pagina, quella che cresce
MAL_TOLLERANZA = 5              # episodi appena usciti che MyAnimeList puo non avere ancora
MESI = ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec')


def _leggi_mal(html):
    # ({numero: 'AAAA-MM-GG'}, numero di pagine) dalla pagina degli episodi di MyAnimeList
    date = {}
    for riga in html.split('<tr class="episode-list-data"')[1:]:
        numero = re.search(r'<td class="episode-number[^"]*"[^>]*>\s*(\d+)\s*</td>', riga)
        giorno = re.search(r'<td class="episode-aired[^"]*"[^>]*>\s*([A-Za-z]{3}) (\d{1,2}), (\d{4})\s*</td>', riga)
        if numero and giorno and giorno.group(1).lower() in MESI:      # niente strptime: in Kodi non e sicuro nei thread
            date[int(numero.group(1))] = '%s-%02d-%02d' % (
                giorno.group(3), MESI.index(giorno.group(1).lower()) + 1, int(giorno.group(2)))
    totale = re.search(r'>Episodes</h2>\s*<span[^>]*>\(([\d,]+)/', html)
    totale = int(totale.group(1).replace(',', '')) if totale else max(date or [0])
    return date, max(1, (totale + 99) // 100)


def _pagina_mal(mal, pagina):
    # (date degli episodi della pagina {numero: 'AAAA-MM-GG'}, numero di pagine); None se non si legge
    percorso = filetools.join(config.get_data_path(), 'mal_%s_%s.json' % (mal, pagina))
    vecchia = None
    try:
        if filetools.isfile(percorso):
            vecchia = json.loads(filetools.read(percorso))
            # le pagine piene non cambiano piu
            if len(vecchia['date']) >= 100 or time.time() - vecchia['letta'] < MAL_DURATA:
                return dict((int(n), d) for n, d in vecchia['date'].items()), vecchia['pagine']
    except Exception:
        vecchia = None
    for tentativo in range(2):
        try:
            html = httptools.downloadpage(MAL_EPISODI % (mal, (pagina - 1) * 100), timeout=10).data
            date, pagine = _leggi_mal(html)
            if date:
                filetools.write(percorso, json.dumps({'date': date, 'pagine': pagine, 'letta': time.time()}))
                return date, pagine
        except Exception:
            logger.error('anime: MyAnimeList\n%s' % traceback.format_exc())
        time.sleep(1)
    logger.error('anime: date degli episodi di MyAnimeList %s non lette' % mal)
    if vecchia:
        return dict((int(n), d) for n, d in vecchia['date'].items()), vecchia['pagine']
    return None


def _date_mal(mal, pagine_volute):
    # date delle pagine chieste e numero dell'ultimo episodio noto a MyAnimeList: (date, ultimo) oppure None
    prima = _pagina_mal(mal, 1)
    if not prima:
        return None
    pagine = prima[1]
    date = {}
    for p in sorted(set([1, pagine] + [p for p in pagine_volute if 0 < p <= pagine])):
        letta = _pagina_mal(mal, p)
        if not letta:
            return None
        date.update(letta[0])
    return (date, max(date)) if date else None


def _giorni_vicini(giorno):
    try:
        base = datetime.date(*[int(x) for x in giorno.split('-')])
        return [giorno] + [(base + datetime.timedelta(d)).isoformat() for d in (-1, 1)]
    except (ValueError, TypeError):
        return [giorno]


def _abbina_data(numero, date, stagioni, episodi_di):
    # (stagione, episodio, numero di episodi TMDB coperti) dell'episodio MyAnimeList 'numero', o None se non e sicuro.
    # stagioni: [(numero, data di inizio)]; episodi_di(stagione): {episodio: dati TMDB}
    giorno = date.get(numero)
    if not giorno:
        return None
    stesso_giorno = sorted(n for n in date if date[n] == giorno)
    vicini = _giorni_vicini(giorno)
    iniziate = [n for n, inizio in stagioni if inizio and inizio <= max(vicini)]
    for data in vicini:
        trovati = [(s, e) for s in iniziate[-2:] for e, dati in sorted(episodi_di(s).items())
                   if dati.get('air_date') == data]
        if not trovati:
            continue
        posizione = stesso_giorno.index(numero)
        if len(trovati) == len(stesso_giorno):
            return trovati[posizione] + (1,)
        if len(stesso_giorno) == 1:              # speciale che TMDB divide: il video del sito li contiene tutti
            return trovati[0] + (len(trovati),)
        return None
    return None


def _stagioni_di(serie):
    return sorted((s.get('season_number'), s.get('air_date') or '') for s in serie.get('seasons') or []
                  if (s.get('season_number') or 0) > 0)


def ultimo_numero(elementi):
    numeri = [int(n) for n in (str(e.number or '').strip() for e in elementi) if n.isdigit()]
    return max(numeri) if numeri else None


def _prova(testo, *valori):
    # righe per le prove: si cercano nel log di Kodi con ANIME-TEST
    try:
        logger.info('ANIME-TEST ' + testo % valori)
    except Exception:
        pass


def lingua_file(nome):
    # i siti dichiarano una lingua sola per tutta la scheda, ma alcune (Detective Conan) hanno le prime puntate doppiate:
    # la lingua vera si legge dal nome del file (..._ITA.mp4 o ..._SUB_ITA.mp4). '' se il nome non la dice
    nome = (nome or '').split('|')[0].split('?')[0].rsplit('/', 1)[-1].upper()
    if 'SUB_ITA' in nome:
        return 'Sub-ITA'
    if '_ITA.' in nome or '_ITA_' in nome:
        return 'ITA'
    return ''


def _numero_mal(tmdb_id, mal, stagione, episodio, posizione):
    # per il canale TMDb: il numero MyAnimeList dell'episodio TMDB, cercato per data. posizione = numero contando
    # di fila le stagioni TMDB, che non e mai piu basso di quello giapponese
    if not mal:
        return None
    giorno = (_stagione(tmdb_id, stagione, tmdb.def_lang).get(episodio) or {}).get('air_date')
    _prova('canale TMDb: cerco %sx%s, data TMDB %s, scheda MyAnimeList %s', stagione, episodio, giorno, mal)
    if not giorno:
        _prova('canale TMDb: TMDB non ha la data, uso la posizione %s', posizione)
        return None
    pagina = (posizione - 1) // 100 + 1
    letti = _date_mal(mal, [pagina, pagina - 1, pagina - 2])
    if not letti:
        _prova('canale TMDb: date MyAnimeList non lette, uso la posizione %s', posizione)
        return None
    date = letti[0]
    for data in _giorni_vicini(giorno):
        trovati = sorted(n for n in date if date[n] == data)
        if trovati:
            stessi = sorted(e for e, d in _stagione(tmdb_id, stagione, tmdb.def_lang).items() if d.get('air_date') == giorno)
            numero = trovati[min(stessi.index(episodio), len(trovati) - 1)]
            _prova('canale TMDb: %sx%s del %s = puntata giapponese %s (%s)', stagione, episodio, giorno, numero, data)
            return numero
    _prova('canale TMDb: nessuna puntata MyAnimeList il %s, uso la posizione %s', giorno, posizione)
    return None


# Speciali lunghi: in Giappone uno speciale da un'ora e un episodio solo, i siti italiani di solito lo dividono in
# due (numerazione internazionale). TMDB lo tiene intero, ma ne da la durata: contando due volte le puntate doppie si
# ottiene il numero del sito. Vale solo per le serie a numerazione continua. Se un video dimostra che la scheda non
# divide gli speciali (dura quanto lo speciale intero) la cosa resta scritta e si torna alla numerazione giapponese.

SCHEDE_FILE = 'tmdb_anime_intere.json'
DIVIDI_SPECIALI = False     # il sito decide, non TMDB: le parti non si ricavano piu dalle durate di TMDB (i siti numerano come vogliono)
DOPPIA_DA = 1.7             # una puntata e doppia se dura almeno questo multiplo di quella tipica


def _durata_tipica(durate):
    durate = sorted(d for d in durate if d)
    return durate[len(durate) // 2] if durate else 0


def _elenco_parti(tmdb_id):
    # ([(stagione, episodio, parte, parti)], durata tipica in minuti): la posizione n-1 e la puntata n di un sito che
    # divide gli speciali. ([], 0) se le stagioni di TMDB non si leggono tutte o non c'e una durata tipica
    chiave = ('parti', str(tmdb_id))
    if chiave in _MEMORIA:
        return _MEMORIA[chiave]
    serie = tmdb.Tmdb.get_json('%s/tv/%s?api_key=%s' % (tmdb.host, tmdb_id, tmdb.api)) or {}
    stagioni = sorted(s.get('season_number') for s in serie.get('seasons') or []
                      if (s.get('season_number') or 0) > 0 and s.get('episode_count'))
    with futures.ThreadPoolExecutor(max_workers=8) as gruppo:
        lette = list(gruppo.map(lambda n: _stagione(tmdb_id, n, tmdb.def_lang), stagioni))
    if not lette or not all(lette):
        return [], 0
    tipica = _durata_tipica([e.get('runtime') for dati in lette for e in dati.values()])
    if tipica < 15:
        return [], 0
    elenco = []
    for stagione, dati in zip(stagioni, lette):
        for episodio in sorted(dati):
            durata = dati[episodio].get('runtime') or 0
            parti = int(round(float(durata) / tipica)) if durata >= DOPPIA_DA * tipica else 1
            elenco += [(stagione, episodio, parte, parti) for parte in range(1, parti + 1)]
    _MEMORIA[chiave] = (elenco, tipica)
    return elenco, tipica


def _schede_intere():
    # schede che non dividono gli speciali: {'canale|id MyAnimeList': True}
    try:
        percorso = filetools.join(config.get_data_path(), SCHEDE_FILE)
        if filetools.isfile(percorso):
            return json.loads(filetools.read(percorso) or '{}')
    except Exception:
        logger.error('anime: elenco delle schede non letto')
    return {}


def controlla_durata(item, secondi):
    # chiamata durante la riproduzione: una meta di speciale che dura quanto lo speciale intero vuol dire che questa
    # scheda non divide, quindi segue la numerazione giapponese
    tipica = item.anime_doppia
    if not tipica or secondi < int(tipica) * 60 * DOPPIA_DA:
        return
    try:
        schede = _schede_intere()
        schede['%s|%s' % (item.channel, item.anime_mal)] = True
        filetools.write(filetools.join(config.get_data_path(), SCHEDE_FILE), json.dumps(schede))
        _prova('%s, scheda MyAnimeList %s: il video dura %d minuti, non divide gli speciali. Riapri l\'elenco',
               item.channel, item.anime_mal, secondi // 60)
    except Exception:
        logger.error('anime: scheda non salvata')


def _speciali_divisi(tmdb_id, canale, mal, fino_a):
    # elenco delle parti se la scheda divide gli speciali e prima della puntata 'fino_a' ce n'e almeno uno, altrimenti
    # None (i due conteggi coincidono o la scheda segue il Giappone: vale il metodo delle date)
    if not DIVIDI_SPECIALI:
        return None
    elenco, tipica = _elenco_parti(tmdb_id)
    if not any(voce[3] > 1 for voce in elenco[:fino_a]):
        return None
    if _schede_intere().get('%s|%s' % (canale, mal)):
        _prova('%s, scheda MyAnimeList %s: non divide gli speciali (verificato dalla durata)', canale, mal)
        return None
    return elenco, tipica


def _senza_parte(nome):
    return re.sub(r'\s*[(\[](?:\d\s*/\s*\d|(?:parte|part)\s*\d|prima parte|seconda parte)[)\]]$', '', nome,
                  flags=re.IGNORECASE)


# Canali anime (animeunity, animeworld): dalla scheda del sito alla numerazione e ai titoli di TMDB.
# Servono per mostrare il titolo dell'episodio, per dare a Trakt l'id giusto e per l'episodio successivo.

def _scheda_tmdb(anilist=None, mal=None):
    # (id TMDB, voce della tabella) della scheda AniList o MyAnimeList; voce e [stagione, anilist, mal, scarto, tipo]
    voci = (_tabella() or {}).get('tv') or {}
    for posizione, valore in ((1, anilist), (2, mal)):
        try:
            valore = int(valore)
        except (TypeError, ValueError):
            continue
        for tmdb_id, elenco in voci.items():
            for v in elenco:
                if v[posizione] == valore:
                    return tmdb_id, v
    return None


def _stagione(tmdb_id, stagione, lingua):
    url = '%s/tv/%s/season/%s?api_key=%s&language=%s' % (tmdb.host, tmdb_id, stagione, tmdb.api, lingua)
    return dict((e.get('episode_number'), e) for e in (tmdb.Tmdb.get_json(url) or {}).get('episodes') or [])


def _generico(nome):
    # TMDB senza titolo tradotto scrive "Episodio 5" o "Episode 5"
    return not nome or bool(re.match(r'^(?:Episodio|Episode)\s+\d+$', nome))


def _numeri_sito(valore):
    # numero dell'episodio sul sito: [n] per un episodio, [primo, ultimo] per un video con due numeri ("786-787"),
    # [] se non e un numero
    m = re.match(r'^\s*(\d+)\s*(?:-\s*(\d+)\s*)?$', str(valore or ''))
    if not m:
        return []
    return [int(n) for n in m.groups() if n]


def numera(elementi, anilist=None, mal=None, ultimo=None, giapponese=None):
    # elementi: lista di (item, numero dell'episodio sul sito). Dove la tabella e TMDB hanno l'episodio, scrive
    # stagione, episodio, titolo e id TMDB; gli altri restano come li ha scritti il sito.
    # ultimo: numero piu alto della scheda, quando in elementi ce n'e solo una parte
    # giapponese: True o False se si sa gia quale numerazione usa il sito, None per capirlo dai numeri
    try:
        trovata = _scheda_tmdb(anilist, mal)
        if not trovata:
            _prova('anilist %s mal %s non in tabella: restano i titoli del sito', anilist, mal)
            return
        tmdb_id, voce = trovata
        stagione, scarto, tipo = voce[0], voce[3] or 0, voce[4]
        _prova('anilist %s mal %s: TMDB %s, stagione tabella %s, scarto %s, tipo %s, episodi da numerare %s',
               anilist, mal, tmdb_id, stagione, scarto, tipo, len(elementi))
        if stagione and tipo in TIPI_FUORI_STAGIONE:
            return
        if stagione is None and tipo not in TIPI_SERIE:
            return
        conteggi = []
        stagioni = []
        date = None            # date di MyAnimeList, solo se il sito segue la numerazione giapponese
        divisi = None          # (elenco delle parti, durata tipica) se il sito divide gli speciali
        if stagione is None:
            serie = tmdb.Tmdb.get_json('%s/tv/%s?api_key=%s' % (tmdb.host, tmdb_id, tmdb.api)) or {}
            conteggi = sorted((s.get('season_number'), s.get('episode_count') or 0)
                              for s in serie.get('seasons') or [] if (s.get('season_number') or 0) > 0)
            stagioni = _stagioni_di(serie)
            numeri = [n for x in elementi for n in _numeri_sito(x[1]) if n > 0]
            if not numeri:
                return
            massimo = max(numeri + [ultimo or 0])
            divisi = None if giapponese else _speciali_divisi(tmdb_id, elementi[0][0].channel, voce[2], massimo)
            if divisi:
                _prova('ultimo numero del sito %s: il sito divide gli speciali lunghi, li conto doppi', massimo)
        if stagione is None and not divisi and giapponese is not False:
            letti = _date_mal(voce[2], [(n - 1) // 100 + 1 for n in numeri]) if voce[2] else None
            if not letti:
                _prova('date MyAnimeList non lette: restano i titoli del sito')
                return             # senza le date non si sa quale numerazione sia: meglio i titoli del sito
            # piu episodi di quanti ne conta il Giappone: il sito usa la numerazione internazionale, come TMDB
            if giapponese or max(numeri + [ultimo or 0]) <= letti[1] + MAL_TOLLERANZA:
                date = letti[0]
            _prova('ultimo numero del sito %s, ultimo di MyAnimeList %s: numerazione %s',
                   max(numeri + [ultimo or 0]), letti[1], 'giapponese, abbino per data' if date is not None else
                   'internazionale, conto le stagioni TMDB')
        lette = {}
        inglesi = {}

        def leggi(memoria, numero_stagione, lingua):
            if numero_stagione not in memoria:
                memoria[numero_stagione] = _stagione(tmdb_id, numero_stagione, lingua)
            return memoria[numero_stagione]

        if len(elementi) > 100 and stagione is None:
            with futures.ThreadPoolExecutor(max_workers=8) as gruppo:
                numeri = [n for n, _ in conteggi]
                for n, dati_stagione in zip(numeri, gruppo.map(lambda n: _stagione(tmdb_id, n, tmdb.def_lang), numeri)):
                    lette[n] = dati_stagione

        righe = [0]            # nel log al massimo 40 episodi per elenco

        def riga(testo, *valori):
            righe[0] += 1
            if righe[0] <= 40:
                _prova(testo, *valori)

        def abbina(numero):
            # (stagione, episodio, parti, parte, meta) di TMDB per un numero del sito, None se non c'e
            parti = 1
            parte, meta = 1, 1     # quale parte di uno speciale diviso
            if divisi:
                if numero > len(divisi[0]):
                    riga('sito %s: TMDB non arriva a questo numero, resta il titolo del sito', numero)
                    return None
                s, episodio, parte, meta = divisi[0][numero - 1]
            elif date is not None:
                abbinato = _abbina_data(numero, date, stagioni, lambda n: leggi(lette, n, tmdb.def_lang))
                if not abbinato:
                    riga('sito %s, data %s: nessun episodio TMDB sicuro, resta il titolo del sito', numero, date.get(numero))
                    return None
                s, episodio, parti = abbinato
            elif stagione is None:
                resto, s, episodio = numero, None, None
                for n, quanti in conteggi:
                    if resto <= quanti:
                        ordinati = sorted(leggi(lette, n, tmdb.def_lang))
                        if resto <= len(ordinati):
                            s, episodio = n, ordinati[resto - 1]
                        break
                    resto -= quanti
                if s is None:
                    return None
            else:
                s, episodio = stagione, numero + scarto
            return s, episodio, parti, parte, meta

        for item, numero in elementi:
            estremi = _numeri_sito(numero)
            if not estremi or estremi[0] < 1:
                continue
            numero = estremi[0]
            abbinato = abbina(numero)
            if not abbinato:
                continue
            s, episodio, parti, parte, meta = abbinato
            if len(estremi) == 2:
                # un video del sito con due numeri ("786-787"): vale se i due numeri sono le due parti dello stesso
                # episodio TMDB, che allora e intero; se portano a episodi diversi resta il titolo del sito
                ultimo_abbinato = abbina(estremi[1])
                if not ultimo_abbinato or ultimo_abbinato[:2] != (s, episodio):
                    riga('sito %s: i due numeri non sono lo stesso episodio TMDB, resta il titolo del sito', '-'.join(map(str, estremi)))
                    continue
                parte, meta = 1, 1
                parti = 2          # il video ha tutto l'episodio: via "(1/2)" dal titolo TMDB
            dati = leggi(lette, s, tmdb.def_lang).get(episodio)
            if not dati:
                riga('sito %s: TMDB non ha %sx%s', numero, s, episodio)
                continue
            nome = dati.get('name') or ''
            if _generico(nome) and tmdb.def_lang != 'en':
                nome = (leggi(inglesi, s, 'en').get(episodio) or {}).get('name') or nome
            if _generico(nome):
                nome = 'Episodio %d' % episodio
            if parti > 1:          # "Titolo (1/2)": il video del sito ha tutte le parti
                nome = re.sub(r'\s*[(\[](?:1\s*/\s*\d|(?:parte|part)\s*1|prima parte)[)\]]$', '', nome, flags=re.IGNORECASE)
            if meta > 1:
                nome = '%s (parte %d/%d)' % (_senza_parte(nome), parte, meta)
                dati = dict(dati, runtime=divisi[1])
            item.anime_doppia = divisi[1] if meta > 1 else 0
            # il sito conta le parti come voci a se: ognuna ha il suo stato di visione (vedi platformtools.chiave_episodio)
            item.anime_parte = parte if meta > 1 else 0
            item.anime_parti = meta if meta > 1 else 0
            item.anime_mal = voce[2]
            riga('sito %s (data %s) = TMDB %sx%02d (data %s) %s', numero,
                 date.get(numero) if date is not None else '-', s, episodio, dati.get('air_date'), nome)
            _scrivi(item, tmdb_id, s, episodio, nome, dati)
    except Exception:
        logger.error('anime: titoli TMDB non letti\n%s' % traceback.format_exc())


def numera_stagioni(elementi, tmdb_id):
    # serie con i numeri di fila che la tabella non ha: si contano in ordine le stagioni di TMDB
    try:
        serie = tmdb.Tmdb.get_json('%s/tv/%s?api_key=%s' % (tmdb.host, tmdb_id, tmdb.api)) or {}
        conteggi = sorted((s.get('season_number'), s.get('episode_count') or 0)
                          for s in serie.get('seasons') or [] if (s.get('season_number') or 0) > 0)
        lette = {}
        for item, numero in elementi:
            resto = int(numero)
            for stagione, quanti in conteggi:
                if 0 < resto <= quanti:
                    if stagione not in lette:
                        lette[stagione] = _stagione(tmdb_id, stagione, tmdb.def_lang)
                    ordinati = sorted(lette[stagione])
                    if resto <= len(ordinati):
                        dati = lette[stagione][ordinati[resto - 1]]
                        nome = dati.get('name') or ''
                        _scrivi(item, tmdb_id, stagione, ordinati[resto - 1],
                                'Episodio %d' % ordinati[resto - 1] if _generico(nome) else nome, dati)
                    break
                resto -= quanti
    except Exception:
        logger.error('anime: stagioni TMDB non lette\n%s' % traceback.format_exc())


def _scrivi(item, tmdb_id, stagione, episodio, nome, dati):
    info = item.infoLabels
    if str(info.get('tmdb_id') or '') != str(tmdb_id):
        for chiave in ('imdb_id', 'imdbnumber', 'tvdb_id'):
            info.pop(chiave, None)
    item.contentType = 'episode'
    item.contentSeason = item.season = stagione
    item.contentEpisodeNumber = item.episode = episodio
    info = item.infoLabels
    info.update({'tmdb_id': str(tmdb_id), 'season': stagione, 'episode': episodio, 'mediatype': 'episode',
                 'title': nome})
    if dati.get('overview'):
        info['plot'] = item.plot = dati['overview']
    if dati.get('runtime'):
        info['duration'] = int(dati['runtime']) * 60
    item.immagine_episodio = (IMMAGINI + dati['still_path']) if dati.get('still_path') else ''
    item.title = support.typo('%dx%02d: %s' % (stagione, episodio, nome), 'bold')


MAL_SCHEDA = 'https://myanimelist.net/anime/%s/'
FILM_FILE = 'tmdb_anime_film.json'    # film cercati per titolo e data: {id MAL: id TMDB}
FILM_TOLLERANZA = 3                   # giorni tra la data di MyAnimeList e quella di TMDB
FILM_RICERCHE = 6
FILM_RIPROVA = 7 * 86400          # un film non trovato si ricerca dopo una settimana
_BLOCCO = threading.Lock()


def _scheda_mal(html):
    # (titoli, 'AAAA-MM-GG') dalla pagina di MyAnimeList; si legge il testo, senza dipendere dai tag
    testo = unescape(re.sub(r'<[^>]+>', '\n', html))
    giorno = re.search(r'\bAired:\s*([A-Za-z]{3}) +(\d{1,2}), (\d{4})', testo)
    if not giorno or giorno.group(1).lower() not in MESI:
        return [], ''
    data = '%s-%02d-%02d' % (giorno.group(3), MESI.index(giorno.group(1).lower()) + 1, int(giorno.group(2)))
    inglese = re.search(r'\bEnglish:\s*([^\n]+)', testo)
    romaji = re.search(r'<title>\s*(.*?)\s*-\s*MyAnimeList', html, re.S)
    return [t.strip() for t in (inglese.group(1) if inglese else '', unescape(romaji.group(1)) if romaji else '') if t.strip()], data


def _ricerche_film(titoli):
    # dal piu preciso al piu largo: senza "Movie 11", il solo sottotitolo, infine il nome della saga
    pulisci = lambda t: re.sub(r'\s*\b(?:the movie|movie|film)\s*\d+', '', t or '', flags=re.I).strip(' :-')
    nomi = [pulisci(t) for t in titoli]
    saghe = [n.split(':')[0].strip() for n in nomi if ':' in n]
    sottotitoli = [n.split(':', 1)[1].strip() for n in nomi if ':' in n]
    nomi += saghe + sottotitoli
    uniche = []
    for n in nomi:
        if n and n.lower() not in [u.lower() for u in uniche]:
            uniche.append(n)
    return uniche[:FILM_RICERCHE]


def _noti():
    try:
        percorso = filetools.join(config.get_data_path(), FILM_FILE)
        if filetools.isfile(percorso):
            return json.loads(filetools.read(percorso))
    except Exception:
        pass
    return {}


def _ricorda(chiave, valore):
    # piu thread scrivono lo stesso file. Valore: id TMDB, oppure il momento in cui non e stato trovato
    try:
        with _BLOCCO:
            noti = _noti()
            noti[chiave] = valore
            filetools.write(filetools.join(config.get_data_path(), FILM_FILE), json.dumps(noti))
    except Exception:
        logger.error('anime: film non memorizzato')


def _cerca_film(testo, anno=None):
    parametri = {'api_key': tmdb.api, 'query': testo, 'language': tmdb.def_lang}
    if anno:
        parametri['primary_release_year'] = anno
    dati = tmdb.Tmdb.get_json('%s/search/movie?%s' % (tmdb.host, urlencode(parametri))) or {}
    return [r for r in dati.get('results') or [] if 16 in (r.get('genre_ids') or [])]


def _film_tmdb(item, mal):
    # film che la tabella non ha (es. registrati tra gli speciali della serie): si cerca su TMDB tra i film usciti
    # quell'anno e vale solo un film d'animazione uscito negli stessi giorni indicati da MyAnimeList.
    # None se la scheda MyAnimeList non si legge, '' se su TMDB non c'e
    noto = _noti().get('mal:%s' % mal)
    if noto and not isinstance(noto, float):
        return noto
    titoli, data = _scheda_mal(httptools.downloadpage(MAL_SCHEDA % mal, timeout=10).data)
    if not data:
        logger.error('anime: scheda MyAnimeList %s non letta' % mal)
        return None
    uscita = datetime.date(*[int(n) for n in data.split('-')])
    for testo in _ricerche_film(titoli + [_titolo_sito(item)]):
        buoni = []
        for r in _cerca_film(testo, uscita.year):
            try:
                giorno = datetime.date(*[int(n) for n in r['release_date'].split('-')])
            except Exception:
                continue
            if abs((giorno - uscita).days) <= FILM_TOLLERANZA:
                buoni.append(r)
        _prova('film MAL %s uscito il %s, ricerca TMDB "%s": %d risultati validi', mal, data, testo, len(buoni))
        if len(buoni) == 1:
            _ricorda('mal:%s' % mal, str(buoni[0]['id']))
            return str(buoni[0]['id'])
    return ''


def _titolo_sito(item):
    titolo = item.fulltitle or item.contentTitle or item.title or ''
    return re.sub(r'\[[^\]]*\]|\((?:sub[ -]?)?ita\)|\bsub[ -]?ita\b|\bstreaming\b', '', titolo, flags=re.I).strip(' -:')


def _uguale(testo):
    # per confrontare i titoli: senza "Movie 11", punteggiatura e maiuscole
    testo = re.sub(r'\b(?:the movie|movie|film)\b(?:\s*\d+)?', ' ', testo or '', flags=re.I)
    return re.sub(r'[\W_]+', '', testo.lower(), flags=re.U)


def _film_titolo(item):
    # canali senza id anime: vale solo un film d'animazione con lo stesso identico titolo
    for testo in _ricerche_film([_titolo_sito(item)])[:3]:
        voluto = _uguale(_titolo_sito(item))
        buoni = [r for r in _cerca_film(testo)
                 if voluto in (_uguale(r.get('title')), _uguale(r.get('original_title')))]
        if len(buoni) == 1:
            return str(buoni[0]['id'])
    return ''


def id_film(item, anilist=None, mal=None):
    # ai film senza scheda TMDB (aperti dai menu) da l'id, che serve a Trakt
    try:
        trovato = da_id(anilist, mal)
        attuale = str(item.infoLabels.get('tmdb_id') or '')
        # l'id della serie, preso perche il film e tra i suoi speciali, non vale come id del film
        if attuale and not (trovato and trovato[0] == 'tvshow' and attuale == str(trovato[1])):
            return
        if trovato and trovato[0] == 'movie':
            nuovo = str(trovato[1])
        else:
            nuovo = _film_tmdb(item, mal) if mal else None
        if nuovo:
            item.infoLabels['tmdb_id'] = nuovo
        elif attuale:
            item.infoLabels.pop('tmdb_id', None)
        _prova('film MAL %s: id TMDB %s', mal, nuovo or 'non trovato')
    except Exception:
        logger.error('anime: id TMDB del film non letto\n%s' % traceback.format_exc())


def _e_film(it):
    return (it.contentType == 'movie' or bool(it.film) or 'movie' in str(it.type).lower()
            or 'film' in str(it.categories).lower()
            or bool(re.search(r'\b(?:movie|film)\b', it.fulltitle or '', re.I)))


def speciale(anilist=None, mal=None):
    # True se la tabella mette il titolo nella stagione 0 di una serie (special, OAV): non va mostrato con la
    # copertina e la trama della serie
    for voci in ((_tabella() or {}).get('tv') or {}).values():
        for v in voci:
            if v[0] == 0 and ((anilist and str(v[1]) == str(anilist)) or (mal and str(v[2]) == str(mal))):
                return True
    return False


def scheda_speciale(it, mal=None):
    # copertina e trama proprie dello special, se TMDB lo ha come film. Solo cio che si vede: tipo, azione e id
    # della voce restano, l'id di un film manderebbe fuori strada la numerazione e Trakt
    try:
        noto = (_film_tmdb(it, mal) if mal else '') or _film_titolo(it)
        if not noto:
            return
        prova = support.Item(contentType='movie', contentTitle=_titolo_sito(it))
        prova.infoLabels['tmdb_id'] = noto
        tmdb.set_infoLabels_item(prova, True)
        if not prova.infoLabels.get('title'):
            return
        it.thumbnail = prova.thumbnail or it.thumbnail
        it.fanart = prova.fanart or it.fanart
        trama = prova.infoLabels.get('plot')
        if trama and not (prova.infoLabels.get('plot_inglese') and it.infoLabels.get('plot')):
            it.infoLabels['plot'] = trama
    except Exception:
        logger.error('anime: scheda dello special non letta\n%s' % traceback.format_exc())


def _scheda_elenco(it, ids):
    try:
        noto = _noti().get('url:' + it.url)
        if isinstance(noto, float) and time.time() - noto < FILM_RIPROVA:
            return
        if not noto or isinstance(noto, float):
            anilist, mal = ids(it) if ids else (None, None)
            trovato = da_id(anilist, mal) if anilist or mal else None
            if trovato and trovato[0] == 'movie':
                noto = str(trovato[1])
            elif mal:
                noto = _film_tmdb(it, mal)
            else:
                noto = _film_titolo(it)
            if noto is None:
                return  # sito o MyAnimeList non raggiunti: si riprova la prossima volta
            _ricorda('url:' + it.url, noto or time.time())
        if not noto:
            return
        prova = support.Item(contentType='movie', contentTitle=_titolo_sito(it))
        prova.infoLabels['tmdb_id'] = noto
        if it.infoLabels.get('plot') and not it.infoLabels.get('plot_inglese'):
            prova.infoLabels['plot'] = it.infoLabels['plot']    # resta se TMDB non l'ha in italiano
        tmdb.set_infoLabels_item(prova, True)
        if not prova.infoLabels.get('title'):
            return
        it.infoLabels = prova.infoLabels
        it.contentType = 'movie'
        it.thumbnail = prova.thumbnail or it.thumbnail
        it.fanart = prova.fanart or it.fanart
    except Exception:
        logger.error('anime: scheda del film non letta\n%s' % traceback.format_exc())


def _numero_film(it):
    # ("detectiveconan", "Detective Conan", 23) da "Detective Conan - Film 23 - Il pugno...", altrimenti None
    m = re.match(u'\\s*(.+?)\\s*[-\u2013:]?\\s*\\b(?:film|movie)\\s*(\\d{1,2})\\b', _titolo_sito(it), re.I)
    return (_uguale(m.group(1)), m.group(1).strip(u' -\u2013:'), int(m.group(2))) if m else None


def _verifica_numerato(it):
    # "Detective Conan - Film 08 - Il mago del cielo d'argento": la ricerca per titolo di S4Me puo dare un altro film
    # della saga. Comanda il sito: la scheda vale solo se il suo titolo contiene il sottotitolo scritto dal sito,
    # altrimenti si toglie e il film si cerca con il sottotitolo o con il numero nella raccolta
    try:
        if it.contentType != 'movie' or not it.infoLabels.get('tmdb_id') or not _numero_film(it):
            return
        if _noti().get('url:' + it.url) == str(it.infoLabels['tmdb_id']):
            return                                   # gia trovato dal metodo anime
        sotto = re.split(u'\\b(?:film|movie)\\s*\\d{1,2}\\b', _titolo_sito(it), maxsplit=1, flags=re.I)
        sotto = _uguale(sotto[1]) if len(sotto) > 1 else ''
        if not sotto:
            return
        titoli = [_uguale(it.infoLabels.get(k)) for k in ('title', 'originaltitle', 'original_title')]
        if any(sotto in t for t in titoli if t):
            return
        if not any(re.search('[a-z]', t) for t in titoli if t):
            return                                   # solo titolo giapponese: non si puo confrontare, resta
        _prova('film numerato "%s": la scheda TMDB %s (%s) non ha il sottotitolo del sito, si cerca di nuovo',
               _titolo_sito(it), it.infoLabels['tmdb_id'], it.infoLabels.get('title'))
        it.infoLabels = {'title': it.contentTitle, 'mediatype': 'movie'}
        it.contentType = 'movie'
    except Exception:
        logger.error('anime: verifica del film numerato non riuscita\n%s' % traceback.format_exc())


def _film_raccolta(saga, noti_saga, numero):
    # id del film numero `numero` nella raccolta TMDB della saga. Serve la conferma di almeno due film della stessa
    # saga gia trovati con il titolo identico: devono stare nella raccolta alla distanza giusta. Se escono tutti
    # nello stesso mese (i film annuali), si contano solo quelli di quel mese, saltando riassunti e speciali
    if len(noti_saga) < 2:
        return ''
    parametri = {'api_key': tmdb.api, 'query': saga, 'language': tmdb.def_lang}
    dati = tmdb.Tmdb.get_json('%s/search/collection?%s' % (tmdb.host, urlencode(parametri))) or {}
    oggi = datetime.date.today().isoformat()
    for raccolta in (dati.get('results') or [])[:4]:
        intera = tmdb.Tmdb.get_json('%s/collection/%s?%s' % (tmdb.host, raccolta['id'], urlencode({
            'api_key': tmdb.api, 'language': tmdb.def_lang}))) or {}
        parti = sorted([r for r in intera.get('parts') or [] if '' < (r.get('release_date') or '') <= oggi],
                       key=lambda r: r['release_date'])
        ordine = [str(r['id']) for r in parti]
        presenti = dict((n, i) for n, i in noti_saga.items() if i in ordine)
        if len(presenti) < 2:
            continue
        mesi = [parti[ordine.index(i)]['release_date'][5:7] for i in presenti.values()]
        mese = max(set(mesi), key=mesi.count)
        if mesi.count(mese) > 1:
            ordine = [str(r['id']) for r in parti if r['release_date'][5:7] == mese]
        # vale la distanza su cui concorda la maggior parte dei riferimenti: un riferimento sbagliato non blocca
        distanze = [ordine.index(i) - n for n, i in presenti.items() if i in ordine]
        distanza = max(set(distanze), key=distanze.count) if distanze else 0
        if distanze.count(distanza) < 2 or distanze.count(distanza) * 2 <= len(distanze):
            continue
        posto = numero + distanza
        if 0 <= posto < len(ordine) and ordine[posto] not in presenti.values():
            return ordine[posto]
    return ''


def _per_numero(film):
    # secondo giro: i film numerati che il titolo italiano non ha fatto trovare. In `film` ci sono anche quelli che
    # hanno gia la scheda (dalla ricerca di S4Me): servono da riferimento
    numerati = [(it, _numero_film(it)) for it in film]
    numerati = [(it, n) for it, n in numerati if n]
    for it, (chiave, saga, numero) in numerati:
        if it.infoLabels.get('tmdb_id'):
            _ricorda('saga:%s:%d' % (chiave, numero), str(it.infoLabels['tmdb_id']))
    for it, (chiave, saga, numero) in numerati:
        if it.infoLabels.get('tmdb_id'):
            continue
        inizio = 'saga:%s:' % chiave
        noti_saga = dict((int(k[len(inizio):]), v) for k, v in _noti().items() if k.startswith(inizio))
        try:
            trovato = _film_raccolta(saga, noti_saga, numero)
        except Exception:
            logger.error('anime: raccolta TMDB non letta\n%s' % traceback.format_exc())
            return
        _prova('film %d di "%s" per numero nella raccolta: %s', numero, saga, trovato or 'non trovato')
        if trovato:
            _ricorda('url:' + it.url, trovato)
            _scheda_elenco(it, None)


def _trama_pagina(pagina):
    # la trama scritta nella pagina del sito: sotto o accanto a "Trama", oppure nel riquadro della descrizione
    pagina = re.sub(r'(?is)<(script|style)\b.*?</\1>|<!--.*?-->|<meta\b[^>]*>', ' ', pagina or '')
    inizi = [m.end() for m in re.finditer(r'(?i)>\s*trama\s*:?\s*(?=<)|\btrama\s*:', pagina)]
    inizi += [m.end() for m in re.finditer(r'(?i)<div[^>]+class="desc"[^>]*>', pagina)]
    for inizio in inizi:
        pezzo = re.sub(r'(?i)</(?:p|div|li|h\d)>|<br\s*/?>\s*<br\s*/?>', '\n', pagina[inizio:inizio + 4000])
        for riga in re.sub(r'<[^>]*>', '', pezzo).split('\n'):
            riga = ' '.join(unescape(riga).split()).lstrip(u' :-\u2013')
            if len(riga) >= 60:
                return riga
    return ''


def _trama_sito(it, pagina):
    try:
        if it.__dict__.get('trama_sito'):    # gia letta nell'elenco del sito
            it.infoLabels['plot'] = it.trama_sito
            it.infoLabels.pop('plot_inglese', None)
            return
        chiave = 'trama:' + it.url
        nota = _noti().get(chiave)
        if isinstance(nota, float) and time.time() - nota < FILM_RIPROVA:
            return
        if not nota or isinstance(nota, float):
            data = pagina(it) if pagina else httptools.downloadpage(it.url).data
            if not data:
                return
            nota = _trama_pagina(data)
            _ricorda(chiave, nota or time.time())
        _prova('trama del sito per %s: %s', it.url, 'trovata' if nota else 'non trovata')
        if nota:
            it.infoLabels['plot'] = nota
            it.infoLabels.pop('plot_inglese', None)
    except Exception:
        logger.error('anime: trama del sito non letta\n%s' % traceback.format_exc())


def trame(itemlist, pagina=None):
    # dove TMDB non ha la trama, o solo quella inglese, si tiene la locandina TMDB e si prende la trama del sito
    senza = [it for it in itemlist if it.url and it.action in ['check', 'findvideos', 'episodios']
             and (it.infoLabels.get('plot_inglese') or not it.infoLabels.get('plot'))]
    if senza:
        with futures.ThreadPoolExecutor(max_workers=3) as gruppo:
            list(gruppo.map(lambda it: _trama_sito(it, pagina), senza))
    for it in itemlist:
        it.__dict__.pop('trama_sito', None)    # non deve finire negli indirizzi delle voci


def _titolo_troncato(it):
    # S4Me, se non trova il titolo intero, cerca solo cio che precede i due punti: uno special o un film prende
    # cosi la scheda della serie
    if it.contentType != 'tvshow' or not it.infoLabels.get('tmdb_id'):
        return False
    titolo = _titolo_sito(it)
    corto = _uguale(scrapertools.title_unify(titolo))
    return (len(corto) < len(_uguale(titolo))
            and corto in (_uguale(it.infoLabels.get('title')), _uguale(it.infoLabels.get('tvshowtitle'))))


def _film_come_s4me(it):
    # la stessa ricerca che fa S4Me per un film, col titolo intero: TMDB riconosce anche i titoli alternativi, e
    # il titolo che restituisce puo essere scritto in un altro modo (o in giapponese)
    trovato = tmdb.Tmdb(searched_text=_titolo_sito(it), search_type='movie')
    if trovato.get_id() and 16 in (trovato.result.get('genre_ids') or [16]):
        return trovato.get_id()
    return ''


def _scheda_propria(it, ids):
    # la scheda del titolo intero: quella indicata dagli id del sito, oppure il film TMDB con lo stesso titolo.
    # Se non c'e (stagioni con sottotitolo) resta quella della serie
    try:
        chiave = 'spec2:' + it.url    # spec: sono le ricerche senza esito della versione precedente
        noto = _noti().get(chiave)
        if isinstance(noto, float) and time.time() - noto < FILM_RIPROVA:
            return
        if not noto or isinstance(noto, float):
            anilist, mal = ids(it) if ids else (None, None)
            trovato = da_id(anilist, mal) if anilist or mal else None
            if trovato and (trovato[0] == 'movie' or str(trovato[1]) != str(it.infoLabels['tmdb_id'])):
                noto = '%s:%s' % (trovato[0], trovato[1])
            else:
                film = (_film_tmdb(it, mal) if mal else '') or _film_titolo(it) or _film_come_s4me(it)
                noto = 'movie:%s' % film if film else time.time()
            _ricorda(chiave, noto)
        _prova('titolo %s cercato per intero: %s', _titolo_sito(it), noto if not isinstance(noto, float) else 'serie')
        if isinstance(noto, float):
            return
        tipo, numero = noto.split(':')
        prova = support.Item(contentType=tipo, contentTitle=_titolo_sito(it), contentSerieName=_titolo_sito(it))
        prova.infoLabels['tmdb_id'] = numero
        tmdb.set_infoLabels_item(prova, True)
        if not prova.infoLabels.get('title'):
            return
        nuove = prova.infoLabels
        if tipo == 'movie':
            # l'id di un film su una voce che si apre come serie manderebbe fuori strada numerazione e Trakt
            for k in ('tmdb_id', 'imdb_id', 'tvdb_id'):
                nuove.pop(k, None)
        nuove['mediatype'] = 'tvshow'
        nuove['tvshowtitle'] = _titolo_sito(it)
        it.infoLabels = nuove
        it.thumbnail = prova.thumbnail or it.thumbnail
        it.fanart = prova.fanart or it.fanart
    except Exception:
        logger.error('anime: scheda del titolo intero non letta\n%s' % traceback.format_exc())


def schede_film(itemlist, ids=None, pagina=None):
    # trama e locandina TMDB ai film degli elenchi che la ricerca per titolo non trova. `ids` legge dal sito gli id
    # (AniList, MyAnimeList) di una voce, se il sito li ha
    if not config.get_setting('tmdb_active'):
        return
    tutti = [it for it in itemlist if it.url and it.action in ['check', 'findvideos', 'episodios'] and _e_film(it)]
    for it in tutti:
        _verifica_numerato(it)
    film = [it for it in tutti if not (it.contentType == 'movie' and it.infoLabels.get('tmdb_id'))]
    if film:
        _tabella()
        with futures.ThreadPoolExecutor(max_workers=3) as gruppo:
            list(gruppo.map(lambda it: _scheda_elenco(it, ids), film))
        _per_numero(tutti)
        _prova('elenco: %d film senza scheda, %d trovati', len(film), len([f for f in film if f.infoLabels.get('tmdb_id')]))
    troncate = [it for it in itemlist if it.url and it.action in ['check', 'findvideos', 'episodios']
                and _titolo_troncato(it)]
    if troncate:
        _tabella()
        with futures.ThreadPoolExecutor(max_workers=3) as gruppo:
            list(gruppo.map(lambda it: _scheda_propria(it, ids), troncate))
    trame(itemlist, pagina)


def dalla_videoteca(item):
    # nella videoteca (aggiunta, aggiornamento, riproduzione) e nei download resta la numerazione del sito,
    # altrimenti gli episodi gia salvati verrebbero duplicati
    if item.strm_path or item.library_urls or item.contentChannel == 'videolibrary':
        return True
    moduli = ('videolibrary.py', 'videolibrarytools.py', 'service.py', 'downloads.py', 'autorenumber.py')
    return any(os.path.basename(f[0]) in moduli for f in traceback.extract_stack())


def serie_da(corrente, url):
    # la serie dell'episodio in corso, senza i dati dell'episodio: con la stagione gia scritta support.scrape
    # non legge l'elenco
    serie = corrente.clone(url=url, action='episodios', contentType='tvshow', page=0, senza_titoli=True,
                           fulltitle=corrente.show or corrente.contentSerieName)
    for chiave in ('season', 'episode', 'number', 'data', 'elenco_anime'):
        serie.__dict__.pop(chiave, None)
    for chiave in ('season', 'episode', 'title', 'mediatype'):
        serie.infoLabels.pop(chiave, None)
    return serie


def tutti_episodi(episodios, serie):
    # il nome find_episodes dice a support.scrape di dare l'elenco intero, senza pagine ne voci aggiunte
    def find_episodes():
        return episodios(serie)
    return [e for e in find_episodes() if e.action == 'findvideos']


def numeri_sito(item):
    # titolo senza corrispondenza su TMDB: stagione 1 e numero del sito, bastano per l'episodio successivo
    if item.contentType == 'movie' or (item.contentSeason and item.contentEpisodeNumber):
        return
    numero = str(item.number or item.episode or '').strip()
    if numero.isdigit() and int(numero) > 0:
        item.contentSeason = item.contentSeason or 1
        item.contentEpisodeNumber = int(numero)


def successivo(corrente, prossimo):
    # prossimo: l'episodio dall'elenco del canale. Si parte da quello in riproduzione (stessa serie, stessa lingua)
    # e si cambia quello che e proprio dell'episodio: indirizzo, numeri, titolo
    stagione = int(prossimo.contentSeason or prossimo.season or corrente.contentSeason or corrente.season or 1)
    numero = str(prossimo.contentEpisodeNumber or prossimo.episode or prossimo.number or '').strip()
    episodio = int(numero) if numero.isdigit() else 0
    info = dict((k, v) for k, v in corrente.infoLabels.items()
                if k not in ('title', 'plot', 'episode_id', 'aired', 'premiered', 'rating', 'votes', 'duration',
                             'thumbnail', 'poster_path', 'playcount', 'overlay'))
    info.update(dict((k, v) for k, v in prossimo.infoLabels.items() if k in ('tmdb_id', 'title', 'plot', 'duration')))
    info.update({'season': stagione, 'episode': episodio, 'mediatype': 'episode'})
    item = corrente.clone(auto_next=True, no_return=False, global_search=False, url=prossimo.url,
                          title=prossimo.title, infoLabels=info)
    item.number = prossimo.number
    item.anime_doppia, item.anime_mal = prossimo.anime_doppia or 0, prossimo.anime_mal
    item.anime_parte, item.anime_parti = prossimo.anime_parte or 0, prossimo.anime_parti or 0
    item.scws_id = prossimo.scws_id
    item.contentType = 'episode'
    item.contentSeason = item.season = stagione
    item.contentEpisodeNumber = item.episode = episodio
    item.immagine_episodio = prossimo.immagine_episodio or item.thumbnail
    return item
