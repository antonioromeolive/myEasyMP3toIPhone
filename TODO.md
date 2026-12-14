# TODO

## Revisione del codice e dell'interfaccia (14/12/2026)

**Da correggere prima della prossima distribuzione: B01–B03.** Possono cancellare dati o intervenire sull'iPhone
sbagliato. Poi B04–B11, a partire dalle modifiche ai file originali e dal recupero dopo un'interruzione.

Prove con file inventati in cartelle temporanee, interfaccia Qt fuori schermo, iPhone e cataloghi simulati.
I 113 test mirati esistenti sono passati. I casi sotto sono prove aggiuntive da trasformare in test di regressione;
non sono state effettuate scritture su un iPhone vero. Le caselle spuntate indicano gli interventi completati.

### Bug — gravità critica

- [x] **B01 · Copia da iPhone a PC può cancellare una cartella preesistente.**
  [IPhonePanel._save_to](./myeasymp3toiphone/gui/iphone_panel.py#L2837) usa sempre `.salvataggio_iphone` dentro la
  destinazione e ne chiede la rimozione completa anche se il collegamento fallisce prima del primo file.
  Creare una cartella temporanea univoca per ogni operazione e pulire solo quella. **Prova:** un file già presente
  nella cartella omonima deve restare intatto dopo successo, errore e annullamento.
- [x] **B02 · Ricopia può togliere il vecchio brano senza avere una copia pronta.**
  Con una sorgente sparita dopo la lettura, [replace_tracks](./myeasymp3toiphone/phone_actions.py#L604) ha chiesto
  prima l'eliminazione; la lettura del file e la verifica del formato arrivano solo in
  [_send_batches](./myeasymp3toiphone/phone_actions.py#L307). Per un album con una sorgente non disponibile,
  [pending_jobs](./myeasymp3toiphone/gui/main_window.py#L1397) ha proposto **2 eliminazioni e 1 invio** invece
  dei 2 previsti. Preparare e verificare le copie prima di togliere gli originali dall'iPhone, anche per la grafia
  e gli album interi. Se manca una sorgente prevista o il codec non è supportato, bloccare la sostituzione
  interessata, indicare il file e non inviare alcuna eliminazione per quel brano o album.
- [x] **B03 · La destinazione può cambiare durante Applica.**
  [_open_lockdown](./myeasymp3toiphone/iphone.py#L130) sceglie il primo dispositivo a ogni apertura. Invertendo
  l'ordine di due iPhone USB simulati, due aperture consecutive hanno scelto prima A e poi B.
  Legare elenco, coda e sessioni allo stesso identificativo stabile, non al nome. Se il dispositivo cambia, fermarsi
  prima di scrivere, conservare la coda di A e richiedere una nuova anteprima. Provare anche due nomi uguali e lo
  scambio del telefono fra due gruppi di invii.

### Bug — gravità alta

- [x] **B04 · Usa i tag da iPhone a PC scrive anche campi non mostrati.**
  Con *Genere* Pop nel file e Jazz in sospeso e sull'iPhone, la finestra mostrava solo *Titolo*, ma dopo la conferma
  anche il genere dell'MP3 era Jazz. [Il confronto](./myeasymp3toiphone/gui/iphone_panel.py#L1653) e
  [il piano di scrittura](./myeasymp3toiphone/gui/pc_write.py#L94) partono dai tag con le modifiche in sospeso.
  Mostrare come *Ora sul PC* i valori del file e partire da quelli per scrivere solo i campi approvati. Nella prova
  il genere deve restare Pop nel file e Jazz in sospeso.
- [x] **B05 · Un'esportazione fallita può aver già sostituito il file di destinazione.**
  [_copy_and_prepare](./myeasymp3toiphone/library.py#L536) copia sul nome definitivo prima di preparare i tag.
  Simulando un errore sui tag, il riepilogo dava un errore ma il contenuto precedente era già perso.
  Preparare un file temporaneo nella stessa cartella e sostituire la destinazione solo a operazione riuscita e
  quando l'aggiornamento è consentito. Provare anche disco pieno: vecchio file intatto, nessuna copia parziale.
- [x] **B06 · Due sorgenti diverse possono finire in un solo file.**
  In [Importa/Esporta](./myeasymp3toiphone/library.py#L547), due brani con gli stessi tag di destinazione e
  modifiche in sospeso hanno prodotto «1 file copiati, 1 aggiornati» ma un solo MP3. Distinguere gli aggiornamenti
  di copie precedenti dalle collisioni nello stesso lavoro. Riservare nomi distinti o segnalare il conflitto prima
  di scrivere; provare anche titoli che diventano uguali dopo il taglio o la sostituzione dei caratteri non validi.
- [x] **B07 · Se fallisce la rilettura finale, si perde l'esito di Applica.**
  In [IPhonePanel._write](./myeasymp3toiphone/gui/iphone_panel.py#L2019), simulando una disconnessione dopo
  l'azione, è comparso l'avviso ma non è partito il passaggio che rimette in coda i brani tolti e non ricopiati.
  Salvare gli esiti già certi indipendentemente dalla rilettura. Alla riconnessione devono restare da copiare solo
  i brani mancanti, senza ripetere le azioni riuscite.
- [x] **B08 · Annulla tutto resta attivo mentre Applica scrive.**
  [La barra](./myeasymp3toiphone/gui/main_window.py#L1489) mostra *Ferma* ma consente anche di svuotare la coda
  promettendo che sull'iPhone non cambia niente. [Il lavoro già avviato](./myeasymp3toiphone/gui/iphone_panel.py#L2325)
  usa invece un elenco separato. Bloccare lo svuotamento e le modifiche alle voci in corso; lasciare *Ferma* e
  verificare che le azioni non eseguite siano ancora in attesa dopo il riavvio.
- [x] **B09 · Annulla non ferma la scrittura dei tag sul PC.**
  [write_pc_tags](./myeasymp3toiphone/gui/pc_write.py#L205) ignora la richiesta: con annullamento già segnalato
  ha richiesto entrambe le scritture simulate. Finire il solo file in corso, non iniziare il successivo e distinguere
  nel riepilogo file modificati, non riusciti e non iniziati. Mantenere in sospeso i campi non scritti.
- [x] **B10 · Due album nella stessa cartella si sostituiscono in coda.**
  [Il piano](./myeasymp3toiphone/gui/main_window.py#L1750) distingue gli album, [la chiave](./myeasymp3toiphone/pending.py#L89)
  solo cartella e formato. Con due album MP3 diversi la barra ha annunciato due aggiunte, ma è rimasta solo la seconda.
  Distinguere anche l'identità dell'album e conservare la lettura delle vecchie voci. Verificare due azioni distinte
  anche dopo salvataggio e riapertura e la possibilità di toglierne una sola.
- [x] **B11 · Un album inviato a metà risulta ricopiato per intero.**
  In [rebuild_album](./myeasymp3toiphone/phone_actions.py#L876), per un album assente dall'iPhone, un invio riuscito
  e uno fallito hanno prodotto la chiave dell'album fra le azioni fatte, senza brani da riprovare.
  Verificare l'esito di ciascun file, mostrare «1 di 2» e rimettere in attesa solo ciò che manca. Provare anche
  un brano vecchio che l'iPhone non ha tolto.

### Bug — gravità media

- [x] **B12 · Controlli R2/R3: approvato non significa eseguito.**
  [La vista](./myeasymp3toiphone/gui/check_results.py#L985) ha nascosto la correzione APE prima che il lavoro
  partisse, anche se poi la scrittura è fallita. Segnare come tolti solo i vecchi tag di cui la rilettura conferma
  l'assenza; lasciare visibili e riprovabili le righe non riuscite.
- [x] **B13 · Una spunta può perdere la Ricopia dell'album.** Togliendo la spunta a un brano ≈ di un album in
  attesa, [set_wanted](./myeasymp3toiphone/gui/main_window.py#L1274) ha sostituito l'album con una voce per file
  di tipo `album_intero`: zero azioni eseguibili, zero voci alla riapertura. Non convertire un'azione di gruppo
  in una per file; indicare come togliere l'intero album dalla finestra di Applica.
- [x] **B14 · La ricerca cancella la bozza dei tag.** Nella scheda PC, scrivere un titolo e cercare l'artista
  lasciando selezionato lo stesso brano: [il ridisegno](./myeasymp3toiphone/gui/main_window.py#L1209) ripristina
  il titolo vecchio. Cambiando brano, invece, la spunta *Anche sull'iPhone* resta accesa. Conservare la bozza a
  selezione invariata; al cambio effettivo offrire *Salva / Scarta / Resta* e azzerare la spunta per la nuova scelta.
- [x] **B15 · Rileggi selezionati annullato svuota la vista e avvia comunque il controllo.**
  Con due cartelle e annullamento prima della lettura, [reload_paths](./myeasymp3toiphone/gui/main_window.py#L856)
  è passato da due brani a zero e ha richiamato il controllo successivo. Non confondere «non letto» con «vuoto»:
  conservare la vista precedente e non avviare il controllo. Verificare anche *Rileggi* su più cartelle.
- [x] **B16 · Selezionare una correzione grigia genera un errore.** In *Mostra anche quelli che vanno bene così*,
  [le righe di dettaglio](./myeasymp3toiphone/gui/check_results.py#L723) non hanno tipo né indice:
  [la selezione](./myeasymp3toiphone/gui/check_results.py#L803) usa `None` come indice e solleva `TypeError`.
  Risalire al problema padre per dettagli e menu; provare clic e tastiera senza rendere applicabile la correzione.
- [x] **B17 · Verifica online può dichiarare «Completo (0 tracce)».** Con un'edizione trovata ma una scaletta
  vuota, [il confronto](./myeasymp3toiphone/albumcheck.py#L649) non prova il catalogo successivo. Con un numero
  di tracce non valido (`?`) esce invece con `ValueError`. Trattare questi dati come errore del singolo catalogo,
  proseguire con gli altri e non dichiarare completo un album senza tracce di riferimento.
- [x] **B18 · Una voce malformata interrompe la lettura della coda.** Un anno `20xx` in *Cambia i tag* passa
  [il caricamento](./myeasymp3toiphone/pending.py#L216) ma causa `ValueError` al confronto con l'iPhone.
  Validare tipi e intervalli per campo, segnalare la voce non utilizzabile e conservare le altre senza applicare
  automaticamente valori di ripiego.
- [x] **B19 · Suonerie in attesa perse a disco scollegato.** Nella stessa prova la coda ha mantenuto l'MP3 ma
  [reconcile_ringtones](./myeasymp3toiphone/pending.py#L383) ha scartato il file `.m4r`. Distinguere il disco
  assente dal file eliminato come per la musica. Ricollegando il disco, l'invio deve tornare disponibile una volta sola.
- [x] **B20 · La conferma dei tag può essere più larga dello schermo.**
  [PcWriteDialog](./myeasymp3toiphone/gui/pc_write.py#L47) dispone tutte le caselle su una riga. Con 11 campi
  Qt ha richiesto una larghezza minima di 2.908 pixel nella prova fuori schermo. Usare il
  [FlowLayout già disponibile](./myeasymp3toiphone/gui/widgets.py) o un'area scorrevole. Verificare in italiano e
  inglese a 1366×768 e con ridimensionamento al 150% che tutte le caselle e i pulsanti siano raggiungibili.
- [x] **B21 · I comandi dell'editor PC non seguono la selezione modificabile.** Con un album di due brani scelto
  solo nell'elenco, [Cambia i tag](./myeasymp3toiphone/gui/main_window.py#L1146) era attivo ma l'editor ha ricevuto
  zero brani. Con MP3 e WAV selezionati, [Numera in ordine](./myeasymp3toiphone/gui/tag_editor.py#L165) restava
  attivo a campi bloccati. Usare gli stessi destinatari per pulsante, editor e salvataggio; se non si può procedere,
  spiegare quale selezione serve e non creare modifiche per i file in sola lettura.

### Bug — gravità bassa

- [x] **B22 · Conteggio In attesa non aggiornato.** Dopo la spunta nella tabella PC, la coda contava 1 e il
  filtro ancora 0. Far aggiornare a [set_wanted](./myeasymp3toiphone/gui/main_window.py#L1274) gli stessi contatori
  e le stesse viste degli altri comandi di coda. Provare aggiunta e rimozione con *In attesa* attivo.
- [x] **B23 · Tempo e unità sbagliati per gli album interi.** Per una voce di 25 brani,
  [jobs_seconds](./myeasymp3toiphone/gui/iphone_panel.py#L2165) ha restituito 0 secondi e il riepilogo «Brani: 1».
  Includere file, eliminazioni e brani di servizio nella stima; distinguere azioni, album, brani, playlist e suonerie.
- [x] **B24 · La cache non riprova dopo un errore di scrittura.**
  [TagCache.save](./myeasymp3toiphone/tag_cache.py#L182) azzera l'indicatore delle modifiche prima del salvataggio.
  Dopo un errore simulato, due salvataggi hanno fatto un solo tentativo. Ripristinare l'indicatore in caso di errore;
  alla seconda chiamata, senza altre modifiche, la cache deve essere salvata.

### Robustezza — interventi consigliati

- [x] **Rendere recuperabili le interruzioni.** Aggiungere prove con iPhone simulato nei punti B02, B07 e B11:
  prima dell'eliminazione, dopo l'eliminazione e prima della rilettura finale. Riaprire la coda da disco e controllare
  quali file restano da inviare. Non ripetere automaticamente un'operazione dall'esito incerto.
- [x] **Non riscrivere dati illeggibili come se fossero nuovi.** [read_json](./myeasymp3toiphone/config.py#L193)
  restituisce lo stesso risultato per file assente e file illeggibile. Per impostazioni, coda e modifiche in sospeso
  distinguere i due casi, conservare il file originale e offrire il recupero prima del prossimo salvataggio.
- [x] **Evitare scansioni ripetute durante la selezione.** Per 100 album e 1.000 brani sull'iPhone,
  [whole_album_plan](./myeasymp3toiphone/gui/main_window.py#L1750) ha percorso l'intero elenco del telefono 101
  volte. Indicizzare per album e brano una volta per lettura; verificare che i passaggi completi non crescano con
  gli album scelti e che i conteggi restino uguali, anche con identificativi condivisi.

### Interfaccia — miglioramenti di usabilità

- [x] **Mostrare prima le conseguenze di Applica.** Completare la proposta del 26/11 su *Usa i tag*: indicare
  nella [finestra](./myeasymp3toiphone/gui/apply_dialog.py) quali azioni diventano *Ricopia*, quali altri brani
  saranno coinvolti e quali playlist richiederanno un intervento. Usare la stessa anteprima per *Applica ed esci*,
  con *Annulla* come scelta predefinita.
- [x] **Rendere gestibili anche le azioni bloccate.** Se nessuna voce è pronta, sostituire *Applica 0 azioni*
  con *Vedi coda*. Mostrare per ogni voce il motivo e il rimedio (*Apri cartella*, *Ricollega disco*, *Connetti
  iPhone*). Permettere di rimuovere una sola voce senza dover usare *Annulla tutto*.
- [x] **Mostrare tutti i file prima del Cestino.** Per [copie doppie](./myeasymp3toiphone/gui/check_results.py#L687)
  e [suonerie](./myeasymp3toiphone/gui/ringtones_panel.py#L415) sostituire «… e altri N» dopo il quindicesimo file
  con un elenco completo scorrevole e copiabile. Per gli album evidenziare i brani presenti solo nella copia scelta.
- [x] **Distinguere le fasi della copia.** Nel [riepilogo da iPhone a PC](./myeasymp3toiphone/gui/iphone_panel.py#L2880)
  separare *Scaricati*, *Salvati*, *Già presenti* e *Non salvati*. Includere gli errori di sistemazione finale con
  percorso e motivo. Un brano scaricato ma non salvato non deve essere presentato come copiato.
- [x] **Rendere gli stati leggibili senza colore o mouse.** Affiancare a ⟳ una descrizione accessibile che distingua
  *Tag diversi*, *Aggiornamento in attesa* e *Ricopia in attesa*. Dare un nome accessibile alle ✕. Nel
  [tema](./myeasymp3toiphone/gui/theme.py) il testo bianco sul verde ha contrasto 4,25:1, al passaggio del mouse
  3,10:1: puntare ad almeno 4,5:1 per il testo normale. Provare con tastiera, Assistente vocale e temi chiaro/scuro.
  **Fatto** (14/12/2026): colonna iPhone (scheda PC) e Sul PC (scheda iPhone) a parole per lo screen reader, con
  l'azione in attesa; i titoli in corsivo blu della scheda iPhone hanno la descrizione; ✕ di Applica e dell'editor
  con il loro nome. Contrasto almeno 4,5:1 (`tests/test_accessibility.py`): verde, rosso e blu anche al passaggio
  del mouse, e le note grigie e i testi verdi, rossi e arancioni con un colore per il tema chiaro e uno per lo scuro
  (`theme.note_color`, `ok_color`, `error_color`, `warn_color`). **Da provare a mano**: Assistente vocale sulle
  tabelle e il tema scuro di Windows. Dopo le prove sull'iPhone (14/12/2026): nel tema scuro le caselle vuote hanno
  il bordo chiaro (`theme.ReadableStyle`), e nei due editor dei tag *Salva* è verde e *Annulla* rosso quando ci sono
  modifiche (grigi e spenti senza).
- Dopo Applica la scheda **resta com'è** (scelta dell'utente del 14/12/2026): niente ritorno automatico su
  "(Tutti)" né selezione dei brani toccati.

## Ricopia, album interi, sync_id (02/12/2026)

Fatto: Ricopia toglie prima il brano, aspetta che il database dell'iPhone non lo mostri più, poi copia (un brano tolto
e non ricopiato torna in coda come Copia); avviso *Brani che cambiano album* (artista dell'album diverso dal PC);
un album ricopiato tutto va come album intero; tasto destro *Ricopia gli album interi da PC a iPhone*; un sync_id
condiviso da più righe non si riusa; R26 anche sull'iPhone (D-14); niente blocco dell'interfaccia con molte righe
scelte nella scheda iPhone (17 minuti il 02/12); *Mostra i brani* dei Controlli sceglie gli album del problema.
**Provato sul telefono** il 02/12: i 3 album di un gruppo finiti sotto "Artisti Vari" e gli album di due artisti con
il sync_id 2687 condiviso, ricopiati interi: artisti e album con numeri nuovi, nessun sync_id doppio, nessun brano
di servizio rimasto.

Resta:
- **Da provare sul telefono**: l'avviso *Brani che cambiano album* (Ricopia di pochi brani di un album con l'artista
  dell'album diverso); una Ricopia di un brano solo (toglie, controlla, copia); la copia che non parte dopo
  l'eliminazione (deve tornare in coda come Copia).
- **Invio lento**: prima di ogni sessione (25 brani al massimo, `BATCH_INSERTS`) si riscarica il database
  dell'iPhone (circa 20 MB): 228 brani = una dozzina di sessioni. Da valutare se serve davvero una copia nuova a
  ogni sessione (lo stato e l'ancora del protocollo) o se basta leggere solo quelli.
- **`pending.reconcile_sent` è quadratico**: per ogni Ricopia in coda scorre tutto il registro
  (`MainWindow._sent_since`): circa 6 secondi con 228 voci il 02/12. Un indice per percorso.
- **`blocchi.log` scrive un solo stack per blocco** (`faulthandler.dump_traceback_later(repeat=False)`): un blocco di
  17 minuti ha lasciato una foto sola, dei primi 15 secondi. Con `repeat=True` e un intervallo più largo (30 s) si
  vede dove resta fermo; in più i tempi delle fasi del ridisegno dopo Applica nel registro, se superano un paio di
  secondi.
- "An American Dream" sull'iPhone è sotto "Artisti Vari" con un brano solo: se è l'album di un artista, è lo stesso
  caso (R26 non lo vede con un brano solo).

## Rileggi selezionati e Controlli (fatto il 02/12/2026)

1. **Fatto**: *Applica le correzioni scelte…* è spento mentre il programma rilegge (o fa un'altra operazione).
2. **Fatto**: *Controlla di nuovo questi album* (pulsante e tasto destro), per gli album del PC, prima rilegge dal
   disco solo le loro cartelle (`MainWindow.reload_paths`), poi controlla.
3. **Fatto**: **Rileggi selezionati** (Ctrl+F5) nella scheda PC (le cartelle dei brani, artisti o album scelti) e
   nella scheda iPhone (i file sorgente sul PC dei brani scelti: la musica dell'iPhone è un database solo, si legge
   sempre tutta). Nelle Suonerie no: *Rileggi* legge solo la loro cartella, è già svelto.
   **Da provare sui dati veri**: un album cambiato in TagScanner, poi *Rileggi selezionati*.

## Le proposte dubbie di "Associa sorgenti"

Sui dati veri restano 44 proposte non spuntate (regole senza un candidato chiaro). Controllare cosa ne dice l'AI
della scansione e se i candidati sono giusti (versioni dal vivo, remaster). In attesa: l'utente non ha ancora fatto
*Associa sorgenti* con la build nuova.

## Invio di M4A in Apple Lossless (ALAC) — solo se servirà

Oggi si inviano MP3, FLAC e AAC. ALAC vuole il suo formato di inserimento (rustunes `protocol/alac.rs`: tra
l'altro `gapless_heuristic_info`, `analysis_inhibit_flags`). Per ora non serve: i 20 M4A della musica dell'utente
sono tutti AAC.

## Trovati nelle prove del 26/11/2026

- **Ricerca vuota per una scelta dimenticata** (schede PC e iPhone): un artista scelto prima negli elenchi resta
  attivo e la ricerca dice "0 di N brani" senza dire perché. Dire "0 brani di <artista>: cerca in
  tutti" con un clic che toglie la scelta (o una ricerca nuova la toglie da sola: da decidere). Proposta
  dell'utente: dopo Applica, o tornando sulla scheda, mostrare "(Tutti)" o selezionare i brani appena toccati.
  **Fatto** (14/12/2026): nelle due schede, se la ricerca trova brani fuori dalla scelta, la barra dei filtri dice
  "Cerchi solo in «…»: la ricerca trova altri N brani fuori dalla scelta" con **Cerca in tutti**, che toglie la
  scelta e tiene la ricerca. Dopo Applica la scheda resta com'è (deciso il 14/12/2026: niente "(Tutti)").
- **Compilation dalla scheda iPhone non riunisce un album diviso**: "PROVA Raccolta Due" (3 artisti, senza artista
  dell'album) inviata così diventa 3 album sull'iPhone (un album e un artista dell'album per cantante); *Cambia i tag →
  Compilation* mette `compilation` vero ma gli album restano 3, anche riaprendo l'app. Per riunirli serve lo stesso
  artista dell'album, cioè Ricopia. Correggere il suggerimento della casella (oggi fa credere che la spunta riunisca)
  e, se i brani scelti sono in album diversi dell'iPhone, proporre Ricopia con "Artisti Vari".
  **Fatto** (14/12/2026): il suggerimento dice cosa fa davvero; dopo Compilation dalla scheda iPhone un messaggio
  dice in quanti album sono i brani e la strada giusta (scheda PC: Compilation e artista dell'album "Artisti Vari",
  poi Ricopia). La Ricopia non parte da sola: va scelta dalla scheda PC.
- **"Anche sull'iPhone" che non fa niente in silenzio** (editor della scheda PC): con la sola spunta Compilation, già
  presente sull'iPhone, `queue_files(…, UPDATE)` non trova differenze e non mette niente in attesa senza dirlo.
  Dire "Anche sull'iPhone: niente da fare, sull'iPhone hanno già questi tag" (o quanti sono andati in attesa e
  perché gli altri no). Nella finestra di Applica, un *Usa i tag* che cambia artista o artista dell'album diventa
  Ricopia (`plan_updates`): dirlo già nella riga, non solo al momento di applicare.
  **Fatto** (14/12/2026): se non tutti i brani vanno in attesa, un messaggio dice quanti e perché gli altri no
  (già con questi tag, abbinati solo per i tag, non sull'iPhone…); in Applica la riga dice "diventa Ricopia".
- **Album doppio "AA.VV." / "Artisti Vari"** (letto nel database dell'iPhone il 26/11/2026): "100 Greatest Male
  Voices" ha **due righe `album` con lo stesso `sync_id` 3526**: una con artista dell'album "Artisti Vari" (93 brani),
  una con "AA.VV." (7 brani). I 7 brani hanno come artista dell'album del brano "Artisti Vari": solo la riga dell'album
  dice "AA.VV.". Il programma legge l'artista dal brano e raggruppa per `sync_id`, quindi vede un album da 100; l'app
  Musica usa la riga dell'album e ne mostra due. Brani vecchi (pid bassi), origine non chiara. Da fare: un controllo
  (in *Controlla la musica* dell'iPhone) per album con lo stesso `sync_id` in più righe, o con l'artista della riga
  diverso da quello dei suoi brani, che proponga Ricopia di quei brani; provare la Ricopia sui 7.
  **Fatto** (filtro *Nell'album sbagliato sull'iPhone*, pulsante *Rimetti nell'album giusto*): sui dati veri 26 brani
  in 3 album. **Risolto** (02/12/2026): nel database dell'iPhone non c'è più nessun album (né artista dell'album)
  con lo stesso `sync_id` su più righe.
- **L'elenco Compilation dell'app Musica** segue `album.all_compilations`, non la spunta dei brani: *Cambia i tag →
  Compilation* (`update_track`) cambia `item.is_compilation` ma non l'album ("PROVA Album Uno": brani 1, album 0, non
  compare tra le Compilation). Un invio o una Ricopia con Compilation e artista dell'album lo fa ricalcolare
  ("PROVA Raccolta Due" riunita: `all_compilations` 1). Quindi Compilation dalla scheda iPhone dovrebbe diventare
  una Ricopia (o dirlo). **Fatto** (14/12/2026): lo dice (vedi sopra, Compilation dalla scheda iPhone).
- Prova 3 del 26/11/2026: "PROVA Raccolta Due" (3 album, uno per cantante) con artista dell'album e Compilation
  cambiati nella scheda PC, *Anche sull'iPhone* → Applica (Usa i tag diventato Ricopia): un album solo. Restano 3 righe
  `album` vuote (una per cantante), invisibili nell'app.
- **Doppioni sull'iPhone** (26/11/2026, fatto: filtro *Doppioni: stessa canzone nello stesso album*, pulsanti
  *Togli le copie in più* e *Tieni questa copia*, `phone_duplicates`; il filtro *Stessa canzone in più album* è stato
  tolto perché non serviva a niente: le copie nelle raccolte sono legittime, il riquadro dei tag le nomina; se un
  giorno serve spazio: copie vicine, colonna "Anche in", *Togli dalle raccolte*). Sull'elenco
  salvato: 81 canzoni doppie nello stesso album, 82 copie da togliere. Erano nati così: il 24/11 alle 12:11-12:16
  (versione 0.1.33) lo stesso file mandato due volte, a volte nello stesso secondo (Gazzè *Platinum Collection* CD3,
  Supertramp *Breakfast in America*); il 25/11 alle 13:45:52 un invio di 17 brani che c'erano già, senza togliere i
  vecchi (probabilmente una Ricopia rimasta in coda, prima di 8ff0d4b; dal log non si capisce); *The Wall* da due
  cartelle del PC; FLAC + MP3 dello stesso album (Tina Turner, Guccini, Falco). Da ora un invio di un brano che
  sull'iPhone c'è già nello stesso album è una Ricopia (`send_plan`). **Da provare sul telefono**: *Togli le copie
  in più* su tutti, poi Applica; un invio di un album già presente (deve sostituire, non aggiungere). Sui 15 brani di
  Gazzè CD3 i titoli sull'iPhone sono sbagliati (tutti "Comunque Vada" o "Un uomo diverso"): da sistemare i tag.
- **Riquadro dei tag tagliato** (scheda iPhone): la casella "Anche sul PC: …" su una riga sola allargava il riquadro;
  corretto (casella corta, spiegazione in una riga che va a capo; lo stesso per "Anche sull'iPhone" nella scheda PC).

## Ascolta il brano (richiesta del 26/11/2026)

Il formato del file sotto la copertina è fatto (26/11/2026, al minimo per scelta dell'utente: formato, codec e
compressione, `tags.audio_format`, letti dal file solo per il brano selezionato, niente cache). Restano possibili:
lo stesso nella scheda iPhone; un filtro o una colonna dei brani sotto una certa qualità.

1. **Ascolta il brano** come per le suonerie: doppio clic su un brano della tabella (oggi il doppio clic non fa niente)
   e una voce *Ascolta* nel tasto destro. Serve un controllo visibile per fermarlo: una riga "▶ In ascolto: Artista —
   Titolo  ■ Ferma" (sotto l'immagine nel riquadro a destra, o nella barra in basso), che resta finché suona; un altro
   doppio clic cambia brano, *Esc* o ■ lo ferma, si ferma anche chiudendo il programma.
   - Il lettore delle suonerie (`gui/ringtone_dialog.py`: ffmpeg → WAV temporaneo → `winsound`, senza QtMultimedia)
     va bene per pochi secondi; per un brano intero il WAV è grande (~40 MB per 4 minuti) e va preparato prima di
     suonare (attesa), e `winsound` non sa mettere in pausa né andare avanti: solo suonare e fermare. Da valutare:
     preparare solo i primi 30-60 s (ascolto di prova) o tutto il brano in sottofondo; oppure un lettore che legga
     direttamente il file (QtMultimedia: +20 MB nella build, il motivo per cui le suonerie non lo usano).
   - Anche nella scheda iPhone per un brano con la sorgente sul PC (si suona il file del PC); senza sorgente, leggendo
     il file dall'iPhone come fa *Crea una suoneria*.

## Suonerie (fatto il 26/11/2026)

**Prova a mano sul telefono** (iOS 27.2.1, script nella cartella temporanea della sessione): `Ringtones.plist` via AFC
non serve più (sull'iPhone era vuoto); le suonerie passano da una sessione ATC della classe **Ringtone** (file delle
operazioni firmato in `/iTunes_Control/Ringtones/Sync`, ancora in `Ringtones/SyncAnchor.plist`), come go-tunes.
Inviata "PROVA suoneria" (8 s): compare in Impostazioni → Suoni e suona; poi tolta con `delete_track`: sparita.
Sull'iPhone restano le due suonerie dell'utente fatte sul telefono (in `/Purchases`) e 3 `.m4r` del 2019 non
registrati (resti). Un file delle operazioni di un altro programma (22/03/2026, 3 eliminazioni) è stato consumato
dall'iPhone alla prima richiesta di sincronizzazione; le sue firme sono state tolte (copia nella cartella della
sessione).

Fatto: *Crea una suoneria…* (schede PC e iPhone; forma d'onda, inizio e fine, dissolvenze, ascolto con ffmpeg +
winsound invece di QtMultimedia: ~20 MB in meno nella build), scheda **Suonerie** (Invia come suoneria e Elimina
dall'iPhone in attesa fino ad Applica; Copia da iPhone a PC, Ascolta, Rinomina, Sposta nel cestino), *Impostazioni →
Suonerie* (cartella, ffmpeg: vuoto = PATH), cartella delle suonerie esclusa dalla scheda PC.

**Da provare con l'iPhone attaccato** (build nuova): invio e eliminazione da Applica, insieme ad azioni sulla musica
nello stesso Applica; il catalogo `/iTunes_Control/iTunes/Ringtones.plist` che il programma ora scrive (l'iPhone non
lo legge: serve a riconoscere le suonerie messe da un computer); *Crea una suoneria* da un brano dell'iPhone senza
sorgente sul PC (si legge dall'iPhone). Da decidere: i 3 `.m4r` resti del 2019 (LXGU, PLGD, SIOL: "04 Time", "06
Money" e uno senza titolo) si potrebbero togliere via AFC, oggi la scheda li mostra soltanto.

## `$NOME` in tutti i campi di percorso (Impostazioni)

Il campo del percorso di ffmpeg accetta già `$NOME` e `%NOME%` (espansi quando si usa, ma senza un campo che mostri il
valore espanso, e senza una variabile d'ambiente sua: l'utente ha scelto "vuoto = PATH"); lo stesso per **tutti** i
percorsi delle Impostazioni: cartelle della musica, Libreria, cartelle escluse, cartella delle suonerie. Oggi
`config._expanded` espande già `%NOME%`, `$NOME` e `~` per Libreria e cartelle della musica, ma solo se scritti a mano
in `settings.json`: le Impostazioni le scelgono con la finestra delle cartelle e non lasciano scrivere; le cartelle
escluse (`hidden_folders`) non si espandono. Serve: un campo di testo accanto a ogni scelta, si salva il `$NOME`, le
Impostazioni e *Informazioni* mostrano anche il valore espanso; una variabile che manca lo dice. Un nome nuovo (per
esempio per ffmpeg) si chiede all'utente e va nella tabella delle variabili, `environment.VARIABLES` e il
`.TEMPLATE.env`; README "Quale valore vince".

## Da provare con l'iPhone attaccato (solo brani PROVA, poi tolti)

Fatto e provato senza telefono (test e finestre di prova); da confermare sul telefono vero:
- **Compilation in Cambia tag**: `update_track` con `is_compilation` (rustunes lo accetta ma non l'ha verificato):
  il brano cambia spunta? L'album nell'app Musica si raccoglie? Se no, la finestra lo spiega già (Rimpiazza).
- **Brani fantasma**: la lettura delle cartelle F00… (`iphone._music_files`) e il brano `F05/W0084007.mp3` segnato
  *senza file* (lo elimina l'utente).
- **Applica** (passo 5): invio, eliminazione e aggiornamento in una volta, poi le spunte in attesa che spariscono.
- **Modifica dei tag dal PC** su un brano collegato: Cambia tag per titolo e album, Rimpiazza per l'artista, il
  promemoria delle playlist.
- **Playlist per artista** (`insert_playlist`, `delete_playlist`: rustunes li ha provati su un telefono, ma solo
  con playlist di 1-42 brani): prima **Prova** ("♪ PROVA", una playlist vera di decine o centinaia di brani, in
  ordine?), poi il piano completo. Controllare che le playlist di CopyTrans abbiano un `sync_id` (se risultano tutte
  "fatte sull'iPhone", il computer non le può cancellare) e il messaggio finale se Sincronizza libreria è attiva.
- **Album e artisti che l'iPhone tiene con il nome vecchio** (prove del 24/11/2026 con l'album "PROVA Raccolta 01"
  di "PROVA ARTISTA", script nella cartella temporanea della sessione):
  - l'iPhone riconosce album e artisti per nome (maiuscole e "01"/"1" non contano) e tiene la grafia che ha già;
  - togliere tutti i brani non basta: album e artista restano nel database, vuoti (nell'app non si vedono). Non
    li toglie né il riavvio, né una sessione che toglie 3 o 19 brani. `delete_album` e `delete_artist` l'iPhone
    li ignora (rustunes, docs/05);
  - reinviare con un nome scritto diversamente e un identificativo nuovo riusa la riga vuota con il nome vecchio;
    lo stesso con *Cambia tag* (`update_track` con album e `album_pid` nuovi): la riga prende il nuovo
    identificativo, il nome resta.
  - un brano scritto "PROVA Raccolta 1" di "PROVA Artista", inviato nello stesso album mentre ha ancora i suoi
    brani: il nome resta. Per album e artisti dell'album vince la prima grafia (per gli artisti dei brani rustunes
    ha visto vincere l'ultima). Un album non si rinomina sul posto: nessun comando lo fa (`update_album` è ignorato
    come `delete_album`).
  - **La pulizia si provoca**: una sessione che toglie 100 brani ha cancellato tutti gli album e gli artisti vuoti
    (anche quelli rimasti dalle sessioni prima), come in rustunes (docs/05, "Group collection in a 100-target
    session"; la regola esatta non è nota: rustunes ha visto pulire anche con 16 brani e non pulire con 90). Dopo,
    l'album reinviato come "PROVA Raccolta 1" di "PROVA Artista" ha preso il nome nuovo.
  - La correzione della grafia (`phone_actions.align_spelling`) è fatta e ora è dentro ogni aggiornamento dal PC
    (`IPhonePanel.split_for_spelling`: niente comando a parte, su richiesta dell'utente); **provata sul
    telefono** il 24/11/2026 come comando a parte: "PROVA Raccolta 1" di "PROVA Artista" è diventato "PROVA Raccolta 01" di "PROVA
    ARTISTA" (album e artista dell'album insieme), 97 brani di servizio inviati e tolti, nessuno rimasto, 17 s in
    tutto; la sessione ha cancellato anche le altre righe vuote. L'utente ha visto il nome nuovo nell'app. **Provata
    dalla finestra su album veri** il 02/12/2026 (*Ricopia gli album interi*, vedi in cima). Sull'iPhone restano vuoti (invisibili) "PROVA
    Raccolta 01" e "PROVA ARTISTA".
- **Prove del 26/11/2026** (brani finti in `C:\temp\PROVA-myEasyMP3toIPhone`, album "PROVA Album Uno" di "PROVA
  Artista"): *Copia da PC a iPhone* di 3 brani + **Applica**: ok; con l'app Musica aperta l'album nuovo è comparso da
  solo, senza chiuderla. *Cambia i tag* con Compilation sui 3 brani: ok (nel database dell'iPhone `compilation`
  vero, colonna Sul PC ⟳, 3 azioni applicate); nell'app Musica nessun cambiamento visibile, nemmeno riaprendola: con un
  solo artista e l'artista dell'album scritto l'album resta sotto quell'artista. Da provare con "PROVA Raccolta Due"
  (artisti diversi, senza artista dell'album).
- **App Musica che non si aggiorna da sola**: dopo ogni scrittura il programma manda l'avviso di fine
  sincronizzazione di iTunes (`com.apple.itunes-mobdev.syncDidFinish`, `iphone.post_sync_finished`). Con l'app
  Musica aperta: se si aggiorna da sola, togliere dal messaggio finale l'invito a chiuderla e riaprirla; se no,
  provare anche `syncWillStart` all'inizio della sessione.

## Copertine degli album (24/11/2026)

Sull'iPhone 59 album su 234 non avevano l'immagine dell'album: tutti messi da altri programmi (i brani hanno la
copertina, all'album manca la riga `best_artwork_token`); i 90 album con brani inviati da qui ce l'hanno tutti.
Due album veri rimpiazzati dal PC: l'immagine c'è, confermato nell'app. Fatto *Sistema le
copertine (PC → iPhone)*. Restano:
- 7 album senza sorgente sul PC (non c'erano più): l'utente li ha salvati dall'iPhone sul PC, ora associati e con
  la copertina nei file; manca *Sistema le copertine* su quei 56 brani;
- i 2 album con la copertina in scala di grigi si vedono nell'app (controllato dall'utente il 24/11/2026): il
  problema delle miniature vuote che rustunes descrive qui non c'è, niente da fare;
- le copertine in un'immagine a parte nella cartella (`folder.jpg`, `cover.jpg`) non si usano ancora; sui dati veri
  nessun album senza immagine ne aveva bisogno.

## Da provare con l'AI locale (Ollama acceso)

- *Controlla la musica* → **Brani duplicati**: le 368 coppie dubbie (versioni live, remix…) sulla collezione vera;
  controllare qualche risposta.
- **Artisti scritti in modi diversi**: i 22 gruppi dubbi, con e senza MusicBrainz.
- In inglese, i motivi dell'AI devono arrivare in inglese.

## Da provare sui dati veri (le novità del 22/11/2026)

Fatto e provato con i test (risposte finte, nessuna rete tranne una prova di Deezer e Apple Music); da guardare sulla
musica vera:
- **Tutti i tipi di tag** (ID3v2 → APEv2 → ID3v1, WMA/WAV/AIFF in sola lettura): l'MP3 d'esempio che nella scheda
  PC era senza tag è stato cancellato. Trovarne un altro che TagScanner legge e il programma no, e vedere cosa dice
  *Tag letti da* nell'editor. Alla prima apertura gli MP3 della cache con un campo vuoto si rileggono.
- **Associa sorgenti** con il nome della cartella: quanti brani trova senza impronta sulla Libreria vera, e se i
  *molto probabile* sono giusti. Provare anche *Tutta la Libreria* e i brani selezionati che hanno già una sorgente.
- **Sul PC** nella scheda iPhone: ✔/⟳ per le sorgenti fuori dalla cartella aperta (quanto ci mette con migliaia di
  brani su un disco esterno), ≈ e il filtro *Da rivedere*, ✖, *Associa le probabili*.
- **Sorgenti proposte in rosso** (album intero in una cartella): quante ne trova sulla Libreria vera, se sono giuste,
  *Associa questa sorgente*. **Allinea i tag** nei due versi, con l'iPhone attaccato (solo brani PROVA).
- **Verifica album online**: Deezer e Apple Music sulla Libreria vera (album italiani: il negozio Apple è quello di
  Windows), l'ordine dei servizi, *Ferma*, la finestra dei risultati non modale. Discogs con `DISCOGS_TOKEN`
  impostata. L'AI per le edizioni dubbie con Ollama acceso.

## Versione per macOS (da valutare)

Analisi del 24/11/2026, solo leggendo il codice: su un Mac non è ancora stato provato niente.

**Cosa va già bene.** PySide6, pymobiledevice3, mutagen, keyring (sul Mac usa il Portachiavi) e la cartella dati
`~/.myEasyMP3toIPhone` funzionano anche su macOS. Il protocollo verso l'iPhone (ATC, AFC) è lo stesso. Sul Mac il
servizio che parla con l'iPhone (usbmuxd) fa parte del sistema: non c'è da installare il driver di Apple come su
Windows. Le parti scritte solo per Windows sono poche:
- `albumcheck.store_country`: legge il paese da Windows con `ctypes.windll`, e sul Mac oggi risponde sempre `US`.
  Serve `QLocale` o `locale`.
- `gui/file_actions.open_in_explorer`: Esplora risorse. Sul Mac va `open -R`.
- I testi che nominano Windows: Gestione credenziali, `%USERPROFILE%`, variabili di Windows, Esplora risorse,
  "Dispositivi Apple". Vanno resi neutri o scelti secondo il sistema.
- Le variabili d'ambiente: un programma aperto dal Finder non vede quelle di `.zshrc`, quindi sul Mac vale soprattutto
  il file `myEasyMP3toIPhone.env` della cartella dati. Da spiegare nel README.
- Percorsi: i limiti di Windows (230 caratteri, nomi riservati) sul Mac non servono ma non fanno danni. I percorsi del
  registro della provenienza scritti da un PC Windows sono già "di un altro computer".

**Cosa costa.**
1. **Un Mac.** PyInstaller non costruisce per macOS da Windows: build e prove si fanno su un Mac (Apple Silicon;
   per i Mac Intel serve una seconda build o una build universale). In alternativa una macchina macOS di GitHub
   Actions per la sola build, ma le prove con l'iPhone vogliono un Mac vero.
2. **La build e la distribuzione.** Un `.app` (PyInstaller `--windowed`, icona `.icns`) in un `.dmg`.
   `vscode_deploy.py` è condiviso e pensato per Windows (zip, cartella di installazione): per il Mac serve uno script
   a parte (non si cambia qui).
3. **La firma di Apple (facoltativa).** Senza l'Apple Developer Program (99 $ all'anno) il programma non è firmato né
   notarizzato. Per uso personale basta aprirlo la prima volta con tasto destro → Apri (o `xattr -dr
   com.apple.quarantine`). Per distribuirlo ad altri la firma serve.
4. **Il rischio più grosso: il Finder.** Sul Mac, quando colleghi l'iPhone, il Finder (AMPDevicesAgent) apre da solo
   una sessione di sincronizzazione. Va provato se occupa il canale ATC e blocca gli invii del programma, e se
   "Gestisci manualmente musica" va attivato anche dal Finder. Se il Finder può sincronizzare da solo, l'avviso "non
   premere Sincronizza" vale anche lì.
5. **Le prove.** Tutte quelle con l'iPhone attaccato (sezione sopra), di nuovo sul Mac.

**Stima.**
- Codice: 1-2 giorni.
- Build e pacchetto `.app`/`.dmg`: 1-2 giorni.
- Prove con l'iPhone su Mac: 1 giorno, di più se il Finder dà problemi.
- Spese: nessuna se c'è già un Mac e il programma serve solo a te; altrimenti il Mac e i 99 $ all'anno per la firma.
- Da decidere prima: per chi è la versione Mac (solo tu o anche altri) e se c'è un Mac per le prove.

## Cartella dati su OneDrive, più PC uno alla volta (bassa probabilità)

Analisi del 26/11/2026, solo leggendo il codice. Programma installato su ogni PC; cartella dati con
`MYEASYMP3TOIPHONE_HOME=%OneDrive%\myEasyMP3toIPhone` (variabile di Windows su ogni PC: `%OneDrive%` si espande).

**Va già.** Il registro della provenienza ha una copia sull'iPhone e si unisce a ogni connessione (ripara anche una
copia OneDrive vecchia); cartelle della musica per computer; elenco e impronte dell'iPhone, Cartelle preferite (nomi),
profili AI e le azioni in attesa per brano dell'iPhone valgono ovunque. Le chiavi sono nella Gestione credenziali di
ogni PC: da riscrivere su ognuno, o `$NOME`.

**Il nodo: un brano ha una sola sorgente** (`provenance.Link`: un PC, un file). Su PC-B un brano di PC-A è "PC-A":
niente ✔/⟳, Ricopia, Usa i tag; *Associa sorgenti* non lo propone; associarlo a mano toglie la sorgente a PC-A (vince
la riga più recente). Strade: con gli stessi percorsi sui due PC basta "PC-B ha la stessa musica di PC-A"; con percorsi
diversi servono collegamenti per computer, quello di PC-B ricavato con l'impronta (solo se è la stessa copia del file;
per rip diversi restano le regole, confermate). Cambia il formato del registro anche sull'iPhone: oggi una versione
vecchia ignora un registro di altro formato e riscrive il suo sull'iPhone, perdendo le righe nuove.

**Dati legati ai percorsi di un PC.** `modifiche_tag.json` e le voci per file di `iphone_in_attesa.json` (una Ricopia
in attesa con un file di PC-A fallirebbe da PC-B): serve il nome del PC. `hidden_folders`, `last_*`, posizione della
finestra: da dividere per computer. `library_dir`: un PC senza le sue cartelle userebbe la Libreria dell'altro.
`cache_tag.json` (15 MB, mai pulita, riscritta tutta a ogni salvataggio): meglio una per PC fuori da OneDrive.

**OneDrive.** Il lucchetto `myEasyMP3toIPhone.instance.lock` (`setStaleLockTime(0)`): un lucchetto rimasto da un altro
PC non si riconosce come vecchio, PC-B non parte (da provare); può invece dire "aperto su PC-A". Ritardo e copie in
conflitto (`settings-PCB.json`) se si cambia PC troppo in fretta. `os.replace` può fallire mentre OneDrive tiene il file
(il registro non lo gestisce): riprovare. Cartella dati "Sempre su questo dispositivo"; log a rotazione e `Backup\`
meglio sul PC; il `.env` con chiavi in chiaro viaggerebbe.

**Versioni diverse.** Nessun controllo per dati di formato più nuovo: una versione vecchia potrebbe riscrivere vuoti i
file che non sa leggere. Serve "dati di una versione più nuova: aggiorna il programma".

**Ordine.** 1) controllo delle versioni, avviso "aperto su PC-A", salvataggi che riprovano; 2) cache, log e backup
fuori da OneDrive, impostazioni dei percorsi per computer; 3) azioni in attesa e modifiche dei tag con il PC;
4) collegamenti per computer nel registro (il pezzo grosso). Da sapere prima: stessi percorsi sui due PC? Copie
identiche dei file o rip diversi?
