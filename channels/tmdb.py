# -*- coding: utf-8 -*-
# Canale TMDb per S4Me.
# Crediti: la struttura del menu (sezioni, sottosezioni, piattaforme, collezioni) e' ripresa da TMDb Helper di
# jurialmunkey: https://github.com/jurialmunkey/plugin.video.themoviedb.helper
# Mostra le categorie di TMDB (film e serie) e al click riproduce subito: il video si chiede direttamente ai player
# raggiungibili da un id (VixSrc con l'id TMDB, vidxgo con l'id IMDb), senza cercare il titolo nei siti.
# I riferimenti sono solo id, quindi il canale non dipende dai domini dei siti e i widget non si rompono.
# Per gli anime si aggiungono i server trovati per id AniList o MyAnimeList dal modulo tmdb_anime (facoltativo).
# Tutto il resto lo fa S4Me: autoplay o finestra dei server, e "Cerca negli altri canali" dal menu contestuale.

import sys
import time
from datetime import datetime, timedelta
from urllib.parse import quote

from core import support, tmdb, servertools, db
from core.item import Item
from platformcode import config, logger, platformtools

# Canali da provare in ordine di priorita. Ogni canale deve avere play(item) che costruisce
# l'indirizzo da item.tmdb / infoLabels['tmdb_id'] (con item.season e item.episode per le serie).
# Facoltativa: disponibile(tmdb_id, tipo, stagione, episodio), per saltare subito chi non ha il titolo.
CANALI = ['vixsrc']

# Player raggiungibili direttamente da un id, senza passare dai siti. Vidxgo usa l'id IMDb senza "tt":
# <host>/<imdb> per i film, <host>/<imdb>/<stagione>/<episodio> per le serie (come fanno i canali che lo usano).
VIDXGO_HOST = 'https://v.vidxgo.co'   # usato solo se servers/vidxgo.py non indica il suo HOST

# il canale non usa nessun sito, solo TMDB
host = ''

IMG = 'https://image.tmdb.org/t/p/'
# False: nelle liste i titoli non hanno la copertina davanti (resta lo sfondo). True la rimette.
COPERTINE = True
ATTESA_SERVER = 10  # secondi per controllare che un server abbia davvero il video
ATTESA_SERVER_ALTRI = 2  # dopo il primo server valido, secondi concessi agli altri

# Menu come quello di TMDb Helper (senza Trakt e senza le voci legate alla libreria di Kodi): la radice ha Film, Serie TV,
# Persone, Cerca e TheMovieDb. Film, Serie TV e Persone mostrano subito le sezioni; TheMovieDb le raggruppa in
# sottosezioni. Voci: (titolo, azione, argomento). L'azione 'lista' apre l'elenco di titoli di quel percorso TMDB.
MENU_FILM = [
    ('Popolare', 'lista', 'movie/popular'),
    ('Più apprezzati', 'lista', 'movie/top_rated'),
    ('In arrivo', 'lista', 'movie/upcoming?region=IT'),
    ('Di tendenza oggi', 'lista', 'trending/movie/day'),
    ('Di tendenza questa settimana', 'lista', 'trending/movie/week'),
    ('Al cinema', 'lista', 'movie/now_playing?region=IT'),
    ('Generi', 'generi', 'movie'),
    ('Provider', 'piattaforme', 'movie'),
    ('Entrate più alte', 'lista', 'discover/movie?sort_by=revenue.desc'),
    ('I più votati', 'lista', 'discover/movie?sort_by=vote_count.desc'),
    ('Studi', 'studi', ''),
    ('Collezioni', 'collezioni', ''),
    ('Parole chiave', 'parole_chiave', ''),
]

MENU_SERIE = [
    ('Popolare', 'lista', 'tv/popular'),
    ('Più apprezzati', 'lista', 'tv/top_rated'),
    ('Di tendenza oggi', 'lista', 'trending/tv/day'),
    ('Di tendenza questa settimana', 'lista', 'trending/tv/week'),
    ('In onda oggi', 'lista', 'tv/airing_today'),
    ('Attualmente in onda', 'lista', 'tv/on_the_air'),
    ('Prossimo in onda nella libreria', 'lista', 'calendario_libreria'),
    ('Library dei prossimi in onda', 'lista', 'in_onda_libreria'),
    ('Generi', 'generi', 'tv'),
    ('Provider', 'piattaforme', 'tv'),
    ('I più votati', 'lista', 'discover/tv?sort_by=vote_count.desc'),
    ('Reti', 'reti', ''),
]

MENU_PERSONE = [
    ('Popolare', 'persone', 'person/popular'),
    ('Di tendenza oggi', 'persone', 'trending/person/day'),
    ('Di tendenza questa settimana', 'persone', 'trending/person/week'),
]

# TheMovieDb: le sezioni con piu voci sono sottosezioni, quelle con una sola voce si aprono direttamente
GRUPPI = [
    ('Popolare', [('Popolare Film', 'lista', 'movie/popular'), ('Popolare Serie TV', 'lista', 'tv/popular'),
                  ('Popolare Persone', 'persone', 'person/popular')]),
    ('Più apprezzati', [('Più apprezzati Film', 'lista', 'movie/top_rated'),
                        ('Più apprezzati Serie TV', 'lista', 'tv/top_rated')]),
    ('In arrivo', [('In arrivo Film', 'lista', 'movie/upcoming?region=IT'),
                   ('Al cinema Film', 'lista', 'movie/now_playing?region=IT'),
                   ('In onda oggi Serie TV', 'lista', 'tv/airing_today'),
                   ('Attualmente in onda Serie TV', 'lista', 'tv/on_the_air')]),
    ('Di tendenza', [('Di tendenza oggi Film', 'lista', 'trending/movie/day'),
                     ('Di tendenza oggi Serie TV', 'lista', 'trending/tv/day'),
                     ('Di tendenza oggi Persone', 'persone', 'trending/person/day'),
                     ('Di tendenza questa settimana Film', 'lista', 'trending/movie/week'),
                     ('Di tendenza questa settimana Serie TV', 'lista', 'trending/tv/week'),
                     ('Di tendenza questa settimana Persone', 'persone', 'trending/person/week')]),
    ('Generi', [('Generi Film', 'generi', 'movie'), ('Generi Serie TV', 'generi', 'tv')]),
    ('Provider', [('Provider Film', 'piattaforme', 'movie'), ('Provider Serie TV', 'piattaforme', 'tv')]),
    ('Entrate più alte', [('Entrate più alte', 'lista', 'discover/movie?sort_by=revenue.desc')]),
    ('I più votati', [('I più votati Film', 'lista', 'discover/movie?sort_by=vote_count.desc'),
                      ('I più votati Serie TV', 'lista', 'discover/tv?sort_by=vote_count.desc')]),
    ('Studi', [('Studi Film', 'studi', ''), ('Reti Serie TV', 'reti', '')]),
    ('Collezioni', [('Collezioni', 'collezioni', '')]),
    ('Parole chiave', [('Parole chiave', 'parole_chiave', '')]),
]


# Icone delle voci di menu: S4Me le sceglie dal titolo (support.thumb con un Item), come fa per i canali con
# @support.menu. Per le poche voci che quel riconoscimento non copre si indica l'icona a mano.
ICONE_A_MANO = {'collezioni': 'movie', 'più apprezzati': 'top_rated', 'di tendenza': 'popular', 'persone': 'star',
                'provider': 'on_the_air', 'entrate': 'top_rated', 'libreria': 'videolibrary', 'cronologia': 'update',
                'continua': 'update', 'prossimi episodi': 'on_the_air'}


def _icona(titolo):
    nome = titolo.lower()
    for parte, icona in ICONE_A_MANO.items():
        if parte in nome:
            return support.thumb(icona)
    try:
        trovata = support.thumb(Item(title=titolo)).thumbnail
    except Exception:
        trovata = ''
    # mai l'icona generica senza nome (e quella del pulsante "successivo"): se una lista ha la stessa immagine del
    # suo genitore, S4Me la sostituisce con il segnaposto di film e serie e il pulsante appare come una cartella
    return trovata or support.thumb('all')


def _successivo(item, pagina, tipo=None):
    # il pulsante "Successivo >" costruito come fa support.scrape: un Item nuovo (non una copia della voce genitore),
    # con l'icona del framework e prevthumb. Il tipo non deve restare 'undefined': Kodi disegna quel tipo come
    # cartella (stesso difetto gia risolto negli altri canali), quindi si usa film o serie TV
    tipo = tipo or item.contentType
    if tipo not in ('movie', 'tvshow'):
        tipo = 'movie'
    return Item(channel=item.channel, action=item.action, contentType=tipo,
                title=support.typo(config.get_localized_string(30992), 'color std bold'),
                fulltitle=item.fulltitle, show=item.show, url=item.url, args=item.args, page=pagina,
                thumbnail=support.thumb(), prevthumb=item.prevthumb if item.prevthumb else item.thumbnail)


def _cartella(item, titolo, azione, args=''):
    # collezioni e persone passano da 'peliculas': cosi S4Me le mostra con la stessa vista dei film (locandine
    # grandi, senza la miniatura davanti al titolo)
    if azione == 'collezioni':
        azione, args = 'lista', 'collezioni'
    elif azione == 'persone':
        azione = 'lista'
    return Item(channel=item.channel, title=support.typo(titolo, 'bold'),
                action='peliculas' if azione == 'lista' else azione, args=args, page=1,
                thumbnail=_icona(titolo), folder=True)


def _cerca(item, titolo, contenuto, args=''):
    return Item(channel=item.channel, title=support.typo(titolo, 'bold'), action='search', contentType=contenuto,
                args=args, thumbnail=support.thumb('search'), folder=True)


def mainlist(item):
    logger.debug()
    if item.global_search:
        return [Item(channel=item.channel, title='Cerca', action='search', contentType=c, globalsearch=True, folder=True)
                for c in ('movie', 'tvshow')]
    itemlist = [_cartella(item, 'Film', 'menu_film'), _cartella(item, 'Serie TV', 'menu_serie'),
                _cartella(item, 'Cerca', 'menu_cerca')]
    from core import trakt_tools
    if trakt_tools.is_active():
        itemlist += [_cartella(item, 'Continua a guardare', 'lista', 'trakt_continua'),
                     _cartella(item, 'Prossimi episodi', 'lista', 'trakt_prossimi')]
    support.channel_config(item, itemlist)
    return itemlist


def _cerca_cartella(item, titolo, contenuto, args=''):
    # Cartella "Cerca": se non ci sono ricerche passate apre subito la tastiera, altrimenti mostra
    # "Nuova ricerca", le ultime ricerche e la voce per cancellarle (si decide in cerca_cartella, al clic)
    return Item(channel=item.channel, title=support.typo(titolo, 'bold'), action='peliculas', args='cerca_cartella',
                tipo_ricerca=contenuto, args_ricerca=args, thumbnail=support.thumb('search'), folder=True)


def menu_film(item):
    return [_cerca_cartella(item, 'Cerca', 'movie'), _scopri_cartella(item, 'movie')] + \
           [_cartella(item, *voce) for voce in MENU_FILM]


def menu_serie(item):
    return [_cerca_cartella(item, 'Cerca', 'tvshow'), _scopri_cartella(item, 'tv')] + \
           [_cartella(item, *voce) for voce in MENU_SERIE]


def menu_persone(item):
    return [_cerca_cartella(item, 'Cerca', 'undefined', 'persone')] + [_cartella(item, *voce) for voce in MENU_PERSONE]


def menu_cerca(item):
    return [_cerca_cartella(item, 'Cerca film', 'movie'), _cerca_cartella(item, 'Cerca serie TV', 'tvshow'),
            _cerca_cartella(item, 'Cerca persone', 'undefined', 'persone')]


def menu_tmdb(item):
    itemlist = [_cerca(item, 'Cerca', 'undefined')]
    for nome, voci in GRUPPI:
        if len(voci) > 1:
            itemlist.append(_cartella(item, nome, 'gruppo', nome))
        else:
            itemlist.append(_cartella(item, *voci[0]))
    return itemlist


def gruppo(item):
    for nome, voci in GRUPPI:
        if nome == item.args:
            return [_cartella(item, *voce) for voce in voci]
    return []


# TMDB

def _date(percorso):
    ora = datetime.now()
    for chiave, giorni in (('{oggi}', 0), ('{fra7}', -7), ('{fa180}', 180), ('{fa365}', 365), ('{fa1095}', 1095)):
        percorso = percorso.replace(chiave, (ora - timedelta(days=giorni)).strftime('%Y-%m-%d'))
    return percorso


# lingua e paese degli elenchi, come TMDb Helper: la lingua per titoli e trame, il paese per uscite al cinema e piattaforme
LINGUE = ['it-IT', 'en-US', 'en-GB', 'es-ES', 'fr-FR', 'de-DE', 'pt-PT', 'pt-BR']
try:
    LINGUA = LINGUE[int(config.get_setting('lingua', 'tmdb') or 0)]
except (TypeError, ValueError, IndexError):
    LINGUA = LINGUE[0]
PAESE = LINGUA.split('-')[1]

# parole frequenti nelle trame, per capire se TMDB ha risposto nella lingua chiesta
_PAROLE = {'it': ('il', 'di', 'che', 'la', 'un', 'una', 'del', 'della', 'per', 'con', 'sono', 'nel'),
           'es': ('el', 'de', 'que', 'la', 'los', 'una', 'del', 'por', 'con', 'las', 'para', 'es'),
           'fr': ('le', 'de', 'et', 'la', 'les', 'des', 'une', 'du', 'dans', 'est', 'pour', 'qui'),
           'de': ('der', 'die', 'und', 'das', 'ein', 'eine', 'mit', 'ist', 'den', 'sich', 'von', 'nicht'),
           'pt': ('o', 'de', 'que', 'a', 'um', 'uma', 'do', 'da', 'com', 'para', 'os', 'em')}
