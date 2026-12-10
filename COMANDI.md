# Legenda dei comandi (`python manage.py ...`)

Tutti i comandi si lanciano dalla cartella del progetto, con l'ambiente attivo:

```
cd ~/Documenti/controlli
source .venv/bin/activate
```

Per l'aiuto di un comando: `python manage.py NOME --help`.

## Dopo ogni `git pull`

| Che cosa voglio fare | Comando |
|---|---|
| Aggiornare le tabelle del database | `python manage.py migrate` |
| Aggiornare ruoli e diritti (quando cambiano) | `python manage.py crea_ruoli` |
| Eseguire le prove | `python manage.py test` oppure, per alcune app, `python manage.py test elaborazione archivio` |
| Avviare l'applicativo | `python manage.py runserver` |
| Avviare l'applicativo insieme al processo che esegue i lavori lanciati dall'interfaccia | `./avvia.sh` |
| Avviare solo il processo dei lavori (per esempio su un'altra macchina) | `python manage.py esegui_lavori --tipi elabora_file` |

## Prima installazione

| Che cosa voglio fare | Comando |
|---|---|
| Creare l'utente amministratore | `python manage.py createsuperuser` |
| Caricare le decodifiche (classi ISTAT, tipi di identificativo, attività) | `python manage.py carica_decodifiche` |
| Caricare il catalogo delle entità da estrarre | `python manage.py carica_catalogo` |
| Caricare le regole di rischio di partenza | `python manage.py carica_regole` |

Questi tre "carica" si possono rilanciare: non toccano ciò che è già stato modificato a mano.

## File caricati: lettura ed estrazione

| Che cosa voglio fare | Comando |
|---|---|
| Elaborare tutti i file in attesa | `python manage.py elabora_coda` |
| Elaborarne al massimo N (per le prove) | `python manage.py elabora_coda --massimo 1` |
| Lavorare per un tempo limitato (processo notturno) | `python manage.py elabora_coda --minuti 240` |

Serve il modello locale avviato in Unsloth Studio e la chiave nella variabile
`UNSLOTH_STUDIO_AUTH_TOKEN` (o nel file `.env`). Senza modello i file di testo passano
dalle sole regole e restano da elaborare; le scansioni aspettano.

## Anagrafica delle società e indice a regole

| Che cosa voglio fare | Comando |
|---|---|
| Importare attività, dipendenti e fatturato per periodo da un CSV | `python manage.py importa_anagrafica percorso/file.csv --fonte "da dove viene"` |
| Calcolare l'indice di rischio a regole sui dati reali | `python manage.py calcola_indici` |
| Rimettere in ordine i nomi delle società (prevale l'anagrafica ufficiale) | `python manage.py allinea_denominazioni` |

`calcola_indici` aggiorna da solo la fotografia dei dati reali: dopo, la chat usa i dati reali.
Un file di esempio con dati inventati è in `indici/esempio_anagrafica.csv`.

## Analisi di rete (app grafo)

| Che cosa voglio fare | Comando |
|---|---|
| Vedere versioni di codice, schema e calcolo, e quale coppia calcolo/dati è in uso | `python manage.py grafo_versioni` |
| Prendere la fotografia dei dati reali senza calcolare nulla | `python manage.py grafo_dati_reali` |
| Capire perché una società non ha rapporti nella mappa o nella chat | `python manage.py grafo_diagnosi 10276` |
| Addestrare la GNN e calcolare i punteggi (oggi sui dati simulati) | `python manage.py grafo_calcolo` |
| Calcolare le spiegazioni richieste dalla chat e rimaste in coda | `python manage.py grafo_calcolo --spiegazioni` |
| Fare una domanda senza la chat (prova degli strumenti) | `python manage.py grafo_consulta "quali sono le aziende più rischiose?"` |
| Produrre la mappa investigativa di una società | `python manage.py grafo_mappa --soggetto "nome o numero"` |

`grafo_calcolo` richiede le librerie di `grafo/requirements-calcolo.txt` (torch e simili).

## Chat (Unsloth Studio)

| Che cosa voglio fare | Comando |
|---|---|
| Creare un token personale per un utente (ripiego: la via normale è l'accesso OAuth dal browser) | `python manage.py grafo_token NOME_UTENTE --etichetta "pc ufficio"` |
| Avviare il server MCP su un solo computer, senza rete (solo prove) | `python manage.py grafo_server_mcp` |

Il servizio MCP vero non ha un comando: è una pagina dell'applicativo
(`/grafo/mcp/`) ed è attivo quando gira `runserver`.

## Sequenze tipiche

Provare un documento dall'inizio alla fine:

```
python manage.py runserver            # in un terminale; caricare e confermare il file dall'interfaccia
python manage.py elabora_coda --massimo 1     # in un altro terminale
# dall'interfaccia: "Testo ed entità estratte", controllare ruoli ed entità, chiudere la revisione
python manage.py calcola_indici       # porta documenti e società nell'analisi di rete
python manage.py grafo_versioni       # controlla quale coppia calcolo/dati è in uso
```

Aggiornare i dati delle società:

```
python manage.py importa_anagrafica nuovo_file.csv --fonte "Camera di Commercio 2026"
python manage.py calcola_indici
```

## Lo stesso, dall'interfaccia: la sequenza

L'Amministratore lancia tutto dalla scheda "Aggiornamento dati" della pagina iniziale (o da
`/lavori/`). I pulsanti sono in un posto solo e nell'ordine in cui vanno usati; registrano la
richiesta, che viene eseguita dal processo `esegui_lavori` (deve essere acceso).

**Percorso dei dati reali**

| Passo | Dall'interfaccia | Da comando | Che cosa aggiorna |
|---|---|---|---|
| 1 | Caricare i file (lo fa l'ispettore) | - | I file in archivio |
| 2 | Elabora i file in attesa | `python manage.py elabora_coda` | Lo stato dei file; niente ancora nel grafo |
| 3 | Rivedere e confermare i documenti (lo fa l'ispettore) | - | I documenti confermati |
| 4 | Importa l'anagrafica da CSV | `python manage.py importa_anagrafica file.csv` | L'anagrafica per periodo |
| 5 | Aggiorna il grafo e calcola gli indici | `python manage.py calcola_indici` | Ciò che leggono chat, mappa, classifica e spazio degli indici |

I passi 1-3 portano i rapporti fra società, il passo 4 i dati per le regole: sono indipendenti, e il
passo 5 li usa entrambi. **Il passo 5 va rilanciato ogni volta che si conferma un documento o si
importa un'anagrafica**: finché non lo si fa, chat e mappa mostrano la situazione precedente.

**Che cosa entra oltre ai documenti confermati.** Accanto al passo 5 ci sono due caselle: "documenti non
ancora confermati" e "anche da file con lettura incompleta". In fase di prova sono spuntate (impostazione
`CALCOLO_AMMETTE` in `config/settings.py`); i rapporti che ne vengono sono segnati "(non verificato)" e
tratteggiati in mappa e nello spazio degli indici. Da comando: `python manage.py calcola_indici --solo-verificati`
usa i soli documenti confermati.

**Rete simulata (prototipo)**: "Calcola la GNN (dati simulati)" (`grafo_calcolo`) e "Calcola le
spiegazioni in coda". Lavorano su una rete inventata dal programma: non leggono né i file caricati
né l'anagrafica, e non cambiano ciò che si vede delle società vere.

**Strumenti di servizio**, fuori sequenza: "Riallinea le denominazioni" (`allinea_denominazioni`) e
"Fotografa i dati reali senza calcolare" (`grafo_dati_reali`), che è la sola prima parte del passo 5
e serve per un controllo: la sua fotografia non è usata da chat e mappa finché non si fa il passo 5.

## Archivio di prova (dati simulati)

Per collaudare l'analisi senza aspettare le indagini vere: società, fatture, visure e indagini
**inventate**, con dentro comportamenti irregolari noti (`indici/prova.py` dice quali e che traccia
lasciano). Va in un **database a parte**: il comando si rifiuta dove ci sono già società.

```bash
createdb controlli_prova
export CONTROLLI_DB_NAME=controlli_prova        # vale per questo terminale: tutti i comandi usano il database di prova
python manage.py migrate
python manage.py createsuperuser                # per esempio: admin
python manage.py crea_archivio_di_prova --assegna-a admin --verita ~/verita_prova.csv
python manage.py calcola_indici                 # fotografa i dati e calcola l'indice a regole
./avvia.sh                                      # l'applicativo sul database di prova
```

| Che cosa | Comando |
|---|---|
| Vedere che cosa creerebbe, senza scrivere | `python manage.py crea_archivio_di_prova --solo-progetto` |
| Più o meno società (da 60 a 9000; predefinito 600) | `--societa 1200` |
| Un archivio diverso (lo stesso seme dà lo stesso archivio) | `--seme 2` |
| Tornare ai dati veri | chiudere il terminale, oppure `unset CONTROLLI_DB_NAME` |
| Buttare l'archivio di prova | `dropdb controlli_prova` |

`--assegna-a` serve perché le indagini le vede solo chi vi è assegnato. `--verita` scrive, fuori
dall'archivio, quale comportamento è stato piantato in ogni società: è il termine di confronto per
giudicare ciò che l'analisi trova. Dietro i file dell'archivio di prova non c'è un PDF: la pagina
di un file non mostra l'originale.

## Che cosa NON si fa con un comando

- Caricare file, rivedere entità e ruoli, cancellare un file: dall'interfaccia (`/archivio/`).
- Modificare regole di rischio, catalogo delle entità, decodifiche, utenti e ruoli: dall'amministrazione (`/admin/`).
- Parametri e restrizioni dell'analisi di rete: dal cruscotto (`/grafo/cruscotto/`).
- Vedere le società in tre dimensioni, con indice a regole e scostamenti: dalla pagina `/indici/spazio/`.
