"""
CODA DI ELABORAZIONE: prende i file ricevuti, li fa leggere e ne salva testo ed entità.

    ricevuto --> in elaborazione --> elaborato        tutto a posto
                                 --> da rivedere      qualcosa va confermato da una persona
                                 --> errore           lettura fallita: si ritenta, fino a un massimo
                                 --> ricevuto         lettura PARZIALE: fatte le sole regole perché il
                                                      modello non era disponibile; il file resta da
                                                      elaborare e viene completato quando il modello torna

Regole (DECISIONI.md, n. 66 e 70-75):
  - un file si elabora UNA volta: "elaborato" è definitivo;
  - se il tempo finisce, i file non presi restano "ricevuto" e si riprende la volta dopo,
    prima quelli con priorità più alta, poi i più vecchi;
  - un file che nessun lettore disponibile sa leggere viene saltato, non segnato come errore;
  - ogni entità è salvata con il file, la pagina e la citazione da cui viene;
  - le entità fuori catalogo si raccolgono comunque, con la voce vuota.

I LETTORI sono intercambiabili: ognuno dichiara quali nature di file sa leggere e
restituisce una Lettura. Qui ce ne sono due: i file che sono già testo (regole, più
il modello per le entità) e le scansioni e i PDF (modello visivo). Le prove ne usano
uno finto.

DOCUMENTI (DECISIONI.md, n. 80): se il modello riconosce nel file un documento
commerciale, se ne salvano tipo, numero, data, totale e le parti con il loro ruolo.
Una parte è legata a un soggetto solo se il suo identificativo è fra quelli che le
regole hanno letto nel file. Un file con un documento è sempre "da rivedere".

DAL DOCUMENTO ALLA SCHEDA (n. 83): quando una persona conferma un documento, il nome
di ogni parte legata a un soggetto diventa la sua DENOMINAZIONE (un'entità con fonte
"documento") e, se il soggetto non ne aveva una, anche il suo nome in anagrafica.
La scheda del soggetto elenca i documenti confermati in cui compare, con il ruolo.

PER LA CHAT (n. 84): descrivi_azienda() dice in parole ciò che si sa di un'azienda;
la usa lo strumento "scheda" del servizio MCP (grafo/servizio_mcp.py).

REVISIONE (DECISIONI.md, n. 78): dalla pagina "Testo ed entità estratte" il revisore
sceglie le entità da conservare e chiude la revisione in un solo passo
(chiudi_revisione); un'entità scartata si può ripristinare (ripristina).
"""
import collections
import datetime
import decimal
import logging
import os
import re
import time

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from archivio import caricamento, deposito
from archivio import models as archivio
from archivio import servizi as servizi_archivio
from archivio.models import Evento, Fascicolo, FileCaricato
from decodifiche.models import TipoIdentificativo
from soggetti import servizi as anagrafica
from soggetti.models import IdentificativoSoggetto, Soggetto

from . import lettura_modello, models, regole, riconoscimento
from .models import Documento, Elaborazione, EntitaEstratta, ParteDelDocumento, TestoPagina, VoceCatalogo

registro = logging.getLogger("elaborazione.coda")

ELABORATO, DA_RIVEDERE, ERRORE, SALTATO, PARZIALE = "elaborato", "da rivedere", "errore", "saltato", "parziale"

# Un file di testo lungo si passa al modello a pezzi di questa lunghezza (caratteri)
CARATTERI_PER_PEZZO = 6000

# Etichetta prodotta dalle regole -> codice del tipo di identificativo in anagrafica
TIPO_PER_REGOLA = {regole.COE: "COE", regole.PARTITA_IVA: "PIVA_IT"}
# Etichette delle regole che, lette da una scansione, vanno confermate da una persona
DELICATE_SE_DA_SCANSIONE = (regole.COE, regole.PARTITA_IVA, regole.IMPORTO)

# pagine: [(numero, testo, origine)]   entita: [dizionari con etichetta, valore, pagina, fonte, ...]
# completa: falso se sono state applicate le sole regole perché il modello non era disponibile
# documento: il documento commerciale riconosciuto nel file (vedi lettura_modello), o None
# avvisi: ciò che il revisore deve sapere di una lettura riuscita solo in parte (per esempio una
#         risposta del modello tagliata): il file va rivisto anche se non ci sarebbero altri motivi
Lettura = collections.namedtuple(
    "Lettura", "pagine entita modello versione_prompt completa documento avvisi", defaults=(True, None, ())
)


def _impostazione(nome, predefinito):
    return getattr(settings, nome, predefinito)


def massimo_tentativi():
    return int(_impostazione("ELABORAZIONE_MASSIMO_TENTATIVI", 3))


def _compatto(testo):
    return re.sub(r"[\W_]+", "", str(testo or "").lower())


# =====================================================================
# 1. LETTORI
# =====================================================================
def importo_da_testo(testo):
    """'€ 1.234,56' -> Decimal('1234.56'); None se non è un importo leggibile."""
    cifre = re.sub(r"[^\d.,]", "", str(testo or ""))
    if "," in cifre:
        cifre = cifre.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", cifre):
        cifre = cifre.replace(".", "")
    try:
        importo = decimal.Decimal(cifre).quantize(decimal.Decimal("0.01"))
    except decimal.InvalidOperation:
        return None
    return importo if abs(importo) < 10 ** 12 else None


def data_da_testo(testo):
    """La prima data riconoscibile nel testo, come datetime.date; None se non ce n'è."""
    for trovata in regole.estrai(str(testo or "")):
        if trovata["etichetta"] == regole.DATA:
            try:
                return datetime.date.fromisoformat(trovata["normalizzato"])
            except ValueError:
                return None
    return None


def unisci_documento(primo, secondo, pagina):
    """
    Un documento può stare su più pagine: ciò che una pagina non dice lo completa la
    successiva (il totale è spesso sull'ultima). Le parti già note non si ripetono.
    """
    if secondo is None:
        return primo
    if primo is None:
        return dict(secondo, pagina=pagina)
    for campo in ("tipo", "numero", "data", "totale"):
        primo[campo] = primo[campo] or secondo[campo]
    note = {(p["ruolo"], _compatto(p["denominazione"])) for p in primo["parti"]}
    primo["parti"] += [p for p in secondo["parti"] if (p["ruolo"], _compatto(p["denominazione"])) not in note]
    return primo


