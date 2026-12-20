# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# Canale per ToonItalia
# ------------------------------------------------------------

import re
from core import scrapertools, support, httptools
host = support.config.get_channel_url()
headers = [['Referer', host]]

# una puntata nella scheda: "005 - Titolo - PLAYER", "1x05 - Titolo - PLAYER", "778 (725 Jap) - Titolo", "27 (Oav) - Titolo"
RIGA = re.compile(u'^(?:(\\d{1,2})\\s*[x\u00d7]\\s*)?(\\d{1,4})([a-z])?(?:-\\d+)?\\s*(?:\\(([^)]*)\\))?\\s*[-\u2013\u2014]+\\s*(.*)$')
EXTRA = re.compile(r'\b(?:oav|ova|magic kaito|special[ei]?|extra|film|movie|spin)\b', re.IGNORECASE)
SALTO = 5      # dopo l'ultima puntata con il numero giapponese, un salto cosi grande vuol dire che il sito passa a quello


@support.menu
def mainlist(item):
    menu = [('Anime',['/category/anime/', 'peliculas', '', 'undefined']),
            ('Anime ITA {submenu}',['/anime-ita/', 'peliculas', 'list', 'undefined']),
            ('Anime Sub-ITA {submenu}',['/contatti/', 'peliculas', 'list', 'undefined']),
            ('Film Animazione',['/film-animazione/', 'peliculas', 'list', 'movie']),
            ('Serie TV',['/serie-tv/', 'peliculas', 'list', 'tvshow'])]
    search = ''
    return locals()

def search(item, text):
    item.contentType = 'undefined'
    item.args = 'search'
    item.url = "{}/?s={}".format(host, text)
    support.info(item.url)
    try:
        return peliculas(item)
    except:
        import sys
        for line in sys.exc_info():
            support.logger.error("%s" % line)
        return []

@support.scrape
def peliculas(item):
    anime = True
    action = 'check'
    deflang = 'ITA' if ('sub' not in item.url and 'contatti' not in item.url) else 'Sub-ITA'
    if 'film-animazione' in item.url:
        item.contentType = 'movie'

    if item.args == 'list':
        pagination = 20
        # solo l'elenco dei titoli, senza le voci del menu del sito
        patronBlock = r'<ul class="lcp_catlist"[^>]*>(?P<block>.*?)</ul>'
        patron = r'<li[^>]*><a href="(?P<url>[^"]+)"[^>]*>(?P<title>[^<]+)'
    elif item.args == 'search':
        patronBlock = r'<main[^>]+>(?P<block>.*)</main>'
        # la classe dell'articolo ha le categorie del sito: i film hanno category-movie
        patron = r'<article[^>]+class="(?P<classi>[^"]+)".*?(?:<div class="entry-categories">(?P<categories>.*?)<!-- \.entry-categories -->.*?)?class="entry-title[^>]+><a href="(?P<url>[^"]+)"[^>]*>(?P<title>[^<]+)</a>'
        patronNext = r'<a class="next page-numbers" href="([^"]+)"'
    else:
        pagination = 20
        patronBlock = r'<main[^>]+>(?P<block>.*)</main>'
        # la classe dell'articolo ha le categorie del sito: i film hanno category-movie
        patron = r'<article[^>]+class="(?P<classi>[^"]+)".*?(?:<div class="entry-categories">(?P<categories>.*?)<!-- \.entry-categories -->.*?)?class="entry-title[^>]+><a href="(?P<url>[^"]+)"[^>]*>(?P<title>[^<]+)</a>'
        patronNext = r'<a class="next page-numbers" href="([^"]+)"'

    def itemHook(item):
        support.info(item.title)
        item.title = item.title.strip('- ').strip()
        if hasattr(item, 'categories') and item.categories and 'sub-ita' in item.categories.lower():
            item.title = item.title.replace('[ITA]', '[Sub-ITA]')
            item.contentLanguage = 'Sub-ITA'
        nome, anno = _nome_film(item.fulltitle)
        if item.contentType == 'undefined' and item.classi:
            # film o serie lo dice il sito (categoria movie, o "Film NN" nel titolo), non la ricerca su TMDb
            film = re.search(u'[-\u2013]\\s*(?:film|movie)\\s*\\d+', item.fulltitle or '', re.I)
            item.contentType = 'movie' if 'category-movie' in item.classi or film else 'tvshow'
        if item.contentType == 'movie' or nome != item.fulltitle:
            item.contentTitle = nome
            if anno:
                item.infoLabels['year'] = anno
        return item

    def fullItemlistHook(itemlist):
        from channels import tmdb_anime
        tmdb_anime.schede_film(itemlist, pagina=lambda it: _scarica(it.url))
        return itemlist

    return locals()


