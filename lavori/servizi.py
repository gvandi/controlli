"""
LA CODA DEI LAVORI: che cosa si può lanciare, come si chiede e come si esegue.

NOVITÀ
    [2] I lavori sono presentati come UNA SEQUENZA ordinata (PERCORSO), non più divisi fra le
        sezioni della pagina iniziale: prima il percorso dei dati reali, passo per passo e
        con i passi che fa una persona, poi la rete simulata, poi gli strumenti di servizio.
        Ogni voce dice a che cosa serve, che cosa le serve prima e che cosa aggiorna.
        "Calcola gli indici" si chiama ora "Aggiorna il grafo e calcola gli indici", perché
        è ciò che fa. Il tipo resta "calcola_indici": lo storico non cambia.
    [4] "Aggiorna il grafo e calcola gli indici" e "Fotografa i dati reali" hanno le caselle dei criteri
        di ammissione (elaborazione/ammissione.py): che cosa entra oltre ai documenti confermati.
    [3] Un lavoro fallito dice prima che cosa è successo e che cosa fare, poi il dettaglio tecnico.
    [1] Prima versione: coda nel database, processo esegui_lavori.

    richiedi()   chiamata dalle pagine: registra la richiesta (o restituisce quella già aperta)
    prendi()     chiamata dal processo esegui_lavori: prende il lavoro più vecchio
    esegui()     lo esegue e ne scrive l'esito; un errore diventa "fallito", non ferma il processo

Ogni tipo di lavoro è una funzione che riceve il Lavoro e restituisce l'esito in
parole, fatto di soli conteggi. Le funzioni importano ciò che serve al momento
dell'uso: il processo che elabora i file non ha bisogno di PyTorch, e viceversa.
"""
import collections
import datetime
import logging

from django.db import transaction
from django.utils import timezone

from .models import APERTI, FALLITO, FINITO, IN_CORSO, RICHIESTO, Esecutore, Lavoro

registro = logging.getLogger(__name__)

# I tre gruppi in cui la sequenza è divisa
REALI, SIMULATA, SERVIZIO = "reali", "simulata", "servizio"
# Dopo quanti secondi senza segnale un esecutore si considera fermo
SECONDI_DI_VITA = 30


# ---------------------------------------------------------------------
# Che cosa fa ciascun tipo di lavoro
# ---------------------------------------------------------------------
def _elabora_file(lavoro):
    from elaborazione import coda

    r = coda.esegui(minuti=lavoro.parametri.get("minuti"), massimo=lavoro.parametri.get("massimo"))
    testo = (
        f"Elaborati: {r[coda.ELABORATO]}; da rivedere: {r[coda.DA_RIVEDERE]}; solo regole, in attesa del modello: "
        f"{r[coda.PARZIALE]}; errori: {r[coda.ERRORE]}; saltati: {r[coda.SALTATO]}; ancora in attesa: {r['in attesa']}."
    )
    for motivo, numero in r["motivi"].items():
        testo += f"\nSaltati ({numero}): {motivo}"
    return testo


def _importa_anagrafica(lavoro):
    from indici import importazione

    r = importazione.importa(lavoro.ingresso, lavoro.parametri.get("fonte") or lavoro.nome_ingresso)
    testo = f"Righe nuove: {r['create']}; aggiornate: {r['aggiornate']}; rifiutate: {len(r['rifiutate'])}."
    for numero, motivo in r["rifiutate"][:20]:
        testo += f"\nRiga {numero}: {motivo}"
    if len(r["rifiutate"]) > 20:
        testo += f"\n... e altre {len(r['rifiutate']) - 20} righe rifiutate"
    return testo


def _calcola_indici(lavoro):
    from grafo import contratto
    from indici import calcolo

    from elaborazione import ammissione

    r = calcolo.esegui(criteri=ammissione.da_parametri(lavoro.parametri.get("ammette")))
    if r["esecuzione"] is None:
        return "Nessun dato reale: importare l'anagrafica o caricare almeno un documento."
    return (
        f"Calcolo {contratto.VERSIONE_CALCOLO_REGOLE} / dati n. {r['versione_dati'].numero}: {r['aziende']} società, "
        f"{r['segnalate']} sopra soglia, {r['senza_dati']} senza dati per periodo, {r['regole']} regole attive."
        f"\nRapporti fra società: {r['relazioni']}, di cui non verificati: {r['non_verificate']}."
        f"\nDati ammessi: {ammissione.descrivi(r['criteri'], solo_documenti=True)}."
    )


def _allinea_denominazioni(lavoro):
    from indici import allineamento

    return f"Denominazioni cambiate: {len(allineamento.esegui())}."


