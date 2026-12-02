"""
VALORI IN COMUNE FRA SOCIETÀ, per le regole che si appoggiano a una voce del catalogo
(DECISIONI.md, n. 107).

Una regola con una voce (RegolaDiRischio.voce) scatta per una società quando il valore di quella
voce è lo stesso di almeno "minimo_altre" ALTRE società: lo stesso amministratore, lo stesso
socio, la stessa sede legale.

    Che cosa conta:
      - solo le entità CONFERMATE da una persona nella revisione: un errore di lettura del
        modello non deve poter segnalare una società;
      - non scartate, attribuite a una società, di file non annullati;
      - mai quelle dei caricamenti riservati a un'indagine: l'indice è visibile a tutti.
    Che cosa vuol dire "lo stesso valore": uguale a meno di maiuscole, accenti, punteggiatura e
    ordine delle parole ("Rossi Mario" e "Mario  ROSSI" sono la stessa persona). Due omonimi
    veri risultano uguali: per questo la spiegazione riporta il valore e le società, e la
    regola dà un peso, non una certezza.
    Valgono tutti i valori confermati di una società per quella voce, non solo il più recente:
    un amministratore di ieri è comunque un legame.

    calcola(regole)   -> {numero della regola: {numero del soggetto: [{"valore", "altre": [soggetti]}]}}
    impronta(regole)  -> una stringa che cambia se cambiano le regole o i valori su cui lavorano
"""
import collections
import hashlib
import json
import re
import unicodedata

from archivio import models as archivio
from elaborazione.models import EntitaEstratta


def chiave(valore):
    """La forma con cui due valori si confrontano: minuscole senza accenti, parole in ordine alfabetico."""
    piano = unicodedata.normalize("NFKD", str(valore or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(sorted(re.findall(r"[a-z0-9]+", piano)))


def _entita(voci):
    return (
        EntitaEstratta.objects.filter(voce__in=voci, confermata=True, ritirata=False, soggetto__isnull=False)
        .exclude(file__stato=archivio.FILE_ANNULLATO)
        .filter(file__fascicolo__faldone__riservato=False, file__fascicolo__riservato_a__isnull=True)
        .order_by("pk").values_list("voce_id", "soggetto_id", "valore")
    )


def _per_voce(voci):
    """{voce: {chiave: {"valore": come è scritto la prima volta, "soggetti": {numeri}}}}"""
    per_voce = collections.defaultdict(dict)
    for voce, soggetto, valore in _entita(voci):
        forma = chiave(valore)
        if forma:
            per_voce[voce].setdefault(forma, {"valore": " ".join(valore.split()), "soggetti": set()})["soggetti"].add(soggetto)
    return per_voce


def calcola(regole):
    """
    Per ogni regola che ha una voce, le società per cui la condizione sul valore condiviso vale:
        {numero della regola: {numero del soggetto: [{"valore", "altre": [numeri dei soggetti]}]}}
    Una regola senza voce non compare.
    """
    con_voce = [regola for regola in regole if regola.voce_id]
    per_voce = _per_voce({regola.voce_id for regola in con_voce})
    esito = {}
    for regola in con_voce:
        per_soggetto = collections.defaultdict(list)
        for gruppo in per_voce.get(regola.voce_id, {}).values():
            if len(gruppo["soggetti"]) - 1 >= max(regola.minimo_altre, 1):
                for soggetto in gruppo["soggetti"]:
                    per_soggetto[soggetto].append({"valore": gruppo["valore"], "altre": sorted(gruppo["soggetti"] - {soggetto})})
        esito[regola.pk] = dict(per_soggetto)
    return esito


def impronta(regole):
    """
    Cambia se cambia una regola attiva o un valore confermato delle voci su cui lavorano: serve a
    capire se l'indice calcolato è ancora quello che le regole darebbero ora.
    """
    definizioni = sorted(
        (r.codice, r.tipo, str(r.peso), r.prefissi_attivita, r.classi_dipendenti, r.classi_fatturato, r.voce_id, r.minimo_altre)
        for r in regole
    )
    valori = sorted((voce, soggetto, chiave(valore)) for voce, soggetto, valore in _entita({r.voce_id for r in regole if r.voce_id}))
    return hashlib.sha256(json.dumps([definizioni, valori], default=str).encode()).hexdigest()[:32]