_INGLESE = ('the', 'and', 'of', 'to', 'is', 'his', 'her', 'with', 'their', 'who', 'when', 'an')


def _tmdb(percorso, pagina=None, lingua=None):
    percorso = percorso.replace('region=IT', 'region=%s' % PAESE)
    sep = '&' if '?' in percorso else '?'
    url = '%s/%s%sapi_key=%s&language=%s' % (tmdb.host, percorso, sep, tmdb.api, lingua or LINGUA)
    if pagina:
        url += '&page=%d' % pagina
    return url


def _in_inglese(dati):
    # True se le trame sono in inglese anche se e' stata chiesta un'altra lingua. A volte TMDB risponde cosi per
    # un elenco intero (tutte le trame e i titoli in inglese), poi torna normale
    parole = _PAROLE.get(LINGUA.split('-')[0])
    if not parole:
        return False
    inglesi = proprie = 0
    for r in dati.get('results') or []:
        testo = (r.get('overview') or '').lower().split()
        if len(testo) < 8:
            continue
        en = sum(1 for p in testo if p in _INGLESE)
        loc = sum(1 for p in testo if p in parole)
        if en > loc:
            inglesi += 1
        else:
            proprie += 1
    return inglesi >= 5 and inglesi > proprie * 2


def _latino(testo):
    return all(ord(c) < 0x250 or not c.isalpha() for c in testo or '')


def _titoli_latini(dati, percorso, pagina):
    # TMDB senza traduzione italiana restituisce il titolo originale (giapponese, hindi, ecc.): Kodi lo mostra con dei
    # quadratini e la ricerca negli altri canali non trova niente. Per i titoli non latini di una pagina si prova la stessa
    # pagina in inglese e, se manca ancora qualcosa, in qualche altra lingua: una chiamata per lingua, mai una per titolo
    risultati = dati.get('results') or []
    mancanti = set(r.get('id') for r in risultati if not _latino(r.get('title') or r.get('name')))
    trovati = {}
    for lingua in ('en-US', 'es-ES', 'fr-FR', 'de-DE'):
        if not mancanti:
            break
        try:
            url = _tmdb(percorso, pagina, lingua)
            altra = tmdb.Tmdb.get_json(url, cache=False) or {}
        except Exception:
            logger.error('tmdb: titoli in %s non disponibili' % lingua)
            continue
        for r in altra.get('results') or []:
            nome = r.get('title') or r.get('name')
            if r.get('id') in mancanti and _latino(nome):
                trovati[r.get('id')] = nome
                mancanti.discard(r.get('id'))
    # titoli ancora senza versione latina: si guardano le traduzioni e i titoli alternativi di quel solo titolo
    # (al massimo 10 per pagina, per non fare troppe richieste)
    tipo = 'movie' if 'movie' in percorso.split('?')[0] else 'tv'
    for tmdb_id in list(mancanti)[:10]:
        nome = _titolo_da_traduzioni(tipo, tmdb_id)
        if nome:
            trovati[tmdb_id] = nome
    _trame_inglesi(risultati, percorso, pagina)
    return trovati


def _trame_inglesi(risultati, percorso, pagina):
    # senza traduzione italiana TMDB lascia la trama vuota: si riempie con quella inglese, presa dalla stessa pagina
    # in inglese (una sola chiamata per pagina, mai una per titolo). Se manca anche li resta vuota
    senza = set(r.get('id') for r in risultati if r.get('id') and not r.get('overview'))
    if not senza:
        return
    try:
        url = _tmdb(percorso, pagina, 'en-US')
        altra = tmdb.Tmdb.get_json(url, cache=False) or {}
    except Exception:
        logger.error('tmdb: trame in inglese non disponibili')
        return
    inglesi = dict((r.get('id'), r.get('overview')) for r in altra.get('results') or [] if r.get('overview'))
    for r in risultati:
        if r.get('id') in senza and inglesi.get(r.get('id')):
            r['overview'] = inglesi[r['id']]


def _titolo_da_traduzioni(tipo, tmdb_id):
    # una sola richiesta per titolo, con traduzioni e titoli alternativi: si prende un titolo in alfabeto latino
    # (inglese e italiano per primi)
    candidati = []
    try:
        dati = tmdb.Tmdb.get_json('%s/%s/%s?api_key=%s&append_to_response=translations,alternative_titles'
                                  % (tmdb.host, tipo, tmdb_id, tmdb.api)) or {}
        for t in (dati.get('translations') or {}).get('translations') or []:
            d = t.get('data') or {}
            nome = d.get('title') or d.get('name')
            if nome and _latino(nome):
                candidati.append((0 if t.get('iso_639_1') == 'en' else 1 if t.get('iso_639_1') == 'it' else 2, nome))
        alt = dati.get('alternative_titles') or {}
        for t in alt.get('titles') or alt.get('results') or []:
            if t.get('title') and _latino(t['title']):
                candidati.append((3, t['title']))
    except Exception:
        logger.error('tmdb: traduzioni di %s non disponibili' % tmdb_id)
        return None
    return sorted(candidati, key=lambda c: c[0])[0][1] if candidati else None


_NOMI_LINGUE = {'ja': 'giapponese', 'ko': 'coreano', 'zh': 'cinese', 'cn': 'cinese', 'th': 'thai', 'hi': 'hindi',
                'ar': 'arabo', 'ru': 'russo', 'fa': 'persiano', 'he': 'ebraico', 'bn': 'bengalese', 'ta': 'tamil',
                'te': 'telugu', 'ml': 'malayalam', 'uk': 'ucraino', 'el': 'greco'}


def _durate(risultati, tipo):
    # la durata non e nelle liste di TMDB: si chiede la scheda di ogni titolo della pagina, in parallelo (come TMDb
    # Helper). Per i film e' runtime, per le serie la durata di una puntata.
    from concurrent import futures

    def una(r):
        try:
            d = tmdb.Tmdb.get_json(_tmdb('%s/%s' % (tipo, r['id']))) or {}
        except Exception:
            return
        minuti = d.get('runtime') if tipo == 'movie' else (
            (d.get('episode_run_time') or [None])[0] or (d.get('last_episode_to_air') or {}).get('runtime'))
        if minuti:
            r['_durata'] = minuti

    elenco = [r for r in risultati if r.get('id')]
    if elenco:
        with futures.ThreadPoolExecutor(max_workers=10) as executor:
            list(executor.map(una, elenco))
    _senza_durata_a_destra()


def _senza_durata_a_destra():
    # senza un metodo di ordinamento Kodi mostra la durata a destra di ogni riga (maschera %D). La skin la mostra gia
    # in basso accanto alla data, quindi si indica un ordinamento 'non ordinato' con la seconda etichetta vuota
    try:
        import xbmcplugin
        xbmcplugin.addSortMethod(int(sys.argv[1]), xbmcplugin.SORT_METHOD_UNSORTED, '%L', ' ')
    except Exception:
        logger.error('tmdb: metodo di ordinamento non impostato')


def ridisegno(item):
    # chiamata dal launcher quando ridisegna una lista salvata dopo una visione
    if item.action in ('peliculas', 'seasons', 'episodios', 'search'):
        _senza_durata_a_destra()


def _elemento(r, tipo, base, latini=None):
    # un elemento costruito solo con i dati gia presenti nella risposta di TMDB: nessuna chiamata in piu
    tmdb_id = r.get('id')
    nome = r.get('title') or r.get('name')
    visibile = nome
    if not _latino(nome):
        trovato = (latini or {}).get(tmdb_id)
        if trovato:
            nome = visibile = trovato
        else:
            # nessun titolo latino su TMDB: nella lista si mostra la lingua, al posto dei quadratini
            visibile = 'Titolo %s' % _NOMI_LINGUE.get(r.get('original_language'), 'non leggibile')
    if not tmdb_id or not nome:
        return None
    data = r.get('release_date') or r.get('first_air_date') or ''
    anno = data[:4]
    voto = round(r.get('vote_average') or 0, 1)
    titolo = support.typo(visibile, 'bold')
    if tipo == 'movie' and (not data or data > datetime.now().strftime('%Y-%m-%d')):
        # come TMDb Helper: film non ancora uscito (o senza data) in rosso e corsivo
        # solo rosso: la data la mostra gia la skin in basso e il click apre l'avviso con la data
        titolo = _rosso(titolo)
    # niente anno ne voto nel titolo: la skin mostra la data (premiered) in basso e il voto sulla copertina
    info = {'tmdb_id': str(tmdb_id), 'year': anno, 'plot': r.get('overview') or '', 'rating': voto}
    if data:
        info['premiered'] = data
    minuti = r.get('_durata') or r.get('runtime') or (r.get('episode_run_time') or [0])[0]
    if minuti:
        info['duration'] = int(minuti) * 60  # Kodi vuole i secondi
    poster = (IMG + 'w500' + r['poster_path']) if r.get('poster_path') else support.thumb('movie')
    fanart = (IMG + 'original' + r['backdrop_path']) if r.get('backdrop_path') else ''
    comuni = dict(channel=base.channel, title=titolo, fulltitle=nome, show=nome,
                  thumbnail=poster if COPERTINE else '', fanart=fanart,
                  plot=r.get('overview') or '', tmdb=str(tmdb_id),
                  data_uscita=data, tmdb_stat=True,  # tmdb_stat: la videoteca non deve cercare di nuovo il titolo su TMDB
                  titolo_originale=(r.get('original_title') or r.get('original_name') or ''))
    if tipo == 'movie':
        info.update(mediatype='movie', title=nome)
        azione = _azione_click(base.channel)
        if data and data > datetime.now().strftime('%Y-%m-%d'):
            # non ancora uscito: azione propria che mostra solo l'avviso. Con findvideos il launcher di S4Me aggiunge la
            # notifica "Nessun elemento da visualizzare" e dopo il primo click l'avviso non compariva piu
            azione = 'non_uscito'
        menu = [{'title': 'Vai alla collezione', 'action': 'collezione_del_film', 'channel': base.channel}]
        if azione != 'findvideos':
            # con findvideos S4Me aggiunge da solo la voce; con le altre azioni la si aggiunge qui (add_movie salva findvideos)
            menu.append({'title': config.get_localized_string(60353), 'action': 'add_pelicula_to_library'})
        return Item(action=azione, contentType='movie', contentTitle=nome, infoLabels=info, context=menu, **comuni)
    info.update(mediatype='tvshow', tvshowtitle=nome)
    return Item(action='seasons', folder=True, contentType='tvshow', contentSerieName=nome, infoLabels=info,
                context=[{'title': config.get_localized_string(60352), 'action': 'aggiungi_serie'}], **comuni)


def _elenco(percorso, pagina, tipo):
    # come TMDb Helper: l'elenco gia completo (titoli latini, trame, durate) resta in cache per 6 ore, poi si riscarica.
    # La cache generale di S4Me non scade mai e mostrava elenchi vecchi rispetto a TMDb Helper
    chiave = _tmdb(percorso, pagina)
    try:
        riga = db['tmdb_elenchi'].get(chiave)
        if riga and (datetime.now() - riga[1]).total_seconds() <= VALIDITA_ELENCHI:
            return riga[0]
    except Exception:
        logger.error('tmdb: cache degli elenchi non leggibile')
    try:
        dati = tmdb.Tmdb.get_json(chiave, cache=False) or {}
        if _in_inglese(dati):
            # risposta in inglese invece che nella lingua scelta: si richiede saltando la cache del server di TMDB
            logger.info('tmdb: elenco arrivato in inglese, lo richiedo di nuovo')
            dati = tmdb.Tmdb.get_json('%s&_=%d' % (chiave, int(time.time())), cache=False) or {}
    except Exception:
        logger.error('tmdb: elenco non disponibile')
        return {}, {}
    if not dati.get('results'):
        return dati, {}
    sbagliato = _in_inglese(dati)
    latini = _titoli_latini(dati, percorso, pagina)
    _durate(dati.get('results') or [], tipo)
    if sbagliato:
        # ancora in inglese: si mostra, ma non si salva, cosi la prossima apertura lo riscarica
        logger.info('tmdb: elenco ancora in inglese, non salvato in cache')
        return dati, latini
    try:
        db['tmdb_elenchi'][chiave] = [(dati, latini), datetime.now()]
    except Exception:
        logger.error('tmdb: elenco non salvato in cache')
    return dati, latini


def peliculas(item):
    logger.debug()
    # elenchi che S4Me deve mostrare con la vista a locandine dei film: la vista dipende dall'azione 'peliculas'
    smistamento = {'scopri_cartella': scopri_cartella, 'scopri_nuova': scopri_nuova, 'scopri_cancella': scopri_cancella,
                   'collezioni': collezioni, 'cerca_collezioni': cerca_collezioni,
                   'scheda_collezione': collezione, 'filmografia_persona': filmografia,
                   'cerca_cartella': cerca_cartella, 'cerca_storico': cerca_storico, 'cerca_cancella': cerca_cancella,
                   'calendario_libreria': calendario_libreria, 'in_onda_libreria': in_onda_libreria,
                   'trakt_continua': trakt_continua, 'trakt_prossimi': trakt_prossimi}
    if item.args in smistamento:
        return smistamento[item.args](item)
    if 'person' in (item.args or '').split('?')[0].split('/'):
        return persone(item)
    percorso = _date(item.args or ('movie/popular' if item.contentType == 'movie' else 'tv/popular'))
    if 'with_crew=' in percorso:
        return _film_diretti(item, percorso)
    tipo = 'movie' if 'movie' in percorso.split('?')[0] else 'tv'
    pagina = int(item.page or 1)
    itemlist = []
    dati, latini = _elenco(percorso, pagina, tipo)
    if not dati:
        return itemlist
    _senza_durata_a_destra()  # anche quando l'elenco viene dalla cache e _durate non viene eseguita
    for r in dati.get('results') or []:
        el = _elemento(r, tipo, item, latini)
        if el:
            itemlist.append(el)
    if (dati.get('total_pages') or 1) > pagina:
        itemlist.append(_successivo(item, pagina + 1, 'movie' if tipo == 'movie' else 'tvshow'))
    return itemlist


