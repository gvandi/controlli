"""
Pagine dell'archivio.

    /archivio/                    i faldoni, con il numero di fascicoli visibili
    /archivio/faldone/CODICE/     i fascicoli visibili di un faldone
    /archivio/fascicolo/N/        un fascicolo (indagine, azienda o caricamento)
    /archivio/file/N/             un file caricato: metadati propri e soggetti
    /archivio/file/N/scarica/     il contenuto originale del file

Ogni pagina parte da Fascicolo.objects.visibili_a(utente). Un fascicolo che
l'utente non può vedere risponde 404, come uno che non esiste.
"""
import datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, permission_required
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.clickjacking import xframe_options_sameorigin

from decodifiche.models import TipoDocumento, TipoIdentificativo
from soggetti import servizi as anagrafica

from . import cancellazione, caricamento, models, servizi
from .models import Caricamento, Faldone, Fascicolo, FileCaricato

MASSIMO_IN_ELENCO = 200


def _tipi_identificativo():
    return TipoIdentificativo.valide_il(datetime.date.today()).order_by("ordine", "codice")


def _tipi_documento():
    return TipoDocumento.valide_il(datetime.date.today()).order_by("ordine", "codice")


def _tipo_scelto(request):
    numero = request.POST.get("tipo", "")
    return _tipi_identificativo().filter(pk=int(numero) if numero.isdigit() else 0).first()


@login_required
@permission_required("archivio.view_fascicolo", raise_exception=True)
def faldoni(request):
    return render(request, "archivio/faldoni.html", {"faldoni": servizi.conteggi_per_faldone(request.user)})


