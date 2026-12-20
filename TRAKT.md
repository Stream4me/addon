# Stream4Me and Trakt

## Notice

Stream4Me (S4Me) is a free, open source add-on for Kodi. It uses the Trakt API to show which movies and episodes you have already watched, to record what you watch and to resume playback on another device. **Trakt for S4Me uses Trakt but is not endorsed or certified by Trakt.** Trakt and the Trakt logo are trademarks of Trakt.

## What the Trakt integration does

* Signs you in to your own Trakt account with the Trakt device code flow. You scan a QR code that opens the Trakt page with the code already filled in, or you type the code on the Trakt website, and you authorize the app there. S4Me never sees your Trakt password.
* Reads your watched movies and shows, so the add-on can display a check mark on movies, episodes, seasons and shows you have already seen.
* Reads the playback progress saved on Trakt, if you turn on "Resume playback from Trakt", so you can continue on another device. This option is off by default.
* Checks the date of your last activity on Trakt, so the data stays up to date. The lists are downloaded again when something has changed and each time Kodi starts.
* Reports what you play from S4Me to Trakt (scrobble: start, stop and progress), so Trakt can save the watched titles and the resume point. If the Trakt add-on (script.trakt) is enabled, S4Me leaves the reporting to it, so nothing is sent twice.
* Adds titles to your Trakt history or removes them from it when you choose "Segna come visto" (mark as watched) or "Segna come non visto" (mark as unwatched) in the "Opzioni Trakt S4Me" context menu. Removing always asks for confirmation, because the removed plays cannot be recovered.
* Reads your watchlist, collection, favorites, recently watched and most watched titles, calendars, "continue watching" and next episodes, and your ratings, to show them in S4Me. It also reads your hidden items and your profile settings. "Continue watching" uses the playback points saved on Trakt and the list `/sync/progress/up_next_nitro`, the one used by the Trakt website, which is not described in the public API documentation.
* In the TMDb channel (Trakt menu) it also shows lists built from your data, like the Kodi add-on TMDb Helper: "To watch" (the watchlist without the titles already watched), "Based on recently watched" and "Based on your most watched" (TMDb recommendations for one of the last 5 titles), "Your shows airing this week", "Upcoming episodes of your shows" (the next episode of each show you watched) and the Trakt calendars of season premieres, new shows and all shows. The recommendations come from TMDb: only the TMDb ID of the title is sent there.
* Saves ratings (1 to 10) when you choose "Vota" (rate) in the "Opzioni Trakt S4Me" context menu, or in the window shown at the end of a video, which is on by default for movies and episodes and can be turned off in the settings. You can change or remove a rating at any time. The ratings are also written to the Kodi library as user ratings.
* Adds titles to your Trakt watchlist or collection, or removes them, when you choose it in the same menu. The automatic sync of the collection is in the Trakt Kodi library section of the settings (see below): it covers the whole Kodi library, S4Me videolibrary included.
* Sends to your Trakt history the plays marked as watched in S4Me that Trakt does not have yet: if Trakt has not recorded a play about a minute after it ended, S4Me downloads your watched list again and, if the title is still missing, adds it to the history (`/sync/history`). It does not do it while a video is playing.
* If you turn it on, also reports videos that are not played through S4Me (scrobble), except the places you exclude in the settings. If a title has no TMDb ID, it is reported by title and year. Live TV and PVR recordings are never reported.
* "Sync now", in the settings and in the context menu, downloads your data again at any time.
* If you turn it on, sends the Trakt requests through the proxy you set in the settings.
* If you turn it on (Trakt Kodi library section of the settings), syncs the native Kodi library with Trakt: movies and episodes are added to or removed from your Trakt collection, watched titles are sent to Trakt and the ones watched on Trakt are marked as watched in Kodi, resume points and ratings are copied in both directions. The section has a main switch, off by default: until you turn it on, nothing is synced. Under it each part has its own switch. As in script.trakt, adding to the collection, sending and receiving watched titles and syncing ratings are on by default, while removing titles from the collection, resume points and the sync after every library update are off. It does not run while script.trakt is active.
* Adds the "Opzioni Trakt S4Me" entry to the context menu of the native Kodi library (movies, shows, seasons, episodes): rate, mark as watched or unwatched (in Kodi and on Trakt), watchlist, collection, sync now.
* Scrobble options: separate switches for movies and episodes, a start delay in minutes, a notification at every scrobble, and a search for the alternative show title on Trakt. Rating options: minimum view time, rate again, default rating. Other options: exclude videos started by scripts, delay at service start, notifications during the sync.
* Does not change comments or profile settings on your Trakt account.
* Lets you sign in and sign out at any time from the add-on settings (Videolibrary, Trakt section).