def _voce(item, titolo, percorso):
    return item.clone(title=support.typo(titolo, 'bold'), action='peliculas', args=percorso, page=1,
                      thumbnail=_icona(titolo), folder=True)


def piattaforme(item):
    # come TMDb Helper: i provider sono quelli che TMDB elenca per l'Italia (stesso ordine, stesse icone)
    logger.debug()
    tipo = item.args or 'movie'
    try:
        dati = tmdb.Tmdb.get_json(_tmdb('watch/providers/%s?watch_region=IT' % tipo)) or {}
    except Exception:
        logger.error('tmdb: provider non disponibili')
        dati = {}
    itemlist = []
    for p in sorted(dati.get('results') or [], key=lambda x: x.get('display_priority', 9999)):
        voce = _voce(item, p['provider_name'],
                     'discover/%s?watch_region=IT&with_watch_providers=%s&sort_by=popularity.desc' % (tipo, p['provider_id']))
        if p.get('logo_path'):
            voce.thumbnail = IMG + 'w500' + p['logo_path']
        itemlist.append(voce)
    if not itemlist:
        platformtools.dialog_notification('TMDb', 'Elenco delle piattaforme non disponibile')
    return itemlist


def generi(item):
    logger.debug()
    tipo = item.args or 'movie'
    try:
        dati = tmdb.Tmdb.get_json(_tmdb('genre/%s/list' % tipo))
    except Exception:
        logger.error('tmdb: generi non disponibili')
        return []
    return [_voce(item, g['name'], 'discover/%s?with_genres=%s&sort_by=popularity.desc' % (tipo, g['id']))
            for g in sorted((dati or {}).get('genres', []), key=lambda x: x.get('name', ''))]


# Da scoprire: elenco discover di TMDB con piu filtri insieme (come "Da scoprire" di TMDb Helper).
# I filtri si scelgono nella finestra di configurazione del framework; le ultime ricerche restano nel menu.

MAX_SCOPERTE = 10
SCOPRI_LINGUE = [('Tutte', ''), ('Italiano', 'it'), ('Inglese', 'en'), ('Giapponese', 'ja'), ('Coreano', 'ko'),
                 ('Spagnolo', 'es'), ('Francese', 'fr'), ('Tedesco', 'de'), ('Cinese', 'zh'), ('Hindi', 'hi')]
SCOPRI_VOTI = [('Qualsiasi', ''), ('5 o più', '5'), ('6 o più', '6'), ('7 o più', '7'), ('8 o più', '8')]
SCOPRI_NUMERO_VOTI = [('Qualsiasi', ''), ('50 o più', '50'), ('200 o più', '200'), ('1000 o più', '1000')]
# (nome, ordine per i film, ordine per le serie); le entrate esistono solo per i film
SCOPRI_ORDINI = [('Popolarità', 'popularity.desc', 'popularity.desc'), ('Voto', 'vote_average.desc', 'vote_average.desc'),
                 ('Più recenti', 'primary_release_date.desc', 'first_air_date.desc'),
                 ('Più vecchi', 'primary_release_date.asc', 'first_air_date.asc'),
                 ('Titolo', 'title.asc', 'name.asc'), ('Entrate', 'revenue.desc', '')]
SCOPRI_ETA = {'movie': ['T', '6+', '10+', '14+', '18+'], 'tv': ['T', 'VM14', 'VM18']}
# piattaforme mostrate subito nella finestra (id TMDB), le altre sono in "Scegli..."
SCOPRI_PIATTAFORME = [8, 119, 337, 350, 39, 29, 531, 1899, 222, 359, 109, 283, 300]
SCOPRI_SCEGLI = 'Scegli...'
# senza un minimo di voti l'ordine per voto mette in cima titoli votati da una o due persone
SCOPRI_MINIMO_PER_VOTO = '200'


def _scopri_cartella(item, tipo):
    return Item(channel=item.channel, title=support.typo('Da scoprire', 'bold'), action='peliculas',
                args='scopri_cartella', tipo_scopri=tipo, thumbnail=support.thumb('search_genre'), folder=True)


def _leggi_scoperte(tipo):
    from core import channeltools
    try:
        return [x for x in (channeltools.get_channel_setting('scoperte', 'tmdb', {}) or {}).get(tipo, []) if x]
    except Exception:
        return []


def _scrivi_scoperte(tipo, elenco):
    from core import channeltools
    try:
        dati = channeltools.get_channel_setting('scoperte', 'tmdb', {}) or {}
        dati[tipo] = elenco[:MAX_SCOPERTE]
        channeltools.set_channel_setting('scoperte', dati, 'tmdb')
    except Exception:
        logger.error('tmdb: ricerca da scoprire non salvata')


def _salva_scoperta(tipo, nuova, vecchia=''):
    # nuova = {'nome', 'percorso', 'filtri'}; vecchia = percorso della ricerca modificata, che resta al suo posto
    elenco = _leggi_scoperte(tipo)
    posizione = 0
    for n, s in enumerate(elenco):
        if vecchia and s.get('percorso') == vecchia:
            posizione = n
            if s.get('rinominata'):
                nuova = dict(nuova, nome=s['nome'], rinominata=True)
    elenco = [s for s in elenco if s.get('percorso') not in (vecchia, nuova['percorso'])]
    elenco.insert(posizione, nuova)
    _scrivi_scoperte(tipo, elenco)


def scopri_cartella(item):
    tipo = item.tipo_scopri or 'movie'
    salvate = _leggi_scoperte(tipo)
    if not salvate:
        # niente da elencare: i filtri subito, come la tastiera in "Cerca"
        return scopri_nuova(item)
    itemlist = [Item(channel=item.channel, title=support.typo('Nuova ricerca', 'bold'), action='peliculas',
                     args='scopri_nuova', tipo_scopri=tipo, thumbnail=support.thumb('add'), folder=True)]
    for s in salvate:
        itemlist.append(_voce(item, s['nome'], s['percorso']))
        itemlist[-1].thumbnail = support.thumb('search_genre')
        itemlist[-1].tipo_scopri = tipo
        itemlist[-1].context = [{'title': titolo, 'action': azione, 'channel': item.channel} for titolo, azione in
                                (('Modifica', 'scopri_modifica'), ('Rinomina', 'scopri_rinomina'),
                                 ('Cancella', 'scopri_cancella_una'))]
    itemlist.append(Item(channel=item.channel, title=support.typo('Cancella ricerche salvate', 'bold'),
                         action='peliculas', args='scopri_cancella', tipo_scopri=tipo,
                         thumbnail=support.thumb('delete'), folder=False))
    return itemlist


def scopri_cancella(item):
    from core import channeltools
    try:
        dati = channeltools.get_channel_setting('scoperte', 'tmdb', {}) or {}
        dati.pop(item.tipo_scopri or 'movie', None)
        channeltools.set_channel_setting('scoperte', dati, 'tmdb')
    except Exception:
        logger.error('tmdb: ricerche da scoprire non cancellate')
    platformtools.dialog_notification('TMDb', 'Ricerche salvate cancellate', sound=False)
    import xbmc
    xbmc.executebuiltin('Action(ParentDir)')
    return None


def _aggiorna_scoperte(tipo):
    if _leggi_scoperte(tipo):
        platformtools.itemlist_refresh()
    else:
        # ricaricata, la cartella ormai vuota aprirebbe subito i filtri
        import xbmc
        xbmc.executebuiltin('Action(ParentDir)')


# Voci del menu contestuale di una ricerca salvata, riconosciuta dal suo percorso (item.args)

def scopri_modifica(item):
    tipo = item.tipo_scopri or 'movie'
    salvata = next((s for s in _leggi_scoperte(tipo) if s.get('percorso') == item.args), {})
    # le ricerche salvate prima di questa voce non hanno i filtri: la finestra parte vuota
    nuova = _scopri_finestra(item, tipo, salvata.get('filtri') or {})
    if nuova:
        _salva_scoperta(tipo, nuova, item.args)
        _aggiorna_scoperte(tipo)


def scopri_rinomina(item):
    tipo = item.tipo_scopri or 'movie'
    elenco = _leggi_scoperte(tipo)
    for s in elenco:
        if s.get('percorso') == item.args:
            nome = (platformtools.dialog_input(s['nome'], 'Rinomina') or '').strip()
            if nome and nome != s['nome']:
                s.update(nome=nome, rinominata=True)
                _scrivi_scoperte(tipo, elenco)
                _aggiorna_scoperte(tipo)
            return


def scopri_cancella_una(item):
    tipo = item.tipo_scopri or 'movie'
    _scrivi_scoperte(tipo, [s for s in _leggi_scoperte(tipo) if s.get('percorso') != item.args])
    _aggiorna_scoperte(tipo)


def _scopri_generi(tipo):
    # [[id, nome]]
    try:
        dati = tmdb.Tmdb.get_json(_tmdb('genre/%s/list' % tipo)) or {}
    except Exception:
        logger.error('tmdb: generi non disponibili')
        dati = {}
    return [[g['id'], g['name']] for g in sorted(dati.get('genres') or [], key=lambda x: x.get('name', ''))]


def _scopri_piattaforme(tipo):
    # [[id, nome]] delle piattaforme italiane: prima le principali, poi le altre in ordine alfabetico
    try:
        dati = tmdb.Tmdb.get_json(_tmdb('watch/providers/%s?watch_region=IT' % tipo)) or {}
    except Exception:
        logger.error('tmdb: provider non disponibili')
        dati = {}
    nomi = dict((p['provider_id'], p['provider_name'].strip()) for p in dati.get('results') or [])
    principali = [[i, nomi.pop(i)] for i in SCOPRI_PIATTAFORME if i in nomi]
    return principali, sorted(([i, n] for i, n in nomi.items()), key=lambda x: x[1].lower())


def scopri_nuova(item):
    tipo = item.tipo_scopri or 'movie'
    nuova = _scopri_finestra(item, tipo, {})
    if not nuova:
        return None
    _salva_scoperta(tipo, nuova)
    return peliculas(item.clone(args=nuova['percorso'], page=1))


# Filtri di una ricerca, salvati con id e valori di TMDB (non con la posizione negli elenchi, che puo cambiare):
# genere, senza_genere, piattaforma, studio, attori, registi, parole = [[id, nome]]; testo_* = quello scritto a mano;
# lingua, anno_da, anno_a, voto, numero_voti, eta, ordine = testo; in_onda = vero o falso

def _scopri_finestra(item, tipo, filtri):
    # finestra dei filtri, gia compilata se si modifica una ricerca. Restituisce {'nome', 'percorso', 'filtri'} o None
    film = tipo == 'movie'
    generi_tmdb = _scopri_generi(tipo)
    principali, altre = _scopri_piattaforme(tipo)
    ordini = [[o[0], o[1 if film else 2]] for o in SCOPRI_ORDINI if o[1 if film else 2]]
    controlli, valori, scelte = [], {}, {}

    def elenco(chiave, etichetta, coppie):
        # coppie (nome, valore): la finestra lavora con le posizioni
        valore = filtri.get(chiave) or coppie[0][1]
        valori[chiave] = next((n for n, c in enumerate(coppie) if c[1] == valore), 0)
        scelte[chiave] = [c[1] for c in coppie]
        controlli.append({'id': chiave, 'type': 'list', 'label': etichetta, 'default': 0,
                          'lvalues': [c[0] for c in coppie], 'enabled': True, 'visible': True})

    def multiplo(chiave, etichetta, vuoto, subito, tutte):
        # un valore solo dall'elenco, oppure "Scegli..." per prenderne piu di uno dopo l'OK
        scelti = filtri.get(chiave) or []
        ids = [x[0] for x in subito]
        voce = SCOPRI_SCEGLI
        if len(scelti) == 1 and scelti[0][0] in ids:
            valori[chiave] = ids.index(scelti[0][0]) + 2
        else:
            valori[chiave] = 1 if scelti else 0
            if scelti:
                voce = '%s (%s)' % (SCOPRI_SCEGLI, ', '.join(x[1] for x in scelti))
        scelte[chiave] = {'subito': subito, 'tutte': tutte, 'titolo': etichetta}
        controlli.append({'id': chiave, 'type': 'list', 'label': etichetta, 'default': 0,
                          'lvalues': [vuoto, voce] + [x[1] for x in subito], 'enabled': True, 'visible': True})

    def testo(chiave, etichetta):
        valori[chiave] = filtri.get(chiave) or ''
        controlli.append({'id': chiave, 'type': 'text', 'label': etichetta, 'default': '', 'enabled': True, 'visible': True})

    multiplo('genere', 'Genere', 'Tutti', generi_tmdb, generi_tmdb)
    multiplo('senza_genere', 'Genere da escludere', 'Nessuno', generi_tmdb, generi_tmdb)
    multiplo('piattaforma', 'Piattaforma', 'Tutte', principali, principali + altre)
    elenco('eta', 'Classificazione per età', [('Tutte', '')] + [(e, e) for e in SCOPRI_ETA[tipo]])
    elenco('lingua', 'Lingua originale', SCOPRI_LINGUE)
    testo('anno_da', 'Anno da (es. 1990)')
    testo('anno_a', 'Anno a (es. 2010)')
    elenco('voto', 'Voto minimo', SCOPRI_VOTI)
    elenco('numero_voti', 'Numero minimo di voti', SCOPRI_NUMERO_VOTI)
    if film:
        testo('testo_attori', 'Attori, separati da virgola')
        testo('testo_registi', 'Registi, separati da virgola')
    testo('testo_parole', 'Parole chiave in inglese')
    testo('testo_studio', 'Studio (es. Disney)' if film else 'Rete (es. Netflix)')
    if not film:
        valori['in_onda'] = bool(filtri.get('in_onda'))
        controlli.append({'id': 'in_onda', 'type': 'bool', 'label': 'Con episodi in onda nei prossimi 7 giorni',
                          'default': False, 'enabled': True, 'visible': True})
    elenco('ordine', 'Ordina per', ordini)

    contesto = Item(channel=item.channel, tipo_scopri=tipo, scopri_scelte=scelte, scopri_prima=filtri)
    scelta = platformtools.show_channel_settings(list_controls=controlli, dict_values=valori, callback='scopri_filtri',
                                                 caption='Da scoprire: %s' % ('Film' if film else 'Serie TV'), item=contesto)
    return scelta if isinstance(scelta, dict) and scelta.get('percorso') else None


