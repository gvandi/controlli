"""
Operazioni sull'archivio. Le pagine (views.py) non scrivono mai direttamente
nelle tabelle: passano da qui, così le regole stanno in un posto solo.
"""
import datetime

from django.db import transaction
from django.db.models import Q

from soggetti import servizi as anagrafica

from . import models
from .models import Assegnazione, CollegamentoFile, Evento, Faldone, Fascicolo, Irregolarita, SoggettoInIndagine


class OperazioneNonAmmessa(Exception):
    """L'utente non può fare questa operazione su questo fascicolo."""


def conteggi_per_faldone(utente):
    """[(faldone, numero di fascicoli che l'utente può vedere)]: mai il totale reale."""
    visibili = Fascicolo.objects.visibili_a(utente)
    return [(faldone, visibili.filter(faldone=faldone).count()) for faldone in Faldone.objects.order_by("ordine")]


def fascicolo_azienda(soggetto):
    """Il fascicolo del soggetto nel faldone Aziende; lo crea se non c'è. Restituisce (fascicolo, creato)."""
    return Fascicolo.objects.get_or_create(
        faldone=Faldone.objects.get(codice=models.AZIENDE),
        soggetto=soggetto,
        defaults={"titolo": anagrafica.etichetta(soggetto)[:200]},
    )


def allinea_titolo(soggetto):
    """Il titolo del fascicolo dell'azienda segue la denominazione del soggetto. Restituisce il fascicolo."""
    fascicolo, creato = fascicolo_azienda(soggetto)
    titolo = anagrafica.etichetta(soggetto)[:200]
    if not creato and fascicolo.titolo != titolo:
        fascicolo.titolo = titolo
        fascicolo.save(update_fields=["titolo"])
    return fascicolo


def acquisisci_azienda(tipo, valore, denominazione=""):
    """
    Trova o crea il soggetto con quell'identificativo e il suo fascicolo nel faldone
    Aziende. Può sollevare anagrafica.IdentificativoNonValido.
    """
    with transaction.atomic():
        soggetto, _ = anagrafica.trova_o_crea(tipo, valore, denominazione)
        # la denominazione può essere arrivata dopo: il titolo la segue
        fascicolo = allinea_titolo(soggetto)
    return fascicolo


def apri_indagine(utente, titolo, descrizione=""):
    """Apre un fascicolo d'indagine: chi lo apre vi è assegnato e ne decide le persone (DECISIONI.md, n. 18)."""
    if not utente.has_perm("archivio.apre_indagini"):
        raise OperazioneNonAmmessa("Non hai il diritto di aprire indagini.")
    titolo = (titolo or "").strip()
    if not titolo:
        raise OperazioneNonAmmessa("Indicare il titolo dell'indagine.")
    with transaction.atomic():
        fascicolo = Fascicolo.objects.create(
            faldone=Faldone.objects.get(codice=models.INDAGINI), titolo=titolo[:200],
            descrizione=(descrizione or "").strip(), creato_da=utente,
        )
        Assegnazione.objects.create(fascicolo=fascicolo, utente=utente, assegnato_da=utente)
    return fascicolo


def e_indagine(fascicolo):
    return fascicolo.faldone.codice == models.INDAGINI


def _solo_chi_ha_aperto(fascicolo, utente):
    if not e_indagine(fascicolo) or fascicolo.creato_da_id != utente.pk:
        raise OperazioneNonAmmessa("Le persone assegnate le decide chi ha aperto l'indagine.")


def _solo_assegnati(fascicolo, utente):
    if not e_indagine(fascicolo) or not fascicolo.assegnazioni.filter(utente=utente).exists():
        raise OperazioneNonAmmessa("Operazione riservata alle persone assegnate all'indagine.")


def assegna(fascicolo, persona, da):
    _solo_chi_ha_aperto(fascicolo, da)
    Assegnazione.objects.get_or_create(fascicolo=fascicolo, utente=persona, defaults={"assegnato_da": da})


def revoca(fascicolo, persona, da):
    _solo_chi_ha_aperto(fascicolo, da)
    if persona.pk == fascicolo.creato_da_id:
        raise OperazioneNonAmmessa("Chi ha aperto l'indagine non può essere tolto.")
    Assegnazione.objects.filter(fascicolo=fascicolo, utente=persona).delete()


def aggiungi_soggetto(fascicolo, tipo, valore, da, nota=""):
    """Collega all'indagine il soggetto con quell'identificativo (creandolo provvisorio se manca)."""
    _solo_assegnati(fascicolo, da)
    with transaction.atomic():
        soggetto, _ = anagrafica.trova_o_crea(tipo, valore)
        SoggettoInIndagine.objects.get_or_create(
            fascicolo=fascicolo, soggetto=soggetto, defaults={"aggiunto_da": da, "nota": (nota or "")[:255]}
        )
    return soggetto


def togli_soggetto(fascicolo, numero, da):
    _solo_assegnati(fascicolo, da)
    SoggettoInIndagine.objects.filter(fascicolo=fascicolo, pk=numero).delete()


