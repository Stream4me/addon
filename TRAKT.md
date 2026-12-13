# Stream4Me and Trakt

## Notice

Stream4Me (S4Me) is a free, open source add-on for Kodi. It uses the Trakt API to show which movies and episodes you have already watched, to record what you watch and to resume playback on another device. **Trakt for S4Me uses Trakt but is not endorsed or certified by Trakt.** Trakt and the Trakt logo are trademarks of Trakt.

## What the Trakt integration does

* Signs you in to your own Trakt account with the Trakt device code flow. You scan a QR code that opens the Trakt page with the code already filled in, or you type the code on the Trakt website, and you authorize the app there. S4Me never sees your Trakt password.
* Reads your watched movies and shows, so the add-on can display a check mark on movies, episodes, seasons and shows you have already seen.
* Reads the playback progress saved on Trakt, if you turn on "Resume playback from Trakt", so you can continue on another device. This option is off by default.
* Checks the date of your last activity on Trakt, so the data stays up to date. The lists are downloaded again when something has changed and each time Kodi starts.
* Reports what you play from S4Me to Trakt (scrobble: start, stop and progress), so Trakt can save the watched titles and the resume point. This happens only if Trakt sync is on and the separate Kodi add-on script.trakt is not active. If script.trakt is active, it does the reporting, with its own Trakt app and its own settings.
* Adds titles to your Trakt history or removes them from it when you choose "Segna come visto" (mark as watched) or "Segna come non visto" (mark as unwatched) in the "Opzioni Trakt S4Me" context menu. Removing always asks for confirmation, because the removed plays cannot be recovered.
* Does not change anything else on your Trakt account: no lists, ratings, comments or profile settings.
* Lets you sign in and sign out at any time from the add-on settings (Videolibrary, Trakt section).

## Privacy policy

* S4Me has no server for Trakt data. The add-on sends your Trakt data directly from your device to api.trakt.tv and auth.trakt.tv, and to no other service.
* The data sent to Trakt is the identifier of the title (TMDb ID, season and episode), the playback progress and the action (start, stop, add to or remove from history), together with your access token.
* The QR code is created on your device, without external services, and its image is deleted when the sign-in window closes.
* The following data is stored only on your device, in the add-on data folder of Kodi:
  * `settings_channels/trakt_data.json`: access token and refresh token;
  * `settings_channels/trakt_sync.json`: copy of your watched list and, if you use it, of your playback progress;
  * `trakt_listing.json`: the last list shown by S4Me, used to redraw it after a video;
  * `settings.xml`: your Trakt user name, shown in the settings.
* If you choose "Save a copy of playback data", S4Me creates a file in the folder you select. It contains the resume points saved on your device and the copy of your Trakt watched list and progress. It does not contain the tokens. The file stays there until you delete it.
* Your Trakt data is not sent to the developers of S4Me and is not shared with third parties.
* Signing out from the add-on settings removes the tokens, the user name and the stored copy of your Trakt data from your device. What is saved on your Trakt account does not change. You can also delete the files above by hand.
* You can revoke the access of the app at any time from your Trakt account, in Settings, Connected Apps.
* The Trakt integration is optional and is off by default. If you do not sign in and do not enable it, no request is made to Trakt.
* Use of Trakt itself is covered by the Trakt terms of use and privacy policy, available on trakt.tv.

## Source code

The integration is open source and can be read in the repository. The main file is `core/trakt_tools.py`.

---

# Stream4Me e Trakt

## Avviso

Stream4Me (S4Me) è un addon gratuito e open source per Kodi. Usa le API di Trakt per mostrare quali film ed episodi hai già visto, registrare ciò che guardi e riprendere la visione su un altro dispositivo. **Questa applicazione usa Trakt ma non è approvata né certificata da Trakt.** Trakt e il logo Trakt sono marchi di Trakt.

## Cosa fa l'integrazione con Trakt