## Privacy policy

* S4Me has no server for Trakt data. The add-on sends your Trakt data directly from your device to api.trakt.tv and auth.trakt.tv, and to no other service.
* The data sent to Trakt is the identifier of the title (TMDb ID, season and episode; the title and year when there is no ID), the playback progress, the rating and the action (start, stop, add to or remove from history, watchlist, collection or ratings), together with your access token.
* The QR code is created on your device, without external services, and its image is deleted when the sign-in window closes.
* The following data is stored only on your device, in the add-on data folder of Kodi:
  * `settings_channels/trakt_data.json`: access token and refresh token;
  * `settings_channels/trakt_sync.json`: copy of your watched list, of your ratings and, if you use it, of your playback progress;
  * `trakt_listing.json`: the last list shown by S4Me, used to redraw it after a video;
  * `settings.xml`: your Trakt user name, shown in the settings, and the proxy you set, if any.
* If you choose "Save a copy of playback data", S4Me creates a file in the folder you select. It contains the resume points saved on your device and the copy of your Trakt watched list and progress. It does not contain the tokens. The file stays there until you delete it.
* Your Trakt data is not sent to the developers of S4Me and is not shared with third parties.
* Signing out from the add-on settings removes the tokens, the user name and the stored copy of your Trakt data from your device. What is saved on your Trakt account does not change. You can also delete the files above by hand.
* You can revoke the access of the app at any time from your Trakt account, in Settings, Connected Apps.
* The Trakt integration is optional and is off by default. If you do not sign in and do not enable it, no request is made to Trakt.
* Use of Trakt itself is covered by the Trakt terms of use and privacy policy, available on trakt.tv.

## Source code

The integration is open source and can be read in the repository. The main files are `core/trakt_tools.py`, `core/trakt_extra.py` and `core/trakt_kodisync.py`.

The Trakt app of S4Me needs only the `/scrobble` permission: everything else is covered by the normal access of the signed-in user.

---

# Stream4Me e Trakt

## Avviso

Stream4Me (S4Me) è un addon gratuito e open source per Kodi. Usa le API di Trakt per mostrare quali film ed episodi hai già visto, registrare ciò che guardi e riprendere la visione su un altro dispositivo. **Questa applicazione usa Trakt ma non è approvata né certificata da Trakt.** Trakt e il logo Trakt sono marchi di Trakt.

## Cosa fa l'integrazione con Trakt

