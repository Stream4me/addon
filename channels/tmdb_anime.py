# -*- coding: utf-8 -*-
# Anime: collega le schede dei siti alle serie TMDB, senza tabelle esterne.
#
# Un sito ha una scheda per ogni stagione ("Attack on Titan 3 Part 2"), TMDB una serie sola con le stagioni. Una scheda si
# aggancia al punto in cui la serie comincia (o riprende dopo una pausa) nello stesso periodo in cui e uscita la scheda:
# da li gli episodi si contano di fila. Se il titolo, la data o il numero di episodi non tornano non si abbina niente.
#
# Lo usano il canale TMDb, per aggiungere i server di AnimeUnity (server), e i canali anime, per dare a Trakt, ai punti di
# visione e all'episodio successivo i numeri di TMDB (collega, successivo). I titoli degli elenchi restano quelli del sito.

import datetime
import json
import os
import re
import time
import traceback
import unicodedata

from core import httptools, tmdb
from platformcode import logger, platformtools

try:
    from urllib.parse import quote_plus, urlencode
except ImportError:
    from urllib import quote_plus, urlencode

RICERCHE_MAX = 3                # titoli diversi da provare in una ricerca
PAUSA = 28                      # giorni senza episodi dopo i quali la serie "riprende"
LUNGA = 100                     # da quanti episodi una scheda e una serie lunga, con gli speciali da controllare
DOPPIA_DA = 1.7                 # un episodio e doppio se dura almeno questo multiplo di quello tipico
LINGUE = ('ja', 'zh', 'ko', 'cn')
TIPI = {'tv': 0, 'tv_short': 1, 'ona': 1, 'special': 2}      # tipi di scheda che possono essere episodi di una serie
MESI = ('gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic')
TRIMESTRI = {'spring': 4, 'summer': 7, 'fall': 10}

_MEMORIA = {}


# Titoli

def _parole(titolo):
    testo = unicodedata.normalize('NFKD', u'%s' % (titolo or '')).lower()
    testo = u''.join(c for c in testo if not unicodedata.combining(c))
    return re.sub(r"[^\w]+|_", ' ', re.sub(u"['\u2019`]", '', testo)).split()


def _latino(titolo):
    return bool(titolo) and all(ord(c) < 0x250 or not c.isalpha() for c in titolo)


_STAGIONE = re.compile(r'^(?:the|final|season|stagione|part|parte|cour|tv|ita|series|serie|chapters?|special|[ivx]+|\d{1,2}|'
                       r'\d(?:st|nd|rd|th)|first|second|third|fourth|prima|seconda|terza|quarta|finale)$')


def _somiglia(titoli, nomi):
    # quanto un titolo del sito corrisponde ai nomi TMDB: 0 uguale, 1 con in piu solo "2", "Season 3 Part 2" e simili,
    # 2 con un sottotitolo in piu, None se e un'altra cosa
    migliore = None
    for titolo in titoli:
        parole = _parole(titolo)
        for nome in nomi:
            if not nome or parole[:len(nome)] != nome:
                continue
            resto = parole[len(nome):]
            voto = 0 if not resto else 1 if all(_STAGIONE.match(p) for p in resto) else 2
            migliore = voto if migliore is None else min(migliore, voto)
    return migliore


def _senza_stagione(titolo):
    # "Attack on Titan 3 Part 2" -> "Attack on Titan"
    parole = re.sub(r'[\[(][^\])]*[\])]', ' ', titolo or '').split()
    while len(parole) > 1 and _STAGIONE.match(''.join(_parole(parole[-1])) or 'tv'):
        parole.pop()
    return ' '.join(parole).strip(' :-')


def _ricerche(titoli):
    # testi con cui cercare: i titoli, poi senza la parte dopo i due punti
    testi = []
    for t in list(titoli) + [t.split(':')[0] for t in titoli if ':' in (t or '')]:
        t = (t or '').strip()
        if _latino(t) and len(t) > 1 and t.lower() not in [x.lower() for x in testi]:
            testi.append(t)
    return testi


# TMDB

def _json(percorso, **parametri):
    parametri['api_key'] = tmdb.api
    return tmdb.Tmdb.get_json('%s/%s?%s' % (tmdb.host, percorso, urlencode(sorted(parametri.items())))) or {}


def _giorno(testo):
    try:
        return datetime.date(*[int(n) for n in (testo or '').split('-')])
    except (TypeError, ValueError):
        return None


def _nomi_tmdb(dati):
    traduzioni = (dati.get('translations') or {}).get('translations') or []
    altri = dati.get('alternative_titles') or {}
    nomi = [dati.get('name') or dati.get('title')]
    for lingua in ('en', 'it'):
        nomi += [(t.get('data') or {}).get('name') or (t.get('data') or {}).get('title')
                 for t in traduzioni if t.get('iso_639_1') == lingua]
    nomi += [dati.get('original_name') or dati.get('original_title')]
    nomi += [t.get('title') for t in altri.get('results') or altri.get('titles') or []
             if t.get('iso_3166_1') in ('JP', 'US', 'GB', 'IT')]
    return [n for n in nomi if _latino(n)]


