# -*- coding: utf-8 -*-
# ------------------------------------------------------------
# XBMC entry point
# ------------------------------------------------------------

import os
import sys
import xbmc

# functions that on kodi 19 moved to xbmcvfs
try:
    import xbmcvfs
    xbmc.translatePath = xbmcvfs.translatePath
    xbmc.validatePath = xbmcvfs.validatePath
    xbmc.makeLegalFilename = xbmcvfs.makeLegalFilename
except:
    pass
from platformcode import config, logger

logger.info("init...")
if len(sys.argv) > 1 and sys.argv[1] != '-1':
    # Kodi sta chiedendo una lista: chi vuole ridisegnarla dopo uno stop deve sapere che e' gia partita
    # (trakt_tools.refresh_after_stop)
    import time
    import xbmcgui
    xbmcgui.Window(10000).setProperty('s4me.lista_chiesta', str(time.time()))

librerias = xbmc.translatePath(os.path.join(config.get_runtime_path(), 'lib'))
sys.path.insert(0, librerias)
os.environ['TMPDIR'] = config.get_temp_file('')

from platformcode import launcher

if sys.argv[2] == "":
    launcher.start()

try:
    launcher.run()
finally:
    # i thread rimasti (archivio, proxy locale) devono finire con lo script: Kodi li aspetterebbe per sempre
    from core import script_ended
    script_ended()