def _pezzi(testo, massimo=CARATTERI_PER_PEZZO):
    """Divide un testo lungo in pezzi, tagliando dove finisce un paragrafo o almeno una riga."""
    pezzi = []
    while len(testo) > massimo:
        taglio = max(testo.rfind("\n\n", 0, massimo), testo.rfind("\n", 0, massimo))
        taglio = taglio if taglio > massimo // 2 else massimo
        pezzi.append(testo[:taglio])
        testo = testo[taglio:]
    return pezzi + [testo] if testo or not pezzi else pezzi


class _passo:
    """
    Aggiunge a una lettura fallita il punto in cui è fallita: "Pagina 2, entità: Risposta tagliata...".
    Si usa due volte, una dentro l'altra: quella interna dice il passaggio, quella esterna la pagina.
    """

    def __init__(self, nome, pagina=None):
        self.nome, self.pagina = nome, pagina

    def __enter__(self):
        return self

    def __exit__(self, tipo, errore, traccia):
        if tipo is None or not issubclass(tipo, lettura_modello.LetturaFallita):
            return False
        testo = str(errore)
        if self.nome:
            testo = f"{self.nome}: {testo}"
        if self.pagina:
            testo = f"pagina {self.pagina}, {testo[:1].lower()}{testo[1:]}"
        raise lettura_modello.LetturaFallita(testo[:1].upper() + testo[1:]) from errore


class LettoreTesto:
    """
    File che sono già testo (testo semplice, XML): niente OCR. Le regole fisse
    leggono identificativi, date e importi; il modello propone le altre entità.

    Costruito con un LettoreModello, gli chiede le entità. Se il modello non è
    disponibile applica le sole regole e dichiara la lettura NON completa: il file
    resta da elaborare e verrà completato quando il modello torna.
    Costruito senza modello usa le sole regole e la lettura è completa: serve
    alle prove e a chi vuole espressamente fare a meno del modello.
    """

    nome = "testo-2"
    nature = (riconoscimento.TESTO, riconoscimento.XML)

    def __init__(self, modello=None):
        self._modello = modello

    def disponibile(self):
        return True, ""

    def leggi(self, percorso, natura, voci):
        with open(percorso, "rb") as contenuto:
            testo = contenuto.read().decode("utf-8", errors="replace")
        con_modello = self._modello is not None and self._modello.disponibile()[0]
        pagine, entita, evento, documento, avvisi = [], [], "", None, []
        for numero, pezzo in enumerate(_pezzi(testo), start=1):
            pagine.append((numero, pezzo, models.TESTO_DIRETTO))
            entita += [dict(e, pagina=numero, fonte=models.DA_REGOLA) for e in regole.estrai(pezzo)]
            if con_modello:
                with _passo("", numero):
                    proposte, evento, proposto, nuovi = self._modello.leggi_testo(pezzo, voci, evento)
                avvisi += [f"Pagina {numero}: {avviso}." for avviso in nuovi]
                entita += [dict(proposta, pagina=numero, fonte=models.DA_MODELLO) for proposta in proposte]
                documento = unisci_documento(documento, proposto, numero)
        if con_modello:
            return Lettura(
                pagine, entita, self._modello.modello, lettura_modello.VERSIONE_PROMPT, documento=documento,
                avvisi=tuple(avvisi),
            )
        return Lettura(pagine, entita, "", "", completa=self._modello is None)


class LettoreModello:
    """
    Scansioni e PDF, con il modello visivo locale: per ogni pagina la trascrizione,
    poi le regole sul testo, poi le entità proposte dal modello.
    """

    nome = "modello-visivo-1"
    nature = (riconoscimento.PDF, riconoscimento.IMMAGINE)

    def __init__(self, cliente=None, pagine_del_pdf=None, immagine_come_jpeg=None):
        self._cliente = cliente
        self._pagine_del_pdf = pagine_del_pdf or lettura_modello.pagine_del_pdf
        self._immagine_come_jpeg = immagine_come_jpeg or lettura_modello.immagine_come_jpeg

    @property
    def modello(self):
        return _impostazione("ELABORAZIONE_MODELLO_NOME", "")

    def disponibile(self):
        if self._cliente is not None:
            return True, ""
        indirizzo = _impostazione("ELABORAZIONE_MODELLO_URL", "")
        chiave = os.environ.get(_impostazione("ELABORAZIONE_MODELLO_VARIABILE_CHIAVE", ""), "")
        if not indirizzo or not self.modello or not chiave:
            return False, "modello locale non configurato (indirizzo, nome o chiave mancanti)"
        try:
            from openai import OpenAI
            import pdf2image  # noqa: F401
        except ImportError as errore:
            return False, f"libreria mancante: {errore.name} (vedi elaborazione/requirements-lettura.txt)"
        self._cliente = OpenAI(base_url=indirizzo, api_key=chiave)
        return True, ""

    def _parametri(self):
        return (
            int(_impostazione("ELABORAZIONE_MODELLO_MASSIMO_TOKEN", 6000)),
            dict(_impostazione("ELABORAZIONE_MODELLO_OPZIONI", {})),
        )

    def leggi_testo(self, testo, voci, evento_precedente=""):
        """
        Ciò che il modello propone per un testo: le entità, l'ultimo evento incontrato e
        l'eventuale documento commerciale con le sue parti, e gli
        avvisi su ciò che della risposta non si è potuto usare.
        Gli identificativi li leggono le regole: quelli proposti dal modello non si usano (n. 23).
        """
        massimo, opzioni = self._parametri()
        with _passo("entità"):
            proposte, evento, avvisi = lettura_modello.estrai_entita_con_avvisi(
                self._cliente, self.modello, testo, voci, evento_precedente, massimo, opzioni
            )
        with _passo("documento e parti"):
            documento = lettura_modello.estrai_documento(self._cliente, self.modello, testo, massimo, opzioni)
        riservate_alle_regole = {_compatto(etichetta) for etichetta in TIPO_PER_REGOLA}
        return [p for p in proposte if _compatto(p["etichetta"]) not in riservate_alle_regole], evento, documento, avvisi

    def entita_dal_testo(self, testo, voci, evento_precedente=""):
        """Come leggi_testo, senza il documento."""
        return self.leggi_testo(testo, voci, evento_precedente)[:2]

    def leggi(self, percorso, natura, voci):
        massimo, opzioni = self._parametri()
        if natura == riconoscimento.PDF:
            immagini = self._pagine_del_pdf(percorso, int(_impostazione("ELABORAZIONE_PUNTI_PER_POLLICE", 200)))
        else:
            immagini = [self._immagine_come_jpeg(percorso)]
        pagine, entita, evento, documento, avvisi = [], [], "", None, []
        for numero, jpeg in enumerate(immagini, start=1):
            with _passo("trascrizione", numero):
                testo = lettura_modello.trascrivi(self._cliente, self.modello, jpeg, massimo, opzioni)
            pagine.append((numero, testo, models.TESTO_OCR))
            entita += [dict(e, pagina=numero, fonte=models.DA_REGOLA) for e in regole.estrai(testo)]
            with _passo("", numero):
                proposte, evento, proposto, nuovi = self.leggi_testo(testo, voci, evento)
            avvisi += [f"Pagina {numero}: {avviso}." for avviso in nuovi]
            entita += [dict(proposta, pagina=numero, fonte=models.DA_MODELLO) for proposta in proposte]
            documento = unisci_documento(documento, proposto, numero)
        return Lettura(
            pagine, entita, self.modello, lettura_modello.VERSIONE_PROMPT, documento=documento, avvisi=tuple(avvisi)
        )


