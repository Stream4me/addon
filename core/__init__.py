# -*- coding: utf-8 -*-

import os
import sys

# Appends the main plugin dir to the PYTHONPATH if an internal package cannot be imported.
# Examples: In Plex Media Server all modules are under "Code.*" package, and in Enigma2 under "Plugins.Extensions.*"
try:
    import core
except:
    sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Connect to database
from . import filetools
from platformcode import config
from collections import defaultdict
from lib import sqlitedict
from lib.sqlitedict import SqliteDict


class nested_dict_sqlite(defaultdict):
    'like defaultdict but default_factory receives the key'

    def __missing__(self, key):
        self[key] = value = self.default_factory(key)
        return value

    def __getitem__(self, table):
        value = super(nested_dict_sqlite, self).__getitem__(table)
        if not (value.conn and value.conn.is_alive()):
            # a script finito la tabella si chiude quando non serve piu: chi lavora ancora durante la
            # riproduzione (vidxgo, Trakt) la ritrova aperta
            self.pop(table, None)
            value = super(nested_dict_sqlite, self).__getitem__(table)
        return value

    def close(self):
        # copia dell'elenco: altri thread (es. sincronizzazione Trakt, cache DNS) possono aprire
        # una tabella mentre si chiude, e scorrere il dizionario originale darebbe RuntimeError
        for table in list(self.values()):
            # a script finito la tabella puo' essersi gia chiusa da sola (ogni scrittura e' gia salvata)
            if table.conn and table.conn.is_alive():
                try:
                    table.close()
                except RuntimeError:
                    pass
        self.clear()


db_name = filetools.join(config.get_data_path(), "db.sqlite")
db = nested_dict_sqlite(lambda table: SqliteDict(db_name, table, 'c', True))


def script_ended():
    """Da chiamare in fondo allo script. Un canale in ritardo puo' riaprire l'archivio dopo db.close(), e il proxy
    per FlareSolverr resta in ascolto: Kodi aspetterebbe questi thread senza limite e non riuscirebbe a chiudersi."""
    sqlitedict.script_ended.set()
    ipv4proxy = sys.modules.get('core.ipv4proxy')
    if ipv4proxy:
        ipv4proxy.stop()
