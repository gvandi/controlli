"""
ARCHIVIO DI PROVA (DECISIONI.md, n. 111): società, documenti, visure e indagini SIMULATI, per
collaudare l'analisi di rete sui "dati reali" senza aspettare le indagini vere.

Tutto ciò che questo modulo scrive è inventato: nomi, codici, importi, persone. Nessun dato reale.
Serve un DATABASE A PARTE (vedi COMANDI.md): il comando si rifiuta di scrivere dove ci sono già società.

    progetta(societa, seme)   -> il progetto dell'archivio, senza toccare il database (non usa Django):
                                 lo stesso seme dà lo stesso archivio
    scrivi(progetto, ...)     -> lo scrive nelle tabelle vere, passando dove può dai servizi dell'applicativo

CHE COSA C'È DENTRO. Una rete di società "normali" che comprano da fornitori plausibili, e in mezzo
quattro gruppi con un comportamento irregolare. Per ciascun gruppo è scritto qui sotto quale traccia
lascia nei dati: è ciò che un calcolo può, o non può, imparare.

    falsa_fatturazione     "cartiere": commercio all'ingrosso, nessun dipendente, fatturato alto;
                           molte fatture di importo tondo verso pochi clienti, quasi nessun acquisto.
    triangolazione         terne di società con lo stesso amministratore che si fatturano in cerchio
                           (A->B->C->A) importi quasi uguali a pochi giorni di distanza.
    fuori_oggetto_licenza  attività dichiarata di servizi alla persona, ma vendite da grossista verso
                           molti negozi. La traccia è debole: il programma non legge ancora CHE COSA
                           è stato venduto (le righe dei documenti), solo a chi e per quanto.
    prodotti_diversi_dal_pubblicizzato
                           NESSUNA traccia nei dati: servirebbero i prodotti pubblicizzati e quelli
                           venduti. Sono qui apposta: un calcolo onesto su questo tipo non deve
                           trovare nulla; se "trova" qualcosa sta imparando altro.

Non tutte le società irregolari sono state "scoperte": una parte è stata indagata (irregolarità
definitiva, in lavorazione o annullata), le altre no, e sono quelle che l'analisi dovrebbe far
emergere. Una parte delle società normali ha un controllo chiuso senza rilievi. La verità intera
sta solo nel progetto ("verita"), e il comando la può scrivere in un file CSV a parte.
"""
import datetime
import hashlib
import random

NORMALE = ""
TIPI = ("falsa_fatturazione", "triangolazione", "fuori_oggetto_licenza", "prodotti_diversi_dal_pubblicizzato")
PERIODO = "2025"
PRIMO_COE = 70001
UTENTE_DI_PROVA = "analista_prova"
TITOLO_DOCUMENTI = "ARCHIVIO DI PROVA - fatture simulate"
TITOLO_VISURE = "ARCHIVIO DI PROVA - visure simulate"

# (codice attività, come si chiama nel nome, oggetto sociale, dipendenti minimi e massimi, fatturato per dipendente)
SETTORI = (
    ("10.71", "Forno", "produzione di pane e prodotti di pasticceria", 2, 25, 70_000),
    ("25.62", "Meccanica", "lavori di meccanica generale", 4, 60, 110_000),
    ("41.20", "Costruzioni", "costruzione di edifici residenziali e non residenziali", 3, 40, 130_000),
    ("46.39", "Ingrosso Alimentari", "commercio all'ingrosso di prodotti alimentari", 2, 30, 380_000),
    ("46.90", "Ingrosso", "commercio all'ingrosso non specializzato", 2, 25, 420_000),
    ("47.11", "Market", "commercio al dettaglio di prodotti alimentari", 2, 35, 160_000),
    ("47.71", "Moda", "commercio al dettaglio di abbigliamento", 1, 12, 140_000),
    ("49.41", "Trasporti", "trasporto di merci su strada", 3, 45, 120_000),
    ("56.10", "Ristorante", "ristorazione con somministrazione", 3, 20, 60_000),
    ("62.01", "Software", "produzione di software", 2, 30, 95_000),
    ("69.20", "Studio Contabile", "contabilità e consulenza fiscale", 1, 10, 80_000),
    ("96.02", "Estetica", "servizi di parrucchieri e di altri trattamenti estetici", 1, 8, 45_000),
)
FORNITORI_TIPICI = {"46.39", "46.90", "10.71", "25.62", "49.41", "62.01", "69.20"}   # da chi si compra di solito
SERVIZI_ALLA_PERSONA = "96.02"
NEGOZI = {"47.11", "47.71", "56.10"}