# =====================================================================
# INDAGINE SU UNA SOCIETÀ E IRREGOLARITÀ (DECISIONI.md, n. 108)
# =====================================================================
def apri_indagine_sulla_societa(utente, soggetto):
    """
    Apre un fascicolo d'indagine dalla scheda di una società: il titolo porta nome e
    identificativi (il COE è la chiave con cui lo si ritrova) e la società è già nell'indagine.
    """
    with transaction.atomic():
        fascicolo = apri_indagine(utente, f"Indagine - {anagrafica.etichetta(soggetto)}")
        SoggettoInIndagine.objects.create(fascicolo=fascicolo, soggetto=soggetto, aggiunto_da=utente)
        _evento(fascicolo, utente, "indagine aperta", "dalla scheda della società")
    return fascicolo


def indagini_della_societa(soggetto, utente):
    """
    Le indagini che riguardano la società FRA QUELLE CHE L'UTENTE PUÒ VEDERE, dalla più recente,
    ognuna con .irregolarita_della_societa, .senza_rilievi e .senza_rilievi_il. A chi non è assegnato l'elenco è vuoto: non si
    capisce nemmeno che un'indagine esiste.
    """
    indagini = list(
        Fascicolo.objects.visibili_a(utente)
        .filter(faldone__codice=models.INDAGINI, soggetti_in_indagine__soggetto=soggetto)
        .distinct().order_by("-creato_il")
    )
    per_indagine = {}
    for riga in Irregolarita.objects.filter(fascicolo__in=indagini, soggetto=soggetto):
        per_indagine.setdefault(riga.fascicolo_id, []).append(riga)
    esiti = dict(
        SoggettoInIndagine.objects.filter(fascicolo__in=indagini, soggetto=soggetto, esito=models.ESITO_SENZA_RILIEVI)
        .values_list("fascicolo_id", "esito_il")
    )
    for indagine in indagini:
        indagine.irregolarita_della_societa = per_indagine.get(indagine.pk, [])
        indagine.senza_rilievi, indagine.senza_rilievi_il = indagine.pk in esiti, esiti.get(indagine.pk)
    return indagini


def _evento(fascicolo, utente, azione, dettaglio=""):
    Evento.objects.create(fascicolo=fascicolo, utente=utente, azione=azione[:30], dettaglio=dettaglio[:500])


def _data(testo, di_che_cosa="dell'irregolarità"):
    try:
        data = datetime.date.fromisoformat((testo or "").strip())
    except ValueError:
        raise OperazioneNonAmmessa(f"Indicare la data {di_che_cosa} (giorno, mese, anno).") from None
    if data > datetime.date.today():
        raise OperazioneNonAmmessa(f"La data {di_che_cosa} non può essere nel futuro.")
    return data


def _irregolarita_che_contano(fascicolo, numero_soggetto):
    return Irregolarita.objects.filter(
        fascicolo=fascicolo, soggetto_id=numero_soggetto, stato__in=models.STATI_CHE_CONTANO
    )


def segna_esito(fascicolo, numero_riga, esito, data, da):
    """
    L'esito del controllo su una società dell'indagine: "senza rilievi" (con la data di chiusura)
    oppure di nuovo in corso. Non si chiude senza rilievi una società che in questa indagine ha
    un'irregolarità in lavorazione o definitiva: prima va annullata quella.
    """
    _solo_assegnati(fascicolo, da)
    riga = fascicolo.soggetti_in_indagine.filter(pk=numero_riga).first()
    if riga is None:
        raise OperazioneNonAmmessa("Scegliere una società dell'indagine.")
    esito = _scelta(esito, models.ESITI_DEL_CONTROLLO, "l'esito del controllo")
    if esito == models.ESITO_SENZA_RILIEVI:
        if _irregolarita_che_contano(fascicolo, riga.soggetto_id).exists():
            raise OperazioneNonAmmessa(
                "Questa società ha un'irregolarità in lavorazione o definitiva in questa indagine: "
                "il controllo non può chiudersi senza rilievi finché non è annullata."
            )
        riga.esito_il = _data(data, "di chiusura del controllo")
    else:
        riga.esito_il = None
    riga.esito = esito
    riga.save()
    _evento(fascicolo, da, "esito del controllo", f"{anagrafica.etichetta(riga.soggetto)}: {riga.get_esito_display().lower()}")
    return riga


def _scelta(valore, scelte, che_cosa):
    if valore not in dict(scelte):
        raise OperazioneNonAmmessa(f"Scegliere {che_cosa}.")
    return valore


def _non_chiuso_senza_rilievi(fascicolo, numero_soggetto, stato):
    """Un'irregolarità che conta e l'esito "senza rilievi" non stanno insieme nella stessa indagine."""
    chiuso = fascicolo.soggetti_in_indagine.filter(soggetto_id=numero_soggetto, esito=models.ESITO_SENZA_RILIEVI)
    if stato in models.STATI_CHE_CONTANO and chiuso.exists():
        raise OperazioneNonAmmessa(
            "Per questa società il controllo risulta chiuso senza rilievi: riportalo prima a «controllo in corso»."
        )