def _scopri_scegli(titolo, coppie, prima):
    # finestra a scelta multipla su [[id, nome]], con le scelte precedenti gia segnate. None se annullata o vuota
    gia = [x[0] for x in prima or []]
    scelti = platformtools.dialog_multiselect(titolo, [c[1] for c in coppie],
                                              preselect=[n for n, c in enumerate(coppie) if c[0] in gia])
    return [coppie[i] for i in scelti] if scelti else None


def _scopri_nomi(testo, cosa):
    # persone o parole chiave scritte a mano, separate da virgola: [[id, nome]], None se una non si trova.
    # Vale il nome identico; se non c'e si sceglie tra i risultati di TMDB
    trovati = []
    for nome in [x.strip() for x in testo.split(',') if x.strip()]:
        try:
            dati = tmdb.Tmdb.get_json(_tmdb('search/%s?query=%s' % (cosa, quote(nome)))) or {}
        except Exception:
            dati = {}
        risultati = [x for x in dati.get('results') or [] if x.get('id') and x.get('name')]
        if not risultati:
            platformtools.dialog_notification('TMDb', 'Nessun risultato per "%s"' % nome)
            return None
        scelto = next((x for x in risultati if x['name'].lower() == nome.lower()), None)
        if not scelto and len(risultati) == 1:
            scelto = risultati[0]
        if not scelto:
            etichette = []
            for x in risultati:
                opere = ', '.join(o.get('title') or o.get('name') or '' for o in (x.get('known_for') or [])[:2])
                etichette.append('%s (%s)' % (x['name'], opere) if opere else x['name'])
            n = platformtools.dialog_select('Risultati per "%s"' % nome, etichette)
            if n < 0:
                return None
            scelto = risultati[n]
        trovati.append([scelto['id'], scelto['name']])
    return trovati


def _scopri_studi(testo, tipo):
    # studio (film) o rete (serie) scritto a mano: si cerca su TMDB e si sceglie tra i risultati
    if tipo == 'movie':
        # la ricerca di TMDB mette in fondo gli studi principali (Walt Disney Pictures a pagina 3): si leggono fino
        # a 5 pagine e si ordinano per numero, perche gli studi storici hanno i numeri piu bassi
        risultati = []
        for pagina in range(1, 6):
            try:
                dati = tmdb.Tmdb.get_json(_tmdb('search/company?query=%s' % quote(testo), pagina)) or {}
            except Exception:
                break
            risultati += dati.get('results') or []
            if pagina >= (dati.get('total_pages') or 1):
                break
    else:
        # TMDB non ha la ricerca delle reti: si usa l'elenco completo delle reti gia usato dalla voce "Reti"
        parola = testo.lower()
        tutte, _ = _esportazione('reti', 100000, 1)
        risultati = [{'id': i, 'name': n} for i, n in tutte if parola in (n or '').lower()]
    risultati = sorted([r for r in risultati if r.get('id') and r.get('name')], key=lambda r: r['id'])[:30]
    if not risultati:
        platformtools.dialog_notification('TMDb', 'Nessuno studio trovato per "%s"' % testo)
        return None
    coppie = [[r['id'], r['name']] for r in risultati]
    return coppie if len(coppie) == 1 else _scopri_scegli('Scegli uno o più risultati', coppie, [])


def scopri_filtri(item, valori):
    # chiamata dalla finestra con l'OK: dalle posizioni ai valori di TMDB. None se una scelta viene annullata o un nome
    # non si trova: nessuna ricerca, invece di un elenco senza il filtro chiesto
    tipo = item.tipo_scopri or 'movie'
    prima = item.scopri_prima or {}
    filtri = {}
    for chiave, scelte in (item.scopri_scelte or {}).items():
        n = int(valori.get(chiave) or 0)
        if isinstance(scelte, dict):
            if n > 1:
                filtri[chiave] = [scelte['subito'][n - 2]]
            elif n == 1:
                filtri[chiave] = _scopri_scegli(scelte['titolo'], scelte['tutte'], prima.get(chiave))
                if not filtri[chiave]:
                    return None
        elif n or chiave == 'ordine':
            filtri[chiave] = scelte[n]
    for chiave in ('anno_da', 'anno_a'):
        anno = str(valori.get(chiave) or '').strip()
        if anno.isdigit() and len(anno) == 4:
            filtri[chiave] = anno
    if valori.get('in_onda'):
        filtri['in_onda'] = True
    for chiave, cerca in (('attori', lambda t: _scopri_nomi(t, 'person')), ('registi', lambda t: _scopri_nomi(t, 'person')),
                          ('parole', lambda t: _scopri_nomi(t, 'keyword')), ('studio', lambda t: _scopri_studi(t, tipo))):
        testo = str(valori.get('testo_' + chiave) or '').strip()
        if not testo:
            continue
        # testo non cambiato: restano le scelte gia fatte
        filtri[chiave] = prima.get(chiave) if testo == prima.get('testo_' + chiave) else cerca(testo)
        if not filtri[chiave]:
            return None
        filtri['testo_' + chiave] = testo
    nome, percorso = _scopri_percorso(tipo, filtri)
    logger.info('tmdb: da scoprire %s -> %s' % (nome, percorso))
    return {'nome': nome, 'percorso': percorso, 'filtri': filtri}


def _scopri_percorso(tipo, filtri):
    # (nome della ricerca, percorso discover di TMDB). Virgola = tutti insieme, barra = almeno uno
    film = tipo == 'movie'
    parametri, nomi = [], []
    for chiave, parametro, unione, prefisso in (
            ('genere', 'with_genres', ',', ''), ('senza_genere', 'without_genres', ',', 'senza '),
            ('piattaforma', 'watch_region=IT&with_watch_providers', '|', 'su '), ('attori', 'with_cast', ',', 'con '),
            ('registi', 'with_crew', ',', 'di '), ('parole', 'with_keywords', ',', ''),
            ('studio', 'with_companies' if film else 'with_networks', '|', '')):
        scelti = filtri.get(chiave)
        if scelti:
            parametri.append('%s=%s' % (parametro, unione.join(str(x[0]) for x in scelti)))
            nomi.append(prefisso + (' o ' if unione == '|' else ' e ').join(x[1] for x in scelti))
    if filtri.get('eta'):
        parametri.append('certification_country=IT&certification=%s' % quote(filtri['eta']))
        nomi.append('età ' + filtri['eta'])
    if filtri.get('lingua'):
        parametri.append('with_original_language=%s' % filtri['lingua'])
        nomi.append(next((l[0] for l in SCOPRI_LINGUE if l[1] == filtri['lingua']), filtri['lingua']).lower())
    campo_data = 'primary_release_date' if film else 'first_air_date'
    da, a = filtri.get('anno_da'), filtri.get('anno_a')
    if da:
        parametri.append('%s.gte=%s-01-01' % (campo_data, da))
    if a:
        parametri.append('%s.lte=%s-12-31' % (campo_data, a))
    if da or a:
        nomi.append('%s-%s' % (da, a) if da and a else 'dal ' + da if da else 'fino al ' + a)
    if filtri.get('voto'):
        parametri.append('vote_average.gte=%s' % filtri['voto'])
        nomi.append('voto %s o più' % filtri['voto'])
    if filtri.get('in_onda'):
        parametri.append('air_date.gte={oggi}&air_date.lte={fra7}')
        nomi.append('con episodi in onda')
    ordine = filtri.get('ordine') or 'popularity.desc'
    minimo = filtri.get('numero_voti') or (SCOPRI_MINIMO_PER_VOTO if 'vote_average' in ordine else '')
    if minimo:
        parametri.append('vote_count.gte=%s' % minimo)
    if ordine.endswith('date.desc') and not a:
        # i piu recenti senza anno finale: niente titoli non ancora usciti
        parametri.append('%s.lte={oggi}' % campo_data)
    parametri.append('sort_by=%s' % ordine)
    nomi.append('per ' + next((o[0] for o in SCOPRI_ORDINI if ordine in o[1:]), SCOPRI_ORDINI[0][0]).lower())
    return ('%s: %s' % ('Film' if film else 'Serie TV', ', '.join(nomi)),
            'discover/%s?%s' % (tipo, '&'.join(parametri)))


def _film_diretti(item, percorso):
    # with_crew di TMDB comprende anche i film solo scritti o prodotti: si tengono quelli diretti da tutti i registi
    # chiesti. I film di una persona sono pochi: un elenco unico, senza pagine
    diretti = None
    for persona in percorso.split('with_crew=')[1].split('&')[0].split(','):
        try:
            opere = tmdb.Tmdb.get_json(_tmdb('person/%s/movie_credits' % persona)) or {}
        except Exception:
            opere = {}
        ids = set(o.get('id') for o in opere.get('crew') or [] if o.get('job') == 'Director')
        diretti = ids if diretti is None else diretti & ids
    itemlist, pagina, totale = [], 1, 1
    while pagina <= min(totale, 10):
        dati, latini = _elenco(percorso, pagina, 'movie')
        totale = dati.get('total_pages') or 1
        itemlist += [el for el in (_elemento(r, 'movie', item, latini) for r in dati.get('results') or []
                                   if r.get('id') in diretti) if el]
        pagina += 1
    _senza_durata_a_destra()
    return itemlist


# Cronologia delle ricerche: salvata con le impostazioni del canale (stesso meccanismo degli altri canali), una lista per tipo

MAX_STORIA = 20


def _chiave_storia(item):
    return 'persone' if (item.args == 'persone' or item.args_ricerca == 'persone') else (item.contentType or item.tipo_ricerca or 'undefined')


def _leggi_storia(chiave):
    from core import channeltools
    try:
        dati = channeltools.get_channel_setting('cronologia_ricerche', 'tmdb', {}) or {}
        return [x for x in dati.get(chiave, []) if x]
    except Exception:
        return []


def _salva_storia(chiave, testo):
    from core import channeltools
    try:
        dati = channeltools.get_channel_setting('cronologia_ricerche', 'tmdb', {}) or {}
        elenco = [x for x in dati.get(chiave, []) if x.lower() != testo.lower()]
        dati[chiave] = ([testo] + elenco)[:MAX_STORIA]
        channeltools.set_channel_setting('cronologia_ricerche', dati, 'tmdb')
    except Exception:
        logger.error('tmdb: cronologia delle ricerche non salvata')


def cerca_cartella(item):
    contenuto = item.tipo_ricerca or 'undefined'
    args = item.args_ricerca or ''
    storia = _leggi_storia('persone' if args == 'persone' else contenuto)
    if not storia:
        # niente da elencare: la tastiera subito, come la ricerca di S4Me
        from core import channeltools
        ultima = channeltools.get_channel_setting('Last_searched', 'search', '') if config.get_setting('last_search') else ''
        testo = platformtools.dialog_input(ultima)
        if testo is None:
            return None
        channeltools.set_channel_setting('Last_searched', testo, 'search')
        return search(item.clone(args=args, contentType=contenuto), testo)
    itemlist = [_cerca(item, 'Nuova ricerca', contenuto, args)]
    for testo in storia:
        itemlist.append(Item(channel=item.channel, title=support.typo(testo, 'bold'), action='peliculas',
                             args='cerca_storico', tipo_ricerca=contenuto, args_ricerca=args, testo=testo,
                             contentType=contenuto, thumbnail=support.thumb('search'), folder=True))
    if storia:
        itemlist.append(Item(channel=item.channel, title=support.typo('Cancella cronologia ricerche', 'bold'),
                             action='peliculas', args='cerca_cancella', tipo_ricerca=contenuto, args_ricerca=args,
                             thumbnail=_icona('cronologia'), folder=False))
    return itemlist


def cerca_storico(item):
    # una ricerca gia fatta, rilanciata dalla cronologia
    ricerca = item.clone(args=item.args_ricerca or '', contentType=item.tipo_ricerca or 'undefined')
    return search(ricerca, item.testo)