def lettori_predefiniti():
    """I lettori della coda vera: lo stesso modello serve i file di testo e le scansioni."""
    modello = LettoreModello()
    return [LettoreTesto(modello), modello]


# =====================================================================
# 2. CATALOGO
# =====================================================================
def voci_valide():
    oggi = datetime.date.today()
    return VoceCatalogo.objects.filter(
        Q(valida_dal__isnull=True) | Q(valida_dal__lte=oggi), Q(valida_al__isnull=True) | Q(valida_al__gte=oggi)
    ).order_by("ordine", "codice")


def _indice_delle_voci():
    """{etichetta compatta: voce}: per codice, descrizione e sinonimi."""
    indice = {}
    for voce in voci_valide():
        for nome in [voce.codice, voce.descrizione] + voce.sinonimi.splitlines():
            if _compatto(nome):
                indice.setdefault(_compatto(nome), voce)
    return indice


def promuovi(etichetta, voce):
    """
    Riconosce un'etichetta fuori catalogo come un altro nome di una voce: la aggiunge
    ai sinonimi e collega le entità già raccolte con quell'etichetta. I file non si
    rileggono. Restituisce quante entità sono diventate significative.
    """
    etichetta = " ".join(str(etichetta).split())
    if not _compatto(etichetta):
        return 0
    if _compatto(etichetta) not in {_compatto(s) for s in [voce.codice, voce.descrizione] + voce.sinonimi.splitlines()}:
        voce.sinonimi = (voce.sinonimi.rstrip("\n") + "\n" + etichetta).lstrip("\n")
        voce.save(update_fields=["sinonimi"])
    promosse = [
        e.pk for e in EntitaEstratta.objects.filter(voce__isnull=True).only("pk", "etichetta")
        if _compatto(e.etichetta) == _compatto(etichetta)
    ]
    return EntitaEstratta.objects.filter(pk__in=promosse).update(voce=voce)


# =====================================================================
# 3. ELABORAZIONE DI UN FILE
# =====================================================================
def _fallito(file, messaggio, elaborazione=None, definitivo=False):
    tentativi = massimo_tentativi() if definitivo else file.tentativi + 1
    FileCaricato.objects.filter(pk=file.pk).update(
        stato=archivio.FILE_ERRORE, tentativi=tentativi, ultimo_errore=messaggio[:2000]
    )
    if elaborazione is not None:
        Elaborazione.objects.filter(pk=elaborazione.pk).update(
            esito=models.ESITO_ERRORE, errore=messaggio[:2000], finita_il=timezone.now()
        )
    return ERRORE, messaggio


def elabora_file(file, lettori):
    """
    Elabora un file già preso dalla coda. Restituisce (esito, messaggio), con esito
    fra ELABORATO, DA_RIVEDERE, PARZIALE, ERRORE e SALTATO. Non solleva eccezioni: un file
    andato male non deve fermare la coda.
    """
    percorso = deposito.percorso(caricamento.cartella_deposito(), file.impronta)
    try:
        with open(percorso, "rb") as contenuto:
            natura = riconoscimento.natura(contenuto.read(2048))
    except OSError:
        return _fallito(file, "Il contenuto del file non è nel deposito.", definitivo=True)

    lettore = next((l for l in lettori if natura in l.nature), None)
    if lettore is None:
        return _fallito(file, f"Tipo di file non gestito ({natura}).", definitivo=True)
    disponibile, motivo = lettore.disponibile()
    if not disponibile:
        return SALTATO, motivo

    gia_parziale = Elaborazione.objects.filter(file=file, esito=models.ESITO_PARZIALE).exists()
    elaborazione = Elaborazione.objects.create(file=file, natura=natura, motore=lettore.nome)
    try:
        lettura = lettore.leggi(percorso, natura, [(v.codice, v.descrizione) for v in voci_valide()])
        if not lettura.completa and gia_parziale:
            # Le regole sono già state applicate una volta: finché il modello non torna non c'è altro da fare
            elaborazione.delete()
            return SALTATO, "file di testo già letti con le sole regole, in attesa del modello"
        with transaction.atomic():
            return _salva(file, elaborazione, lettura), ""
    except lettura_modello.LetturaFallita as errore:
        return _fallito(file, str(errore), elaborazione)
    except Exception as errore:
        registro.exception("Errore nell'elaborazione del file %s", file.pk)
        return _fallito(file, f"Errore imprevisto: {errore}", elaborazione)