* Accede al tuo account Trakt con un codice. Inquadri un QR che apre la pagina di Trakt con il codice già inserito, oppure scrivi il codice sul sito di Trakt, e autorizzi l'app da lì. S4Me non vede mai la tua password di Trakt.
* Legge i film e le serie che hai visto, per mostrare la spunta su film, episodi, stagioni e serie già guardati.
* Legge i punti di ripresa salvati su Trakt, se attivi "Riprendi la visione da Trakt", per continuare su un altro dispositivo. La voce è disattivata di default.
* Controlla la data dell'ultima attività sul tuo account, così i dati restano aggiornati. Gli elenchi vengono scaricati di nuovo quando qualcosa è cambiato e a ogni avvio di Kodi.
* Comunica a Trakt ciò che guardi da S4Me (scrobble: inizio, stop e avanzamento), così Trakt salva i titoli visti e il punto di ripresa. Succede solo se la sincronizzazione con Trakt è attiva e l'addon separato script.trakt non è attivo. Se script.trakt è attivo lo fa lui, con una sua app Trakt e le sue impostazioni.
* Aggiunge titoli allo storico di Trakt, o li toglie, quando scegli "Segna come visto" o "Segna come non visto" nel menu contestuale "Opzioni Trakt S4Me". Prima di togliere chiede sempre conferma, perché le visioni tolte non si possono recuperare.
* Non modifica altro sul tuo account Trakt: né liste, né voti, né commenti, né impostazioni del profilo.
* Puoi accedere e uscire in qualsiasi momento dalle impostazioni dell'addon (Videoteca, sezione Trakt).

## Informativa sulla privacy

* S4Me non ha un server per i dati di Trakt. L'addon invia i tuoi dati di Trakt direttamente dal tuo dispositivo ad api.trakt.tv e auth.trakt.tv, e a nessun altro servizio.
* I dati inviati a Trakt sono l'identificativo del titolo (ID di TMDb, stagione ed episodio), l'avanzamento della visione e l'azione (inizio, stop, aggiunta allo storico o rimozione), insieme al tuo token di accesso.
* Il QR viene creato sul tuo dispositivo, senza servizi esterni, e l'immagine viene cancellata quando si chiude la finestra di accesso.
* Questi dati sono salvati solo sul tuo dispositivo, nella cartella dati dell'addon in Kodi:
  * `settings_channels/trakt_data.json`: token di accesso e token di rinnovo;
  * `settings_channels/trakt_sync.json`: copia dell'elenco dei visti e, se li usi, dei punti di ripresa;
  * `trakt_listing.json`: l'ultima lista mostrata da S4Me, usata per ridisegnarla dopo un video;
  * `settings.xml`: il tuo nome utente di Trakt, mostrato nelle impostazioni.
* Se scegli "Salva una copia dei dati di visione", S4Me crea un file nella cartella che indichi. Contiene i punti di ripresa salvati sul dispositivo e la copia dei visti e dei punti di ripresa di Trakt. Non contiene i token. Il file resta lì finché non lo elimini.
* I tuoi dati di Trakt non vengono inviati agli sviluppatori di S4Me e non vengono condivisi con terzi.
* Uscendo dalle impostazioni dell'addon si cancellano dal dispositivo i token, il nome utente e la copia dei dati di Trakt. Ciò che è salvato sul tuo account Trakt non cambia. Puoi anche eliminare a mano i file indicati sopra.
* Puoi revocare l'accesso dell'app in qualsiasi momento dal tuo account Trakt, in Impostazioni, App collegate.
* L'integrazione con Trakt è facoltativa ed è disattivata di default. Se non fai l'accesso e non la attivi, non viene fatta nessuna richiesta a Trakt.
* L'uso di Trakt è regolato dai termini di utilizzo e dall'informativa sulla privacy di Trakt, disponibili su trakt.tv.

## Codice sorgente

L'integrazione è open source e si può leggere nel repository. Il file principale è `core/trakt_tools.py`.