def cerca_cancella(item):
    from core import channeltools
    try:
        dati = channeltools.get_channel_setting('cronologia_ricerche', 'tmdb', {}) or {}
        dati.pop('persone' if item.args_ricerca == 'persone' else (item.tipo_ricerca or 'undefined'), None)
        channeltools.set_channel_setting('cronologia_ricerche', dati, 'tmdb')
    except Exception:
        logger.error('tmdb: cronologia delle ricerche non cancellata')
    platformtools.dialog_notification('TMDb', 'Cronologia cancellata', sound=False)
    # si torna al menu: ricaricata, la cartella ormai vuota aprirebbe subito la tastiera
    import xbmc
    xbmc.executebuiltin('Action(ParentDir)')
    return None


# Serie della libreria di Kodi con la prossima puntata in onda (come TMDb Helper: due voci, il calendario per giorno e
# l'elenco ordinato). Le serie si leggono dalla libreria di Kodi, i dati dell'episodio successivo vengono da TMDB.

def _serie_libreria():
    import json
    import xbmc
    try:
        risposta = json.loads(xbmc.executeJSONRPC(json.dumps(
            {'jsonrpc': '2.0', 'id': 1, 'method': 'VideoLibrary.GetTVShows',
             'params': {'properties': ['uniqueid', 'imdbnumber']}})))
    except Exception:
        logger.error('tmdb: libreria di Kodi non letta')
        return []
    ids = []
    for serie in (risposta.get('result') or {}).get('tvshows') or []:
        trovato = (serie.get('uniqueid') or {}).get('tmdb') or ''
        if not str(trovato).isdigit():
            trovato = serie.get('imdbnumber') or ''
        if str(trovato).isdigit() and trovato not in ids:
            ids.append(str(trovato))
    return ids


def _prossime_puntate():
    # [(data, scheda serie TMDB)] per le serie della libreria che hanno una puntata in arrivo
    from concurrent import futures
    ids = _serie_libreria()
    if not ids:
        platformtools.dialog_notification('TMDb', 'Nessuna serie nella libreria di Kodi')
        return []

    def scheda(id_serie):
        try:
            return tmdb.Tmdb.get_json(_tmdb('tv/%s' % id_serie)) or {}
        except Exception:
            return {}

    with futures.ThreadPoolExecutor(max_workers=10) as executor:
        schede = list(executor.map(scheda, ids))
    oggi = datetime.now().strftime('%Y-%m-%d')
    prossime = []
    for r in schede:
        pross = r.get('next_episode_to_air') or {}
        if r.get('id') and r.get('name') and (pross.get('air_date') or '') >= oggi:
            prossime.append((pross['air_date'], r, pross))
    prossime.sort(key=lambda x: x[0])
    if not prossime:
        platformtools.dialog_notification('TMDb', 'Nessuna puntata in arrivo per le serie della libreria')
    return prossime


def _voce_puntata(item, data, r, pross):
    el = _elemento(r, 'tv', item)
    if not el:
        return None
    giorno = '%s/%s' % (data[8:10], data[5:7])
    el.title = support.typo(r['name'], 'bold') + support.typo('%dx%02d %s' % (
        pross.get('season_number') or 0, pross.get('episode_number') or 0, giorno), '_ [] color std')
    return el


def in_onda_libreria(item):
    return [v for v in (_voce_puntata(item, d, r, p) for d, r, p in _prossime_puntate()) if v]


def calendario_libreria(item):
    from datetime import timedelta
    if not item.giorno:
        itemlist = []
        nomi = ('lun', 'mar', 'mer', 'gio', 'ven', 'sab', 'dom')
        for n in range(14):
            d = datetime.now() + timedelta(days=n)
            etichetta = 'Oggi' if n == 0 else 'Domani' if n == 1 else '%s %s/%s' % (nomi[d.weekday()], d.strftime('%d'), d.strftime('%m'))
            itemlist.append(Item(channel=item.channel, title=support.typo(etichetta, 'bold'), action='peliculas',
                                 args='calendario_libreria', giorno=d.strftime('%Y-%m-%d'), page=1,
                                 thumbnail=support.thumb('update'), folder=True))
        return itemlist
    return [v for v in (_voce_puntata(item, d, r, p) for d, r, p in _prossime_puntate() if d == item.giorno) if v]


# Liste di Trakt, solo con l'accesso fatto: i dati arrivano da core/trakt_tools.py, titoli e immagini da TMDB

def _voce_trakt(item, voce):
    # un film, o un episodio con il nome della serie davanti: al click si riproducono per id come nel resto del canale
    tipo = 'tv' if voce['episode'] else 'movie'
    percorso = '%s/%s' % (tipo, voce['tmdb'])
    r = tmdb.Tmdb.get_json(_tmdb(percorso)) or {}
    if not r.get('overview'):
        r['overview'] = (tmdb.Tmdb.get_json(_tmdb(percorso, lingua='en-US')) or {}).get('overview') or ''
    latini = {}
    if not _latino(r.get('title') or r.get('name')):
        latini[r.get('id')] = _titolo_da_traduzioni(tipo, voce['tmdb'])
    el = _elemento(r, tipo, item, latini)
    if not el:
        return None
    el.lista_trakt = True
    if voce.get('pausa'):
        el.trakt_pausa = voce['pausa']
    if tipo == 'movie':
        return el
    s, e, nome = voce['season'], voce['episode'], el.contentSerieName
    dati = tmdb.Tmdb.get_json(_tmdb('%s/season/%d/episode/%d' % (percorso, s, e))) or {}
    ep = el.clone(title=support.typo('%s %dx%02d' % (nome, s, e) + (': ' + dati['name'] if dati.get('name') else ''), 'bold'),
                  action=_azione_click(item.channel), folder=False, contentType='episode', contentSeason=s,
                  contentEpisodeNumber=e, season=s, episode=e, plot=dati.get('overview') or el.plot, data_uscita='',
                  context=[{'title': 'Vai alla serie', 'action': 'vai_alla_serie', 'channel': item.channel}])
    ep.infoLabels.update(title=dati.get('name') or 'Episodio %d' % e, plot=ep.plot)
    for chiave, valore in (('premiered', dati.get('air_date')), ('duration', int(dati.get('runtime') or 0) * 60),
                           ('rating', round(dati.get('vote_average') or 0, 1))):
        if valore:
            ep.infoLabels[chiave] = valore
    return ep


def _voci_trakt(item, voci):
    from concurrent import futures

    def crea(voce):
        try:
            return _voce_trakt(item, voce)
        except Exception:
            import traceback
            logger.error('tmdb: titolo di trakt %s non letto\n%s' % (voce, traceback.format_exc()))

    with futures.ThreadPoolExecutor(max_workers=10) as executor:
        itemlist = [el for el in executor.map(crea, voci) if el]
    _senza_durata_a_destra()
    return itemlist


def trakt_continua(item):
    from core import trakt_tools
    return _voci_trakt(item, trakt_tools.continue_watching()) if trakt_tools.is_active() else []


def trakt_prossimi(item):
    from core import trakt_tools
    if not trakt_tools.is_active():
        return []
    pagina = int(item.page or 1)
    voci, altre = trakt_tools.next_episodes(pagina)
    itemlist = _voci_trakt(item, [v for v in (_non_visto(v) for v in voci) if v])
    if altre:
        itemlist.append(_successivo(item, pagina + 1, 'tvshow'))
    return itemlist


def _non_visto(voce):
    # subito dopo una visione Trakt puo proporre ancora l'episodio appena finito: si passa al successivo
    from core import trakt_tools
    otmdb = None
    while trakt_tools.is_watched(voce['tmdb'], voce['season'], voce['episode']):
        otmdb = otmdb or tmdb.Tmdb(id_Tmdb=voce['tmdb'], search_type='tv')
        _, stagione, prossimo = _prossimo_episodio(otmdb, voce['season'], voce['episode'])
        if not prossimo:
            return None
        voce = dict(voce, season=stagione, episode=prossimo['episode_number'])
    return voce


def vai_alla_serie(item):
    # dal menu contestuale di un episodio, anche da un widget: si apre l'elenco delle stagioni
    import xbmc
    serie = Item(channel=item.channel, action='seasons', contentType='tvshow', contentSerieName=item.contentSerieName,
                 fulltitle=item.fulltitle, show=item.show, tmdb=item.tmdb, thumbnail=item.thumbnail, fanart=item.fanart,
                 infoLabels={'tmdb_id': item.tmdb, 'mediatype': 'tvshow', 'tvshowtitle': item.contentSerieName}, folder=True)
    indirizzo = 'plugin://plugin.video.s4me/?' + serie.tourl()
    if platformtools.get_window() == 'WINDOW_VIDEO_NAV':
        xbmc.executebuiltin('Container.Update(%s)' % indirizzo)
    else:
        xbmc.executebuiltin('ActivateWindow(videos,%s,return)' % indirizzo)
    return None


def search(item, text):
    logger.debug(text)
    itemlist = []
    if text and not item.globalsearch:
        _salva_storia('persone' if item.args == 'persone' else (item.contentType or 'undefined'), text)
    if item.args == 'persone':
        try:
            dati = tmdb.Tmdb.get_json(_tmdb('search/person?query=%s' % quote(text), 1)) or {}
        except Exception:
            logger.error('tmdb: ricerca persone non riuscita')
            return itemlist
        return _persone_da_risultati(item, dati.get('results') or [])
    try:
        for tipo in ('movie', 'tv'):
            if item.contentType in ('movie', 'tvshow') and ('movie' if item.contentType == 'movie' else 'tv') != tipo:
                continue
            percorso = 'search/%s?query=%s' % (tipo, quote(text))
            dati = tmdb.Tmdb.get_json(_tmdb(percorso, 1)) or {}
            latini = _titoli_latini(dati, percorso, 1)
            _durate(dati.get('results') or [], tipo)
            for r in dati.get('results') or []:
                el = _elemento(r, tipo, item, latini)
                if el:
                    itemlist.append(el)
    except Exception:
        import traceback
        logger.error(traceback.format_exc())
    return itemlist


# Collezioni (le saghe di TMDB). TMDB non ha un elenco di tutte le collezioni: si cercano per nome, oppure si apre
# quella a cui appartiene un film dal menu contestuale. Una chiamata per ricerca e una per collezione.

def _parti_collezione(item, id_collezione):
    itemlist = []
    try:
        dati = tmdb.Tmdb.get_json(_tmdb('collection/%s' % id_collezione)) or {}
    except Exception:
        logger.error('tmdb: collezione non disponibile')
        return itemlist
    _durate(dati.get('parts') or [], 'movie')
    for r in sorted(dati.get('parts') or [], key=lambda x: x.get('release_date') or '9999'):
        el = _elemento(r, 'movie', item)
        if el:
            itemlist.append(el)
    if not itemlist:
        platformtools.dialog_notification('TMDb', 'Collezione vuota')
    return itemlist


# Collezioni, studi, reti e parole chiave: come TMDb Helper usano le esportazioni giornaliere ufficiali di TMDB (id e
# nome), perche ne il sito ne l'API hanno un elenco. Si scaricano una volta e si tengono in un piccolo database
# temporaneo per qualche giorno, ordinate per id. Per le collezioni i nomi in italiano si chiedono a TMDB solo per la
# pagina che si apre: 20 collezioni, in parallelo.
ESPORTAZIONI = {'collezioni': 'collection', 'studi': 'production_company', 'reti': 'tv_network', 'parole': 'keyword'}
URL_ESPORTAZIONE = 'https://files.tmdb.org/p/exports/%s_ids_%s.json.gz'
VALIDITA_ELENCO = 7 * 24 * 3600
PER_PAGINA = 20
VALIDITA_ELENCHI = 6 * 3600  # ore di validita di un elenco di titoli, come TMDb Helper


def _scarica_esportazione(esportazione):
    import gzip
    import json
    from urllib.request import Request, urlopen
    # il file del giorno esce nelle prime ore: se manca si prova con i giorni precedenti
    for giorni in range(4):
        data = (datetime.utcnow() - timedelta(days=giorni)).strftime('%m_%d_%Y')
        try:
            risposta = urlopen(Request(URL_ESPORTAZIONE % (esportazione, data), headers={'User-Agent': 'Mozilla/5.0'}),
                               timeout=60)
            righe = gzip.decompress(risposta.read()).decode('utf-8').splitlines()
        except Exception:
            logger.error('tmdb: esportazione %s del %s non disponibile' % (esportazione, data))
            continue
        elenco = []
        for riga in righe:
            try:
                d = json.loads(riga)
            except ValueError:
                continue
            if d.get('id') and d.get('name'):
                elenco.append((d['id'], d['name']))
        if elenco:
            return elenco
    return []


def _esportazione(tipo, limite, pagina):
    # restituisce (righe della pagina, c'e una pagina successiva)
    import os
    import sqlite3
    esportazione = ESPORTAZIONI[tipo]
    conn = sqlite3.connect(os.path.join(config.get_temp_file(''), 'tmdb_esportazioni.db'))
    try:
        conn.execute('CREATE TABLE IF NOT EXISTS meta (tipo TEXT PRIMARY KEY, aggiornato REAL)')
        riga = conn.execute('SELECT aggiornato FROM meta WHERE tipo=?', (tipo,)).fetchone()
        if not riga or time.time() - riga[0] > VALIDITA_ELENCO:
            elenco = _scarica_esportazione(esportazione)
            if elenco:
                conn.execute('DROP TABLE IF EXISTS %s' % esportazione)
                conn.execute('CREATE TABLE %s (id INTEGER PRIMARY KEY, name TEXT)' % esportazione)
                conn.executemany('INSERT OR REPLACE INTO %s VALUES (?, ?)' % esportazione, elenco)
                conn.execute('INSERT OR REPLACE INTO meta VALUES (?, ?)', (tipo, time.time()))
                conn.commit()
        try:
            righe = conn.execute('SELECT id, name FROM %s ORDER BY id LIMIT ? OFFSET ?' % esportazione,
                                 (limite + 1, (pagina - 1) * limite)).fetchall()
        except sqlite3.Error:
            righe = []
    finally:
        conn.close()
    return righe[:limite], len(righe) > limite