NOMI = ("Aldo", "Bianca", "Carlo", "Dora", "Elio", "Fulvia", "Gino", "Ilaria", "Leo", "Mara", "Nico", "Olga",
        "Piero", "Rita", "Sandro", "Tina", "Ugo", "Vera", "Walter", "Zita")
COGNOMI = ("Albani", "Bertozzi", "Casadei", "Donati", "Evangelisti", "Fabbri", "Gasperoni", "Lombardi", "Mularoni",
           "Nanni", "Orlandi", "Pasolini", "Righi", "Santi", "Tamagnini", "Ugolini", "Valentini", "Zanotti")


def _persona(caso):
    # due nomi: con seicento società gli omonimi per caso restano pochi, come nella realtà
    primo, secondo = caso.sample(NOMI, k=2)
    return f"{caso.choice(COGNOMI)} {primo} {secondo}"


def _importo(valore):
    return round(max(valore, 50.0), 2)


def _giorno(caso, da=1, a=364):
    return datetime.date(2025, 1, 1) + datetime.timedelta(days=caso.randint(da - 1, a - 1))


def progetta(societa=600, seme=1, oggi=None):
    """
    Il progetto dell'archivio di prova:
        {"societa": [{"coe", "nome", "ateco", "oggetto", "dipendenti", "fatturato", "amministratore", "tipo"}],
         "fatture": [(coe del venditore, coe dell'acquirente, numero, data, totale)],
         "indagini": [{"titolo", "societa": [{"coe", "tipo", "stato", "esito", "data"}]}],
         "verita": [{"coe", "nome", "tipo", "indagata", "esito"}]}
    "tipo" è il comportamento irregolare piantato ("" = società normale). In un'indagine, per ogni
    società c'è o un'irregolarità (tipo, stato, data) o un esito ("senza_rilievi" con la data, oppure
    "" = controllo ancora in corso).
    """
    if not 60 <= societa <= 9000:
        raise ValueError("Il numero di società deve stare fra 60 e 9000.")
    caso = random.Random(seme)
    oggi = oggi or datetime.date.today()

    # ---- quante società per ogni comportamento
    quante = {
        "falsa_fatturazione": max(3, societa * 6 // 100),
        "triangolazione": max(1, societa * 8 // 300) * 3,          # a terne
        "fuori_oggetto_licenza": max(3, societa * 5 // 100),
        "prodotti_diversi_dal_pubblicizzato": max(3, societa * 4 // 100),
    }
    ruoli = [tipo for tipo, n in quante.items() for _ in range(n)]
    ruoli += [NORMALE] * (societa - len(ruoli))
    caso.shuffle(ruoli)

    elenco, terne, in_attesa = [], [], []
    for posto, tipo in enumerate(ruoli):
        ateco, nome, oggetto, minimo, massimo, per_dipendente = caso.choice(SETTORI)
        dipendenti = caso.randint(minimo, massimo)
        fatturato = dipendenti * per_dipendente * caso.uniform(0.6, 1.5)
        amministratore = _persona(caso)
        if tipo == "falsa_fatturazione":
            ateco, nome, oggetto = "46.90", "Ingrosso", "commercio all'ingrosso non specializzato"
            dipendenti, fatturato = 0, caso.uniform(400_000, 3_000_000)
        elif tipo == "fuori_oggetto_licenza":
            ateco, nome, oggetto = SERVIZI_ALLA_PERSONA, "Estetica", "servizi di parrucchieri e di altri trattamenti estetici"
            dipendenti, fatturato = caso.randint(1, 4), caso.uniform(300_000, 1_200_000)
        elif tipo == "triangolazione":
            in_attesa.append(posto)
            if len(in_attesa) == 3:
                terne.append(tuple(in_attesa))
                in_attesa = []
        coe = str(PRIMO_COE + posto)
        elenco.append({
            "coe": coe, "nome": f"Prova {posto + 1:04d} {nome} S.r.l.", "ateco": ateco, "oggetto": oggetto,
            "dipendenti": dipendenti, "fatturato": round(fatturato, 2), "amministratore": amministratore, "tipo": tipo,
        })
    for terna in terne:   # lo stesso amministratore per le tre società che si fatturano in cerchio
        for posto in terna[1:]:
            elenco[posto]["amministratore"] = elenco[terna[0]]["amministratore"]

    # ---- le fatture
    fatture, progressivo = [], {}

    def fattura(venditore, acquirente, data, totale):
        progressivo[venditore] = progressivo.get(venditore, 0) + 1
        fatture.append((elenco[venditore]["coe"], elenco[acquirente]["coe"], f"{progressivo[venditore]}/2025", data, _importo(totale)))

    fornitori = [i for i, s in enumerate(elenco) if s["ateco"] in FORNITORI_TIPICI and s["tipo"] != "falsa_fatturazione"]
    negozi = [i for i, s in enumerate(elenco) if s["ateco"] in NEGOZI]
    tutte = list(range(societa))
    for posto, una in enumerate(elenco):
        if una["tipo"] == "falsa_fatturazione":
            continue   # una cartiera non compra quasi nulla: vedi sotto
        acquisti = una["fatturato"] * caso.uniform(0.35, 0.6)
        scelti = caso.sample([f for f in fornitori if f != posto], k=min(caso.randint(2, 5), len(fornitori) - 1))
        for fornitore in scelti:
            volte = caso.randint(2, 5)
            for _ in range(volte):
                fattura(fornitore, posto, _giorno(caso), acquisti / len(scelti) / volte * caso.uniform(0.6, 1.4))

    for posto, una in enumerate(elenco):
        if una["tipo"] == "falsa_fatturazione":
            clienti = caso.sample([i for i in tutte if i != posto], k=caso.randint(3, 6))
            for _ in range(caso.randint(8, 15)):
                tondo = round(una["fatturato"] / 12 * caso.uniform(0.5, 1.5) / 5000) * 5000 or 5000
                fattura(posto, caso.choice(clienti), _giorno(caso), tondo)
            fattura(caso.choice(fornitori), posto, _giorno(caso), caso.uniform(300, 2500))
        elif una["tipo"] == "fuori_oggetto_licenza":
            clienti = caso.sample([i for i in negozi if i != posto], k=min(caso.randint(8, 14), len(negozi) - 1))
            for cliente in clienti:
                for _ in range(caso.randint(1, 3)):
                    fattura(posto, cliente, _giorno(caso), una["fatturato"] / len(clienti) / 2 * caso.uniform(0.6, 1.4))
    for a, b, c in terne:
        for _ in range(caso.randint(3, 5)):
            inizio, base = caso.randint(1, 340), caso.uniform(20_000, 90_000)
            for passo, (venditore, acquirente) in enumerate(((a, b), (b, c), (c, a))):
                fattura(venditore, acquirente, _giorno(caso, inizio + passo * 3, inizio + passo * 3 + 4), base * caso.uniform(0.98, 1.02))

    # ---- le indagini: non tutto ciò che è irregolare è stato scoperto
    def quando():
        return (oggi - datetime.timedelta(days=caso.randint(1, 300))).isoformat()

    def scoperta(tipo):
        stato = caso.choices(("definitiva", "in_lavorazione", "annullata"), weights=(55, 35, 10))[0]
        return {"tipo": tipo, "stato": stato, "esito": "", "data": quando()}

    indagini = []
    verita = {
        posto: {"coe": una["coe"], "nome": una["nome"], "tipo": una["tipo"], "indagata": "no", "esito": ""}
        for posto, una in enumerate(elenco)
    }
    in_terna = {posto: terna for terna in terne for posto in terna}
    viste = set()
    for posto, una in enumerate(elenco):
        if posto in viste:
            continue
        if una["tipo"] and caso.random() < 0.6:
            gruppo = in_terna.get(posto, (posto,))   # una terna si indaga tutta insieme
            righe = [{"coe": elenco[p]["coe"], **scoperta(elenco[p]["tipo"])} for p in gruppo]
            viste.update(gruppo)
        elif not una["tipo"] and caso.random() < 0.2:
            gruppo = (posto,)
            if caso.random() < 0.05:    # qualche società normale ha avuto un'irregolarità poi annullata
                righe = [{"coe": una["coe"], "tipo": caso.choice(TIPI), "stato": "annullata", "esito": "", "data": quando()}]
            elif caso.random() < 0.85:
                righe = [{"coe": una["coe"], "tipo": "", "stato": "", "esito": "senza_rilievi", "data": quando()}]
            else:
                righe = [{"coe": una["coe"], "tipo": "", "stato": "", "esito": "", "data": ""}]
        else:
            continue
        indagini.append({"titolo": f"Indagine di prova n. {len(indagini) + 1:03d} - COE {elenco[gruppo[0]]['coe']}", "societa": righe})
        for p, riga in zip(gruppo, righe):
            verita[p]["indagata"] = "si"
            verita[p]["esito"] = riga["stato"] or riga["esito"] or "in corso"

    return {"societa": elenco, "fatture": fatture, "indagini": indagini, "verita": [verita[p] for p in sorted(verita)]}


def riassunto(progetto):
    """Poche righe che dicono che cosa c'è nel progetto, per chi lancia il comando."""
    per_tipo = {tipo: 0 for tipo in TIPI}
    scoperte = {tipo: 0 for tipo in TIPI}
    senza_rilievi = 0
    for riga in progetto["verita"]:
        if riga["tipo"]:
            per_tipo[riga["tipo"]] += 1
            scoperte[riga["tipo"]] += riga["esito"] in ("definitiva", "in_lavorazione")
        senza_rilievi += riga["esito"] == "senza_rilievi"
    righe = [
        f"Società: {len(progetto['societa'])} | fatture: {len(progetto['fatture'])} | indagini: {len(progetto['indagini'])}",
        f"Controlli chiusi senza rilievi (esempi negativi): {senza_rilievi}",
    ]
    for tipo in TIPI:
        righe.append(
            f"  {tipo}: {per_tipo[tipo]} società, di cui con irregolarità definitiva o in lavorazione: {scoperte[tipo]} "
            f"(da far emergere: {per_tipo[tipo] - scoperte[tipo]})"
        )
    return righe


def verita_in_csv(progetto):
    righe = ["coe;denominazione;comportamento_piantato;indagata;esito"]
    righe += [f"{r['coe']};{r['nome']};{r['tipo'] or 'normale'};{r['indagata']};{r['esito']}" for r in progetto["verita"]]
    return "\n".join(righe) + "\n"


def _in_euro(valore):
    intero, decimali = f"{valore:.2f}".split(".")
    gruppi = []
    while intero:
        gruppi.insert(0, intero[-3:])
        intero = intero[:-3]
    return ".".join(gruppi) + "," + decimali


class NonVuoto(Exception):
    """Il database contiene già delle società: l'archivio di prova va in un database a parte."""


def scrivi(progetto, assegna_a=None):
    """
    Scrive il progetto nel database. Solleva NonVuoto se ci sono già società.
    assegna_a: un utente da assegnare a tutte le indagini di prova, perché le veda dalle pagine
    (le indagini le vede solo chi vi è assegnato, anche se è superutente).
    Restituisce {"societa", "fatture", "indagini", "rifiutate": righe dell'anagrafica non importate}.
    """
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from django.db import transaction

    from archivio import models as archivio
    from archivio import servizi as servizi_archivio
    from decodifiche.models import TipoIdentificativo
    from elaborazione import models as elaborazione
    from soggetti import servizi as anagrafica
    from soggetti.models import Soggetto

    from . import importazione

    if Soggetto.objects.exists():
        raise NonVuoto(
            "Questo database contiene già delle società. L'archivio di prova va creato in un database a parte "
            "(vedi COMANDI.md, «Archivio di prova»): non si mescolano dati simulati e dati veri."
        )

    with transaction.atomic():
        # ---- anagrafica e dati per periodo, dalla stessa porta dei dati veri: il CSV
        righe = ["coe;periodo;denominazione;ateco;dipendenti;fatturato"]
        righe += [
            f"{s['coe']};{PERIODO};{s['nome']};{s['ateco']};{s['dipendenti']};{_in_euro(s['fatturato'])}"
            for s in progetto["societa"]
        ]
        importate = importazione.importa("\n".join(righe), fonte="archivio di prova (dati simulati)")
        coe = TipoIdentificativo.objects.get(codice="COE")
        soggetti = {s["coe"]: anagrafica.trova(coe, s["coe"]) for s in progetto["societa"]}
        soggetti = {codice: soggetto for codice, soggetto in soggetti.items() if soggetto is not None}
        fascicoli = {codice: servizi_archivio.fascicolo_azienda(soggetto)[0] for codice, soggetto in soggetti.items()}
        nomi = {s["coe"]: s["nome"] for s in progetto["societa"]}

        utente, _ = get_user_model().objects.get_or_create(username=UTENTE_DI_PROVA, defaults={"is_active": True})
        utente.set_unusable_password()
        utente.save()
        utente.user_permissions.add(Permission.objects.get(content_type__app_label="archivio", codename="apre_indagini"))
        utente = get_user_model().objects.get(pk=utente.pk)   # senza i diritti tenuti in memoria

        def caricamento(titolo):
            fascicolo = archivio.Fascicolo.objects.create(
                faldone=archivio.Faldone.objects.get(codice=archivio.CARICAMENTI), titolo=titolo,
                stato=archivio.CONFERMATO, creato_da=utente,
                descrizione="Dati simulati creati dal comando crea_archivio_di_prova: nessun file vero dietro queste righe.",
            )
            archivio.Caricamento.objects.create(fascicolo=fascicolo, provenienza="simulazione", natura="documenti")
            return fascicolo

        def file_finti(fascicolo, percorsi):
            creati = archivio.FileCaricato.objects.bulk_create([
                archivio.FileCaricato(
                    fascicolo=fascicolo, percorso_originale=percorso, dimensione=0, stato=archivio.FILE_ELABORATO,
                    impronta=hashlib.sha256(f"archivio di prova:{percorso}".encode()).hexdigest(), caricato_da=utente,
                )
                for percorso in percorsi
            ])
            letture = elaborazione.Elaborazione.objects.bulk_create([
                elaborazione.Elaborazione(file=file, esito=elaborazione.ESITO_OK, motore="simulazione") for file in creati
            ])
            return dict(zip(percorsi, zip(creati, letture)))

        # ---- le fatture: un file finto per ogni coppia venditore-acquirente, con dentro i suoi documenti
        per_coppia = {}
        for venditore, acquirente, numero, data, totale in progetto["fatture"]:
            if venditore in soggetti and acquirente in soggetti:
                per_coppia.setdefault((venditore, acquirente), []).append((numero, data, totale))
        dei_documenti = caricamento(TITOLO_DOCUMENTI)
        percorso = {coppia: f"fatture_prova_COE{coppia[0]}_a_COE{coppia[1]}.pdf" for coppia in per_coppia}
        finti = file_finti(dei_documenti, [percorso[coppia] for coppia in per_coppia])
        documenti, di_chi = [], []
        for coppia, fatture in per_coppia.items():
            file, lettura = finti[percorso[coppia]]
            for pagina, (numero, data, totale) in enumerate(fatture, start=1):
                documenti.append(elaborazione.Documento(
                    elaborazione=lettura, file=file, pagina=pagina, tipo="fattura", numero=numero, data=data,
                    totale=totale, data_scritta=data.strftime("%d/%m/%Y"), totale_scritto=_in_euro(totale), confermato=True,
                ))
                di_chi.append(coppia)
        documenti = elaborazione.Documento.objects.bulk_create(documenti)
        elaborazione.ParteDelDocumento.objects.bulk_create([
            elaborazione.ParteDelDocumento(
                documento=documento, ruolo=ruolo, ruolo_proposto=ruolo, denominazione=nomi[codice],
                identificativo=f"COE {codice}", soggetto=soggetti[codice],
            )
            for documento, coppia in zip(documenti, di_chi)
            for ruolo, codice in ((elaborazione.MITTENTE, coppia[0]), (elaborazione.DESTINATARIO, coppia[1]))
        ])
        archivio.CollegamentoFile.objects.bulk_create([
            archivio.CollegamentoFile(file=finti[percorso[coppia]][0], fascicolo=fascicoli[codice], origine="simulazione")
            for coppia in per_coppia for codice in coppia
        ])

        # ---- le visure: amministratore e oggetto sociale, già confermati da "una persona"
        delle_visure = caricamento(TITOLO_VISURE)
        con_visura = [s for s in progetto["societa"] if s["coe"] in soggetti]
        finti = file_finti(delle_visure, [f"visura_prova_COE{s['coe']}.pdf" for s in con_visura])
        voci = {voce.codice: voce for voce in elaborazione.VoceCatalogo.objects.filter(codice__in=("AMMINISTRATORE", "OGGETTO_SOCIALE"))}
        entita = []
        for una in con_visura:
            file, lettura = finti[f"visura_prova_COE{una['coe']}.pdf"]
            for codice, etichetta, valore in (
                ("AMMINISTRATORE", "amministratore", una["amministratore"]), ("OGGETTO_SOCIALE", "oggetto sociale", una["oggetto"]),
            ):
                if codice in voci:
                    entita.append(elaborazione.EntitaEstratta(
                        elaborazione=lettura, file=file, voce=voci[codice], etichetta=etichetta, valore=valore,
                        valore_normalizzato=valore, pagina=1, soggetto=soggetti[una["coe"]], fonte=elaborazione.DA_PERSONA,
                        verificata=True, confermata=True,
                    ))
        elaborazione.EntitaEstratta.objects.bulk_create(entita)
        archivio.CollegamentoFile.objects.bulk_create([
            archivio.CollegamentoFile(file=finti[f"visura_prova_COE{s['coe']}.pdf"][0], fascicolo=fascicoli[s["coe"]], origine="simulazione")
            for s in con_visura
        ])

        # ---- le indagini, dagli stessi servizi che usa l'analista
        aperte = 0
        for indagine in progetto["indagini"]:
            righe = [riga for riga in indagine["societa"] if riga["coe"] in soggetti]
            if not righe:
                continue
            fascicolo = servizi_archivio.apri_indagine(utente, indagine["titolo"], "Indagine simulata: dati di prova.")
            aperte += 1
            if assegna_a is not None and assegna_a.pk != utente.pk:
                servizi_archivio.assegna(fascicolo, assegna_a, utente)
            for riga in righe:
                soggetto = servizi_archivio.aggiungi_soggetto(fascicolo, coe, riga["coe"], utente, "dati di prova")
                if riga["tipo"]:
                    servizi_archivio.registra_irregolarita(
                        fascicolo, soggetto.pk, riga["tipo"], riga["data"], riga["stato"], "Irregolarità simulata.", utente
                    )
                elif riga["esito"]:
                    legame = fascicolo.soggetti_in_indagine.get(soggetto=soggetto)
                    servizi_archivio.segna_esito(fascicolo, legame.pk, riga["esito"], riga["data"], utente)

    return {
        "societa": len(soggetti), "fatture": len(documenti), "indagini": aperte, "rifiutate": importate["rifiutate"],
    }