@login_required
@permission_required("archivio.view_fascicolo", raise_exception=True)
def faldone(request, codice):
    faldone = get_object_or_404(Faldone, codice=codice.upper())
    errore = None
    puo_aprire_indagini = faldone.codice == models.INDAGINI and request.user.has_perm("archivio.apre_indagini")
    puo_aggiungere_aziende = faldone.codice == models.AZIENDE and request.user.has_perm("soggetti.add_soggetto")
    puo_caricare = faldone.codice == models.CARICAMENTI and caricamento.puo_caricare(request.user)

    if request.method == "POST":
        try:
            if request.POST.get("azione") == "apri_indagine" and puo_aprire_indagini:
                nuovo = servizi.apri_indagine(
                    request.user, request.POST.get("titolo", ""), request.POST.get("descrizione", "")
                )
                return redirect("archivio:fascicolo", numero=nuovo.pk)
            if request.POST.get("azione") == "apri_indagine_societa" and puo_aprire_indagini:
                # dalla scheda di una società: l'indagine nasce con la società già dentro
                numero = request.POST.get("fascicolo_societa", "")
                della_societa = Fascicolo.objects.visibili_a(request.user).filter(
                    pk=int(numero) if numero.isdigit() else 0, faldone__codice=models.AZIENDE, soggetto__isnull=False,
                ).select_related("soggetto").first()
                if della_societa is None:
                    raise servizi.OperazioneNonAmmessa("Società non trovata.")
                nuovo = servizi.apri_indagine_sulla_societa(request.user, della_societa.soggetto)
                return redirect("archivio:fascicolo", numero=nuovo.pk)
            if request.POST.get("azione") == "aggiungi_azienda" and puo_aggiungere_aziende:
                tipo = _tipo_scelto(request)
                if tipo is None:
                    raise servizi.OperazioneNonAmmessa("Scegliere il tipo di identificativo.")
                nuovo = servizi.acquisisci_azienda(
                    tipo, request.POST.get("valore", ""), request.POST.get("denominazione", "")
                )
                return redirect("archivio:fascicolo", numero=nuovo.pk)
            if request.POST.get("azione") == "nuovo_caricamento" and puo_caricare:
                numero = request.POST.get("indagine", "")
                indagine = (
                    caricamento.indagini_di(request.user).filter(pk=int(numero)).first() if numero.isdigit() else None
                )
                if numero and indagine is None:
                    raise caricamento.NonAmmesso("Indagine non valida.")
                nuovo = caricamento.nuovo(request.user, request.POST.get("titolo", ""), indagine)
                return redirect("archivio:fascicolo", numero=nuovo.pk)
        except (servizi.OperazioneNonAmmessa, caricamento.NonAmmesso, anagrafica.IdentificativoNonValido) as problema:
            errore = str(problema)

    fascicoli = Fascicolo.objects.visibili_a(request.user).filter(faldone=faldone)
    cerca = request.GET.get("q", "").strip()
    e_indagini = faldone.codice == models.INDAGINI
    tipo_cercato = request.GET.get("tipo", "") if e_indagini else ""
    stato_cercato = request.GET.get("stato", "") if e_indagini else ""
    if e_indagini:
        fascicoli = servizi.cerca_indagini(fascicoli, cerca, tipo_cercato, stato_cercato)
    elif cerca:
        fascicoli = fascicoli.filter(
            Q(titolo__icontains=cerca) | Q(soggetto__identificativi__valore_normalizzato__icontains=cerca)
        ).distinct()
    quanti = fascicoli.count()
    elenco = list(fascicoli.order_by("-creato_il")[:MASSIMO_IN_ELENCO])
    stati = caricamento.avanzamento(elenco)
    for riga in elenco:
        riga.stato_mostrato = stati[riga.pk]
    if e_indagini:
        # accanto a ogni indagine le sue società e le irregolarità che ha prodotto
        societa, prodotte = {}, {}
        for legame in models.SoggettoInIndagine.objects.filter(fascicolo__in=elenco).select_related("soggetto"):
            societa.setdefault(legame.fascicolo_id, []).append(
                anagrafica.etichetta(legame.soggetto) + (" - senza rilievi" if legame.esito else "")
            )
        for irregolarita in models.Irregolarita.objects.filter(fascicolo__in=elenco):
            prodotte.setdefault(irregolarita.fascicolo_id, []).append(irregolarita)
        for riga in elenco:
            riga.societa, riga.irregolarita_prodotte = societa.get(riga.pk, []), prodotte.get(riga.pk, [])
    return render(request, "archivio/faldone.html", {
        "e_indagini": e_indagini, "tipo_cercato": tipo_cercato, "stato_cercato": stato_cercato,
        "tipi_irregolarita": models.TIPI_IRREGOLARITA, "stati_irregolarita": models.STATI_IRREGOLARITA,
        "faldone": faldone,
        "fascicoli": elenco,
        "cerca": cerca,
        "quanti": quanti,
        "errore": errore,
        "puo_aprire_indagini": puo_aprire_indagini,
        "puo_aggiungere_aziende": puo_aggiungere_aziende,
        "tipi": _tipi_identificativo() if puo_aggiungere_aziende else [],
        "puo_caricare": puo_caricare,
        "indagini": caricamento.indagini_di(request.user).order_by("titolo") if puo_caricare else [],
    })