* Accede al tuo account Trakt con un codice. Inquadri un QR che apre la pagina di Trakt con il codice già inserito, oppure scrivi il codice sul sito di Trakt, e autorizzi l'app da lì. S4Me non vede mai la tua password di Trakt.
* Legge i film e le serie che hai visto, per mostrare la spunta su film, episodi, stagioni e serie già guardati.
* Legge i punti di ripresa salvati su Trakt, se attivi "Riprendi la visione da Trakt", per continuare su un altro dispositivo. La voce è disattivata di default.
* Controlla la data dell'ultima attività sul tuo account, così i dati restano aggiornati. Gli elenchi vengono scaricati di nuovo quando qualcosa è cambiato e a ogni avvio di Kodi.
* Comunica a Trakt ciò che guardi da S4Me (scrobble: inizio, stop e avanzamento), così Trakt salva i titoli visti e il punto di ripresa. Se l'addon Trakt (script.trakt) è attivo, S4Me lascia fare a lui, così niente viene inviato due volte.
* Aggiunge titoli allo storico di Trakt, o li toglie, quando scegli "Segna come visto" o "Segna come non visto" nel menu contestuale "Opzioni Trakt S4Me". Prima di togliere chiede sempre conferma, perché le visioni tolte non si possono recuperare.
* Legge la watchlist, la collezione, i preferiti, i titoli visti di recente e i più visti, i calendari, "continua a guardare" e i prossimi episodi, e i tuoi voti, per mostrarli in S4Me. Legge anche gli elementi nascosti e le impostazioni del profilo. "Continua a guardare" usa i punti di ripresa salvati su Trakt e l'elenco `/sync/progress/up_next_nitro`, lo stesso del sito di Trakt, che non è descritto nella documentazione pubblica delle API.
* Nel canale TMDb (menu Trakt) mostra anche elenchi costruiti con i tuoi dati, come l'addon per Kodi TMDb Helper: "Da guardare" (la watchlist senza i titoli già visti), "Basato sui visti di recente" e "Basato sui tuoi più visti" (i consigliati di TMDb per uno degli ultimi 5 titoli), "Le tue serie in onda questa settimana", "Prossime uscite delle tue serie" (il prossimo episodio di ogni serie che hai visto) e i calendari di Trakt delle prime puntate, delle serie nuove e di tutte le serie. I consigliati arrivano da TMDb: lì viene inviato solo l'ID TMDb del titolo.
* Salva i voti (da 1 a 10) quando scegli "Vota" nel menu contestuale "Opzioni Trakt S4Me" oppure nella finestra che compare a fine video, attiva di default per film ed episodi e disattivabile nelle impostazioni. Puoi cambiare o togliere un voto quando vuoi. I voti vengono scritti anche nella libreria di Kodi come voto utente.
* Aggiunge titoli alla watchlist o alla collezione di Trakt, o li toglie, quando lo scegli nello stesso menu. La sincronizzazione automatica della collezione si trova nella sezione Trakt libreria di Kodi delle impostazioni (vedi sotto): riguarda tutta la libreria di Kodi, compresa la videoteca di S4Me.
* Invia allo storico di Trakt le visioni segnate come viste in S4Me che Trakt non ha ancora: se circa un minuto dopo la fine Trakt non ha registrato la visione, S4Me scarica di nuovo i tuoi visti e, se il titolo manca ancora, lo aggiunge allo storico (`/sync/history`). Non lo fa mentre un video è in riproduzione.
* Se la attivi, comunica a Trakt anche i video che non passano da S4Me (scrobble), tranne i luoghi che escludi nelle impostazioni. Se un titolo non ha l'ID di TMDb, viene comunicato per titolo e anno. La TV in diretta e le registrazioni PVR non vengono mai comunicate.
* "Sincronizza ora", nelle impostazioni e nel menu contestuale, scarica di nuovo i tuoi dati in qualsiasi momento.
* Se la attivi, fa passare le richieste a Trakt dal proxy indicato nelle impostazioni.
* Se la attivi (sezione Trakt libreria di Kodi nelle impostazioni), sincronizza la libreria nativa di Kodi con Trakt: film ed episodi vengono aggiunti alla collezione di Trakt o tolti, i titoli visti vengono inviati a Trakt e quelli visti su Trakt vengono segnati come visti in Kodi, punti di ripresa e voti vengono copiati nei due sensi. La sezione ha un interruttore generale, spento di default: finché non lo accendi non viene sincronizzato niente. Sotto, ogni parte ha il suo interruttore. Come in script.trakt, l'aggiunta alla collezione, l'invio e la ricezione dei titoli visti e la sincronizzazione dei voti sono accese di default, mentre la rimozione dalla collezione, i punti di ripresa e la sincronizzazione dopo ogni aggiornamento della libreria sono spente. Non parte se script.trakt è attivo.
* Aggiunge la voce "Opzioni Trakt S4Me" al menu contestuale della libreria nativa di Kodi (film, serie, stagioni, episodi): vota, segna come visto o non visto (in Kodi e su Trakt), watchlist, collezione, sincronizza ora.
* Opzioni dello scrobble: interruttori separati per film ed episodi, ritardo di inizio in minuti, notifica a ogni scrobble, e ricerca del titolo alternativo della serie su Trakt. Opzioni dei voti: tempo minimo di visione, votare di nuovo, voto predefinito. Altre opzioni: escludere i video avviati da script, ritardo all'avvio del servizio, notifiche durante la sincronizzazione.
* Non modifica i commenti né le impostazioni del profilo del tuo account Trakt.
* Puoi accedere e uscire in qualsiasi momento dalle impostazioni dell'addon (Videoteca, sezione Trakt).

