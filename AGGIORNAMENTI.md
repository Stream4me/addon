# Come si aggiorna S4Me

L'aggiornamento automatico (`platformcode/updater.py`) segue i commit del ramo `test`:

1. legge in `last_commit.txt` l'ultimo commit installato;
2. applica uno alla volta i commit successivi, come patch sui file presenti (i merge si saltano);
3. dopo ogni patch confronta l'impronta di ogni file con quella del commit: se non e' identica scarica il file intero.

Il punto 3 serve quando un commit viene applicato due volte, per esempio se l'aggiornamento si interrompe e riparte, o se
era stato installato uno zip che conteneva gia' le modifiche: la patch puo' riuscire lo stesso e lasciare righe doppie.