@login_required
@permission_required("archivio.view_fascicolo", raise_exception=True)
def fascicolo(request, numero):
    fascicolo = (
        Fascicolo.objects.visibili_a(request.user)
        .filter(pk=numero).select_related("faldone", "soggetto", "creato_da").first()
    )
    if fascicolo is None:
        raise Http404  # stessa risposta per "non esiste" e "non lo puoi vedere"
    if caricamento.e_caricamento(fascicolo):
        return _pagina_caricamento(request, fascicolo)
    indagine = servizi.e_indagine(fascicolo)
    errore = None

    if request.method == "POST" and indagine:
        azione = request.POST.get("azione")
        try:
            if azione in ("assegna", "revoca"):
                numero_persona = request.POST.get("utente", "")
                persona = get_user_model().objects.filter(
                    pk=int(numero_persona) if numero_persona.isdigit() else 0, is_active=True
                ).first()
                if persona is None:
                    raise servizi.OperazioneNonAmmessa("Scegliere una persona.")
                (servizi.assegna if azione == "assegna" else servizi.revoca)(fascicolo, persona, request.user)
            elif azione == "aggiungi_soggetto":
                tipo = _tipo_scelto(request)
                if tipo is None:
                    raise servizi.OperazioneNonAmmessa("Scegliere il tipo di identificativo.")
                servizi.aggiungi_soggetto(
                    fascicolo, tipo, request.POST.get("valore", ""), request.user, request.POST.get("nota", "")
                )
            elif azione == "segna_esito":
                riga = request.POST.get("riga", "")
                servizi.segna_esito(
                    fascicolo, int(riga) if riga.isdigit() else 0, request.POST.get("esito", ""),
                    request.POST.get("data", ""), request.user,
                )
            elif azione == "registra_irregolarita":
                societa = request.POST.get("societa", "")
                servizi.registra_irregolarita(
                    fascicolo, int(societa) if societa.isdigit() else 0, request.POST.get("tipo_irregolarita", ""),
                    request.POST.get("data", ""), request.POST.get("stato", ""), request.POST.get("note", ""), request.user,
                )
            elif azione == "aggiorna_irregolarita":
                riga = request.POST.get("riga", "")
                servizi.aggiorna_irregolarita(
                    fascicolo, int(riga) if riga.isdigit() else 0, request.POST.get("data", ""),
                    request.POST.get("stato", ""), request.POST.get("note", ""), request.user,
                )
            elif azione == "nuovo_caricamento":
                # i documenti dell'indagine (verbale, ingiunzione...) entrano con un caricamento riservato a lei
                nuovo = caricamento.nuovo(
                    request.user, request.POST.get("titolo", "") or f"Documenti - {fascicolo.titolo}", fascicolo
                )
                return redirect("archivio:fascicolo", numero=nuovo.pk)
            elif azione == "togli_soggetto":
                riga = request.POST.get("riga", "")
                servizi.togli_soggetto(fascicolo, int(riga) if riga.isdigit() else 0, request.user)
            return redirect("archivio:fascicolo", numero=fascicolo.pk)
        except (servizi.OperazioneNonAmmessa, caricamento.NonAmmesso, anagrafica.IdentificativoNonValido) as problema:
            errore = str(problema)

    contesto = {"fascicolo": fascicolo, "indagine": indagine, "errore": errore}
    if indagine:
        assegnazioni = list(fascicolo.assegnazioni.select_related("utente").order_by("assegnato_il"))
        assegnati = [a.utente_id for a in assegnazioni]
        contesto.update({
            "assegnazioni": assegnazioni,
            "decide_le_persone": fascicolo.creato_da_id == request.user.pk,
            "persone_assegnabili": get_user_model().objects.filter(is_active=True)
            .exclude(pk__in=assegnati).order_by("username"),
            "soggetti": [
                {"riga": riga, "etichetta": anagrafica.etichetta(riga.soggetto)}
                for riga in fascicolo.soggetti_in_indagine.select_related("soggetto").order_by("aggiunto_il")
            ],
            "tipi": _tipi_identificativo(),
            "irregolarita": [
                {"riga": riga, "societa": anagrafica.etichetta(riga.soggetto)}
                for riga in fascicolo.irregolarita.select_related("soggetto", "registrata_da")
            ],
            "tipi_irregolarita": models.TIPI_IRREGOLARITA,
            "stati_irregolarita": models.STATI_IRREGOLARITA,
            "esiti": models.ESITI_DEL_CONTROLLO,
            "oggi": datetime.date.today().isoformat(),
            "caricamenti": [
                {"fascicolo": c, "file": c.file.exclude(stato=models.FILE_ANNULLATO).count()}
                for c in fascicolo.riservati.order_by("-creato_il")
            ],
            "puo_caricare": caricamento.puo_caricare(request.user),
            "registro": fascicolo.eventi.select_related("utente").order_by("-quando")[:20],
        })
    elif fascicolo.soggetto_id:
        contesto["indagini"] = servizi.indagini_della_societa(fascicolo.soggetto, request.user)
        contesto["puo_aprire_indagini"] = request.user.has_perm("archivio.apre_indagini")
        contesto["identificativi"] = fascicolo.soggetto.identificativi.select_related("tipo").order_by("pk")
        contesto["file_collegati"] = servizi.file_collegati_visibili(fascicolo, request.user)
    return render(request, "archivio/fascicolo.html", contesto)


# =====================================================================
# CARICAMENTO DEI FILE
# =====================================================================
def _numero(request, campo):
    valore = request.POST.get(campo, "")
    return int(valore) if valore.isdigit() else 0