def _nome_film(titolo):
    # (nome da cercare su TMDB, anno): "Aladdin - 1992", "Detective Conan - Film 11 - L'isola mortale"
    nome = scrapertools.decodeHtmlentities(titolo or '').strip()
    anno = scrapertools.find_single_match(nome, u'(?:\\s*[-\u2013]\\s*|\\s+\\()((?:19|20)\\d\\d)\\)?$')
    if anno:
        nome = re.sub(u'(?:\\s*[-\u2013]\\s*|\\s+\\()(?:19|20)\\d\\d\\)?$', '', nome)
    nome = re.sub(u'\\s*[-\u2013]\\s*(?:film|movie)\\s*\\d+\\s*[-\u2013:]\\s*', ': ', nome, flags=re.IGNORECASE)
    return nome.strip(), anno


def _scarica(url):
    return httptools.downloadpage(url, headers=headers, ignore_response_code=True).data


def _lingua(testo, base):
    testo = testo.lower()
    if re.search(r'sub[- ]?ita', testo):
        return 'Sub-ITA'
    return 'ITA' if re.search(r'\bita\b', testo) else base


def _base(pagina, item):
    # lingua delle sezioni che non la scrivono: quella della scheda, non quella della puntata in riproduzione
    if item.lingua_scheda:
        return item.lingua_scheda
    if 'category-sub-ita' in pagina and not re.search(r'category-ita\b', pagina):
        return 'Sub-ITA'
    if 'category-ita' in pagina:
        return 'ITA'
    return 'Sub-ITA' if item.contentLanguage == 'Sub-ITA' else 'ITA'


def _righe(pagina, base='ITA'):
    # le puntate della scheda, sezione per sezione: stagioni, OAV e Magic Kaito hanno numeri che ripartono
    inizio = pagina.find('Trama:')
    testo = pagina[inizio:] if inizio > -1 else pagina
    elenco, lingua, extra, sezione = [], base, False, ''
    for pezzo in re.split(r'(?is)(<h[1-4][^>]*>.*?</h[1-4]>)', testo):
        if re.match(r'(?i)<h[1-4]', pezzo):
            sezione = scrapertools.decodeHtmlentities(re.sub(r'<[^>]+>', '', pezzo)).strip(' :\n')
            lingua = _lingua(sezione, base)
            extra = bool(EXTRA.search(sezione)) and not re.search(r'(?i)stagione|episodi', sezione)
            continue
        for riga in re.split(r'(?i)<br\s*/?>|</p>|<p[^>]*>|</li>', pezzo):
            link = riga.find('<a ')
            if link < 0:
                continue
            prima = scrapertools.decodeHtmlentities(re.sub(r'<[^>]+>', '', riga[:link])).replace(u'\xa0', u' ')
            trovato = RIGA.match(prima.strip())
            if not trovato:
                continue
            stagione, numero, lettera, nota, titolo = trovato.groups()
            nota = nota or ''
            jap = scrapertools.find_single_match(nota, r'(?i)(\d+)\s*jap')
            fuori = extra or bool(EXTRA.search(nota))
            if nota and not jap and not fuori:
                titolo = '(%s) %s' % (nota, titolo)
            elenco.append({'stagione': int(stagione) if stagione else 0, 'numero': int(numero),
                           'lettera': lettera or '', 'jap': int(jap) if jap else 0, 'extra': fuori, 'sezione': sezione,
                           'titolo': titolo.strip(u' -\u2013\u2014'), 'lingua': _lingua(titolo, lingua),
                           'links': riga[link:]})
    # "385 parte 1, 385 parte 2, 387": un numero scritto due volte al posto del successivo
    for n in range(1, len(elenco) - 1):
        prima, voce, dopo = elenco[n - 1], elenco[n], elenco[n + 1]
        if not voce['stagione'] and voce['numero'] == prima['numero'] and dopo['numero'] == prima['numero'] + 2 \
                and voce['extra'] == prima['extra']:
            voce['numero'] += 1
    return elenco


def check(item):
    item.pagina = _scarica(item.url)
    link = item.pagina.find('Link Streaming')
    if link > -1 and not _righe(item.pagina):
        return _film(item, item.pagina[link:])
    if item.infoLabels.get('mediatype') != 'tvshow':
        # scheda presa da un film con lo stesso nome: non vale per la serie
        for chiave in ('tmdb_id', 'imdb_id', 'tvdb_id'):
            item.infoLabels.pop(chiave, None)
    itemlist = episodios(item)
    if not itemlist:
        item.pagina = ''
        itemlist = findvideos(item)
    return itemlist