## Informativa sulla privacy

* S4Me non ha un server per i dati di Trakt. L'addon invia i tuoi dati di Trakt direttamente dal tuo dispositivo ad api.trakt.tv e auth.trakt.tv, e a nessun altro servizio.
* I dati inviati a Trakt sono l'identificativo del titolo (ID di TMDb, stagione ed episodio; titolo e anno se manca l'ID), l'avanzamento della visione, il voto e l'azione (inizio, stop, aggiunta o rimozione dallo storico, dalla watchlist, dalla collezione o dai voti), insieme al tuo token di accesso.
* Il QR viene creato sul tuo dispositivo, senza servizi esterni, e l'immagine viene cancellata quando si chiude la finestra di accesso.
* Questi dati sono salvati solo sul tuo dispositivo, nella cartella dati dell'addon in Kodi:
  * `settings_channels/trakt_data.json`: token di accesso e token di rinnovo;
  * `settings_channels/trakt_sync.json`: copia dell'elenco dei visti, dei tuoi voti e, se li usi, dei punti di ripresa;
  * `trakt_listing.json`: l'ultima lista mostrata da S4Me, usata per ridisegnarla dopo un video;
  * `settings.xml`: il tuo nome utente di Trakt, mostrato nelle impostazioni, e l'eventuale proxy indicato.
* Se scegli "Salva una copia dei dati di visione", S4Me crea un file nella cartella che indichi. Contiene i punti di ripresa salvati sul dispositivo e la copia dei visti e dei punti di ripresa di Trakt. Non contiene i token. Il file resta lì finché non lo elimini.
* I tuoi dati di Trakt non vengono inviati agli sviluppatori di S4Me e non vengono condivisi con terzi.
* Uscendo dalle impostazioni dell'addon si cancellano dal dispositivo i token, il nome utente e la copia dei dati di Trakt. Ciò che è salvato sul tuo account Trakt non cambia. Puoi anche eliminare a mano i file indicati sopra.
* Puoi revocare l'accesso dell'app in qualsiasi momento dal tuo account Trakt, in Impostazioni, App collegate.
* L'integrazione con Trakt è facoltativa ed è disattivata di default. Se non fai l'accesso e non la attivi, non viene fatta nessuna richiesta a Trakt.
* L'uso di Trakt è regolato dai termini di utilizzo e dall'informativa sulla privacy di Trakt, disponibili su trakt.tv.

## Codice sorgente

L'integrazione è open source e si può leggere nel repository. I file principali sono `core/trakt_tools.py`, `core/trakt_extra.py` e `core/trakt_kodisync.py`.

All'app Trakt di S4Me serve solo il permesso `/scrobble`: tutto il resto rientra nel normale accesso dell'utente collegato.