def _azioni_sui_soggetti(request, su):
    """Le tre azioni sui campi COE, uguali per il caricamento e per il singolo file. Vero se ne ha eseguita una."""
    azione = request.POST.get("azione")
    if azione == "coe_aggiungi":
        tipo = _tipo_scelto(request)
        if tipo is None:
            raise caricamento.NonAmmesso("Scegliere il tipo di identificativo.")
        caricamento.dichiara_soggetto(su, request.user, tipo, request.POST.get("valore", ""))
    elif azione == "coe_togli":
        caricamento.togli_soggetto_dichiarato(su, request.user, _numero(request, "riga"))
    elif azione == "coe_principale":
        caricamento.rendi_principale(su, request.user, _numero(request, "riga"))
    else:
        return False
    return True


def _pagina_caricamento(request, fascicolo):
    errore, resoconto = None, None
    # Un fascicolo del faldone Caricamenti ha sempre la sua riga di metadati
    dati_caricamento, _ = Caricamento.objects.get_or_create(fascicolo=fascicolo)
    if request.method == "POST":
        azione = request.POST.get("azione")
        try:
            if azione == "carica":
                singoli = request.FILES.getlist("file")
                di_cartella = request.FILES.getlist("cartella")
                percorsi = [""] * len(singoli) + request.POST.getlist("percorso_cartella")
                if not singoli and not di_cartella:
                    raise caricamento.NonAmmesso("Scegliere almeno un file, una cartella o un file ZIP.")
                # Qui non si rimanda alla pagina: il resoconto va mostrato subito
                resoconto = caricamento.aggiungi_file(fascicolo, request.user, singoli + di_cartella, percorsi)
            else:
                if azione == "metadati":
                    caricamento.salva_metadati(dati_caricamento, request.user, request.POST, _tipi_documento())
                elif azione == "conferma":
                    caricamento.conferma(fascicolo, request.user)
                elif azione == "annulla":
                    caricamento.annulla(fascicolo, request.user)
                elif azione == "elimina":
                    caricamento.elimina_bozza(fascicolo, request.user)
                    return redirect("archivio:faldone", codice=models.CARICAMENTI)
                else:
                    _azioni_sui_soggetti(request, fascicolo)
                return redirect("archivio:fascicolo", numero=fascicolo.pk)
        except (caricamento.NonAmmesso, anagrafica.IdentificativoNonValido) as problema:
            errore = str(problema)

    ripetute = caricamento.doppioni(fascicolo)
    elenco = list(fascicolo.file.order_by("percorso_originale"))
    for riga in elenco:
        riga.doppione = riga.impronta in ripetute
    puo_caricare = caricamento.puo_caricare(request.user)
    return render(request, "archivio/caricamento.html", {
        "fascicolo": fascicolo,
        "stato_mostrato": caricamento.avanzamento([fascicolo])[fascicolo.pk],
        "caricamento": Caricamento.objects.select_related("tipo_documento").get(pk=fascicolo.pk),
        "errore": errore,
        "resoconto": resoconto,
        "file": elenco,
        "dimensione_totale": sum(riga.dimensione for riga in elenco),
        "dichiarati": [
            {"riga": riga, "etichetta": anagrafica.etichetta(riga.soggetto)}
            for riga in caricamento.dichiarati(fascicolo)
        ],
        "in_bozza": fascicolo.stato == models.BOZZA and puo_caricare,
        "annullabile": fascicolo.stato == models.CONFERMATO and puo_caricare,
        "tipi": _tipi_identificativo(),
        "tipi_documento": _tipi_documento(),
        "nature": models.NATURE,
        "eventi": fascicolo.eventi.select_related("utente").order_by("-quando")[:30],
    })


def _file_visibile(request, numero):
    """Il file, solo se l'utente può vedere il fascicolo a cui appartiene; altrimenti 404."""
    riga = (
        FileCaricato.objects.filter(pk=numero, fascicolo__in=Fascicolo.objects.visibili_a(request.user))
        .select_related("fascicolo__faldone", "fascicolo__caricamento", "tipo_documento").first()
    )
    if riga is None:
        raise Http404
    return riga


