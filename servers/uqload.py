# -*- coding: utf-8 -*-
# --------------------------------------------------------
# Conector Uqload By Alfa development Group
# --------------------------------------------------------
import re

from core import httptools
from platformcode import config
from platformcode import logger

# modi in cui la pagina scrive l'indirizzo del video
PATRONI = [r'sources:\s*\[\s*\{?\s*(?:file|src)\s*:\s*["\']([^"\']+)',
           r'sources:.?\["([^"]+)"\]']


def _pagine(page_url):
    # Uqload ha due forme di pagina: /e/ID.html e /embed-ID.html. Si prova prima quella data, poi l'altra
    pagine = [page_url]
    m = re.match(r'(https?://[^/]+)/(?:e/|embed-)([0-9a-zA-Z]+)', page_url)
    if m:
        for altra in ('%s/embed-%s.html' % (m.group(1), m.group(2)), '%s/e/%s.html' % (m.group(1), m.group(2))):
            if altra not in pagine:
                pagine.append(altra)
    return pagine


def test_video_exists(page_url):
    logger.debug("(page_url='%s')" % page_url)

    data = httptools.downloadpage(page_url)

    if data.code == 404:
        return False,  config.get_localized_string(70449) % "Uqload"

    return True, ""


def _sorgenti(data):
    # il lettore e' scritto in JS compresso (p.a.c.k.e.r): lo si scompatta e si cerca l'indirizzo dentro
    testi = [data]
    try:
        from lib import jsunpack
        for m in re.finditer(r"eval\(function\(p,a,c,k,e,[rd]\).*?\.split\('\|'\).*?\)\)", data, re.DOTALL):
            try:
                testi.append(jsunpack.unpack(m.group(0)))
            except Exception as e:
                logger.error("Uqload: scompattamento fallito: %s" % e)
    except Exception as e:
        logger.error("Uqload: jsunpack non disponibile: %s" % e)
    for testo in reversed(testi):
        for patron in PATRONI:
            for url in re.findall(patron, testo, re.DOTALL):
                if url.startswith('http'):
                    yield url


def get_video_url(page_url, premium=False, user="", password="", video_password=""):
    logger.debug("url=" + page_url)

    video_urls = []
    sito = re.match(r'(https?://[^/]+)', page_url)
    referer = (sito.group(1) if sito else 'https://uqload.vc') + '/'
    for pagina in _pagine(page_url):
        data = httptools.downloadpage(pagina).data
        for url in _sorgenti(data):
            if url not in [v[1].split('|')[0] for v in video_urls]:
                tipo = 'hls' if '.m3u8' in url else ('mp4' if '.mp4' in url else 'video')
                video_urls.append([" [Uqload] " + tipo, url + '|Referer=' + referer])
        if video_urls:
            break
        logger.error("Uqload: nessun video in %s (lunghezza %d)" % (pagina, len(data)))

    return video_urls