def _lista_esportazione(item, tipo, parametro, tipo_tmdb):
    # studi, reti e parole chiave: 250 per pagina, ognuno apre i titoli collegati
    logger.debug()
    pagina = int(item.page or 1)
    righe, altre = _esportazione(tipo, 250, pagina)
    if not righe and pagina == 1:
        platformtools.dialog_notification('TMDb', 'Elenco non disponibile')
    itemlist = [_voce(item, nome, 'discover/%s?%s=%s&sort_by=popularity.desc' % (tipo_tmdb, parametro, id_e))
                for id_e, nome in righe]
    if altre:
        itemlist.append(_successivo(item, pagina + 1))
    return itemlist


def studi(item):
    return _lista_esportazione(item, 'studi', 'with_companies', 'movie')


def reti(item):
    return _lista_esportazione(item, 'reti', 'with_networks', 'tv')


def parole_chiave(item):
    return _lista_esportazione(item, 'parole', 'with_keywords', 'movie')


def _scheda_collezione(id_c):
    try:
        return tmdb.Tmdb.get_json(_tmdb('collection/%s' % id_c)) or {}
    except Exception:
        logger.error('tmdb: collezione %s non disponibile' % id_c)
        return {}


def collezioni(item):
    logger.debug()
    from concurrent import futures
    pagina = int(item.page or 1)
    righe, altre = _esportazione('collezioni', PER_PAGINA, pagina)
    if not righe:
        platformtools.dialog_notification('TMDb', 'Elenco delle collezioni non disponibile')
        return []
    blocco = [id_c for id_c, _ in righe]
    with futures.ThreadPoolExecutor(max_workers=10) as executor:
        schede = list(executor.map(_scheda_collezione, blocco))
    itemlist = []
    if pagina == 1:
        itemlist.append(item.clone(title=support.typo('Cerca per nome', 'bold'), action='peliculas', args='cerca_collezioni',
                                   contentType='movie', thumbnail=support.thumb('search'), folder=True))
    for id_c, r in zip(blocco, schede):
        if not r.get('name') or not r.get('parts'):
            continue
        poster = (IMG + 'w500' + r['poster_path']) if r.get('poster_path') else support.thumb('movie')
        fanart = (IMG + 'original' + r['backdrop_path']) if r.get('backdrop_path') else ''
        itemlist.append(Item(channel=item.channel, action='peliculas', args='scheda_collezione', contentType='movie', title=support.typo(r['name'], 'bold'),
                             collezione=str(id_c), thumbnail=poster if COPERTINE else support.thumb('movie'), fanart=fanart,
                             plot=r.get('overview') or '', folder=True))
    if altre:
        itemlist.append(_successivo(item, pagina + 1))
    return itemlist


def cerca_collezioni(item):
    logger.debug()
    testo = platformtools.dialog_input('', 'Cerca una collezione')
    if not testo:
        return []
    itemlist = []
    try:
        dati = tmdb.Tmdb.get_json(_tmdb('search/collection?query=%s' % quote(testo), 1)) or {}
    except Exception:
        logger.error('tmdb: ricerca collezioni non riuscita')
        return itemlist
    for r in dati.get('results') or []:
        if not r.get('id') or not r.get('name'):
            continue
        poster = (IMG + 'w500' + r['poster_path']) if r.get('poster_path') else support.thumb('movie')
        fanart = (IMG + 'original' + r['backdrop_path']) if r.get('backdrop_path') else ''
        itemlist.append(Item(channel=item.channel, action='peliculas', args='scheda_collezione', contentType='movie', title=support.typo(r['name'], 'bold'),
                             collezione=str(r['id']), thumbnail=poster if COPERTINE else support.thumb('movie'), fanart=fanart,
                             plot=r.get('overview') or '', folder=True))
    if not itemlist:
        platformtools.dialog_notification('TMDb', 'Nessuna collezione trovata')
    return itemlist


def collezione(item):
    logger.debug()
    return _parti_collezione(item, item.collezione)


def collezione_del_film(item):
    # dal menu contestuale di un film: si apre la collezione a cui appartiene, se ne ha una
    logger.debug()
    tmdb_id = item.infoLabels.get('tmdb_id') or item.tmdb
    try:
        dati = tmdb.Tmdb.get_json(_tmdb('movie/%s' % tmdb_id)) or {}
    except Exception:
        logger.error('tmdb: scheda del film non disponibile')
        return []
    raccolta = dati.get('belongs_to_collection') or {}
    if not raccolta.get('id'):
        platformtools.dialog_notification('TMDb', 'Questo film non fa parte di una collezione')
        return []
    return _parti_collezione(item, raccolta['id'])


def _persone_da_risultati(item, risultati):
    itemlist = []
    for r in risultati:
        if not r.get('id') or not r.get('name'):
            continue
        foto = (IMG + 'w500' + r['profile_path']) if r.get('profile_path') else support.thumb('star')
        noti = ', '.join(x.get('title') or x.get('name') or '' for x in (r.get('known_for') or [])[:3])
        itemlist.append(Item(channel=item.channel, action='peliculas', args='filmografia_persona', contentType='movie', title=support.typo(r['name'], 'bold'),
                             persona=str(r['id']), thumbnail=foto if COPERTINE else support.thumb('star'), plot=noti, folder=True))
    return itemlist


def persone(item):
    logger.debug()
    pagina = int(item.page or 1)
    try:
        dati = tmdb.Tmdb.get_json(_tmdb(item.args, pagina)) or {}
    except Exception:
        logger.error('tmdb: elenco persone non disponibile')
        return []
    itemlist = _persone_da_risultati(item, dati.get('results') or [])
    if (dati.get('total_pages') or 1) > pagina:
        itemlist.append(_successivo(item, pagina + 1))
    return itemlist


def filmografia(item):
    # film e serie di una persona, dai piu popolari
    logger.debug()
    try:
        dati = tmdb.Tmdb.get_json(_tmdb('person/%s/combined_credits' % item.persona)) or {}
    except Exception:
        logger.error('tmdb: filmografia non disponibile')
        return []
    itemlist = []
    visti = set()
    for r in sorted(dati.get('cast') or [], key=lambda x: x.get('popularity') or 0, reverse=True):
        tipo = r.get('media_type')
        if tipo not in ('movie', 'tv') or (tipo, r.get('id')) in visti:
            continue
        visti.add((tipo, r.get('id')))
        el = _elemento(r, tipo, item)
        if el:
            itemlist.append(el)
    return itemlist


# Serie: prima le stagioni (azione seasons, riconosciuta da S4Me per la vista delle stagioni, dati gia nella
# scheda della serie), poi gli episodi di una sola stagione. Una chiamata a TMDB per livello, mai una per episodio.

def seasons(item):
    logger.debug()
    itemlist = []
    id_serie = item.infoLabels.get('tmdb_id') or item.tmdb
    nome = item.contentSerieName or item.fulltitle
    try:
        otmdb = tmdb.Tmdb(id_Tmdb=id_serie, search_type='tv')
        elenco = (otmdb.result or {}).get('seasons') or []
    except Exception:
        logger.error('tmdb: scheda serie non disponibile')
        return itemlist
    trama = item.plot or (otmdb.result or {}).get('overview') or ''
    if not trama:  # senza trama in italiano si ripiega sull'inglese, una sola chiamata
        try:
            url = _tmdb('tv/%s' % id_serie, lingua='en-US')
            trama = (tmdb.Tmdb.get_json(url) or {}).get('overview') or ''
        except Exception:
            trama = ''
    oggi = datetime.now().strftime('%Y-%m-%d')
    ultima = max([x.get('season_number') or 0 for x in elenco] or [0])
    for s in elenco:
        n = s.get('season_number')
        if not n:  # salta gli speciali (stagione 0)
            continue
        img = (IMG + 'w500' + s['poster_path']) if s.get('poster_path') else item.thumbnail
        nome_stagione = s.get('name') or 'Stagione %d' % n
        titolo_stagione = support.typo(nome_stagione, 'bold')
        uscita = s.get('air_date') or ''
        if n == ultima and uscita <= oggi:
            # la data della stagione puo essere gia passata (o mancare) senza nessun episodio uscito: si guardano gli episodi
            uscita = _prima_uscita(otmdb, n, oggi)
        if uscita > oggi:  # non ancora uscita: solo rosso, la data la mostra l'avviso al click
            titolo_stagione = _rosso(titolo_stagione)
        itemlist.append(item.clone(title=titolo_stagione,
                                   action='episodios', season=n, contentSeason=n, thumbnail=img,
                                   plot=s.get('overview') or trama, fulltitle=nome, show=nome, folder=True,
                                   videolibrary=False))  # la voce "Aggiungi alla videoteca" e' gia in context
    # come gli altri canali: voce "Aggiungi alla videoteca" in fondo, salva tutte le stagioni tramite episodios
    support.videolibrary(itemlist, item.clone(action='episodios', season=''), function='episodios')
    _senza_durata_a_destra()
    return itemlist


def aggiungi_serie(item):
    # dal menu contestuale della serie: stessa cosa della voce in fondo all'elenco, S4Me chiama episodios senza stagione
    from core import videolibrarytools
    serie = item.clone(action='episodios', season='', contentType='tvshow', from_action='', from_channel='')
    videolibrarytools.add_tvshow(serie)


def episodios(item):
    logger.debug()
    itemlist = []
    id_serie = item.infoLabels.get('tmdb_id') or item.tmdb
    nome = item.contentSerieName or item.fulltitle
    oggi = datetime.now().strftime('%Y-%m-%d')
    # senza stagione (aggiunta alla videoteca, aggiornamento automatico della libreria) servono tutte le stagioni
    # e gli episodi con azione findvideos, perche il canale non guarda piu come si e arrivati li
    libreria = not item.season or support.stackCheck(['add_tvshow'])
    try:
        otmdb = tmdb.Tmdb(id_Tmdb=id_serie, search_type='tv')
        if libreria:
            stagioni = [s['season_number'] for s in (otmdb.result or {}).get('seasons') or [] if s.get('season_number')]
        else:
            stagioni = [int(item.season)]
    except Exception:
        logger.error('tmdb: scheda serie non disponibile')
        return itemlist
    azione = 'findvideos' if libreria else _azione_click(item.channel)
    prossima = ''  # data del primo episodio non ancora uscito, per l'avviso "Prossimamente"
    for n in stagioni:
        try:
            dati = otmdb.get_season(n) or {}
        except Exception:
            logger.error('tmdb: stagione %s non disponibile' % n)
            continue
        for e in dati.get('episodes') or []:
            num = e.get('episode_number')
            if num is None or (e.get('air_date') or '9999') > oggi:
                futura = e.get('air_date') or ''
                if futura and (not prossima or futura < prossima):
                    prossima = futura
                # episodio non ancora uscito: solo rosso, al click l'avviso con la data (non entra in videoteca)
                if num is not None and futura and not libreria:
                    itemlist.append(item.clone(
                        title=_rosso(support.typo('%dx%02d' % (n, num) + (': ' + (e.get('name') or '') if e.get('name') else ''),
                                                  'bold')),
                        action='non_uscito', contentType='episode', contentSeason=n, contentEpisodeNumber=num,
                        season=n, episode=num, thumbnail=item.thumbnail, tmdb=str(id_serie), fulltitle=nome, show=nome,
                        contentSerieName=nome, context=[], data_uscita=futura, plot=e.get('overview') or item.plot or ''))
                continue  # episodi non ancora usciti
            titolo = e.get('name') or ''
            # gli episodi ereditano la copertina della stagione (o della serie se la stagione non ce l'ha): niente
            # immagini per ogni episodio. Quelle le prende il tmdb di S4Me quando la serie va in videoteca
            img = item.thumbnail
            itemlist.append(item.clone(title=support.typo('%dx%02d' % (n, num) + (': ' + titolo if titolo else ''), 'bold'),
                                       action=azione, contentType='episode', contentSeason=n,
                                       contentEpisodeNumber=num, season=n, episode=num, thumbnail=img,
                                       tmdb=str(id_serie), fulltitle=nome, show=nome, contentSerieName=nome, context=[],
                                       plot=e.get('overview') or item.plot or ''))
    if not itemlist and not libreria:
        # stagione senza nessun episodio uscito: si avvisa con la data, se TMDB la conosce
        platformtools.dialog_ok('Prossimamente', '%s - Stagione %s\n%s' % (
            nome, item.season, 'Uscita prevista: %s' % _data_it(prossima) if prossima else 'Data di uscita non ancora annunciata'))
        return itemlist
    if not libreria:
        _senza_durata_a_destra()  # il tmdb di S4Me aggiunge la durata agli episodi: a destra non deve comparire
        # episodi gia visti (anche da altri canali), come negli altri canali
        support.check_trakt(itemlist)
    return itemlist


def _prima_uscita(otmdb, n, oggi):
    # come TMDb Helper: una stagione e non ancora uscita se nessun suo episodio e gia uscito (anche se TMDB non ne elenca
    # nessuno). Ritorna '' se almeno un episodio e uscito o se la stagione non si puo leggere, altrimenti la data del
    # primo episodio in uscita, o '9999-12-31' se TMDB non annuncia nessuna data
    try:
        dati = otmdb.get_season(n) or {}
    except Exception:
        return ''
    date = [e.get('air_date') or '' for e in dati.get('episodes') or []]
    if any(d and d <= oggi for d in date):
        return ''
    futuri = sorted(d for d in date if d)
    return futuri[0] if futuri else '9999-12-31'