def _salva(file, elaborazione, lettura):
    """Scrive testo, entità e collegamenti di una lettura riuscita. Restituisce lo stato finale del file."""
    testi = {numero: testo for numero, testo, _ in lettura.pagine}
    origini = {numero: origine for numero, _, origine in lettura.pagine}
    TestoPagina.objects.bulk_create([
        TestoPagina(elaborazione=elaborazione, pagina=numero, testo=testo, origine=origine)
        for numero, testo, origine in lettura.pagine
    ])

    indice = _indice_delle_voci()
    tipi = {t.codice: t for t in TipoIdentificativo.objects.filter(codice__in=TIPO_PER_REGOLA.values())}
    dichiarati, _ = caricamento.soggetti_effettivi(file)
    principale = next((d.soggetto for d in dichiarati if d.principale), None)
    rivedi_le_scansioni = bool(_impostazione("ELABORAZIONE_RIVEDI_LE_SCANSIONI", True))

    # Primo giro: riconoscere i soggetti nominati nel file attraverso i loro identificativi
    trovati, preparate, per_identificativo = {}, [], {}
    for entita in lettura.entita:
        nominato = None
        tipo = tipi.get(TIPO_PER_REGOLA.get(entita["etichetta"], ""))
        if entita["fonte"] == models.DA_REGOLA and tipo is not None and tipo.accetta(entita.get("normalizzato", "")):
            nominato, _ = anagrafica.trova_o_crea(tipo, entita["normalizzato"])
            trovati[nominato.pk] = nominato
            per_identificativo[re.sub(r"\D", "", entita["normalizzato"])] = nominato
        preparate.append((entita, nominato))

    if principale is None and len(trovati) == 1:
        principale = next(iter(trovati.values()))  # nessuno dichiarato, uno solo nominato: è lui
    # L'ispettore ha dichiarato dei soggetti, ma il file ne nomina solo altri
    estraneo = bool(dichiarati and trovati and not ({d.soggetto_id for d in dichiarati} & set(trovati)))

    # Ciò che una lettura parziale precedente ha già raccolto da questo file non si ripete
    def chiave(etichetta, normalizzato, pagina):
        return _compatto(etichetta), _compatto(normalizzato), pagina

    gia_raccolte = {
        chiave(*riga) for riga in EntitaEstratta.objects.filter(file=file).values_list(
            "etichetta", "valore_normalizzato", "pagina"
        )
    }

    # Secondo giro: scrivere le entità
    nuove = []
    for entita, nominato in preparate:
        normalizzato = (entita.get("normalizzato") or " ".join(entita["valore"].split()))[:500]
        if chiave(entita["etichetta"][:120], normalizzato, entita.get("pagina")) in gia_raccolte:
            continue
        voce = indice.get(_compatto(entita["etichetta"]))
        da_scansione = origini.get(entita.get("pagina")) == models.TESTO_OCR
        verificata = entita["fonte"] == models.DA_REGOLA or regole.compare_nel_testo(
            entita["valore"], testi.get(entita.get("pagina"), "")
        )
        motivo = ""
        if estraneo and nominato is None:
            motivo = "Il file non nomina nessuna delle società dichiarate"
        elif rivedi_le_scansioni and da_scansione and (
            entita["etichetta"] in DELICATE_SE_DA_SCANSIONE
            or (voce is not None and voce.tipo_valore in ("identificativo", "importo"))
        ):
            motivo = "Identificativo o importo letto da una scansione"
        nuove.append(EntitaEstratta(
            elaborazione=elaborazione, file=file, voce=voce,
            etichetta=entita["etichetta"][:120], valore=entita["valore"][:500],
            valore_normalizzato=normalizzato,
            pagina=entita.get("pagina"),
            citazione=entita.get("citazione")
            or regole.citazione_dal_testo(entita["valore"], testi.get(entita.get("pagina"), "")),
            evento=entita.get("evento", "")[:200], periodo=entita.get("periodo", "")[:20],
            fonte=entita["fonte"], verificata=verificata, soggetto=nominato or principale,
            da_rivedere=bool(motivo), motivo_revisione=motivo,
        ))
    EntitaEstratta.objects.bulk_create(nuove)
    _segnala_valori_in_conflitto(file)

    # Il file riguarda anche le aziende dichiarate e quelle che nomina
    for dichiarato in dichiarati:
        servizi_archivio.collega_file_all_azienda(file, dichiarato.soggetto, "dichiarato")
    for soggetto in trovati.values():
        servizi_archivio.collega_file_all_azienda(file, soggetto, "estratto")

    _salva_documento(file, elaborazione, lettura.documento, per_identificativo)

    if not lettura.completa:
        # Fatte le sole regole: il file resta da elaborare, e lo completerà il modello
        FileCaricato.objects.filter(pk=file.pk).update(stato=archivio.FILE_RICEVUTO, ultimo_errore="")
        Elaborazione.objects.filter(pk=elaborazione.pk).update(
            esito=models.ESITO_PARZIALE, finita_il=timezone.now(), pagine=len(lettura.pagine)
        )
        return PARZIALE

    # Una lettura riuscita solo in parte (per esempio una risposta tagliata) va sempre rivista,
    # e il revisore deve sapere perché: l'avviso resta sul file e sull'elaborazione
    avviso = " ".join(lettura.avvisi)[:2000]
    da_rivedere = _qualcosa_da_rivedere(file) or bool(avviso)
    stato = archivio.FILE_DA_RIVEDERE if da_rivedere else archivio.FILE_ELABORATO
    FileCaricato.objects.filter(pk=file.pk).update(stato=stato, ultimo_errore=avviso)
    Elaborazione.objects.filter(pk=elaborazione.pk).update(
        errore=avviso,
        esito=models.ESITO_DA_RIVEDERE if da_rivedere else models.ESITO_OK, finita_il=timezone.now(),
        modello=lettura.modello[:120], versione_prompt=lettura.versione_prompt[:20], pagine=len(lettura.pagine),
    )
    return DA_RIVEDERE if da_rivedere else ELABORATO


def _salva_documento(file, elaborazione, proposto, per_identificativo):
    """
    Scrive il documento commerciale riconosciuto nel file, con le sue parti. Una parte
    è legata a un soggetto solo se il suo identificativo è fra quelli che le regole
    hanno letto nel file: il modello non può far nascere un soggetto. Uno per file.
    """
    if not proposto or Documento.objects.filter(file=file).exists():
        return None
    documento = Documento.objects.create(
        elaborazione=elaborazione, file=file, pagina=proposto.get("pagina"),
        tipo=proposto["tipo"][:40], numero=proposto["numero"][:60],
        data=data_da_testo(proposto["data"]), data_scritta=proposto["data"][:60],
        totale=importo_da_testo(proposto["totale"]), totale_scritto=proposto["totale"][:60],
    )
    ParteDelDocumento.objects.bulk_create([
        ParteDelDocumento(
            documento=documento, ruolo=parte["ruolo"], ruolo_proposto=parte["ruolo_proposto"][:60],
            denominazione=parte["denominazione"][:300], identificativo=parte["identificativo"][:60],
            soggetto=per_identificativo.get(re.sub(r"\D", "", parte["identificativo"]) or None),
        )
        for parte in proposto["parti"]
    ])
    return documento


def _qualcosa_da_rivedere(file):
    """Un'entità in attesa, oppure un documento i cui ruoli nessuno ha ancora confermato."""
    return (
        EntitaEstratta.objects.filter(file=file, da_rivedere=True, ritirata=False).exists()
        or Documento.objects.filter(file=file, confermato=False, ritirato=False).exists()
    )