def registra_irregolarita(fascicolo, numero_soggetto, tipo, data, stato, note, da):
    """
    Registra un'irregolarità prodotta dall'indagine a carico di una delle sue società.
    La stessa società non può avere due volte lo stesso tipo nella stessa indagine: si
    aggiorna quella che c'è.
    """
    _solo_assegnati(fascicolo, da)
    riga = fascicolo.soggetti_in_indagine.filter(soggetto_id=numero_soggetto).first()
    if riga is None:
        raise OperazioneNonAmmessa("Scegliere una società dell'indagine.")
    tipo = _scelta(tipo, models.TIPI_IRREGOLARITA, "il tipo di irregolarità")
    stato = _scelta(stato, models.STATI_IRREGOLARITA, "lo stato")
    data = _data(data)
    if Irregolarita.objects.filter(fascicolo=fascicolo, soggetto_id=numero_soggetto, tipo=tipo).exists():
        raise OperazioneNonAmmessa(
            "Per questa società l'indagine ha già un'irregolarità di questo tipo: aggiorna quella."
        )
    _non_chiuso_senza_rilievi(fascicolo, numero_soggetto, stato)
    irregolarita = Irregolarita.objects.create(
        fascicolo=fascicolo, soggetto_id=numero_soggetto, tipo=tipo, data=data, stato=stato,
        note=(note or "").strip(), registrata_da=da,
    )
    _evento(fascicolo, da, "irregolarità registrata", f"{irregolarita.get_tipo_display()}, {irregolarita.get_stato_display().lower()}")
    return irregolarita


def aggiorna_irregolarita(fascicolo, numero, data, stato, note, da):
    """Cambia data, stato e note di un'irregolarità dell'indagine. Il passaggio di stato resta nel registro."""
    _solo_assegnati(fascicolo, da)
    irregolarita = Irregolarita.objects.filter(fascicolo=fascicolo, pk=numero).first()
    if irregolarita is None:
        raise OperazioneNonAmmessa("Irregolarità non trovata in questa indagine.")
    prima = irregolarita.get_stato_display().lower()
    _non_chiuso_senza_rilievi(fascicolo, irregolarita.soggetto_id, stato)
    irregolarita.stato = _scelta(stato, models.STATI_IRREGOLARITA, "lo stato")
    irregolarita.data = _data(data)
    irregolarita.note = (note or "").strip()
    irregolarita.save()
    dopo = irregolarita.get_stato_display().lower()
    _evento(
        fascicolo, da, "irregolarità aggiornata",
        f"{irregolarita.get_tipo_display()}: " + (f"da {prima} a {dopo}" if prima != dopo else f"resta {dopo}"),
    )
    return irregolarita


def cerca_indagini(fascicoli, cerca="", tipo="", stato=""):
    """
    Restringe dei fascicoli d'indagine (già limitati a quelli visibili): per titolo o per
    identificativo di una loro società ("10276" e "COE10276" trovano lo stesso), e per tipo
    e stato di un'irregolarità che hanno prodotto.
    """
    if cerca:
        cifre = "".join(c for c in cerca if c.isdigit())
        filtro = Q(titolo__icontains=cerca) | Q(
            soggetti_in_indagine__soggetto__identificativi__valore_normalizzato__icontains=cerca
        )
        if cifre and cifre != cerca:
            filtro |= Q(soggetti_in_indagine__soggetto__identificativi__valore_normalizzato__icontains=cifre)
        fascicoli = fascicoli.filter(filtro)
    if tipo == models.ESITO_SENZA_RILIEVI:
        # le indagini in cui il controllo su almeno una società si è chiuso senza rilievi
        return fascicoli.filter(soggetti_in_indagine__esito=models.ESITO_SENZA_RILIEVI).distinct()
    if tipo or stato:
        righe = Irregolarita.objects.all()
        if tipo:
            righe = righe.filter(tipo=tipo)
        if stato:
            righe = righe.filter(stato=stato)
        fascicoli = fascicoli.filter(pk__in=righe.values("fascicolo"))
    return fascicoli.distinct()


def collega_file_all_azienda(file, soggetto, origine):
    """
    Collega un file al fascicolo dell'azienda (creandolo se manca). Il file non si
    sposta: resta nel suo caricamento. Restituisce il fascicolo dell'azienda.
    """
    fascicolo, _ = fascicolo_azienda(soggetto)
    CollegamentoFile.objects.get_or_create(file=file, fascicolo=fascicolo, defaults={"origine": origine})
    return fascicolo


def file_collegati_visibili(fascicolo, utente):
    """I file collegati a un fascicolo d'azienda che l'utente può vedere: quelli dei caricamenti a lui visibili."""
    return (
        CollegamentoFile.objects.filter(
            fascicolo=fascicolo, file__fascicolo__in=Fascicolo.objects.visibili_a(utente)
        )
        .exclude(file__stato=models.FILE_ANNULLATO)
        .select_related("file", "file__fascicolo").order_by("-collegato_il")
    )