def _rosso(titolo):
    # stesso formato di TMDb Helper per i titoli non ancora usciti: rosso e corsivo
    return '[COLOR=ffcc0000][I]%s[/I][/COLOR]' % titolo


def _data_it(data):
    # 'YYYY-MM-DD' -> 'GG/MM/AAAA' senza strptime (nel Python di Kodi puo risultare None)
    if data and len(data) >= 10 and data[4] == '-' and data[7] == '-':
        return '%s/%s/%s' % (data[8:10], data[5:7], data[:4])
    return data or ''


# Riproduzione: i player diretti per id, controllati prima di passarli a S4Me

def _carica(nome):
    # stesso caricatore usato da S4Me per eseguire le azioni dei canali
    try:
        return platformtools.channelImport(nome)
    except Exception:
        logger.error('tmdb: canale %s non caricabile' % nome)
        return None


def _con_server(risultato):
    # play() di un canale puo restituire un item senza server: S4Me lo tratterebbe come "directo".
    # Il server si ricava dall'indirizzo con gli stessi schemi usati da servers/*.json.
    if risultato and isinstance(risultato[0], Item) and not risultato[0].server and risultato[0].url:
        try:
            trovato = servertools.get_server_from_url(risultato[0].url)
            if trovato:
                risultato[0].server = trovato[2]
                risultato[0].url = trovato[1]
        except Exception:
            logger.error('tmdb: server non riconosciuto per %s' % risultato[0].url)
    return risultato


def _server_esiste(voce):
    # stesso controllo che S4Me fa prima di riprodurre (server.test_video_exists): l'elenco di un canale
    # puo contenere titoli che poi il server non ha, e a quel punto sarebbe troppo tardi per il fallback
    try:
        if not voce.server or not voce.url:
            return True
        modulo = __import__('servers.%s' % voce.server, None, None, ['servers.%s' % voce.server])
        if hasattr(modulo, 'test_video_exists'):
            risposta = modulo.test_video_exists(page_url=voce.url)
            primo = risposta[0] if isinstance(risposta, (tuple, list)) else risposta
            # valido solo con True: alcuni server rispondono con un testo ("Prossimamente") al posto di False
            return primo is True
    except Exception:
        logger.error('tmdb: controllo del server non riuscito per %s' % voce.server)
    return True


def _dai_canali(item, controlla=True):
    # prova i canali di CANALI in ordine di priorita e restituisce la lista da riprodurre, oppure None
    tmdb_id = item.tmdb or item.infoLabels.get('tmdb_id') or item.infoLabels.get('tmdb_id_show')
    serie = bool(item.season and item.episode)
    tipo = 'tv' if serie else 'movie'
    for nome in CANALI:
        canale = _carica(nome)
        if not canale or not hasattr(canale, 'play'):
            continue
        try:
            if hasattr(canale, 'disponibile') and not canale.disponibile(
                    tmdb_id, tipo, item.season if serie else None, item.episode if serie else None):
                logger.debug('tmdb: %s non ha il titolo, provo il prossimo canale' % nome)
                continue
            proposta = item.clone(channel=nome, action='play', url='', tmdb=str(tmdb_id))
            risultato = canale.play(proposta)
            if risultato:
                risultato = _con_server(risultato)
                if controlla and not _server_esiste(risultato[0]):
                    logger.debug('tmdb: %s ha il titolo nell\'elenco ma il server dice di no, provo il prossimo' % nome)
                    continue
                return risultato
        except Exception:
            import traceback
            logger.error('tmdb: errore su %s\n%s' % (nome, traceback.format_exc()))
    return None


_ESTERNI = {}


def _id_esterni(tmdb_id, tipo):
    # id IMDb ("tt...") e TVDB dall'id TMDB: una richiesta (external_ids), tenuta in cache
    chiave = (tipo, str(tmdb_id))
    if chiave not in _ESTERNI:
        trovato = {'imdb': '', 'tvdb': ''}
        try:
            dati = tmdb.Tmdb.get_json('%s/%s/%s/external_ids?api_key=%s' % (tmdb.host, tipo, tmdb_id, tmdb.api)) or {}
            valore = dati.get('imdb_id') or ''
            if valore.startswith('tt') and valore[2:].isdigit():
                trovato['imdb'] = valore
            if str(dati.get('tvdb_id') or '').isdigit():
                trovato['tvdb'] = str(dati['tvdb_id'])
        except Exception:
            logger.error('tmdb: id esterni non letti per %s' % tmdb_id)
        _ESTERNI[chiave] = trovato
    return _ESTERNI[chiave]


def _id_imdb(tmdb_id, tipo):
    # id IMDb (solo le cifre, senza "tt") per i link vidxgo
    return _id_esterni(tmdb_id, tipo)['imdb'][2:]


def _id_per_trakt(item, voci):
    # I server arrivano da canali diversi e con le infoLabels minime (solo l'id TMDB). Chi legge gli id dal player,
    # come script.trakt, identifica le serie con TVDB o IMDb e i film con TMDB o IMDb: senza, lo scrobble non parte.
    # Come gli altri canali (che hanno le infoLabels complete dal core) si completano qui, una richiesta in cache.
    try:
        tmdb_id = item.tmdb or item.infoLabels.get('tmdb_id') or item.infoLabels.get('tmdb_id_show')
        if not tmdb_id:
            return
        serie = bool(item.season and item.episode)
        esterni = _id_esterni(tmdb_id, 'tv' if serie else 'movie')
        nome = item.contentSerieName or item.fulltitle or item.contentTitle
        for voce in voci:
            info = voce.infoLabels
            info['tmdb_id'] = info.get('tmdb_id') or str(tmdb_id)
            if esterni['imdb']:
                info['imdb_id'] = info.get('imdb_id') or esterni['imdb']
            if serie:
                if esterni['tvdb']:
                    info['tvdb_id'] = info.get('tvdb_id') or esterni['tvdb']
                info['mediatype'] = 'episode'
                info['season'] = info.get('season') or int(item.season)
                info['episode'] = info.get('episode') or int(item.episode)
                if nome:
                    info['tvshowtitle'] = info.get('tvshowtitle') or nome
            else:
                info['mediatype'] = info.get('mediatype') or 'movie'
    except Exception:
        logger.error('tmdb: id per trakt non impostati')


def _da_vidxgo(item, tmdb_id, serie):
    # il link vidxgo costruito dall'id, senza cercare il titolo nei siti che lo usano. Restituisce una lista con un
    # server (non ancora controllato) oppure vuota.
    if not tmdb_id:
        return []
    try:
        if not servertools.is_server_enabled('vidxgo'):
            return []
        imdb = _id_imdb(tmdb_id, 'tv' if serie else 'movie')
        if not imdb:
            logger.info('tmdb: nessun id IMDb per %s, vidxgo saltato' % tmdb_id)
            return []
        host = VIDXGO_HOST
        try:
            modulo = __import__('servers.vidxgo', None, None, ['servers.vidxgo'])
            valore = getattr(modulo, 'HOST', '')
            if isinstance(valore, str) and valore.startswith('http'):
                host = valore
        except Exception:
            pass
        url = '%s/%s' % (host.rstrip('/'), imdb)
        if serie:
            url += '/%s/%s' % (int(item.season), int(item.episode))
        return [item.clone(action='play', server='vidxgo', url=url, serverName='Vidxgo', tmdb_diretto=True)]
    except Exception:
        import traceback
        logger.error('tmdb: vidxgo diretto non riuscito\n%s' % traceback.format_exc())
        return []


def _diretti(item):
    # i player raggiungibili da un id: prima i canali di CANALI (VixSrc, id TMDB), poi vidxgo (id IMDb).
    # Come fa StreamFlix, vidxgo si mostra sempre, senza controllo prima dell'elenco: costruito dall'id non ha una pagina
    # che dica se il titolo c'e, e un controllo lento o fallito lo faceva sparire a caso. Se poi non parte, S4Me passa
    # al server successivo (autoplay) o si sceglie un altro dalla finestra.
    tmdb_id = item.tmdb or item.infoLabels.get('tmdb_id') or item.infoLabels.get('tmdb_id_show')
    serie = bool(item.season and item.episode)
    # anche VixSrc si mostra senza controllo preventivo: il controllo (rete, fino a ATTESA_SERVER secondi) lo faceva sparire
    # dall'elenco quando non rispondeva in tempo, e rallentava l'apertura. Se il titolo non c'e, parte il server dopo.
    validi = list(_dai_canali(item, controlla=False) or [])[:1] + _da_vidxgo(item, tmdb_id, serie)
    if validi and item.cerca_se_vuoto and _tutti_assenti(validi):
        # richiesta da un altro canale (Film in TV): se tutti i player dicono esplicitamente che il titolo non c'e,
        # l'elenco resta vuoto e si passa alla ricerca negli altri canali
        logger.info('tmdb: nessun player diretto ha il titolo, ricerca negli altri canali')
        return []
    logger.info('tmdb: player diretti per id: %s' % (', '.join(v.server or '?' for v in validi) or 'nessuno'))
    return validi


def _assente(voce):
    # True solo se il server risponde esplicitamente che il titolo non c'e (404, "non disponibile"). Un errore, un blocco
    # Cloudflare o un tempo scaduto non sono una risposta: in quei casi il server resta nell'elenco
    try:
        modulo = __import__('servers.%s' % voce.server, None, None, ['servers.%s' % voce.server])
        if not hasattr(modulo, 'test_video_exists'):
            return False
        risposta = modulo.test_video_exists(page_url=voce.url)
        if isinstance(risposta, (tuple, list)) and risposta and risposta[0] is False:
            return 'contenuto non disponibile' in str(risposta[1] if len(risposta) > 1 else '').lower()
    except Exception:
        logger.error('tmdb: controllo di %s non riuscito' % voce.server)
    return False


def _tutti_assenti(server):
    from concurrent import futures
    esecutore = futures.ThreadPoolExecutor(max_workers=len(server))
    lavori = [esecutore.submit(_assente, voce) for voce in server]
    _attendi(lavori, ATTESA_SERVER, ATTESA_SERVER, lambda lavoro: False)
    risultato = all(lavoro.done() and lavoro.result() for lavoro in lavori)
    esecutore.shutdown(wait=False)
    return risultato


def _da_anime(item, lingua):
    # modulo facoltativo: se manca, o se il titolo non e un anime, restituisce una lista vuota
    try:
        from channels import tmdb_anime
        return tmdb_anime.server(item, lingua)
    except ImportError:
        return []
    except Exception:
        import traceback
        logger.error('tmdb: ricerca anime non riuscita\n%s' % traceback.format_exc())
        return []


def _attendi(lavori, massimo, breve, utile):
    # aspetta i lavori paralleli per al massimo `massimo` secondi; quando utile(lavoro) dice che e arrivato un risultato
    # buono, agli altri restano solo `breve` secondi. Controlla ogni secondo, quindi la scadenza vale anche se nessun
    # lavoro finisce, e si ferma se Kodi sta chiudendo. Restituisce 'tutti', 'accorciata' oppure 'tempo'.
    from concurrent import futures
    try:
        import xbmc
        monitor = xbmc.Monitor()
    except Exception:
        monitor = None
    in_attesa = set(lavori)
    scadenza = time.time() + massimo
    accorciata = False
    while in_attesa:
        resto = scadenza - time.time()
        if resto <= 0 or (monitor is not None and monitor.abortRequested() is True):
            return 'accorciata' if accorciata else 'tempo'
        finiti, in_attesa = futures.wait(in_attesa, timeout=min(resto, 1), return_when=futures.FIRST_COMPLETED)
        for lavoro in finiti:
            if utile(lavoro) and not accorciata and breve < massimo:
                accorciata = True
                scadenza = min(scadenza, time.time() + breve)
    return 'tutti'


def _senza_doppi(server):
    # canali diversi danno spesso lo stesso indirizzo (stesso player): si tiene il primo e si prova una volta sola
    unici, visti = [], set()
    for voce in server:
        chiave = (voce.server, voce.url)
        if voce.url and chiave in visti:
            continue
        visti.add(chiave)
        unici.append(voce)
    if len(unici) < len(server):
        logger.info('tmdb: tolti %d server doppi (stesso indirizzo da canali diversi)' % (len(server) - len(unici)))
    return unici


def _server_validi(server):
    # un sito puo dire di avere il titolo e poi il server non averlo (o non rispondere): si controllano tutti i server
    # in parallelo con lo stesso test che S4Me fa prima di riprodurre, e si tengono solo quelli che rispondono.
    # Chi non risponde entro ATTESA_SERVER viene scartato.
    from concurrent import futures
    if not server:
        return []
    server = _senza_doppi(server)
    esecutore = futures.ThreadPoolExecutor(max_workers=len(server))
    lavori = [(voce, esecutore.submit(_server_esiste, voce)) for voce in server]

    def utile(lavoro):
        try:
            return bool(lavoro.result())
        except Exception:
            return True

    # appena un server e valido, agli altri restano ATTESA_SERVER_ALTRI secondi: poi si parte con quelli arrivati
    _attendi([l for _, l in lavori], ATTESA_SERVER, ATTESA_SERVER_ALTRI, utile)
    validi = []
    for voce, lavoro in lavori:
        if not lavoro.done():
            logger.info('tmdb: server %s non ha risposto in tempo, scartato' % voce.server)
            continue
        try:
            if lavoro.result():
                validi.append(voce)
            else:
                logger.info('tmdb: server %s non ha il video, scartato' % voce.server)
        except Exception:
            validi.append(voce)
    esecutore.shutdown(wait=False)
    return validi