def _segnala_valori_in_conflitto(file):
    """
    Due file danno valori diversi per la stessa voce dello stesso soggetto e periodo.
    Se la voce cambia nel tempo o ammette più valori non è un conflitto; altrimenti
    entrambe le entità vanno riviste (DECISIONI.md, n. 73).
    """
    candidate = EntitaEstratta.objects.filter(
        file=file, voce__isnull=False, soggetto__isnull=False, verificata=True,
        voce__multipla=False, voce__cambia_nel_tempo=False,
    )
    for entita in candidate:
        altre = EntitaEstratta.objects.filter(
            voce=entita.voce_id, soggetto=entita.soggetto_id, periodo=entita.periodo, ritirata=False, verificata=True
        ).exclude(pk=entita.pk)
        diverse = [a.pk for a in altre if _compatto(a.valore_normalizzato) != _compatto(entita.valore_normalizzato)]
        if diverse:
            motivo = "Valore diverso da quello di un'altra fonte per la stessa società e periodo"
            EntitaEstratta.objects.filter(pk__in=diverse + [entita.pk]).update(da_rivedere=True, motivo_revisione=motivo)
            FileCaricato.objects.filter(entita__pk__in=diverse, stato=archivio.FILE_ELABORATO).update(
                stato=archivio.FILE_DA_RIVEDERE
            )


# =====================================================================
# 4. LA CODA
# =====================================================================
def sblocca_interrotti(ore=6):
    """
    Un file rimasto "in elaborazione" dopo un'interruzione torna "ricevuto". Si
    considera interrotto se nessuna sua elaborazione è cominciata nelle ultime ore.
    Da usare con un solo processo di coda alla volta.
    """
    limite = timezone.now() - datetime.timedelta(hours=ore)
    return (
        FileCaricato.objects.filter(stato=archivio.FILE_IN_ELABORAZIONE)
        .exclude(elaborazioni__iniziata_il__gte=limite)
        .update(stato=archivio.FILE_RICEVUTO)
    )


def _prendi(gia_presi):
    """
    Il prossimo file da elaborare, già segnato "in elaborazione": prima i ricevuti
    (priorità più alta, poi i più vecchi), poi gli errori ancora ritentabili.
    Solo i file di caricamenti confermati: una bozza o un caricamento annullato non si tocca.
    Un file già preso in questo giro non si riprende: un errore si ritenta la volta dopo.
    """
    with transaction.atomic():
        in_attesa = (
            FileCaricato.objects.select_for_update(skip_locked=True, of=("self",))
            .filter(fascicolo__stato=archivio.CONFERMATO).exclude(pk__in=gia_presi)
            .order_by("-priorita", "caricato_il", "pk")
        )
        file = (
            in_attesa.filter(stato=archivio.FILE_RICEVUTO).first()
            or in_attesa.filter(stato=archivio.FILE_ERRORE, tentativi__lt=massimo_tentativi()).first()
        )
        if file is not None:
            file.stato_precedente = file.stato
            FileCaricato.objects.filter(pk=file.pk).update(stato=archivio.FILE_IN_ELABORAZIONE)
    return file


def esegui(minuti=None, massimo=None, lettori=None):
    """
    Elabora i file in attesa finché ce ne sono, per al più 'minuti' di tempo o
    'massimo' file lavorati (i file saltati non contano nel massimo). Restituisce il
    resoconto: quanti per esito e perché alcuni sono stati saltati. I file non presi
    restano in attesa per la prossima volta.
    """
    lettori = lettori if lettori is not None else lettori_predefiniti()
    scadenza = time.monotonic() + minuti * 60 if minuti else None
    resoconto = {
        ELABORATO: 0, DA_RIVEDERE: 0, PARZIALE: 0, ERRORE: 0, SALTATO: 0, "motivi": {},
        "sbloccati": sblocca_interrotti(),
    }
    # Ogni file si prende al più una volta per giro. Senza questo, un file andato in
    # errore verrebbe ripreso subito e consumerebbe tutti i tentativi in pochi secondi,
    # per esempio mentre il server del modello è spento.
    gia_presi, lavorati = [], 0
    while (massimo is None or lavorati < massimo) and (scadenza is None or time.monotonic() < scadenza):
        file = _prendi(gia_presi)
        if file is None:
            break
        gia_presi.append(file.pk)
        esito, messaggio = elabora_file(file, lettori)
        if esito == SALTATO:
            # Nessun lettore disponibile per questo file: torna com'era
            FileCaricato.objects.filter(pk=file.pk).update(stato=file.stato_precedente)
            resoconto["motivi"][messaggio] = resoconto["motivi"].get(messaggio, 0) + 1
        else:
            lavorati += 1
        resoconto[esito] += 1
    resoconto["in attesa"] = FileCaricato.objects.filter(
        fascicolo__stato=archivio.CONFERMATO, stato=archivio.FILE_RICEVUTO
    ).count()
    return resoconto


# =====================================================================
# 5. RITIRO E REVISIONE
# =====================================================================
def ritira_caricamento(fascicolo):
    """Il caricamento è stato annullato: le entità estratte dai suoi file non valgono più."""
    Documento.objects.filter(file__fascicolo=fascicolo).update(ritirato=True)
    return EntitaEstratta.objects.filter(file__fascicolo=fascicolo, ritirata=False).update(ritirata=True)


def _aggiorna_stato(file):
    """Finita la revisione di tutte le sue entità, il file passa da "da rivedere" a "elaborato"."""
    if not _qualcosa_da_rivedere(file):
        FileCaricato.objects.filter(pk=file.pk, stato=archivio.FILE_DA_RIVEDERE).update(stato=archivio.FILE_ELABORATO)


def conferma(file, numeri=None):
    """Un revisore conferma le entità in attesa del file (tutte, o solo quelle indicate)."""
    in_attesa = EntitaEstratta.objects.filter(file=file, da_rivedere=True, ritirata=False)
    if numeri is not None:
        in_attesa = in_attesa.filter(pk__in=numeri)
    confermate = in_attesa.update(da_rivedere=False, motivo_revisione="", confermata=True)
    _aggiorna_stato(file)
    return confermate


def scarta(file, numeri):
    """Un revisore scarta delle entità: restano nel registro come ritirate, fuori da tutto."""
    scartate = EntitaEstratta.objects.filter(file=file, pk__in=numeri, ritirata=False).update(
        ritirata=True, da_rivedere=False
    )
    _aggiorna_stato(file)
    return scartate


def soggetti_del_file(file):
    """I soggetti che il file riguarda (dichiarati o nominati): quelli a cui si può dare un ruolo."""
    collegamenti = archivio.CollegamentoFile.objects.filter(
        file=file, fascicolo__soggetto__isnull=False
    ).select_related("fascicolo__soggetto").order_by("pk")
    return list({c.fascicolo.soggetto_id: c.fascicolo.soggetto for c in collegamenti}.values())