def _film(item, links):
    if item.infoLabels.get('mediatype') != 'movie':
        # la voce era stata cercata come serie o senza tipo: quegli id possono non essere del film
        for chiave in ('tmdb_id', 'imdb_id', 'tvdb_id'):
            item.infoLabels.pop(chiave, None)
    for chiave in ('season', 'episode', 'tvshowtitle'):
        item.infoLabels.pop(chiave, None)
    nome, anno = _nome_film(item.fulltitle)
    item.contentSerieName = ''
    item.contentType = 'movie'
    item.contentTitle = nome
    if not item.infoLabels.get('tmdb_id'):
        from channels import tmdb_anime
        if anno:
            item.infoLabels['year'] = anno
        tmdb_anime.schede_film([item])
        if not item.infoLabels.get('tmdb_id'):
            from core import tmdb
            tmdb.set_infoLabels_item(item, True)
    item.pagina = ''
    item.data = links
    return findvideos(item)


@support.scrape
def episodios(item):
    anime = True
    item.contentType = 'tvshow'
    pagina = item.pagina if item.pagina else _scarica(item.url)
    item.pagina = ''
    base = _base(pagina, item)
    righe = _righe(pagina, base)
    # le puntate riscritte in una forma sola, per il patron
    data = ''.join(u'<riga indice="%d" stagione="%s" numero="%s" lingua="%s">%s<dati>%s</dati></riga>' % (
        n, r['stagione'] or '', ('%d' % r['numero']) if r['stagione'] else '%03d' % r['numero'], r['lingua'],
        r['titolo'].replace('<', ' ') or 'Episodio', r['links']) for n, r in enumerate(righe)) or u'<vuoto>'
    patron = (r'<riga indice="(?P<indice>\d+)" stagione="(?P<season>\d*)" numero="(?P<episode>\d+)" '
              r'lingua="(?P<lang>[^"]*)">(?P<title>[^<]*)<dati>(?P<data>.*?)</dati>')

    from channels import tmdb_anime
    videoteca = item.senza_titoli or tmdb_anime.dalla_videoteca(item)

    def itemHook(it):
        riga = righe[int(it.indice)]
        it.number = riga['numero']
        it.lingua_scheda = base
        it.chiave = _chiave(riga)
        it.indice = int(it.indice)
        if riga['extra']:
            # OAV, Magic Kaito...: nessun numero di stagione, altrimenti Trakt segnerebbe la puntata sbagliata
            for chiave in ('season', 'episode'):
                it.infoLabels.pop(chiave, None)
            it.season = it.episode = ''
            it.title = support.typo(u'%s %02d - %s' % (riga['sezione'] if not riga['stagione'] else 'Extra',
                                                       riga['numero'], riga['titolo']), 'bold')
            if riga['lingua'] == 'Sub-ITA':
                it.title += support.typo(riga['lingua'], '_ [] color std')
        return it

    def itemlistHook(itemlist):
        if any(r['lettera'] for r in righe):
            return renumber_episodes(itemlist)
        return itemlist

    def fullItemlistHook(itemlist):
        if not videoteca and not _rinumerato(item):
            _numera(item, [e for e in itemlist if e.action == 'findvideos'], righe)
        return itemlist

    return locals()


def _chiave(riga):
    return '%s|%d%s|%d' % (riga['sezione'], riga['numero'], riga['lettera'], riga['stagione'])


def _rinumerato(item):
    # l'utente ha rinumerato la serie a mano: restano i suoi numeri
    from platformcode import autorenumber
    return bool(autorenumber.load(item).get((item.fulltitle or '').strip(), {}).get('episodes'))


def _numerazioni(righe):
    # {indice: (numero, giapponese)} delle puntate numerate di fila. Il sito puo cambiare numerazione a meta: all'inizio
    # quella italiana (speciali lunghi divisi in due), poi scrive il numero giapponese tra parentesi, infine usa quello
    principali = [(n, r) for n, r in enumerate(righe) if not r['extra'] and not r['stagione']]
    con_jap = [(n, r) for n, r in principali if r['jap']]
    esito = {}
    ultimo = max([r['numero'] for n, r in con_jap]) if con_jap else 0
    fine = max([n for n, r in con_jap]) if con_jap else 0
    passato = False
    for n, r in principali:
        if not con_jap:
            esito[n] = (r['numero'], None)
            continue
        if n > fine and r['numero'] > ultimo + SALTO:
            passato = True
        if r['jap']:
            esito[n] = (r['jap'], True)
        elif passato:
            esito[n] = (r['numero'], True)
        else:
            esito[n] = (r['numero'], False)
    return esito