# UpNext: avviso e passaggio automatico all'episodio successivo

def _episodio_upnext(item, nome, stagione, episodio, dati):
    # descrizione di un episodio nel formato che UpNext si aspetta
    still = (IMG + 'original' + dati['still_path']) if dati.get('still_path') else item.thumbnail
    return {'type': 'episode', 'episodeid': -1, 'tvshowid': -1, 'showtitle': nome,
            'season': stagione, 'episode': episodio,
            'title': dati.get('name') or 'Episodio %d' % episodio, 'plot': dati.get('overview') or '',
            'firstaired': dati.get('air_date') or '', 'runtime': int(dati.get('runtime') or 0) * 60,
            'rating': round(dati.get('vote_average') or 0, 1), 'playcount': 0,
            'art': {'thumb': still, 'tvshow.fanart': item.fanart or '', 'tvshow.poster': item.thumbnail or ''}}


def _prossimo_episodio(otmdb, stagione, episodio):
    # episodio successivo gia uscito: stesso blocco di stagione, altrimenti primo della stagione dopo
    oggi = datetime.now().strftime('%Y-%m-%d')
    corrente = {}
    for e in (otmdb.get_season(stagione) or {}).get('episodes') or []:
        if e.get('episode_number') == episodio:
            corrente = e
        elif e.get('episode_number') == episodio + 1 and (e.get('air_date') or '9999') <= oggi:
            return corrente, stagione, e
    numeri = [s.get('season_number') for s in (otmdb.result or {}).get('seasons') or []]
    if stagione + 1 in numeri:
        for e in (otmdb.get_season(stagione + 1) or {}).get('episodes') or []:
            if e.get('episode_number') == 1 and (e.get('air_date') or '9999') <= oggi:
                return corrente, stagione + 1, e
    return corrente, None, None


def _invia_upnext(item):
    # attende che la riproduzione sia partita e manda a UpNext episodio corrente e successivo.
    # Il segnale va dopo l'avvio del video: se arrivasse prima, gli eventi del player lo cancellerebbero.
    import xbmc
    try:
        if not xbmc.getCondVisibility('System.AddonIsEnabled(service.upnext)'):
            return
        id_serie = item.infoLabels.get('tmdb_id') or item.tmdb
        nome = item.contentSerieName or item.fulltitle
        stagione, episodio = int(item.season), int(item.episode)
        otmdb = tmdb.Tmdb(id_Tmdb=id_serie, search_type='tv')
        corrente, ns, prossimo = _prossimo_episodio(otmdb, stagione, episodio)
        if not prossimo:
            logger.info('tmdb: upnext, nessun episodio successivo')
            return
        successivo = item.clone(season=ns, episode=prossimo['episode_number'], contentSeason=ns,
                                contentEpisodeNumber=prossimo['episode_number'], action='findvideos',
                                contentType='episode', url='', no_return=False, da_upnext=True,
                                plot=prossimo.get('overview') or item.plot,
                                title=support.typo('%dx%02d: %s' % (ns, prossimo['episode_number'], prossimo.get('name') or ''), 'bold'))
        dati = {'current_video': _episodio_upnext(item, nome, stagione, episodio, corrente),
                'next_video': _episodio_upnext(item, nome, ns, prossimo['episode_number'], prossimo),
                'play_url': 'plugin://plugin.video.s4me/?' + successivo.tourl()}
        # ogni richiesta ha un suo contrassegno: se ne parte un'altra, questa attesa finisce (altrimenti il segnale di una
        # serie arriverebbe mentre si guarda un'altra serie)
        import xbmcgui
        from platformcode import upnext
        contrassegno = '%s-%s-%s' % (id_serie, stagione, episodio) + str(time.time())
        xbmcgui.Window(10000).setProperty(upnext.PROPRIETA, contrassegno)
        # come negli altri canali il segnale si ripete (all'avvio, dopo 20 e 40 secondi e dopo ogni salto nel video):
        # UpNext dopo un salto rifa' la sua ricerca dell'episodio successivo e, con l'integrazione di TMDb Helper
        # attiva, i suoi dati sostituirebbero i nostri e il prossimo episodio partirebbe da un lettore di TMDb Helper
        upnext.manda(dati, nome, stagione, episodio, contrassegno, 'tmdb', '%dx%02d' % (ns, prossimo['episode_number']))
    except Exception:
        import traceback
        logger.error('tmdb: upnext non riuscito\n%s' % traceback.format_exc())


def _avvia_upnext(item):
    import threading
    if item.season and item.episode:
        threading.Thread(target=_invia_upnext, args=[item.clone()]).start()


def _prossimamente(item):
    # titolo non ancora uscito: inutile cercarlo, si avvisa e basta
    data = item.data_uscita
    if not data or data <= datetime.now().strftime('%Y-%m-%d'):
        return False
    uscita = _data_it(data)
    nome = item.contentSerieName or item.contentTitle or item.fulltitle
    if item.contentType == 'episode' and item.season and item.episode:
        nome += ' %sx%02d' % (item.season, int(item.episode))
    platformtools.dialog_ok('Prossimamente', '%s\nUscita prevista: %s' % (nome, uscita))
    return True


def non_uscito(item):
    # click su un film non ancora uscito: solo l'avviso con la data, niente elenco (None, come fa avvia)
    _prossimamente(item)
    return None


def _scelta_click(canale):
    # impostazione "Al click sul contenuto", nell'ordine delle voci del json: 0 automatico (predefinito), 1 ricerca
    # negli altri canali, 2 riproduci subito, 3 scelta utente. Qui si lavora con i valori interni: 0 riproduci subito,
    # 1 scelta utente, 2 ricerca negli altri canali, 3 automatico: con l'autoplay attivo si riproduce subito, altrimenti
    # si lascia scegliere
    try:
        scelta = {0: 3, 1: 2, 2: 0, 3: 1}.get(int(config.get_setting('al_click', channel=canale) or 0), 3)
    except (TypeError, ValueError):
        scelta = 3
    if scelta == 3:
        scelta = 0 if config.get_setting('autoplay') else 1
    return scelta


def _azione_click(canale):
    # con "Riproduci subito" il click apre findvideos. Con le altre due scelte si usa 'avvia': se il canale non
    # restituisce una lista, S4Me non mostra la notifica "Nessun elemento da visualizzare" che findvideos
    # senza server farebbe comparire appena parte la ricerca
    return 'findvideos' if not _scelta_click(canale) else 'avvia'


def avvia(item):
    if _al_click(item):
        return None
    import xbmc
    # si vuole riprodurre: stessa richiesta con findvideos, senza chiedere di nuovo cosa fare
    xbmc.executebuiltin('RunPlugin(%s?%s)' % (sys.argv[0], item.clone(action='findvideos', salta_scelta=True).tourl()))
    return None


def _al_click(item):
    # impostazione del canale "Al click sul contenuto" (vedi _scelta_click).
    # Restituisce True se il click e stato gestito qui (ricerca avviata o scelta annullata), False per riprodurre.
    scelta = _scelta_click(item.channel)
    if scelta == 1:
        voce = platformtools.dialog_select('Cosa vuoi fare?', ['Riproduci subito', 'Cerca negli altri canali'])
        if voce < 0:
            return True
        scelta = 2 if voce == 1 else 0
    if scelta != 2:
        return False
    _cerca_altrove(item)
    return True


def _cerca_altrove(item):
    # apre la ricerca negli altri canali per il titolo dell'item
    import xbmc
    nome = item.contentSerieName or item.contentTitle or item.fulltitle
    tipo = 'movie' if item.contentType == 'movie' else 'tvshow'
    anno = item.infoLabels.get('year') or ''
    # si apre direttamente la ricerca, senza la finestra "Canali inclusi nella ricerca" che S4Me mostra
    # con l'azione from_context del menu contestuale
    if config.get_setting('new_search'):
        ricerca = Item(channel='globalsearch', action='Search', text=nome, infoLabels=item.infoLabels, mode='search',
                       type=tipo, contentType=tipo, release_date=anno, folder=False)
        comando = 'RunPlugin'
    else:
        ricerca = Item(channel='search', action='channel_search', text=nome, infoLabels=item.infoLabels, mode=tipo,
                       contentType=tipo, release_date=anno)
        comando = 'Container.Update'
    xbmc.executebuiltin('%s(%s?%s)' % (comando, sys.argv[0], ricerca.tourl()))


def _ricorda_server(elenco):
    # con un solo server S4Me lo avvia subito e svuota l'elenco dei server: allo stop la finestra dei server
    # resterebbe vuota. Dopo che S4Me ha svuotato l'elenco, e prima che parta il video, lo si rimette.
    import threading

    def rimetti():
        time.sleep(0.5)
        try:
            from core import db
            if not db['player'].get('itemlist'):
                db['player']['itemlist'] = elenco
            db.close()
        except Exception:
            logger.error('tmdb: elenco dei server non ripristinato')

    threading.Thread(target=rimetti).start()


def _voce_download(item, server):
    # voce per il pulsante Download della finestra dei server. support.download non copia id TMDB, stagione ed episodio,
    # che qui servono: si clona l'item e si passano i server gia trovati
    if not config.get_setting('downloadenabled') or item.contentType not in ('movie', 'episode'):
        return []
    titolo = config.get_localized_string(60354 if item.contentType == 'movie' else 60356)
    if item.contentType == 'episode':
        titolo += ' - ' + item.title
    return [item.clone(channel='downloads', from_channel=item.channel, from_action='findvideos', action='save_download',
                       title=titolo, server='', context=[], per_download=True, thumbnail=support.thumb('downloads'),
                       downloadItemlist=[v.tourl() for v in server])]


def findvideos(item):
    inizio = time.time()
    if item.da_upnext:
        # richiesta arrivata dalla playlist di UpNext: Kodi si aspetta che il plugin risolva l'indirizzo,
        # altrimenti a fine avvio mostra 'riproduzione fallita'. Si risolve con il video finto (come fa la libreria)
        try:
            platformtools.fakeVideo()
        except Exception:
            logger.error('tmdb: fakeVideo non riuscito')
    if _prossimamente(item):
        return []
    if not item.da_upnext and not item.salta_scelta and not item.per_download and _al_click(item):
        return []
    if not item.per_download:
        _avvia_upnext(item)
    server = _diretti(item)
    # anime: scheda trovata per id (modulo tmdb_anime, lista vuota per gli altri titoli), poi stesso controllo dei server.
    # Si aggiungono dopo i player diretti, che sono in elenco anche quando non hanno il titolo.
    # Prima la versione doppiata in italiano; la sottotitolata solo se quella manca o il suo server non e valido
    server += _server_validi(_da_anime(item, 'ITA')) or _server_validi(_da_anime(item, 'Sub-ITA'))
    _id_per_trakt(item, server)
    for voce in server:
        # nella finestra dei server S4Me mostra serverName e ch_name
        voce.serverName = voce.serverName or (voce.server or '').capitalize()
        voce.ch_name = voce.ch_name or 'TMDb'
        # la finestra dei server di S4Me sostituisce thumbnail con il logo del server; il lettore usa contentThumbnail
        # se c'e, quindi si conserva qui la copertina del titolo (altrimenti in "Informazioni" compare il logo)
        voce.contentThumbnail = voce.contentThumbnail or item.contentThumbnail or item.thumbnail
        voce.contentFanart = voce.contentFanart or item.fanart
    logger.info('tmdb: findvideos terminato in %.1f secondi, %d server' % (time.time() - inizio, len(server)))
    if not server:
        if item.cerca_se_vuoto:
            # richiesta da un altro canale (es. Film in TV): se i player diretti non hanno il titolo si passa alla ricerca
            _cerca_altrove(item)
        else:
            platformtools.dialog_notification('TMDb', 'Non disponibile: prova "Cerca negli altri canali" dal menu contestuale')
    elif len(server) == 1 and not config.get_setting('autoplay') and not item.da_upnext and not item.per_download:
        # autoplay spento e un solo server: S4Me lo avvia senza mostrare la finestra, quindi si dice da dove parte
        voce = server[0]
        testo = voce.serverName
        if voce.ch_name and voce.ch_name != 'TMDb':
            testo += ' (%s)' % voce.ch_name
        if voce.extraInfo:
            testo += ' [%s]' % voce.extraInfo
        platformtools.dialog_notification('TMDb', 'Server: %s' % testo, sound=False)
    if not server or item.da_upnext or item.per_download:
        # per_download: il gestore dei download chiede solo i server, senza finestre ne altre voci
        return server
    # come gli altri canali, nell'elenco c'e anche la voce "Aggiungi alla videoteca" (solo per i film)
    completo = support.videolibrary(list(server), item, function='findvideos') + _voce_download(item, server)
    if len(server) == 1:
        _ricorda_server(completo)
    # un server: S4Me lo avvia subito. Piu server: autoplay di S4Me, oppure la finestra dei server se e spento
    return completo


def play(item):
    # avvio diretto da un player esterno (TMDb Helper): solo i canali di CANALI
    logger.debug()
    if item.tmdb_diretto and item.server and (item.url or '').startswith('http'):
        return [item]  # server costruito da questo canale (vidxgo per id): l'indirizzo e gia pronto
    risultato = _dai_canali(item)
    if risultato:
        return risultato
    platformtools.dialog_notification('TMDb', 'Nessun canale ha questo titolo')
    return []