def _rivedi_documento(file, dati):
    """
    Applica al documento del file ciò che il revisore ha deciso:
        {"valido": bool, "tipo", "numero", "data", "totale",
         "parti": {numero: (ruolo, numero del soggetto o None[, nome nel documento])}}
    Non valido = non è un documento: viene ritirato. Una parte senza ruolo è tolta. Il nome,
    se c'è, sostituisce quello letto dal modello (un nome vuoto lascia quello di prima).
    """
    documento = Documento.objects.filter(file=file).first()
    if documento is None:
        return
    if not dati.get("valido"):
        Documento.objects.filter(pk=documento.pk).update(ritirato=True, confermato=False)
        EntitaEstratta.objects.filter(file=file, fonte=models.DA_DOCUMENTO).delete()
        return
    Documento.objects.filter(pk=documento.pk).update(
        tipo=dati.get("tipo", "")[:40], numero=dati.get("numero", "")[:60],
        data=dati.get("data"), totale=dati.get("totale"), confermato=True, ritirato=False,
    )
    ammessi = {soggetto.pk for soggetto in soggetti_del_file(file)}
    for parte in documento.parti.all():
        ruolo, soggetto, *nome = dati.get("parti", {}).get(parte.pk, (parte.ruolo, parte.soggetto_id))
        if nome and nome[0].strip():
            parte.denominazione = " ".join(nome[0].split())[:300]
        if ruolo not in models.RUOLI:
            parte.ritirata = True
        else:
            parte.ruolo, parte.ritirata = ruolo, False
            parte.soggetto_id = soggetto if soggetto in ammessi else None
        parte.save()
    _denominazioni_dal_documento(file, documento)


def _denominazioni_dal_documento(file, documento):
    """
    Il nome con cui un documento confermato chiama una sua parte è la denominazione di
    quel soggetto: lo ha attribuito il ruolo e lo ha confermato una persona. Si riscrive
    a ogni revisione, così segue le correzioni.
    """
    EntitaEstratta.objects.filter(file=file, fonte=models.DA_DOCUMENTO).delete()
    voce = voci_valide().filter(codice="DENOMINAZIONE").first()
    testo = " ".join(TestoPagina.objects.filter(elaborazione__file=file).values_list("testo", flat=True))
    viste = set()
    for parte in documento.parti.filter(ritirata=False, soggetto__isnull=False).select_related("soggetto"):
        nome = anagrafica.nome_vero(parte.denominazione)   # "non rilevata" non è un nome
        if not nome or parte.ruolo == models.LUOGO_DI_DESTINAZIONE or parte.soggetto_id in viste:
            continue
        viste.add(parte.soggetto_id)
        EntitaEstratta.objects.create(
            elaborazione=documento.elaborazione, file=file, voce=voce, etichetta="DENOMINAZIONE",
            valore=nome[:500], valore_normalizzato=nome[:500], pagina=documento.pagina,
            citazione=regole.citazione_dal_testo(nome, testo), evento=f"{documento.tipo} {documento.numero}".strip()[:200],
            fonte=models.DA_DOCUMENTO, verificata=regole.compare_nel_testo(nome, testo), confermata=True,
            soggetto=parte.soggetto,
        )
        # Il nome di un documento vale solo se il soggetto non ne ha già uno vero (n. 93)
        if anagrafica.imposta_denominazione(parte.soggetto, nome):
            servizi_archivio.allinea_titolo(parte.soggetto)


def documenti_del_soggetto(soggetto, utente):
    """
    I documenti ammessi (elaborazione/ammissione.py) in cui il soggetto ha un ruolo, fra i file
    che l'utente può vedere, il più recente per primo:
        [{"documento", "ruolo", "verificato": bool, "altre": [parti]}]
    Con i criteri severi sono i soli documenti confermati.
    """
    from . import ammissione

    visibili = Fascicolo.objects.visibili_a(utente)
    sue = (
        ParteDelDocumento.objects.filter(
            soggetto=soggetto, ritirata=False, documento__in=ammissione.documenti(),
            documento__file__fascicolo__in=visibili,
        ).select_related("documento__file").order_by("-documento__data", "-documento__pk")
    )
    return [
        {
            "documento": parte.documento, "ruolo": parte.ruolo or parte.ruolo_proposto,
            "verificato": parte.documento.confermato,
            "altre": [
                altra for altra in parte.documento.parti.filter(ritirata=False).select_related("soggetto").order_by("pk")
                if altra.pk != parte.pk
            ],
        }
        for parte in sue
    ]