def _dati_reali(lavoro):
    from elaborazione import ammissione
    from grafo import dati_reali

    r = dati_reali.fotografa(criteri=ammissione.da_parametri(lavoro.parametri.get("ammette")))
    if r["versione_dati"] is None:
        return "Nessuna società con dati per periodo e nessun documento utilizzabile: nessuna fotografia."
    stato = "Nuova fotografia" if r["nuova"] else "Nessuna novità: resta la fotografia"
    testo = (
        f"{stato} dati n. {r['versione_dati'].numero}: {r['soggetti']} società, {r['relazioni']} relazioni, "
        f"di cui non verificate: {r['non_verificate']}. Dati ammessi: {ammissione.descrivi(r['criteri'], solo_documenti=True)}."
    )
    if r["senza_rilievi"]:
        testo += f"\nSocietà con un controllo chiuso senza rilievi: {r['senza_rilievi']}."
    if r["irregolarita"] or r["irregolarita_non_mostrate"]:
        testo += (
            f"\nIrregolarità definitive: {r['irregolarita']}; in lavorazione (nei dati per l'addestramento, "
            f"non mostrate): {r['irregolarita_non_mostrate']}."
        )
    if r["nuova"]:
        testo += f"\nChat e mappa non la usano ancora: lanciare «{TIPI['calcola_indici'].titolo}»."
    for motivo, quanti in sorted(r["esclusi"].items()):
        testo += f"\nDocumenti confermati non usati, {motivo}: {quanti}"
    return testo


def _calcola_gnn(lavoro):
    from grafo import calcolo  # richiede PyTorch

    calcolo.esegui_calcolo()
    return (
        "Calcolo della GNN completato sui dati simulati: le fatture e i DDT caricati non vi entrano. "
        "Vedere il cruscotto dell'analisi di rete per la coppia calcolo/dati in uso."
    )


def _spiegazioni(lavoro):
    from grafo import calcolo  # richiede PyTorch

    calcolo.elabora_richieste()
    return "Spiegazioni in coda calcolate."


# Un tipo di lavoro. "serve" = che cosa deve esserci prima; "aggiorna" = che cosa cambia dopo.
Tipo = collections.namedtuple("Tipo", "titolo gruppo spiegazione funzione serve aggiorna")

TIPI = {
    "elabora_file": Tipo(
        "Elabora i file in attesa", REALI,
        "Il modello locale legge i file caricati: testo, entità, documento con mittente e destinatario.", _elabora_file,
        "File caricati e confermati; il modello locale acceso.",
        "Lo stato dei file (elaborato, da rivedere). Niente ancora nel grafo.",
    ),
    "importa_anagrafica": Tipo(
        "Importa l'anagrafica da CSV", REALI,
        "Attività, dipendenti e fatturato delle società, per periodo: sono i dati su cui lavorano le regole.",
        _importa_anagrafica,
        "Un file CSV. Non dipende dai passi precedenti.",
        "L'anagrafica per periodo e il nome delle società. Niente ancora negli indici.",
    ),
    "calcola_indici": Tipo(
        "Aggiorna il grafo e calcola gli indici", REALI,
        "Fa tre cose insieme: fotografa società e rapporti (dai documenti confermati), applica le regole di "
        "rischio, e mette il risultato in uso.", _calcola_indici,
        "Documenti confermati e/o anagrafica importata. Va rilanciato ogni volta che uno dei due cambia.",
        "Ciò che leggono chat, mappa di rete, classifica e spazio degli indici.",
    ),
    "calcola_gnn": Tipo(
        "Calcola la GNN (dati simulati)", SIMULATA,
        "Addestra il modello di rete e calcola i punteggi su una rete inventata dal programma.", _calcola_gnn,
        "PyTorch sulla macchina che esegue. Non usa né i file caricati né l'anagrafica.",
        "Un'esecuzione sui dati simulati, che si sceglie dal cruscotto: non tocca i dati reali.",
    ),
    "spiegazioni": Tipo(
        "Calcola le spiegazioni in coda", SIMULATA,
        "Le spiegazioni dei punteggi della GNN chieste dalla chat e non ancora calcolate.", _spiegazioni,
        "Un calcolo della GNN già fatto; PyTorch.",
        "Le spiegazioni che la chat mostra per l'esecuzione della GNN.",
    ),
    "allinea_denominazioni": Tipo(
        "Riallinea le denominazioni", SERVIZIO,
        "Rimette in ordine i nomi delle società: prevale l'anagrafica ufficiale.", _allinea_denominazioni,
        "Serve solo se una società compare con un nome sbagliato o come «non rilevata».",
        "Il nome delle società in anagrafica.",
    ),
    "dati_reali": Tipo(
        "Fotografa i dati reali senza calcolare", SERVIZIO,
        "La sola prima parte di «Aggiorna il grafo e calcola gli indici»: conta società e rapporti e dice quali "
        "documenti restano fuori.", _dati_reali,
        "Serve per un controllo. Per l'uso normale basta il passo del percorso.",
        "Una fotografia che chat e mappa NON usano finché non si calcolano gli indici.",
    ),
}