def _e_anime(dati):
    generi = [g.get('id') for g in dati.get('genres') or []] or dati.get('genre_ids') or []
    return 16 in generi and dati.get('original_language') in LINGUE


def _animazione(dati):
    return 16 in ([g.get('id') for g in dati.get('genres') or []] or dati.get('genre_ids') or [])


def _serie(tmdb_id):
    # {'nomi', 'episodi': [(stagione, episodio, data, minuti)] in ordine, senza gli speciali della stagione 0}, None se
    # non e una serie animata o le stagioni non si leggono tutte
    chiave = ('serie', str(tmdb_id))
    if chiave in _MEMORIA:
        return _MEMORIA[chiave]
    dati = _json('tv/%s' % tmdb_id, append_to_response='alternative_titles,translations,' +
                 ','.join('season/%d' % n for n in range(1, 19)))
    if not dati.get('id'):
        return None                 # TMDB non risponde: si riprova la prossima volta
    risultato = None
    if _animazione(dati):
        numeri = sorted(s.get('season_number') for s in dati.get('seasons') or []
                        if (s.get('season_number') or 0) > 0 and s.get('episode_count'))
        altre = [n for n in numeri if 'season/%d' % n not in dati]
        for i in range(0, len(altre), 20):
            dati.update((k, v) for k, v in _json('tv/%s' % tmdb_id, append_to_response=','.join(
                'season/%d' % n for n in altre[i:i + 20])).items() if k.startswith('season/'))
        episodi = []
        for n in numeri:
            stagione = (dati.get('season/%d' % n) or {}).get('episodes')
            if not stagione:
                return None
            episodi += [(n, e.get('episode_number'), _giorno(e.get('air_date')), e.get('runtime') or 0)
                        for e in sorted(stagione, key=lambda e: e.get('episode_number') or 0)]
        risultato = {'id': str(tmdb_id), 'anime': _e_anime(dati), 'nomi': _nomi_tmdb(dati), 'episodi': episodi, 'inizi': _inizi(episodi)}
        risultato['parole'] = [_parole(n) for n in risultato['nomi']]
    _MEMORIA[chiave] = risultato
    return risultato


def _inizi(episodi):
    # [(posizione, data, prima puntata di una stagione)] dei punti in cui la serie comincia o riprende
    inizi, prima = [], None
    for n, (_, episodio, data, _) in enumerate(episodi):
        nuova = n == 0 or episodi[n - 1][0] != episodi[n][0]
        if data and (nuova or (prima and (data - prima).days >= PAUSA)):
            inizi.append((n, data, nuova))
        prima = data or prima
    return inizi


# Abbinamento

def _finestre(anno, stagione):
    # periodi (dal, al) in cui puo essere cominciata una scheda, dal piu probabile
    if not anno:
        return []
    if stagione in TRIMESTRI:
        inizio = datetime.date(anno, TRIMESTRI[stagione], 1)
        return [(inizio - datetime.timedelta(20), inizio + datetime.timedelta(80))]
    if stagione == 'winter':        # l'inverno comincia a dicembre: per alcune schede l'anno e quello di dicembre
        return [(datetime.date(anno, 1, 1), datetime.date(anno, 3, 21)),
                (datetime.date(anno, 12, 1), datetime.date(anno, 12, 31)),
                (datetime.date(anno - 1, 12, 1), datetime.date(anno - 1, 12, 31))]
    return []


def _posto(serie, scheda):
    # posizione, negli episodi TMDB, della prima puntata della scheda; None se le date non corrispondono
    if scheda.get('data'):
        finestre = [(scheda['data'] - datetime.timedelta(10), scheda['data'] + datetime.timedelta(10))]
    else:
        finestre = _finestre(scheda.get('anno'), scheda.get('stagione'))
    for dal, al in finestre:
        dentro = [i for i in serie['inizi'] if dal <= i[1] <= al]
        if dentro:
            return min(dentro, key=lambda i: (not i[2], i[0]))
    return None


def _abbina(serie, scheda):
    # (voto, posizione) della scheda nella serie, None se non e sua. scheda: titoli, tipo, anno e stagione oppure data,
    # totale degli episodi (0 se non si sa)
    if scheda['tipo'] not in TIPI:
        return None
    voto = _somiglia(scheda['titoli'], serie['parole'])
    posto = _posto(serie, scheda) if voto is not None else None
    if not posto:
        return None
    if voto == 2:
        # titolo con un sottotitolo: puo essere una serie derivata. Vale se ha gli stessi episodi della stagione
        fine = next((i[0] for i in serie['inizi'] if i[0] > posto[0]), len(serie['episodi']))
        fine_stagione = next((i[0] for i in serie['inizi'] if i[0] > posto[0] and i[2]), len(serie['episodi']))
        if scheda['tipo'] != 'tv' or not scheda['totale'] or min(abs(f - posto[0] - scheda['totale']) for f in (fine, fine_stagione)) > 1:
            return None
    if scheda['tipo'] == 'special' and scheda['totale'] > 2:
        return None
    return (voto, TIPI[scheda['tipo']]), posto[0]