def _applica_correzioni(file, correzioni, nuove, utente):
    """
    Ciò che il revisore ha scritto di suo pugno (vedi chiudi_revisione). Restituisce (quante entità
    corrette, quante aggiunte). Un'entità corretta o aggiunta ha fonte "persona", così resta
    distinguibile da ciò che hanno letto le regole e il modello; ogni correzione va nel registro
    del fascicolo con il valore di prima, perché il dato originale non si perda.
    Le entità che ripetono il nome di una parte del documento (fonte "documento") non si
    correggono qui: seguono la parte, e si riscrivono a ogni revisione.
    """
    testi = dict(TestoPagina.objects.filter(elaborazione__file=file).values_list("pagina", "testo"))

    def nel_testo(valore, pagina):
        return regole.compare_nel_testo(valore, testi.get(pagina, "") if pagina else " ".join(testi.values()))

    corrette = 0
    for entita in EntitaEstratta.objects.filter(file=file, pk__in=list(correzioni), ritirata=False).exclude(
        fonte=models.DA_DOCUMENTO
    ).select_related("voce"):
        voluta = correzioni[entita.pk]
        voce = voluta.get("voce")
        if voce is not None and voce.pk == entita.voce_id:
            etichetta = entita.etichetta          # stessa voce: resta la parola che era nel documento
        else:
            etichetta = voce.codice if voce else (voluta.get("etichetta") or entita.etichetta)
        dopo = {
            "voce_id": voce.pk if voce else None, "etichetta": etichetta[:120],
            "valore": voluta["valore"][:500], "periodo": voluta.get("periodo", "")[:20],
            "soggetto_id": voluta["soggetto"].pk if voluta.get("soggetto") else None,
        }
        prima = {campo: getattr(entita, campo) for campo in dopo}

        def uguale(campo):   # gli spazi in più non sono una correzione
            a, b = prima[campo], dopo[campo]
            return " ".join(a.split()) == " ".join(b.split()) if isinstance(a, str) and isinstance(b, str) else a == b

        if all(uguale(campo) for campo in dopo):
            continue
        dopo = {campo: (prima[campo] if uguale(campo) else valore) for campo, valore in dopo.items()}
        for campo, valore in dopo.items():
            setattr(entita, campo, valore)
        if prima["valore"] != dopo["valore"]:
            entita.valore_normalizzato = " ".join(dopo["valore"].split())[:500]
            entita.verificata = nel_testo(dopo["valore"], entita.pagina)
        entita.fonte = models.DA_PERSONA
        entita.save()
        corrette += 1
        Evento.objects.create(
            fascicolo=file.fascicolo, utente=utente, azione="entità corretta",
            dettaglio=(
                f"{file.percorso_originale}: era «{prima['etichetta']}» = «{prima['valore']}»"
                f"{' (' + prima['periodo'] + ')' if prima['periodo'] else ''}; "
                f"ora «{dopo['etichetta']}» = «{dopo['valore']}»{' (' + dopo['periodo'] + ')' if dopo['periodo'] else ''}"
            )[:500],
        )
    aggiunte = 0
    elaborazione = file.elaborazioni.exclude(esito="errore").order_by("-iniziata_il").first() or file.elaborazioni.order_by("-iniziata_il").first()
    for nuova in nuove if elaborazione is not None else []:
        voce = nuova.get("voce")
        EntitaEstratta.objects.create(
            elaborazione=elaborazione, file=file, voce=voce,
            etichetta=(voce.codice if voce else nuova["etichetta"])[:120], valore=nuova["valore"][:500],
            valore_normalizzato=" ".join(nuova["valore"].split())[:500], pagina=nuova.get("pagina"),
            periodo=nuova.get("periodo", "")[:20], fonte=models.DA_PERSONA, soggetto=nuova.get("soggetto"),
            verificata=nel_testo(nuova["valore"], nuova.get("pagina")), confermata=True,
        )
        aggiunte += 1
        Evento.objects.create(
            fascicolo=file.fascicolo, utente=utente, azione="entità aggiunta",
            dettaglio=f"{file.percorso_originale}: «{voce.codice if voce else nuova['etichetta']}» = «{nuova['valore']}»"[:500],
        )
    return corrette, aggiunte


def chiudi_revisione(file, conservate, documento=None, correzioni=None, nuove=None, utente=None):
    """
    correzioni: {numero dell'entità: {"voce": VoceCatalogo o None, "etichetta", "valore", "periodo",
    "soggetto": Soggetto o None}} per le entità conservate che il revisore ha riscritto;
    nuove: [{"voce", "etichetta", "valore", "periodo", "soggetto", "pagina"}] per quelle che il
    programma non aveva letto e il revisore aggiunge. Vedi _applica_correzioni.


    Il revisore ha scelto che cosa tenere: le entità indicate sono confermate (e la
    conferma prevale sul controllo "il valore compare nel testo"), tutte
    le altre del file sono scartate (restano nel registro come ritirate e si possono
    ripristinare). Il file, se era stato letto per intero, diventa "elaborato"; se la
    lettura non è ancora completa o è fallita, il suo stato non cambia.
    Se il file contiene un documento commerciale, "documento" porta ciò che il revisore
    ha deciso su dati e ruoli (vedi _rivedi_documento); senza, il documento resta da
    confermare e il file resta "da rivedere".
    Restituisce (quante conservate, quante scartate).
    """
    with transaction.atomic():
        vive = EntitaEstratta.objects.filter(file=file, ritirata=False)
        scartate = vive.exclude(pk__in=conservate).update(ritirata=True, da_rivedere=False)
        tenute = vive.filter(pk__in=conservate).update(da_rivedere=False, motivo_revisione="", confermata=True)
        if correzioni or nuove:
            _applica_correzioni(
                file, {n: c for n, c in (correzioni or {}).items() if n in set(conservate)}, nuove or [], utente
            )
        if documento is not None:
            _rivedi_documento(file, documento)
        if not _qualcosa_da_rivedere(file):
            # chiusa la revisione, l'avviso di una lettura riuscita in parte ha fatto il suo lavoro
            FileCaricato.objects.filter(pk=file.pk, stato=archivio.FILE_DA_RIVEDERE).update(
                stato=archivio.FILE_ELABORATO, ultimo_errore=""
            )
    return tenute, scartate


def ripristina(file, numeri):
    """
    Un'entità scartata per errore torna fra quelle del file, in attesa di revisione;
    il file torna "da rivedere". Non vale per i file di un caricamento annullato.
    """
    if file.stato == archivio.FILE_ANNULLATO:
        return 0
    with transaction.atomic():
        ripristinate = EntitaEstratta.objects.filter(file=file, pk__in=numeri, ritirata=True).update(
            ritirata=False, da_rivedere=True, confermata=False,
            motivo_revisione="Ripristinata dopo essere stata scartata",
        )
        if ripristinate:
            FileCaricato.objects.filter(pk=file.pk, stato=archivio.FILE_ELABORATO).update(
                stato=archivio.FILE_DA_RIVEDERE
            )
    return ripristinate


# =====================================================================
# 6. LA SCHEDA DI UN SOGGETTO
# =====================================================================
def scheda_del_soggetto(soggetto, utente):
    """
    Ciò che si sa oggi di un soggetto, voce per voce, dalle entità ammesse (elaborazione/ammissione.py)
    dei file che l'utente può vedere. Restituisce un elenco, una riga per voce del catalogo:
        {"voce", "valori": [entità, la più recente per prima], "mancante": bool}
    Una voce senza valori è "mancante": non ancora arrivata, non zero. Ogni entità ha in più
    l'attributo non_verificata: vero se nessuno l'ha confermata e il controllo non la garantisce.
    Le entità fuori catalogo non hanno una voce: le dà altre_informazioni().
    """
    from . import ammissione

    visibili = Fascicolo.objects.visibili_a(utente)
    note = collections.defaultdict(list)
    entita = (
        ammissione.entita().filter(soggetto=soggetto, voce__isnull=False, file__fascicolo__in=visibili)
        .select_related("voce", "file").order_by("-estratta_il", "-pk")
    )
    for riga in entita:
        riga.non_verificata = not ammissione.verificato(riga)
        note[riga.voce_id].append(riga)
    return [
        {"voce": voce, "valori": note.get(voce.pk, []), "mancante": voce.pk not in note}
        for voce in voci_valide()
    ]


MASSIMO_ALTRE_INFORMAZIONI = 200