@login_required
@permission_required("archivio.view_fascicolo", raise_exception=True)
def file(request, numero):
    riga = _file_visibile(request, numero)
    fascicolo, errore = riga.fascicolo, None
    if request.method == "POST":
        try:
            if request.POST.get("azione") == "togli_file":
                caricamento.togli_file(riga, request.user)
                return redirect("archivio:fascicolo", numero=fascicolo.pk)
            if request.POST.get("azione") == "metadati":
                caricamento.salva_metadati(riga, request.user, request.POST, _tipi_documento())
            else:
                _azioni_sui_soggetti(request, riga)
            return redirect("archivio:file", numero=riga.pk)
        except (caricamento.NonAmmesso, anagrafica.IdentificativoNonValido) as problema:
            errore = str(problema)

    effettivi = caricamento.metadati_effettivi(riga)
    soggetti, ereditati = caricamento.soggetti_effettivi(riga)
    return render(request, "archivio/file.html", {
        "file": riga,
        "fascicolo": fascicolo,
        "errore": errore,
        "effettivi": [
            {"nome": nome, "valore": effettivi[campo][0], "ereditato": effettivi[campo][1]}
            for campo, nome in (
                ("provenienza", "Provenienza"), ("tipo_documento", "Tipo di documento"), ("natura", "Natura"),
                ("periodo_dal", "Periodo dal"), ("periodo_al", "Periodo al"),
            )
        ],
        "soggetti": [{"riga": s, "etichetta": anagrafica.etichetta(s.soggetto)} for s in soggetti],
        "soggetti_ereditati": ereditati,
        "in_bozza": fascicolo.stato == models.BOZZA and caricamento.puo_caricare(request.user),
        "puo_cancellare": cancellazione.puo_cancellare(request.user, riga),
        "tipi": _tipi_identificativo(),
        "tipi_documento": _tipi_documento(),
        "nature": models.NATURE,
    })


@login_required
@permission_required("archivio.cancella_definitivamente", raise_exception=True)
def cancella_file(request, numero):
    """
    Cancellazione definitiva di un file: prima mostra che cosa verrà tolto, poi,
    con la motivazione, cancella. Chi non può vedere il file riceve 404.
    """
    riga = _file_visibile(request, numero)
    fascicolo, errore = riga.fascicolo, None
    anche_soggetti = request.POST.get("anche_soggetti") == "si" if request.method == "POST" else True
    if request.method == "POST" and request.POST.get("azione") == "cancella":
        try:
            riepilogo = cancellazione.cancella(riga, request.user, request.POST.get("motivazione", ""), anche_soggetti)
            return render(request, "archivio/file_cancellato.html", {"fascicolo": fascicolo, "riepilogo": riepilogo})
        except cancellazione.NonAmmessa as problema:
            errore = str(problema)
    return render(request, "archivio/cancella_file.html", {
        "file": riga,
        "fascicolo": fascicolo,
        "errore": errore,
        "anche_soggetti": anche_soggetti,
        "anteprima": cancellazione.anteprima(riga, anche_soggetti),
        "motivazione": request.POST.get("motivazione", ""),
    })


@login_required
@permission_required("archivio.view_fascicolo", raise_exception=True)
def scarica(request, numero):
    """Il contenuto originale, così com'è arrivato, come file da salvare."""
    riga = _file_visibile(request, numero)
    try:
        contenuto = caricamento.apri_contenuto(riga)
    except OSError:
        raise Http404
    return FileResponse(contenuto, as_attachment=True, filename=riga.percorso_originale.rsplit("/", 1)[-1])


@login_required
@permission_required("archivio.view_fascicolo", raise_exception=True)
@xframe_options_sameorigin
def anteprima(request, numero):
    """
    Il contenuto originale da mostrare DENTRO una pagina dell'applicativo (accanto alle entità,
    nella revisione): solo PDF, JPEG e PNG, riconosciuti dai primi byte. Stessa visibilità di
    scarica(). Si può incorniciare solo dalle pagine dell'applicativo stesso.
    """
    riga = _file_visibile(request, numero)
    tipo = caricamento.tipo_in_pagina(riga)
    if tipo is None:
        raise Http404
    risposta = FileResponse(
        caricamento.apri_contenuto(riga), content_type=tipo, filename=riga.percorso_originale.rsplit("/", 1)[-1]
    )
    risposta["X-Content-Type-Options"] = "nosniff"
    risposta["Cache-Control"] = "private, max-age=300"
    return risposta