# Ciò che fa una persona, e che nessun pulsante può fare al suo posto
_CARICARE = ("Caricare i file", "Fatture, DDT e altri documenti: file singoli, una cartella o uno ZIP.",
             "Lo fa l'ispettore, da Caricamento dati.")
_CONFERMARE = (
    "Rivedere e confermare i documenti",
    "Per ogni file letto, controllare entità, mittente e destinatario e confermare. Con i criteri di prova un "
    "documento entra nel grafo anche prima, segnato «non verificato»: la conferma toglie il segno. Servono "
    "comunque mittente, destinatario, data e totale.",
    "Lo fa l'ispettore, dalla pagina «Testo ed entità estratte» del file.",
)

# I lavori che fotografano i dati reali: nella pagina hanno le caselle dei criteri di ammissione
CON_CRITERI = ("calcola_indici", "dati_reali")

# LA SEQUENZA: (gruppo, titolo, nota, voci). Una voce è il nome di un tipo oppure un passo manuale.
PERCORSO = (
    (REALI, "Percorso dei dati reali",
     "In quest'ordine. I passi 1-3 portano i rapporti fra società, il passo 4 i dati per le regole: sono "
     "indipendenti fra loro, e il passo 5 li usa entrambi.",
     (_CARICARE, "elabora_file", _CONFERMARE, "importa_anagrafica", "calcola_indici")),
    (SIMULATA, "Rete simulata (prototipo)",
     "La GNN non è ancora calcolata sui dati reali: questi due lavori servono a provare il modello e non "
     "cambiano ciò che si vede delle società vere.",
     ("calcola_gnn", "spiegazioni")),
    (SERVIZIO, "Strumenti di servizio",
     "Non fanno parte della sequenza: si lanciano quando serve.",
     ("allinea_denominazioni", "dati_reali")),
)


# ---------------------------------------------------------------------
# Chiedere
# ---------------------------------------------------------------------
def richiedi(tipo, utente, parametri=None, ingresso="", nome_ingresso=""):
    """
    Registra la richiesta di un lavoro. Se per quel tipo ce n'è già uno richiesto o in
    corso NON ne crea un altro. Restituisce (lavoro, nuovo).
    """
    if tipo not in TIPI:
        raise ValueError(f"Tipo di lavoro sconosciuto: {tipo}")
    with transaction.atomic():
        aperto = Lavoro.objects.select_for_update().filter(tipo=tipo, stato__in=APERTI).first()
        if aperto is not None:
            return aperto, False
        return Lavoro.objects.create(
            tipo=tipo, richiesto_da=utente, parametri=parametri or {}, ingresso=ingresso,
            nome_ingresso=nome_ingresso[:255],
        ), True


# ---------------------------------------------------------------------
# Eseguire
# ---------------------------------------------------------------------
def prendi(tipi=None):
    """Il lavoro richiesto da più tempo fra i tipi indicati (tutti, se None), messo "in corso"; None se non ce n'è."""
    tipi = list(tipi or TIPI)
    with transaction.atomic():
        occupati = Lavoro.objects.filter(stato=IN_CORSO).values_list("tipo", flat=True)
        lavoro = (
            Lavoro.objects.select_for_update(skip_locked=True)
            .filter(stato=RICHIESTO, tipo__in=tipi).exclude(tipo__in=list(occupati))
            .order_by("richiesto_il", "pk").first()
        )
        if lavoro is None:
            return None
        lavoro.stato, lavoro.iniziato_il = IN_CORSO, timezone.now()
        lavoro.save(update_fields=["stato", "iniziato_il"])
    return lavoro