def _scheda_serie(item):
    # id TMDB della serie: la voce dell'elenco puo essere senza scheda o averne una da film
    if item.infoLabels.get('tmdb_id') and item.infoLabels.get('mediatype') in ['tvshow', 'season', 'episode']:
        return str(item.infoLabels['tmdb_id'])
    from core import tmdb
    prova = support.Item(contentType='tvshow', contentSerieName=_nome_film(item.fulltitle or item.show)[0])
    tmdb.set_infoLabels_item(prova, True)
    return str(prova.infoLabels.get('tmdb_id') or '')


def _numera(item, elementi, righe):
    # stagione, episodio, titolo e id TMDB alle puntate numerate di fila, per Trakt e per l'episodio successivo
    from channels import tmdb_anime
    numerazioni = _numerazioni(righe)
    voluti = [e for e in elementi if e.indice in numerazioni]
    if not voluti:
        return
    tmdb_id = _scheda_serie(item)
    if not tmdb_id:
        return
    voci = (tmdb_anime._tabella().get('tv') or {}).get(tmdb_id) or []
    intere = [v for v in voci if v[0] is None and v[4] in tmdb_anime.TIPI_SERIE]
    if len(intere) == 1:
        # anime: stessa logica degli altri canali, un giro per ogni numerazione usata dal sito
        for giapponese in (None, False, True):
            gruppo = [(e, numerazioni[e.indice][0]) for e in voluti if numerazioni[e.indice][1] is giapponese]
            if gruppo:
                totali = [n for n, g in numerazioni.values() if g is giapponese]
                tmdb_anime.numera(gruppo, intere[0][1], intere[0][2], max(totali), giapponese)
    elif not re.search(r'(?i)(?:\d(?:st|nd|rd|th) season|season \d|stagione \d| [2-9]| I{2,3})\s*$', item.fulltitle or ''):
        tmdb_anime.numera_stagioni([(e, numerazioni[e.indice][0]) for e in voluti], tmdb_id)
    for e in voluti:
        if e.contentLanguage == 'Sub-ITA' and 'Sub-ITA' not in e.title:
            e.title += support.typo(e.contentLanguage, '_ [] color std')


def episodio_successivo(item):
    # chiamata da platformcode/next_episode.py: la puntata dopo nella scheda, con i suoi link
    from channels import tmdb_anime
    pagina = _scarica(item.url)
    serie = tmdb_anime.serie_da(item, item.url)
    serie.pagina = pagina
    elenco = tmdb_anime.tutti_episodi(episodios, serie)
    chiavi = [e.chiave for e in elenco]
    if item.chiave not in chiavi or chiavi.index(item.chiave) + 1 >= len(elenco):
        return None
    prossimo = elenco[chiavi.index(item.chiave) + 1]
    righe = _righe(pagina, _base(pagina, item))
    if righe[prossimo.indice]['extra'] != righe[elenco[chiavi.index(item.chiave)].indice]['extra']:
        return None      # finite le puntate, non si passa da soli agli OAV
    _numera(serie, [prossimo], righe)
    if not righe[prossimo.indice]['extra'] and not prossimo.contentSeason:
        return None      # senza stagione ed episodio sicuri Trakt segnerebbe la puntata sbagliata
    successivo = tmdb_anime.successivo(item, prossimo)
    successivo.data, successivo.chiave, successivo.indice = prossimo.data, prossimo.chiave, prossimo.indice
    successivo.contentLanguage = prossimo.contentLanguage
    successivo.lingua_scheda = prossimo.lingua_scheda
    successivo.__dict__.pop('pagina', None)
    return successivo


def renumber_episodes(itemlist):
    # puntate divise in segmenti (1x01a, 1x01b): si contano in ordine dentro la stagione
    seasons = {}
    for item in itemlist:
        season = item.contentSeason if hasattr(item, 'contentSeason') else 1
        if season not in seasons:
            seasons[season] = []
        seasons[season].append(item)

    renumbered_list = []
    for season_num in sorted(seasons.keys(), key=lambda s: int(s or 0)):
        for index, item in enumerate(seasons[season_num], start=1):
            item.contentEpisodeNumber = index
            item.title = re.sub(r'(\d+x\d+)[a-z]\b', r'\g<1>', item.title)
            item.title = re.sub(r'(\d+)x(\d+)', lambda m: '{}x{:02d}'.format(m.group(1), index), item.title, count=1)
            renumbered_list.append(item)

    return renumbered_list


def findvideos(item):
    from platformcode import next_episode
    if item.contentType != 'movie':
        next_episode.registra(item)  # per la finestra dell'episodio successivo
    return support.server(item, data=item.data)