def _conto_uguale(serie, posto, scheda):
    # in una serie lunga il sito deve avere tanti episodi quanti TMDB, altrimenti conta gli speciali in un altro modo.
    # Una scheda doppiata puo averne di meno
    if any(i[2] and i[0] - posto == scheda['ultimo'] for i in serie['inizi']):
        return True                 # finisce insieme a una stagione: quelle dopo hanno un'altra scheda (Bleach)
    differenza = scheda['ultimo'] - (len(serie['episodi']) - posto)
    margine = 3 if scheda.get('in_corso') else 0
    return differenza <= margine and (differenza >= -margine or bool(scheda.get('parziale')))


# Serie lunghe con speciali di un'ora: TMDB li conta come un episodio, i siti spesso li dividono

def _elenco_parti(serie):
    # ([(stagione, episodio, parte, parti)], durata tipica in minuti)
    durate = sorted(e[3] for e in serie['episodi'] if e[3])
    tipica = durate[len(durate) // 2] if durate else 0
    if tipica < 15:
        return [], 0
    elenco = []
    for stagione, episodio, _, durata in serie['episodi']:
        parti = int(round(float(durata) / tipica)) if durata >= DOPPIA_DA * tipica else 1
        elenco += [(stagione, episodio, parte, parti) for parte in range(1, parti + 1)]
    return elenco, tipica


def _dura(secondi, parti, tipica):
    return bool(secondi) and secondi >= DOPPIA_DA * tipica * 60 and abs(secondi / 60. - parti * tipica) <= 0.3 * parti * tipica


def _allinea(elenco, tipica, video):
    # video: [(primo numero, ultimo numero, secondi)] di tutta la scheda. Restituisce {numero del sito: (stagione,
    # episodio, parte, parti)} dei soli numeri provati, None se il sito conta come TMDB. Uno speciale in un video solo
    # fissa il conto; se cade a un altro numero i titoli da li indietro fino allo speciale di prima non sono sicuri
    inizi = dict((v[0], v) for v in video)
    certi, attesa = {}, {}
    uguale, rotto = True, False
    sicuri = None                   # quanti numeri in attesa vengono prima di uno speciale non provato
    posto = 1
    for stagione, episodio, parte, parti in elenco:
        if parte > 1:
            continue
        if parti == 1:
            v = inizi.get(posto)
            if v and v[0] == v[1] and v[2] >= DOPPIA_DA * tipica * 60 and not rotto:
                rotto = True        # speciale che TMDB non segna come lungo
                sicuri = len(attesa) if sicuri is None else sicuri
            attesa[posto] = (stagione, episodio, 1, 1)
            posto += 1
            continue
        trovato = next((inizi[posto + d] for d in (0, 1, -1, 2, -2, 3, -3)
                        if posto + d in inizi and _dura(inizi[posto + d][2], parti, tipica)), None)
        if trovato:
            if trovato[0] == posto and not rotto:
                certi.update(attesa)
            else:
                uguale = False
            attesa, rotto, sicuri = {}, False, None
            quanti = trovato[1] - trovato[0] + 1
            if quanti > 1:
                uguale = False
            for n in range(quanti):
                certi[trovato[0] + n] = (stagione, episodio, n + 1, quanti)
            posto = trovato[1] + 1
        else:
            if posto in inizi:
                uguale = False
            sicuri = len(attesa) if sicuri is None else sicuri
            for n in range(parti):
                attesa[posto + n] = (stagione, episodio, n + 1, parti)
            posto += parti
    if uguale and not rotto:
        return None
    in_fila = sorted(attesa)
    for n in in_fila[:sicuri]:
        certi[n] = attesa[n]
    if sicuri is not None and sicuri < len(in_fila):    # dove comincia uno speciale l'episodio e quello, intero o diviso
        certi[in_fila[sicuri]] = attesa[in_fila[sicuri]][:2] + (1, 1)
    interi = [voce[:2] for voce in elenco if voce[2] == 1]
    if all(n in certi and n <= len(interi) and certi[n][:2] == interi[n - 1] for v in video for n in (v[0], v[1])):
        return None                 # uno speciale non provato, ma nessun numero si sposta (e in fondo alla serie)
    return certi


def _mappa(serie, posto, scheda, video=None):
    # {numero del sito: (stagione, episodio, parte, parti)} dei soli numeri sicuri. video: [(primo numero, ultimo numero,
    # secondi)] di tutta la scheda, se il sito dice le durate
    episodi = serie['episodi'][posto:]
    piana = dict((n, (e[0], e[1], 1, 1)) for n, e in enumerate(episodi, 1))
    ultimo = scheda['ultimo'] = max([scheda['totale'] or 0, scheda.get('ultimo') or 0])
    if ultimo <= LUNGA and (scheda['totale'] or len(episodi) <= LUNGA):
        if scheda['totale']:
            piana = dict((n, e) for n, e in piana.items() if n <= scheda['totale'])
        return piana
    elenco, tipica = _elenco_parti(serie)
    interi = [voce for voce in elenco if voce[2] == 1]
    primo = next((n for n, voce in enumerate(interi, 1) if voce[3] > 1 and n <= ultimo), 0)
    if primo:
        if video and posto == 0:
            provati = _allinea(elenco, tipica, video)
            return piana if provati is None else provati
        return dict((n, e) for n, e in piana.items() if n < primo)    # fino al primo speciale i due conti sono uguali
    if not _conto_uguale(serie, posto, scheda):
        logger.info('anime: TMDB %s ha %d episodi, il sito %d: numerazione diversa' % (serie['id'], len(episodi), ultimo))
        return {}
    return piana


# AnimeUnity per il canale TMDb

def _canale(nome):
    try:
        canale = platformtools.channelImport(nome)
    except Exception:
        canale = None
    if not canale or not hasattr(canale, 'findvideos'):
        logger.info('anime: canale %s non disponibile' % nome)
        return None
    return canale


def _api(canale, percorso, parametri=None):
    url = canale.host + percorso + (('?' + urlencode(parametri)) if parametri else '')
    try:
        return json.loads(httptools.downloadpage(url, headers=canale.headers).data) or {}
    except Exception:
        logger.error('anime: richiesta %s non riuscita' % url)
        return {}


def scheda_unity(record):
    return {'titoli': [record.get(k) for k in ('title', 'title_eng', 'title_ja', 'title_it') if record.get(k)],
            'tipo': (record.get('type') or '').lower(), 'anno': record.get('year'),
            'stagione': (record.get('season') or '').lower(), 'totale': record.get('total_episodes') or 0,
            'in_corso': record.get('default_status') not in ('completed', 'finished'), 'record': record}


def _cerca_unity(canale, nomi, va_bene):
    # le schede del sito che va_bene accetta, unendo le prime ricerche finche non bastano
    viste = {}
    for testo in _ricerche(nomi)[:RICERCHE_MAX]:
        dati = _api(canale, '/api/archive', [('query', testo)]).get('data') or []
        for record in dati.get('data') or [] if isinstance(dati, dict) else dati:
            viste.setdefault(record.get('id'), record)
        buone = [s for s in map(scheda_unity, viste.values()) if va_bene(s) is not None]
        logger.info('anime: ricerca "%s" su AnimeUnity, %d schede della serie' % (testo, len(buone)))
        if buone:
            return buone
    return []


def _episodi_unity(canale, anime_id):
    chiave = ('episodi', anime_id)
    if chiave not in _MEMORIA or time.time() - _MEMORIA[chiave][0] > 600:
        percorso = '/api/anime/%s/episodes' % anime_id
        dati = _api(canale, percorso)
        episodi, visti = [], set()
        while dati.get('episodes'):
            nuovi = [e for e in dati['episodes'] if e.get('id') not in visti]
            if not nuovi:
                break
            episodi += nuovi
            visti.update(e.get('id') for e in nuovi)
            prossimo = max(_estremi(e)[1] for e in nuovi) + 1
            if prossimo > (dati.get('total') or 0):
                break
            dati = _api(canale, percorso, [('start', prossimo), ('end', prossimo + 119)])
        if not episodi:
            return []
        _MEMORIA[chiave] = (time.time(), episodi)
    return _MEMORIA[chiave][1]


def numeri(valore):
    # numero di una puntata sul sito: (24, 24), oppure (786, 787) se il video ne ha due. (0, 0) se non e un numero
    m = re.match(r'^\s*(\d+)\s*(?:-\s*(?:\d+\s*-\s*)*(\d+)\s*)?$', '%s' % (valore or ''))
    return (int(m.group(1)), int(m.group(2) or m.group(1))) if m else (0, 0)


def _estremi(episodio):
    primo, ultimo = episodio.get('seq_number_start'), episodio.get('seq_number_end')
    return (primo, ultimo or primo) if primo else numeri(episodio.get('number'))


def video_unity(episodi):
    # (primo numero, ultimo numero, secondi) dagli episodi dell'API di AnimeUnity
    uscita = []
    for e in episodi:
        secondi = max([v.get('runtime') or 0 for v in e.get('videos') or []] or [0])
        if _estremi(e)[0] and secondi:
            uscita.append(_estremi(e) + (secondi,))
    return uscita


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


def _trova_episodio(canale, tmdb_id, stagione, episodio):
    # (scheda, [episodi del sito]) dell'episodio TMDB; piu di uno se il sito ha diviso uno speciale
    serie = _serie(tmdb_id)
    voluto = next((n for n, e in enumerate(serie['episodi']) if e[:2] == (stagione, episodio)), None) \
        if serie and serie['anime'] else None
    if voluto is None:
        return None, []
    chiave = ('schede', str(tmdb_id))
    if not _MEMORIA.get(chiave):    # senza risultati si riprova: il sito poteva non rispondere
        _MEMORIA[chiave] = _cerca_unity(canale, serie['nomi'], lambda s: _abbina(serie, s))
    candidate = [_abbina(serie, s) + (s,) for s in _MEMORIA[chiave]]
    # la scheda cominciata per ultima prima dell'episodio; i titoli uguali contano piu di quelli con un sottotitolo
    for voto, posto, scheda in sorted(candidate, key=lambda c: (c[0][0] == 2, -c[1], c[0])):
        if posto > voluto or 0 < scheda['totale'] <= LUNGA and voluto - posto >= scheda['totale']:
            continue
        record = scheda['record']
        elenco = _episodi_unity(canale, record.get('id'))
        scheda['ultimo'] = max([_estremi(e)[1] for e in elenco] or [0])
        mappa = _mappa(serie, posto, scheda, video_unity(elenco))
        voluti = sorted(n for n, voce in mappa.items() if voce[:2] == (stagione, episodio))
        trovati = [e for e in elenco if any(_estremi(e)[0] <= n <= _estremi(e)[1] for n in voluti)]
        logger.info('anime: TMDB %s %dx%02d, AnimeUnity "%s" (%s %s), puntata %s' % (
            tmdb_id, stagione, episodio, record.get('slug'), record.get('season'), record.get('year'),
            ', '.join('%s' % e.get('number') for e in trovati) or 'non trovata'))
        if trovati:
            return scheda, trovati
    return None, []


def _titolo_film(titolo):
    parole = _parole(titolo)
    while len(parole) > 1 and parole[-1] in ('the', 'movie', 'film'):       # "A Silent Voice: The Movie"
        parole.pop()
    return parole


def _stesso_film(titoli, anno, nomi, data):
    # 0 stesso titolo, 1 stesso anno e stesso sottotitolo ("Detective Conan Movie 21: ..."), None se non e quel film
    if abs(anno - data.year) > 1:
        return None
    sito, altri = [_titolo_film(t) for t in titoli], [_titolo_film(n) for n in nomi]
    if any(t and t == n for t in sito for n in altri):
        return 0
    code = [_parole(t.split(':', 1)[1]) for t in titoli if ':' in t]
    coda = [_parole(n.split(':', 1)[1]) for n in nomi if ':' in n]
    inizio = any(t[:1] == n[:1] for t in sito for n in altri)
    return 1 if inizio and anno == data.year and any(c and c == n and len(''.join(c)) > 3 for c in code for n in coda) else None


def _trova_film(canale, tmdb_id):
    dati = _json('movie/%s' % tmdb_id, append_to_response='alternative_titles,translations')
    data = _giorno(dati.get('release_date'))
    if not _e_anime(dati) or not data:
        return None, []
    nomi = _nomi_tmdb(dati)

    def va_bene(scheda):
        if scheda['tipo'] not in ('movie', 'special', 'ova', 'ona') or not scheda['anno']:
            return None
        return _stesso_film(scheda['titoli'], scheda['anno'], nomi, data)

    schede = _cerca_unity(canale, nomi, va_bene)
    for scheda in sorted(schede, key=lambda s: (va_bene(s), abs(s['anno'] - data.year), s['tipo'] != 'movie')):
        elenco = _episodi_unity(canale, scheda['record'].get('id'))
        if elenco:
            logger.info('anime: film TMDB %s, AnimeUnity "%s"' % (tmdb_id, scheda['record'].get('slug')))
            return scheda, elenco[:1]
    return None, []


def server(item, lingua=None):
    # i server di AnimeUnity per l'episodio o il film dell'item TMDb; lista vuota se non e un anime o non si trova.
    # lingua: 'ITA' o 'Sub-ITA' per avere solo quella versione (il canale chiede prima ITA, poi Sub-ITA)
    inizio = time.time()
    tmdb_id = item.tmdb or item.infoLabels.get('tmdb_id') or item.infoLabels.get('tmdb_id_show')
    canale = _canale('animeunity') if tmdb_id else None
    if not canale:
        return []
    serie = bool(item.season and item.episode)
    chiave = ('trovato', str(tmdb_id), item.season if serie else '', item.episode if serie else '')
    if chiave not in _MEMORIA:      # la ricerca si fa una volta sola, anche se poi si chiede l'altra lingua
        _MEMORIA[chiave] = _trova_episodio(canale, tmdb_id, int(item.season), int(item.episode)) if serie \
            else _trova_film(canale, tmdb_id)
    scheda, puntate = _MEMORIA[chiave]
    if not puntate and lingua != 'ITA':
        del _MEMORIA[chiave]        # la prossima volta si riprova: il sito poteva non rispondere
    risultato = []
    for parte, puntata in enumerate(puntate, 1):
        for versione in ('ITA', 'Sub-ITA'):
            if lingua and versione != lingua:
                continue
            video = next((v for v in puntata.get('videos') or [] if v.get('scws_id') and not v.get('is_hidden')
                          and (v.get('language') == 'ita') == (versione == 'ITA')), None)
            if not video:
                continue
            try:
                url = '%s/anime/%s-%s/%s' % (canale.host, scheda['record'].get('id'), scheda['record'].get('slug'), video.get('id'))
                voce = item.clone(channel='animeunity', action='findvideos', url=url, global_search=True,
                                  contentLanguage=versione, scws_id=video.get('scws_id'))
                trovati = _marca(canale.findvideos(voce), versione,
                                 'AnimeUnity' + (' ep. %s' % puntata.get('number') if serie else ''))
                if len(puntate) > 1:                  # speciale che il sito ha in piu video
                    for s in trovati:
                        s.serverName = '%s parte %d/%d' % (s.serverName, parte, len(puntate))
                risultato += trovati
            except Exception:
                logger.error('anime: animeunity, video non letto\n%s' % traceback.format_exc())
    risultato.sort(key=lambda s: s.extraInfo != 'ITA')
    logger.info('anime: %s%d server di AnimeUnity in %.1f secondi' % (
        ('richiesto %s, ' % lingua) if lingua else '', len(risultato), time.time() - inizio))
    return risultato


# Canali anime: numeri di TMDB per Trakt e per i punti di visione

def data_italiana(testo):
    # "08 Gennaio 1996" -> data, None se non si legge
    m = re.search(r'(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(\d{4})', testo or '')
    try:
        return datetime.date(int(m.group(3)), MESI.index(m.group(2).lower()) + 1, int(m.group(1)))
    except (AttributeError, ValueError):
        return None


def scheda_pagina(item, pagina, ultimo=0, tipo='tv'):
    # scheda di AnimeWorld e AnimeSaturn, dalla pagina dell'anime. ultimo: numero piu alto delle puntate del sito
    testo = re.sub(r'<[^>]+>', ' ', pagina or '')
    data = re.search(r'Data di uscita:?\s*(\d{1,2}\s+\w+\s+\d{4})', testo, re.IGNORECASE)
    totale = re.search(r'Episodi:?\s+(\d+)\s', testo)
    titolo = re.sub(r'\[/?[^\]]*\]', '', item.show or item.contentSerieName or item.fulltitle or '').strip()
    originale = re.search(r'data-jtitle="([^"]+)"', pagina or '')
    return {'titoli': [t for t in (titolo, originale.group(1) if originale else '') if t], 'tipo': tipo,
            'ultimo': ultimo, 'parziale': item.contentLanguage == 'ITA' or '(ITA)' in titolo, 'data': data_italiana(data.group(1)) if data else None,
            'totale': int(totale.group(1)) if totale else 0,
            'in_corso': bool(re.search(r'Stato:?\s+In corso', testo, re.IGNORECASE))}


def _cerca_serie(item, scheda):
    # (serie TMDB, posizione) della scheda: prima l'id che il canale ha gia, poi la ricerca per titolo
    provati = []
    if item.infoLabels.get('tmdb_id') and item.contentType != 'movie':
        provati.append(str(item.infoLabels['tmdb_id']))
    def controlla(tmdb_id):
        serie = _serie(tmdb_id)
        trovato = _abbina(serie, scheda) if serie else None
        return (serie, trovato[1]) if trovato else None
    for tmdb_id in provati:
        trovato = controlla(tmdb_id)
        if trovato:
            return trovato
    titoli = [_senza_stagione(t) for t in scheda['titoli']]
    for testo in _ricerche(titoli)[:RICERCHE_MAX]:
        for r in (_json('search/tv', query=testo.encode('utf8'), language='it-IT').get('results') or [])[:6]:
            tmdb_id = str(r.get('id'))
            if tmdb_id in provati or not _e_anime(r):
                continue
            provati.append(tmdb_id)
            trovato = controlla(tmdb_id)
            if trovato:
                return trovato
    return None


def collega(itemlist, item, scheda, video=None):
    # scrive negli episodi dell'elenco id, stagione ed episodio di TMDB, senza toccare i titoli. Gli episodi rinumerati
    # dall'utente (autorenumber) e quelli non sicuri restano come sono
    try:
        episodi = [e for e in itemlist if e.action == 'findvideos']
        for e in episodi:
            ripresa(e)
        if not episodi or item.contentType == 'movie' or _rinumerata(item):
            return itemlist
        if not (scheda.get('data') or scheda.get('anno')):
            return itemlist
        scheda['ultimo'] = max([scheda.get('ultimo') or 0] + [numeri(e.number or e.episode)[1] for e in episodi])
        trovato = _cerca_serie(item, scheda)
        if not trovato:
            logger.info('anime: "%s" non ha una serie TMDB sicura' % (scheda['titoli'] or [''])[0])
            return itemlist
        serie, posto = trovato
        mappa = _mappa(serie, posto, scheda, video)
        collegati = 0
        for e in episodi:
            primo, ultimo = numeri(e.number or e.episode)
            voce = mappa.get(primo)
            if not voce or mappa.get(ultimo, (0, 0))[:2] != voce[:2]:
                _scollega(e)
                continue
            collegati += 1
            _scrivi(e, serie['id'], voce, ultimo > primo)
        logger.info('anime: %s, TMDB %s dalla puntata %dx%s, collegati %d episodi su %d' % (
            (scheda['titoli'] or [''])[0], serie['id'], serie['episodi'][posto][0], serie['episodi'][posto][1],
            collegati, len(episodi)))
    except Exception:
        logger.error('anime: episodi non collegati a TMDB\n%s' % traceback.format_exc())
    return itemlist


def collega_titolo(itemlist, item):
    # per ToonItalia, che non dice le date: serve un titolo uguale a una sola serie TMDB. Il numero e quello scritto dal
    # sito nel titolo della puntata, "05 - ..." di fila oppure "2x05 - ..."; se torna indietro sono cominciati gli extra
    try:
        episodi = [e for e in itemlist if e.action == 'findvideos']
        for e in episodi:
            ripresa(e)
        titolo = re.sub(r'\[/?[^\]]*\]', '', item.show or item.contentSerieName or item.fulltitle or '').strip()
        if not episodi or not titolo or _rinumerata(item):
            return itemlist
        trovati, massimo, extra = [], 0, False
        for e in episodi:
            m = re.match(r'^(?:(\d+)x)?(\d+)(?!\d)', re.sub(r'\[/?[^\]]*\]', '', e.title or '').strip())
            stagione, numero = (int(m.group(1) or 0), int(m.group(2))) if m else (0, 0)
            extra = extra or not stagione and numero <= massimo
            massimo = massimo if extra or stagione else numero
            trovati.append((e, stagione, 0 if extra else numero))
        primo = trovati[0][2]
        candidate = {}
        for testo in _ricerche([titolo, _senza_stagione(titolo)]):
            for r in (_json('search/tv', query=testo.encode('utf8'), language='it-IT').get('results') or [])[:6]:
                serie = _serie(r.get('id')) if _animazione(r) and str(r.get('id')) not in candidate else None
                voto = _somiglia([titolo], serie['parole']) if serie else None
                # "Black Clover 2" va bene se le puntate continuano la numerazione della serie
                if (voto == 0 or voto == 1 and primo > 1 and not trovati[0][1]) and massimo <= len(serie['episodi']) + 3:
                    candidate[serie['id']] = serie
        if len(candidate) != 1:
            logger.info('anime: "%s", %d serie TMDB con lo stesso titolo' % (titolo, len(candidate)))
            return itemlist
        serie = list(candidate.values())[0]
        mappa = _mappa(serie, 0, {'totale': massimo, 'ultimo': massimo, 'in_corso': True, 'parziale': True})
        esistenti = set(voce[:2] for voce in serie['episodi'])
        collegati = 0
        for e, stagione, numero in trovati:
            voce = (stagione, numero, 1, 1) if (stagione, numero) in esistenti else mappa.get(numero) if not stagione else None
            if voce:
                _scrivi(e, serie['id'], voce, False)
                collegati += 1
            else:
                _scollega(e)
        logger.info('anime: %s, TMDB %s, collegati %d episodi su %d' % (titolo, serie['id'], collegati, len(episodi)))
    except Exception:
        logger.error('anime: episodi non collegati a TMDB\n%s' % traceback.format_exc())
    return itemlist


def _rinumerata(item):
    from platformcode import autorenumber
    return bool(autorenumber.load(item).get((item.fulltitle or '').strip()))


def _pulisci_id(item, tmdb_id):
    if str(item.infoLabels.get('tmdb_id') or '') != str(tmdb_id):
        for chiave in ('imdb_id', 'imdbnumber', 'tvdb_id'):
            item.infoLabels.pop(chiave, None)


def _scrivi(item, tmdb_id, voce, intero):
    _pulisci_id(item, tmdb_id)
    stagione, episodio, parte, parti = voce
    titolo = item.title
    item.contentType = 'episode'
    item.infoLabels.update({'tmdb_id': str(tmdb_id), 'season': stagione, 'episode': episodio, 'mediatype': 'episode'})
    item.contentSeason = item.season = stagione
    item.contentEpisodeNumber = item.episode = episodio
    # le parti di uno speciale hanno lo stesso episodio TMDB: ognuna tiene il suo stato (platformtools.chiave_episodio)
    item.anime_parte = parte if parti > 1 and not intero else 0
    item.anime_parti = parti if parti > 1 and not intero else 0
    item.title = titolo


def _scollega(item):
    # numero non sicuro: senza id Trakt non segna un episodio sbagliato
    for chiave in ('tmdb_id', 'imdb_id', 'imdbnumber', 'tvdb_id'):
        item.infoLabels.pop(chiave, None)


def film(item, titoli, anno):
    # film aperto da un canale anime: si mette l'id TMDB se titolo e anno corrispondono. Senza id la ripresa si salva con
    # l'indirizzo del sito (resume_id) e Trakt non segna niente
    item.contentType = 'movie'
    for chiave in ('season', 'episode', 'tvshowtitle'):
        item.infoLabels.pop(chiave, None)
    if item.infoLabels.get('tmdb_id') and item.infoLabels.get('mediatype') != 'movie':
        _scollega(item)
    item.infoLabels['mediatype'] = 'movie'
    try:
        titoli = [re.sub(r'\[[^\]]*\]|\((?:ITA|SUB)[^)]*\)', '', t or '').strip() for t in titoli]
        titoli = [t for t in titoli if t]
        visti = set()
        for testo in _ricerche(titoli + [re.sub(r'\s+Movie\s*\d*\s*:', ':', t) for t in titoli])[:RICERCHE_MAX] if anno else []:
            for r in _json('search/movie', query=testo.encode('utf8'), language='it-IT').get('results') or []:
                data = _giorno(r.get('release_date'))
                if not _e_anime(r) or not data or abs(data.year - int(anno)) > 1 or r['id'] in visti:
                    continue
                visti.add(r['id'])
                nomi = _nomi_tmdb(_json('movie/%s' % r['id'], append_to_response='alternative_titles,translations'))
                if _stesso_film(titoli, int(anno), nomi, data) is not None:
                    _pulisci_id(item, r['id'])
                    item.infoLabels['tmdb_id'] = str(r['id'])
                    logger.info('anime: film "%s", TMDB %s' % (titoli[0], r['id']))
                    return
        logger.info('anime: film "%s" senza una scheda TMDB sicura' % (titoli or [''])[0])
        _scollega(item)
    except Exception:
        logger.error('anime: film non cercato\n%s' % traceback.format_exc())


def film_pagina(item, pagina):
    # film di AnimeWorld e AnimeSaturn: titoli e anno dalla pagina dell'anime
    scheda = scheda_pagina(item, pagina, tipo='movie')
    titolo = re.sub(r'\[/?[^\]]*\]', '', item.fulltitle or item.contentTitle or '').strip()
    film(item, [titolo] + scheda['titoli'], scheda['data'].year if scheda['data'] else None)


# Videoteca ed episodio successivo

def dalla_videoteca():
    # nella videoteca resta la numerazione del sito, altrimenti gli episodi salvati verrebbero duplicati. Nei download i
    # numeri di TMDB servono solo per l'elenco degli episodi
    chiamate = [(os.path.basename(f[0]), f[2]) for f in traceback.extract_stack()]
    moduli = ['videolibrary.py', 'videolibrarytools.py', 'service.py', 'autorenumber.py']
    if ('downloads.py', 'get_episodes') not in chiamate:
        moduli.append('downloads.py')
    return any(nome in moduli for nome, _ in chiamate)


def ripresa(item):
    # chiave della ripresa per i video senza id TMDB (platformtools.local_resume_key): l'indirizzo sul sito. ToonItalia ne
    # ha uno per tutta la serie, quindi si aggiunge il numero scritto nel titolo
    if not item.resume_id:
        numero = re.match(r'^[\dx]+', re.sub(r'\[/?[^\]]*\]', '', item.title or '').strip()) if item.channel == 'toonitalia' else None
        item.resume_id = '%s:%s%s' % (item.channel, re.sub(r'^https?://[^/]+', '', item.url or '').rstrip('/'),
                                      '#' + numero.group() if numero else '')
    return item


def registra(item):
    # nel findvideos del canale: ricorda il video per la finestra del successivo e per "Continua a guardare"
    if item.global_search or item.strm_path or item.contentChannel == 'videolibrary':
        return
    from platformcode import next_episode
    ripresa(item)
    if item.channel == 'toonitalia' and not item.number:
        # "03 - ..." senza stagione: il numero del sito sta solo nel titolo
        scritto = re.match(r'^(\d+)(?![\dx])', re.sub(r'\[/?[^\]]*\]', '', item.title or '').strip())
        if scritto:
            item.number = str(int(scritto.group(1)))
    numero = item.contentEpisodeNumber or numeri(item.number or item.episode)[0]
    if item.contentType != 'movie' and not (item.contentSeason and item.contentEpisodeNumber) and numero:
        item.contentSeason = item.contentSeason or 1
        item.contentEpisodeNumber = numero
    next_episode.registra(item)


def successivo(corrente, episodios, url, **dati):
    # l'episodio dopo quello in riproduzione nell'elenco del canale: si riconosce dall'indirizzo, perche i numeri del sito
    # e quelli di TMDB possono essere diversi
    serie = corrente.clone(url=url, action='episodios', contentType='tvshow', page=0, **dati)
    for chiave in ('season', 'episode', 'number', 'data', 'scws_id'):
        serie.__dict__.pop(chiave, None)
    for chiave in ('season', 'episode', 'title', 'mediatype'):
        serie.infoLabels.pop(chiave, None)
    def find_episodes():            # con questo nome support.scrape da l'elenco intero, senza pagine ne voci aggiunte
        return episodios(serie)
    elenco = [e for e in find_episodes() if e.action == 'findvideos']
    for n, episodio in enumerate(elenco[:-1]):
        # ToonItalia ha un indirizzo solo per tutta la serie: li si guardano i link della puntata
        if episodio.url == corrente.url and (episodio.data or '') == (corrente.data or ''):
            return _prepara(corrente, elenco[n + 1])
    return None


def _prepara(corrente, prossimo):
    numero = numeri(prossimo.number or prossimo.episode)[0]
    stagione = int(prossimo.contentSeason or prossimo.season or 1)
    episodio = int(prossimo.contentEpisodeNumber or prossimo.episode or numero or 0)
    info = dict((k, v) for k, v in corrente.infoLabels.items()
                if k not in ('title', 'plot', 'episode_id', 'aired', 'premiered', 'rating', 'votes', 'duration', 'tmdb_id',
                             'thumbnail', 'poster_path', 'playcount', 'overlay'))
    info.update({'season': stagione, 'episode': episodio, 'mediatype': 'episode'})
    if prossimo.infoLabels.get('tmdb_id'):
        info['tmdb_id'] = prossimo.infoLabels['tmdb_id']
    item = corrente.clone(auto_next=True, no_return=False, global_search=False, url=prossimo.url, title=prossimo.title,
                          infoLabels=info)
    for chiave in ('number', 'scws_id', 'data', 'resume_id'):
        valore = getattr(prossimo, chiave)
        if valore:
            setattr(item, chiave, valore)
        else:
            item.__dict__.pop(chiave, None)
    item.anime_parte, item.anime_parti = prossimo.anime_parte or 0, prossimo.anime_parti or 0
    item.contentType = 'episode'
    item.contentSeason = item.season = stagione
    item.contentEpisodeNumber = item.episode = episodio
    item.immagine_episodio = item.thumbnail
    return item