def esegui(lavoro):
    """Esegue un lavoro preso con prendi() e ne scrive l'esito. Non solleva mai: un errore diventa "fallito"."""
    try:
        esito, stato = TIPI[lavoro.tipo].funzione(lavoro), FINITO
    except ModuleNotFoundError as errore:
        esito, stato = (
            f"Questo lavoro non può essere eseguito su questa macchina, perché manca la libreria '{errore.name}': "
            "va eseguito dal processo avviato sulla macchina che la possiede.", FALLITO,
        )
    except Exception as errore:
        registro.exception("Lavoro %s fallito", lavoro.pk)
        esito, stato = (
            "Il lavoro non è riuscito per un errore imprevisto: nulla di ciò che stava facendo è andato perso, "
            f"si può lanciare di nuovo. Se si ripete, serve chi mantiene il programma.\nDettaglio tecnico: {type(errore).__name__}: {errore}"
        )[:2000], FALLITO
    lavoro.stato, lavoro.esito, lavoro.finito_il, lavoro.ingresso = stato, esito, timezone.now(), ""
    lavoro.save(update_fields=["stato", "esito", "finito_il", "ingresso"])
    return lavoro


def chiudi_interrotti(tipi=None):
    """All'avvio del processo: un lavoro rimasto "in corso" è stato interrotto da uno spegnimento."""
    return Lavoro.objects.filter(stato=IN_CORSO, tipo__in=list(tipi or TIPI)).update(
        stato=FALLITO, finito_il=timezone.now(),
        esito="Interrotto: il processo che lo eseguiva si è fermato. Si può lanciare di nuovo.",
    )


def segnala(nome, tipi=None):
    """Il processo dice che è vivo."""
    Esecutore.objects.update_or_create(
        nome=nome, defaults={"tipi": ",".join(tipi or []), "ultimo_segnale": timezone.now()}
    )


def tipi_serviti():
    """I tipi di lavoro per cui c'è un processo in funzione in questo momento."""
    da = timezone.now() - datetime.timedelta(seconds=SECONDI_DI_VITA)
    serviti = set()
    for esecutore in Esecutore.objects.filter(ultimo_segnale__gte=da):
        serviti |= set(esecutore.tipi.split(",")) if esecutore.tipi else set(TIPI)
    return serviti


# ---------------------------------------------------------------------
# Per le pagine
# ---------------------------------------------------------------------
def storico(massimo=40):
    """
    Gli ultimi lavori, il più recente per primo, con il titolo leggibile: (lavori, in_attivita).
    in_attivita: ce n'è almeno uno richiesto o in corso (la pagina si aggiorna da sola).
    """
    lavori = list(Lavoro.objects.select_related("richiesto_da").order_by("-richiesto_il", "-pk")[:massimo])
    for lavoro in lavori:
        lavoro.titolo = TIPI[lavoro.tipo].titolo if lavoro.tipo in TIPI else lavoro.tipo
    return lavori, any(lavoro.stato in APERTI for lavoro in lavori)


def per_le_pagine():
    """
    La sequenza dei lavori con il loro ultimo stato, per le pagine:
        [{"codice", "titolo", "nota", "voci": [voce, ...]}]
    Una voce ha sempre "titolo", "spiegazione", "passo" (numero nel percorso dei dati reali, o None).
    Se è un lavoro ha anche "tipo", "serve", "aggiorna", "ultimo" (Lavoro o None), "aperto", "servito";
    se è un passo che fa una persona ha "tipo" None e "chi".
    """
    serviti = tipi_serviti()
    ultimi = {}
    for lavoro in Lavoro.objects.select_related("richiesto_da").order_by("-richiesto_il", "-pk")[:200]:
        ultimi.setdefault(lavoro.tipo, lavoro)
    from elaborazione import ammissione

    scelti = ammissione.predefiniti()
    # le caselle dei soli criteri che cambiano il grafo: [(codice, titolo, spiegazione, spuntata)]
    criteri = [
        (codice, titolo_criterio, spiegazione, getattr(scelti, codice))
        for codice, (titolo_criterio, spiegazione) in ammissione.CRITERI.items() if not codice.startswith("entita")
    ]
    gruppi = []
    for codice, titolo, nota, elenco in PERCORSO:
        voci = []
        for posizione, voce in enumerate(elenco, start=1):
            passo = posizione if codice == REALI else None
            if not isinstance(voce, str):
                voci.append({"tipo": None, "titolo": voce[0], "spiegazione": voce[1], "chi": voce[2], "passo": passo})
                continue
            tipo, ultimo = TIPI[voce], ultimi.get(voce)
            voci.append({
                "tipo": voce, "titolo": tipo.titolo, "spiegazione": tipo.spiegazione, "serve": tipo.serve,
                "aggiorna": tipo.aggiorna, "passo": passo, "ultimo": ultimo,
                "criteri": criteri if voce in CON_CRITERI else None,
                "aperto": ultimo is not None and ultimo.stato in APERTI, "servito": voce in serviti,
            })
        gruppi.append({"codice": codice, "titolo": titolo, "nota": nota, "voci": voci})
    return gruppi