def altre_informazioni(soggetto, utente):
    """
    Le entità FUORI CATALOGO ammesse per un soggetto (date, importi, nomi e altro che il modello
    ha letto e che nessuna voce del catalogo riconosce), fra i file che l'utente può vedere, la
    più recente per prima. Vuoto se il criterio entita_fuori_catalogo è spento. Ognuna ha
    l'attributo non_verificata.
    """
    from . import ammissione

    if not ammissione.predefiniti().entita_fuori_catalogo:
        return []
    righe = list(
        ammissione.entita().filter(
            soggetto=soggetto, voce__isnull=True, file__fascicolo__in=Fascicolo.objects.visibili_a(utente)
        ).select_related("file").order_by("-estratta_il", "-pk")[:MASSIMO_ALTRE_INFORMAZIONI]
    )
    for riga in righe:
        riga.non_verificata = not ammissione.verificato(riga)
    return righe


# =====================================================================
# 7. CIÒ CHE SI SA DI UN'AZIENDA, IN PAROLE (per la chat, DECISIONI.md n. 84)
# =====================================================================
MASSIMO_OMONIMI = 10


def trova_azienda(cercata):
    """
    Il soggetto indicato con un identificativo (COE, partita IVA: contano le sole cifre)
    oppure con il nome, anche parziale. Restituisce (soggetto, "") oppure (None, messaggio):
    il messaggio dice che non c'è, o elenca gli omonimi fra cui scegliere.
    """
    cercata = " ".join(str(cercata or "").split())
    if not cercata:
        return None, "Indicare la società: COE, partita IVA oppure nome."
    cifre = re.sub(r"\D", "", cercata)
    if len(cifre) >= 5 and len(re.sub(r"[\W\d_]", "", cercata)) <= 6:  # un identificativo, con al più una sigla (COE, SM, IT)
        # si confrontano le sole cifre: la forma normalizzata può portare una sigla davanti
        candidati = IdentificativoSoggetto.objects.filter(valore_normalizzato__endswith=cifre)
        trovati = Soggetto.objects.filter(pk__in=[
            riga.soggetto_id for riga in candidati if re.sub(r"\D", "", riga.valore_normalizzato) == cifre
        ])
    else:
        trovati = Soggetto.objects.filter(denominazione__icontains=cercata)
    trovati = list(trovati.order_by("denominazione", "pk")[:MASSIMO_OMONIMI + 1])
    if not trovati:
        return None, f"Nessuna società nota corrisponde a «{cercata}»."
    if len(trovati) > 1:
        elenco = "\n".join(f"- {anagrafica.etichetta(s)}" for s in trovati[:MASSIMO_OMONIMI])
        altre = "\n(ce ne sono altre: restringere la ricerca)" if len(trovati) > MASSIMO_OMONIMI else ""
        return None, f"Più società corrispondono a «{cercata}». Indicare l'identificativo di una di queste:\n{elenco}{altre}"
    return trovati[0], ""


def descrivi_azienda(cercata, utente):
    """
    Ciò che l'archivio sa di un'azienda, come testo per la chat: le voci della scheda
    (note e mancanti) e i documenti confermati in cui compare. Come la pagina della
    scheda, usa solo ciò che viene da file che l'utente può vedere: non rivela né le
    indagini né i caricamenti riservati.
    """
    if not utente.has_perm("elaborazione.view_entitaestratta"):
        return "L'utente non ha il diritto di consultare i dati estratti dai file."
    soggetto, messaggio = trova_azienda(cercata)
    if soggetto is None:
        return messaggio
    scheda = scheda_del_soggetto(soggetto, utente)
    documenti = documenti_del_soggetto(soggetto, utente)
    righe = [f"Società: {anagrafica.etichetta(soggetto)}"]
    if soggetto.provvisorio:
        righe.append("Anagrafica provvisoria: la società è nota solo da identificativi dichiarati o letti nei file.")

    note = [riga for riga in scheda if not riga["mancante"]]
    righe.append(f"\nVoci note ({len(note)}):" if note else "\nNessuna voce nota.")
    for riga in note:
        valori = riga["valori"] if riga["voce"].multipla else riga["valori"][:1]
        for entita in valori:
            periodo = f" (periodo {entita.periodo})" if entita.periodo else ""
            pagina = f", pag. {entita.pagina}" if entita.pagina else ""
            righe.append(
                f"- {riga['voce'].descrizione}: {entita.valore}{periodo}{' (NON VERIFICATO)' if entita.non_verificata else ''} "
                f"[dal file {entita.file.percorso_originale}{pagina}, acquisito il {entita.estratta_il:%Y-%m-%d}]"
            )
    mancanti = [riga["voce"].descrizione for riga in scheda if riga["mancante"]]
    if mancanti:
        righe.append(f"\nVoci non ancora arrivate ({len(mancanti)}): " + "; ".join(mancanti) + ".")
        righe.append("Una voce non arrivata è un dato mancante, non un valore zero.")

    altre = altre_informazioni(soggetto, utente)
    if altre:
        righe.append(f"\nAltre informazioni lette nei file, fuori dal catalogo delle voci ({len(altre)}):")
        for entita in altre[:40]:
            righe.append(
                f"- {entita.etichetta}: {entita.valore}{' (NON VERIFICATO)' if entita.non_verificata else ''} "
                f"[dal file {entita.file.percorso_originale}]"
            )
        if len(altre) > 40:
            righe.append(f"... e altre {len(altre) - 40}: sono tutte nella scheda della società.")
    righe.append(f"\nDocumenti in cui compare ({len(documenti)}):" if documenti else "\nNessun documento.")
    for riga in documenti:
        documento = riga["documento"]
        dati = [f"{documento.tipo or 'documento'} n. {documento.numero or '-'}"]
        if documento.data:
            dati.append(f"del {documento.data:%Y-%m-%d}")
        if documento.totale is not None:
            dati.append(f"totale {documento.totale}")
        altre = "; ".join(
            f"{altra.ruolo}: {altra.denominazione}" + (f" ({altra.identificativo})" if altra.identificativo else "")
            for altra in riga["altre"]
        )
        if not riga["verificato"]:
            dati.append("(NON VERIFICATO: ruoli proposti dal modello, non confermati da una persona)")
        righe.append(f"- {' '.join(dati)}; ruolo della società: {riga['ruolo']}" + (f"; altre parti: {altre}" if altre else ""))
    righe.append(
        "\nFonte: file caricati nell'archivio ed elaborati. Questi dati non vengono dall'analisi di rete "
        "e non sono punteggi di rischio."
    )
    return "\n".join(righe)
