"""Prove dell'anagrafica per periodo, delle regole e dell'indice che ne risulta."""
import decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from archivio import models as archivio
from archivio.models import Fascicolo
from decodifiche.models import TipoIdentificativo
from grafo import contratto
from grafo import models as grafo
import types

from grafo import interrogazione, servizio_mcp
from archivio import servizi as servizi_archivio
from elaborazione.models import Elaborazione, EntitaEstratta, VoceCatalogo
from indici import allineamento, calcolo, classifica, condivisione, importazione, prova, spazio
from indici.models import RegolaDiRischio
from soggetti import servizi as anagrafica
from soggetti.models import DatiPerPeriodo

CSV = """coe;piva;periodo;denominazione;ateco;dipendenti;fatturato
10000;;2025;Alfa S.r.l.;47.26;0;350.000,00
54321;;2025;Trasporti Beta S.r.l.;49.41;12;1.250.000,00
20000;;2025;Gamma Commerciale S.r.l.;46.19;0;90.000,00
30000;;2025;Delta S.r.l.;47.11;;
;;2025;Senza identificativo;47;0;1
40000;;25;Periodo sbagliato;47;0;1
1;;2025;COE sbagliato;47;0;1
50000;;2025;Fatturato sbagliato;47;0;molto
"""


class IndiciTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("carica_decodifiche", stdout=StringIO())
        call_command("carica_regole", stdout=StringIO())
        cls.coe = TipoIdentificativo.objects.get(codice="COE")

    def dato(self, coe, periodo="2025"):
        return DatiPerPeriodo.objects.get(soggetto=anagrafica.trova(self.coe, coe), periodo=periodo)

    def test_l_anagrafica_si_importa_per_periodo(self):
        resoconto = importazione.importa(CSV, "prova")
        self.assertEqual((resoconto["create"], resoconto["aggiornate"]), (4, 0))
        self.assertEqual([numero for numero, _ in resoconto["rifiutate"]], [6, 7, 8, 9])
        alfa = self.dato("10000")
        self.assertEqual(
            (alfa.codice_attivita, alfa.dipendenti, alfa.fatturato, alfa.fonte),
            ("47.26", 0, decimal.Decimal("350000.00"), "prova"),
        )
        # un dato che la fonte non dà resta mancante, non zero
        delta = self.dato("30000")
        self.assertEqual((delta.dipendenti, delta.fatturato), (None, None))
        # l'azienda importata è in anagrafica, non più provvisoria, e ha il suo fascicolo
        self.assertEqual((alfa.soggetto.denominazione, alfa.soggetto.provvisorio), ("Alfa S.r.l.", False))
        self.assertTrue(Fascicolo.objects.filter(faldone__codice=archivio.AZIENDE, soggetto=alfa.soggetto).exists())

        # stesso COE e stesso periodo: aggiorna; periodo nuovo (anche anno e mese): aggiunge
        altro = "coe,periodo,dipendenti,fatturato\n10000,2025,2,400000.00\n10000,2026,3,\n10000,2026-03,4,\n"
        resoconto = importazione.importa(altro)
        self.assertEqual((resoconto["create"], resoconto["aggiornate"], resoconto["rifiutate"]), (2, 1, []))
        self.assertEqual(self.dato("10000").dipendenti, 2)
        self.assertEqual(DatiPerPeriodo.objects.filter(soggetto=alfa.soggetto).count(), 3)
        with self.assertRaises(importazione.RigaNonValida):
            importazione.importa("nome;valore\nx;1\n")

    def test_il_nome_dell_anagrafica_ufficiale_prevale_su_quello_nato_dai_file(self):
        # l'azienda è nata da un documento, con un segnaposto al posto del nome
        fascicolo = servizi_archivio.acquisisci_azienda(self.coe, "10000", "non rilevata")
        soggetto = fascicolo.soggetto
        self.assertEqual((soggetto.denominazione, fascicolo.titolo), ("", "Senza denominazione (COE 10000)"))
        # un nome letto in un documento vale finché non c'è di meglio
        self.assertTrue(anagrafica.imposta_denominazione(soggetto, "Alfa (da un DDT)"))
        self.assertFalse(anagrafica.imposta_denominazione(soggetto, "Altro nome da un altro DDT"))
        self.assertFalse(anagrafica.imposta_denominazione(soggetto, "non rilevata", ufficiale=True))

        # il nome del CSV prevale, e lo mostrano tutti: anagrafica, faldone Aziende, spazio degli indici
        importazione.importa("coe;periodo;denominazione;ateco;dipendenti;fatturato\n10000;2025;Alfa Servizi Digitali S.r.l.;62.01;D2;F2\n")
        soggetto.refresh_from_db()
        fascicolo.refresh_from_db()
        self.assertEqual(soggetto.denominazione, "Alfa Servizi Digitali S.r.l.")
        self.assertEqual(fascicolo.titolo, "Alfa Servizi Digitali S.r.l. (COE 10000)")
        self.assertEqual(spazio.costruisci(None)["punti"][0]["nome"], "Alfa Servizi Digitali S.r.l.")
        # un periodo più vecchio importato dopo non cambia il nome; uno più recente sì
        importazione.importa("coe;periodo;denominazione\n10000;2023;Vecchio Nome S.r.l.\n")
        soggetto.refresh_from_db()
        self.assertEqual(soggetto.denominazione, "Alfa Servizi Digitali S.r.l.")
        importazione.importa("coe;periodo;denominazione\n10000;2026;Alfa Digitale S.p.A.\n")
        soggetto.refresh_from_db()
        self.assertEqual(soggetto.denominazione, "Alfa Digitale S.p.A.")

        # i dati già presenti si rimettono in ordine con il comando di riallineamento
        type(soggetto).objects.filter(pk=soggetto.pk).update(denominazione="non rilevata")
        type(fascicolo).objects.filter(pk=fascicolo.pk).update(titolo="non rilevata (COE 10000)")
        senza_anagrafica = servizi_archivio.acquisisci_azienda(self.coe, "20000").soggetto
        type(soggetto).objects.filter(pk=senza_anagrafica.pk).update(denominazione="Non rilevata")
        cambiati = allineamento.esegui()
        self.assertEqual({(s.pk, dopo) for s, _, dopo in cambiati}, {(soggetto.pk, "Alfa Digitale S.p.A."), (senza_anagrafica.pk, "")})
        fascicolo.refresh_from_db()
        self.assertEqual(fascicolo.titolo, "Alfa Digitale S.p.A. (COE 10000)")
        self.assertEqual(allineamento.esegui(), [])   # rilanciato, non cambia nulla

    def test_la_fonte_puo_dare_la_classe_al_posto_del_valore(self):
        testo = (
            "coe;periodo;ateco;dipendenti;fatturato\n"
            "10000;2025;47.26;D0;F2\n"      # classi: la regola scatta come con i valori
            "20000;2025;46.19;d0;f0\n"      # minuscole accettate; fatturato sotto 100.000
            "30000;2025;47.11;0;F3\n"       # un valore e una classe insieme
            "40000;2025;47.11;D99;F1\n"     # classe che non esiste
            "50000;2025;47.11;D0;tanto\n"
        )
        resoconto = importazione.importa(testo)
        self.assertEqual((resoconto["create"], [n for n, _ in resoconto["rifiutate"]]), (3, [5, 6]))
        alfa = self.dato("10000")
        self.assertEqual(
            (alfa.dipendenti, alfa.classe_dipendenti, alfa.fatturato, alfa.classe_fatturato), (None, "D0", None, "F2")
        )
        regola = RegolaDiRischio.objects.get(codice="COMMERCIO_SENZA_DIPENDENTI")
        attese = {"10000": True, "20000": False, "30000": True}
        for coe, attesa in attese.items():
            self.assertEqual(calcolo.scatta(regola, calcolo.descrivi(self.dato(coe))), attesa, coe)
        self.assertEqual(calcolo.descrivi(self.dato("20000"))["classe_fatturato"], "F0")
        # reimportare con il valore al posto della classe toglie la classe
        importazione.importa("coe;periodo;dipendenti\n10000;2025;3\n")
        alfa.refresh_from_db()
        self.assertEqual((alfa.dipendenti, alfa.classe_dipendenti), (3, ""))

    def test_una_regola_scatta_solo_se_valgono_tutte_le_sue_condizioni(self):
        importazione.importa(CSV)
        regola = RegolaDiRischio.objects.get(codice="COMMERCIO_SENZA_DIPENDENTI")
        attese = {"10000": True, "54321": False, "20000": False, "30000": False}  # 20000: fatturato sotto 100.000
        for coe, attesa in attese.items():
            self.assertEqual(calcolo.scatta(regola, calcolo.descrivi(self.dato(coe))), attesa, coe)
        self.assertEqual(
            calcolo.descrivi(self.dato("10000")),
            {"periodo": "2025", "attivita": "47.26", "classe_dipendenti": "D0", "classe_fatturato": "F2"},
        )
        # una regola senza condizioni non scatta mai; due regole dello stesso tipo si combinano senza superare 1
        vuota = RegolaDiRischio(codice="VUOTA", descrizione="", tipo="triangolazione", peso="0.90")
        self.assertFalse(calcolo.scatta(vuota, calcolo.descrivi(self.dato("10000"))))
        seconda = RegolaDiRischio(codice="B", descrizione="", tipo=regola.tipo, peso="0.50")
        indice = contratto.TIPI_IRREGOLARITA.index(regola.tipo)
        self.assertEqual(calcolo.punteggi([regola])[indice], 0.6)
        self.assertEqual(calcolo.punteggi([regola, seconda])[indice], 0.8)

    def test_l_indice_e_un_esecuzione_a_se_dell_analisi_di_rete(self):
        self.assertIsNone(calcolo.esegui()["esecuzione"])  # nessun dato reale
        importazione.importa(CSV)
        resoconto = calcolo.esegui()
        self.assertEqual(
            (resoconto["aziende"], resoconto["segnalate"], resoconto["senza_dati"], resoconto["regole"]), (4, 1, 0, 1)
        )
        esecuzione = resoconto["esecuzione"]
        self.assertEqual(esecuzione.versione_calcolo, "1.0+regole")
        # i lettori che accettano il calcolo 1.0 lo accettano; con ===1.0 l'amministratore lo esclude
        self.assertTrue(contratto.accettata(esecuzione.versione_calcolo, contratto.CALCOLO_ACCETTATO, ""))
        self.assertFalse(contratto.accettata(esecuzione.versione_calcolo, contratto.CALCOLO_ACCETTATO, "===1.0"))

        alfa = grafo.Soggetto.objects.get(riferimento=f"ANAG-{anagrafica.trova(self.coe, '10000').pk}")
        punteggio = grafo.PunteggioRischio.objects.get(esecuzione=esecuzione, soggetto=alfa, tipo="falsa_fatturazione")
        self.assertEqual((punteggio.punteggio, punteggio.sopra_soglia), (0.6, True))
        self.assertFalse(
            grafo.PunteggioRischio.objects.filter(esecuzione=esecuzione, sopra_soglia=True).exclude(soggetto=alfa).exists()
        )
        # la spiegazione è la regola scattata
        spiegazione = grafo.Spiegazione.objects.get(esecuzione=esecuzione, soggetto=alfa)
        self.assertIn("COMMERCIO_SENZA_DIPENDENTI", spiegazione.dati["features"][0]["descrizione"])
        self.assertEqual(grafo.Spiegazione.objects.filter(esecuzione=esecuzione).count(), 1)

        # la classifica della chat non presenta l'indice a regole come se fosse il punteggio della GNN
        utente = get_user_model().objects.create_user("carla", password="x")
        utente.user_permissions.add(Permission.objects.get(content_type__app_label="indici", codename="view_regoladirischio"))
        interrogazione.chiudi()
        self.addCleanup(interrogazione.chiudi)
        servizio_mcp._chiamata.sessione = types.SimpleNamespace(utente=utente)
        self.addCleanup(setattr, servizio_mcp._chiamata, "sessione", None)
        testo = servizio_mcp.classifica()
        for atteso in ("CRITERIO 1 - REGOLE DI RISCHIO (tutte le regole attive: COMMERCIO_SENZA_DIPENDENTI): 1 società:",
                       "indice 0.60; regole scattate: COMMERCIO_SENZA_DIPENDENTI",
                       "CRITERIO 4 - ANALISI DI RETE (GNN): non calcolato sui dati reali"):
            self.assertIn(atteso, testo)
        self.assertNotIn("1. Società", testo)
        self.assertIn("non riconosciuto", servizio_mcp.classifica(tipo="inventato"))
        # gli strumenti del grafo riconoscono l'azienda dal COE comunque scritto, non solo dal numero interno
        for scritto in ("COE10000", "coe 10000", "C.O.E. SM 10000", "10000", 10000, "Alfa"):
            self.assertEqual(interrogazione.risolvi_societa(scritto), (alfa.pk, None), scritto)
        self.assertIn("non è presente", interrogazione.risolvi_societa("99999")[1])

        # rieseguire senza novità sostituisce la stessa esecuzione; con dati nuovi nasce una nuova fotografia
        self.assertEqual(calcolo.esegui()["versione_dati"], resoconto["versione_dati"])
        self.assertEqual(grafo.Esecuzione.objects.count(), 1)
        importazione.importa("coe;periodo;fatturato\n20000;2025;120.000,00\n")  # ora anche la 20000 supera i 100.000
        self.assertNotEqual(calcolo.esegui()["versione_dati"], resoconto["versione_dati"])
        self.assertEqual(grafo.Esecuzione.objects.count(), 2)
        self.assertEqual(grafo.PunteggioRischio.objects.filter(sopra_soglia=True).count(), 1 + 2)


class IrregolaritaNeiDatiTest(TestCase):
    """Le irregolarità dei fascicoli d'indagine nella fotografia dei dati (DECISIONI.md, n. 109)."""

    @classmethod
    def setUpTestData(cls):
        call_command("carica_decodifiche", stdout=StringIO())
        cls.coe = TipoIdentificativo.objects.get(codice="COE")
        importazione.importa(CSV)
        cls.anna = get_user_model().objects.create_user("anna", password="x")
        cls.anna.user_permissions.add(Permission.objects.get(content_type__app_label="archivio", codename="apre_indagini"))
        cls.anna = get_user_model().objects.get(pk=cls.anna.pk)

    def nel_grafo(self, coe):
        return grafo.Soggetto.objects.get(riferimento=f"ANAG-{anagrafica.trova(self.coe, coe).pk}").pk

    def test_le_definitive_si_vedono_quelle_in_lavorazione_no_le_annullate_non_entrano(self):
        indagine = servizi_archivio.apri_indagine(self.anna, "Operazione Tramontana")
        casi = {
            "10000": ("falsa_fatturazione", archivio.IRREGOLARITA_DEFINITIVA),
            "20000": ("triangolazione", archivio.IRREGOLARITA_IN_LAVORAZIONE),
            "54321": ("triangolazione", archivio.IRREGOLARITA_ANNULLATA),
            "60000": ("fuori_oggetto_licenza", archivio.IRREGOLARITA_DEFINITIVA),   # non è nell'anagrafica da CSV
        }
        righe = {}
        for coe, (tipo, stato) in casi.items():
            soggetto = servizi_archivio.aggiungi_soggetto(indagine, self.coe, coe, self.anna)
            righe[coe] = servizi_archivio.registra_irregolarita(indagine, soggetto.pk, tipo, "2026-11-30", stato, "", self.anna)

        resoconto = calcolo.esegui()
        self.assertEqual(resoconto["aziende"], 5)   # le quattro del CSV e la 60000, nodo per la sua irregolarità
        versione = resoconto["versione_dati"]
        accertate = {
            (riga.soggetto_id, riga.tipo): riga.visibile
            for riga in grafo.IrregolaritaAccertata.objects.filter(versione_dati=versione)
        }
        self.assertEqual(accertate, {
            (self.nel_grafo("10000"), "falsa_fatturazione"): True,
            (self.nel_grafo("20000"), "triangolazione"): False,
            (self.nel_grafo("60000"), "fuori_oggetto_licenza"): True,
        })
        ispezionate = dict(grafo.DatiSoggetto.objects.filter(versione_dati=versione).values_list("soggetto_id", "ispezionata"))
        self.assertEqual(
            {coe: ispezionate[self.nel_grafo(coe)] for coe in ("10000", "20000", "54321", "60000")},
            {"10000": True, "20000": False, "54321": False, "60000": True},
        )

        # i lettori mostrano solo le definitive: di quella in lavorazione non c'è traccia
        interrogazione.chiudi()
        self.addCleanup(interrogazione.chiudi)
        self.assertEqual(interrogazione.irregolarita_accertate(self.nel_grafo("10000")), ["falsa_fatturazione"])
        self.assertIn("falsa_fatturazione", interrogazione.stato_compliance(self.nel_grafo("10000")))
        self.assertEqual(interrogazione.irregolarita_accertate(self.nel_grafo("20000")), [])
        self.assertIn("Non ispezionato", interrogazione.stato_compliance(self.nel_grafo("20000")))

        # un controllo chiuso senza rilievi: la società è "verificata senza rilievi" (n. 110)
        riga = indagine.soggetti_in_indagine.get(soggetto=anagrafica.trova(self.coe, "54321"))
        servizi_archivio.segna_esito(indagine, riga.pk, "senza_rilievi", "2026-12-01", self.anna)
        con_esito = calcolo.esegui()["versione_dati"]
        self.assertNotEqual(con_esito, versione)
        versione = con_esito
        interrogazione.chiudi()
        self.assertEqual(interrogazione.stato_compliance(self.nel_grafo("54321")), "Verificato senza rilievi")
        self.assertIn("Non ispezionato", interrogazione.stato_compliance(self.nel_grafo("20000")))

        # senza novità la fotografia resta; un cambio di stato ne dà un'altra, e fino al calcolo c'è l'avviso
        self.assertEqual(calcolo.esegui()["versione_dati"], versione)
        self.assertTrue(calcolo.stato_per_le_pagine()["aggiornati"])
        servizi_archivio.aggiorna_irregolarita(indagine, righe["20000"].pk, "2026-12-01", archivio.IRREGOLARITA_DEFINITIVA, "", self.anna)
        self.assertFalse(calcolo.stato_per_le_pagine()["aggiornati"])
        nuova = calcolo.esegui()["versione_dati"]
        self.assertNotEqual(nuova, versione)
        interrogazione.chiudi()
        self.assertEqual(interrogazione.irregolarita_accertate(self.nel_grafo("20000")), ["triangolazione"])


class ArchivioDiProvaTest(TestCase):
    """L'archivio di prova con dati simulati (DECISIONI.md, n. 111)."""

    def test_lo_stesso_seme_da_lo_stesso_progetto_e_la_verita_resta_fuori(self):
        import datetime

        oggi = datetime.date(2026, 12, 10)
        progetto = prova.progetta(60, seme=3, oggi=oggi)
        self.assertEqual(progetto, prova.progetta(60, seme=3, oggi=oggi))
        self.assertNotEqual(progetto["fatture"], prova.progetta(60, seme=4, oggi=oggi)["fatture"])
        self.assertEqual(len(progetto["societa"]), 60)
        self.assertEqual({s["tipo"] for s in progetto["societa"]}, {"", *contratto.TIPI_IRREGOLARITA})
        self.assertTrue(all(venditore != acquirente for venditore, acquirente, *_ in progetto["fatture"]))
        # una cartiera non ha dipendenti e fattura importi tondi
        cartiera = next(s for s in progetto["societa"] if s["tipo"] == "falsa_fatturazione")
        self.assertEqual(cartiera["dipendenti"], 0)
        emesse = [totale for venditore, _, _, _, totale in progetto["fatture"] if venditore == cartiera["coe"]]
        self.assertTrue(emesse and all(totale % 5000 == 0 for totale in emesse))
        self.assertIn("comportamento_piantato", prova.verita_in_csv(progetto))
        with self.assertRaises(ValueError):
            prova.progetta(10)

    def test_il_comando_scrive_un_archivio_che_l_analisi_sa_leggere(self):
        capo = get_user_model().objects.create_superuser("capo", password="x")
        uscita = StringIO()
        call_command("crea_archivio_di_prova", societa=60, seme=3, assegna_a="capo", stdout=uscita)
        progetto = prova.progetta(60, seme=3)
        self.assertEqual(DatiPerPeriodo.objects.count(), 60)
        self.assertIn("Scritte: 60 società", uscita.getvalue())
        indagini = Fascicolo.objects.filter(faldone__codice=archivio.INDAGINI)
        self.assertEqual(indagini.count(), len(progetto["indagini"]))
        self.assertEqual(Fascicolo.objects.visibili_a(capo).filter(faldone__codice=archivio.INDAGINI).count(), indagini.count())
        contano = sum(1 for r in progetto["verita"] if r["esito"] in ("definitiva", "in_lavorazione"))
        self.assertEqual(archivio.Irregolarita.objects.filter(stato__in=archivio.STATI_CHE_CONTANO).count(), contano)

        # l'analisi lo legge come i dati veri: ogni fattura è un rapporto, le irregolarità e i controlli ci sono
        resoconto = calcolo.esegui()
        self.assertEqual((resoconto["aziende"], resoconto["relazioni"], resoconto["non_verificate"]), (60, len(progetto["fatture"]), 0))
        versione = resoconto["versione_dati"]
        self.assertEqual(grafo.IrregolaritaAccertata.objects.filter(versione_dati=versione).count(), contano)
        self.assertTrue(grafo.DatiSoggetto.objects.filter(versione_dati=versione, ispezionata=True).exists())
        # la terna che si fattura in cerchio ha lo stesso amministratore: la regola sulle voci la vede
        regola = RegolaDiRischio.objects.get(codice="STESSO_AMMINISTRATORE")
        terna = {s["coe"] for s in progetto["societa"] if s["tipo"] == "triangolazione"}
        segnalate = {
            anagrafica.trova(TipoIdentificativo.objects.get(codice="COE"), coe).pk for coe in terna
        }
        self.assertLessEqual(segnalate, set(condivisione.calcola([regola])[regola.pk]))

        # una seconda volta si rifiuta: il database non è più vuoto
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            call_command("crea_archivio_di_prova", societa=60, stdout=StringIO())


class RegoleSulleVociTest(TestCase):
    """Una regola che si appoggia a una voce del catalogo: lo stesso valore di altre società (n. 107)."""

    @classmethod
    def setUpTestData(cls):
        call_command("carica_decodifiche", stdout=StringIO())
        call_command("carica_catalogo", stdout=StringIO())
        call_command("carica_regole", stdout=StringIO())
        cls.coe = TipoIdentificativo.objects.get(codice="COE")
        importazione.importa(
            "coe;periodo;denominazione;ateco;dipendenti;fatturato\n"
            "10000;2025;Alfa S.r.l.;47.26;0;350.000,00\n"
            "20000;2025;Beta S.r.l.;46.19;3;90.000,00\n"
            "30000;2025;Gamma S.r.l.;62.01;5;200.000,00\n"
            "40000;2025;Delta S.r.l.;47.11;2;80.000,00\n"
        )
        cls.voce = VoceCatalogo.objects.get(codice="AMMINISTRATORE")
        cls.fascicoli = {coe: servizi_archivio.acquisisci_azienda(cls.coe, coe) for coe in ("10000", "20000", "30000", "40000")}

    def entita(self, coe, valore, confermata=True, **altro):
        fascicolo = self.fascicoli[coe]
        file = archivio.FileCaricato.objects.create(
            fascicolo=fascicolo, percorso_originale=f"visura_{coe}_{archivio.FileCaricato.objects.count()}.pdf", impronta="0" * 64, dimensione=1,
        )
        return EntitaEstratta.objects.create(
            file=file, elaborazione=Elaborazione.objects.create(file=file), voce=self.voce, etichetta="amministratore",
            valore=valore, soggetto=fascicolo.soggetto, confermata=confermata, **altro,
        )

    def numero(self, coe):
        return self.fascicoli[coe].soggetto.pk

    def regola(self, **altro):
        valori = {"codice": "AMM", "descrizione": "Stesso amministratore", "tipo": "triangolazione", "peso": "0.50",
                  "voce": self.voce, "minimo_altre": 2}
        return RegolaDiRischio.objects.create(**{**valori, **altro})

    def test_la_regola_d_esempio_e_caricata_spenta(self):
        esempio = RegolaDiRischio.objects.get(codice="STESSO_AMMINISTRATORE")
        self.assertEqual((esempio.voce, esempio.minimo_altre, esempio.attiva), (self.voce, 2, False))

    def test_due_valori_sono_lo_stesso_a_meno_di_come_sono_scritti(self):
        self.assertEqual(condivisione.chiave("Rossi  Mario"), condivisione.chiave("MARIO ROSSI."))
        self.assertEqual(condivisione.chiave("Niccolò D'Angelo"), condivisione.chiave("d angelo niccolo"))
        self.assertNotEqual(condivisione.chiave("Mario Rossi"), condivisione.chiave("Maria Rossi"))
        self.assertEqual(condivisione.chiave(" .,- "), "")

    def test_scatta_solo_con_abbastanza_altre_societa_e_solo_su_entita_confermate(self):
        regola = self.regola()
        self.entita("10000", "Rossi Mario")
        self.entita("20000", "MARIO ROSSI")
        self.entita("30000", "Mario Rossi", confermata=False)   # letta dal modello, nessuno l'ha confermata
        self.entita("40000", "Bianchi Anna")
        self.assertEqual(condivisione.calcola([regola]), {regola.pk: {}})   # in comune con una sola altra: ne servono 2

        terza = self.entita("30000", "Mario Rossi")
        comuni = condivisione.calcola([regola])[regola.pk]
        self.assertEqual(set(comuni), {self.numero("10000"), self.numero("20000"), self.numero("30000")})
        self.assertEqual(
            comuni[self.numero("10000")], [{"valore": "Rossi Mario", "altre": sorted([self.numero("20000"), self.numero("30000")])}],
        )
        self.assertTrue(calcolo.scatta(regola, None, comuni[self.numero("10000")]))
        self.assertFalse(calcolo.scatta(regola, None, comuni.get(self.numero("40000"))))

        # un'entità scartata, di un file annullato o di un fascicolo riservato a un'indagine non conta
        terza.ritirata = True
        terza.save()
        self.assertEqual(condivisione.calcola([regola]), {regola.pk: {}})
        terza.ritirata = False
        terza.save()
        archivio.FileCaricato.objects.filter(pk=terza.file_id).update(stato=archivio.FILE_ANNULLATO)
        self.assertEqual(condivisione.calcola([regola]), {regola.pk: {}})

    def test_le_condizioni_sulle_classi_e_sulla_voce_valgono_insieme(self):
        for coe in ("10000", "20000", "30000"):
            self.entita(coe, "Rossi Mario")
        regola = self.regola(minimo_altre=1, prefissi_attivita="47")
        comuni = condivisione.calcola([regola])[regola.pk]
        dato = lambda coe: DatiPerPeriodo.objects.get(soggetto=self.fascicoli[coe].soggetto)
        self.assertTrue(calcolo.scatta(regola, calcolo.descrivi(dato("10000")), comuni.get(self.numero("10000"))))
        self.assertFalse(calcolo.scatta(regola, calcolo.descrivi(dato("20000")), comuni.get(self.numero("20000"))))  # non è commercio al dettaglio
        self.assertFalse(calcolo.scatta(regola, calcolo.descrivi(dato("40000")), comuni.get(self.numero("40000"))))  # nessun valore in comune
        self.assertFalse(calcolo.scatta(regola, None, comuni.get(self.numero("10000"))))  # senza dati per periodo le classi non valgono

    def test_l_indice_segnala_le_societa_e_la_spiegazione_dice_con_chi(self):
        regola = self.regola()
        for coe in ("10000", "20000", "30000"):
            self.entita(coe, "Rossi Mario")
        resoconto = calcolo.esegui()
        self.assertEqual((resoconto["aziende"], resoconto["segnalate"], resoconto["regole"]), (4, 3, 2))
        esecuzione = resoconto["esecuzione"]
        alfa = grafo.Soggetto.objects.get(riferimento=f"ANAG-{self.numero('10000')}")
        punteggio = grafo.PunteggioRischio.objects.get(esecuzione=esecuzione, soggetto=alfa, tipo="triangolazione")
        self.assertEqual((punteggio.punteggio, punteggio.sopra_soglia), (0.5, True))
        descrizione = grafo.Spiegazione.objects.get(
            esecuzione=esecuzione, soggetto=alfa, tipo="triangolazione"
        ).dati["features"][0]["descrizione"]
        for atteso in ("Regola AMM", "AMMINISTRATORE", "«Rossi Mario» in comune con 2 altre società", "Beta S.r.l.", "Gamma S.r.l."):
            self.assertIn(atteso, descrizione)
        # anche lo spazio degli indici e la classifica vedono la regola scattata
        punti = {p["n"]: p for p in spazio.costruisci(regola)["punti"]}
        self.assertTrue(punti[self.numero("10000")]["scatta"])
        self.assertFalse(punti[self.numero("40000")]["scatta"])

        # i dati restano "aggiornati" finché non cambia una regola o un valore confermato su cui lavora
        self.assertTrue(calcolo.stato_per_le_pagine()["aggiornati"])
        self.entita("40000", "Rossi Mario")
        stato = calcolo.stato_per_le_pagine()
        self.assertEqual((stato["aggiornati"], stato["regole_cambiate"]), (False, True))
        self.assertEqual(calcolo.esegui()["segnalate"], 4)
        self.assertTrue(calcolo.stato_per_le_pagine()["aggiornati"])
        RegolaDiRischio.objects.filter(pk=regola.pk).update(minimo_altre=5)
        self.assertTrue(calcolo.stato_per_le_pagine()["regole_cambiate"])


class SpazioTest(TestCase):
    """Le aziende come punti in tre dimensioni: indice a regole e scostamento dalle aziende simili."""

    @classmethod
    def setUpTestData(cls):
        call_command("carica_decodifiche", stdout=StringIO())
        call_command("carica_regole", stdout=StringIO())
        righe = ["coe;periodo;denominazione;ateco;dipendenti;fatturato"]
        righe += [f"{10001 + i};2025;Negozio {i};47.11;D1;F1" for i in range(9)]   # nove negozi uguali
        righe += [
            "10000;2025;Alfa S.r.l.;47.26;D0;F6",      # senza dipendenti e fatturato altissimo
            "20000;2025;Software S.r.l.;62.01;D2;F2",  # sola nella sua attività
            "30000;2025;Incompleta S.r.l.;47.11;D1;",  # manca il fatturato: non si può collocare
        ]
        importazione.importa("\n".join(righe))

    def test_lo_z_score_robusto_non_si_fa_spostare_dai_valori_estremi(self):
        z = spazio.z_robusti([1, 2, 3, 4, 5, 6, 7, 100])
        self.assertAlmostEqual(z[3], -0.169, places=3)   # mediana 4,5 e MAD 2
        self.assertGreater(z[-1], 30)
        # se più di metà dei valori coincide la MAD è zero: si usa lo scarto assoluto medio
        self.assertAlmostEqual(spazio.z_robusti([1, 1, 1, 1, 4])[-1], 3.99, places=2)
        self.assertEqual(spazio.z_robusti([2, 2, 2]), [0.0, 0.0, 0.0])
        self.assertEqual(spazio.z_robusti([5]), [0.0])

    def test_ogni_azienda_ha_tre_coordinate_una_regola_e_uno_scostamento(self):
        regola = RegolaDiRischio.objects.get(codice="COMMERCIO_SENZA_DIPENDENTI")
        dati = spazio.costruisci(regola)
        self.assertEqual((len(dati["punti"]), dati["esclusi"]), (11, 1))
        self.assertEqual([a["codice"] for a in dati["assi"]["attivita"]], ["47", "62"])
        self.assertEqual((dati["rapporti"], dati["fuori"]), ([], {}))  # nessun documento confermato
        per_nome = {p["nome"]: p for p in dati["punti"]}
        alfa, negozio, software = per_nome["Alfa S.r.l."], per_nome["Negozio 0"], per_nome["Software S.r.l."]
        # coordinate: posizione della classe sui due assi ordinati, e divisione dell'attività
        self.assertEqual((alfa["d"], alfa["f"], alfa["a"]), (0, 6, 0))
        self.assertEqual((software["d"], software["f"], software["a"]), (2, 2, 1))
        # per Alfa la regola scatta E Alfa si discosta dalle altre aziende della sua attività
        self.assertEqual((alfa["scatta"], alfa["altre"], alfa["gruppo"]), (True, [], "attività 47"))
        self.assertGreater(alfa["z"], spazio.SOGLIA_Z)
        self.assertEqual((negozio["scatta"], negozio["z"]), (False, 0.0))
        # un'attività con poche aziende si confronta con tutte
        self.assertEqual(software["gruppo"], spazio.TUTTE)
        # ciò che la regola richiede su ogni asse, per evidenziarlo: D0, da F1 in su, la divisione 47
        self.assertEqual(dati["regola"]["dentro"], {"dipendenti": [0], "fatturato": [1, 2, 3, 4, 5, 6, 7], "attivita": [0]})

        # un'altra regola: cambia per chi scatta, non lo scostamento; la prima compare fra le "altre"
        piccoli = RegolaDiRischio.objects.create(
            codice="NEGOZI_PICCOLI", descrizione="Dettaglio con 1-2 dipendenti", tipo="fuori_oggetto_licenza",
            peso="0.30", prefissi_attivita="47.1", classi_dipendenti="D1", attiva=False,
        )
        altro = spazio.costruisci(piccoli)
        self.assertEqual(sum(p["scatta"] for p in altro["punti"]), 9)
        per_nome = {p["nome"]: p for p in altro["punti"]}
        self.assertEqual((per_nome["Alfa S.r.l."]["scatta"], per_nome["Alfa S.r.l."]["altre"]), (False, ["COMMERCIO_SENZA_DIPENDENTI"]))
        self.assertEqual([p["z"] for p in altro["punti"]], [p["z"] for p in dati["punti"]])
        # senza regole restano i soli scostamenti
        nessuna = spazio.costruisci(None)
        self.assertIsNone(nessuna["regola"])
        self.assertFalse(any(p["scatta"] for p in nessuna["punti"]))

    def test_la_classifica_tiene_distinti_i_criteri(self):
        criteri = classifica.criteri()
        nome = lambda numero: criteri["punti"][numero]["nome"]
        # criterio 1: per quali aziende scattano le regole attive, con l'indice che ne risulta
        self.assertEqual([(nome(n), indice, codici) for n, indice, codici in criteri["regole_scattate"]],
                         [("Alfa S.r.l.", 0.6, ["COMMERCIO_SENZA_DIPENDENTI"])])
        # criterio 2: chi si discosta dalle aziende simili, anche senza regole
        self.assertEqual([nome(n) for n, _ in criteri["scostamento"]], ["Alfa S.r.l."])
        self.assertEqual(criteri["rapporti"], [])   # nessun documento confermato
        # due regole sulla stessa azienda si combinano; una regola indicata esclude le altre
        RegolaDiRischio.objects.create(codice="NEGOZI", descrizione="Dettaglio", tipo="triangolazione", peso="0.50", prefissi_attivita="47")
        tutte = classifica.criteri()
        self.assertEqual((len(tutte["regole_scattate"]), tutte["regole_scattate"][0][1:]), (10, (0.8, ["COMMERCIO_SENZA_DIPENDENTI", "NEGOZI"])))
        sola = classifica.criteri(RegolaDiRischio.objects.get(codice="NEGOZI"))
        self.assertEqual({indice for _, indice, _ in sola["regole_scattate"]}, {0.5})

        utente = get_user_model().objects.create_user("dino", password="x")
        self.assertIn("non ha il diritto", classifica.racconta(utente))
        utente.user_permissions.add(Permission.objects.get(content_type__app_label="indici", codename="view_regoladirischio"))
        utente = get_user_model().objects.get(pk=utente.pk)
        testo = classifica.racconta(utente, n=2)
        for atteso in ("SEGNALATE DA PIÙ CRITERI: 1 società:", "- Alfa S.r.l. (COE 10000): regole + scostamento",
                       "tutte le regole attive: COMMERCIO_SENZA_DIPENDENTI, NEGOZI): 10 società, le prime 2:",
                       "CRITERIO 2 - SCOSTAMENTO", "CRITERIO 3 - RAPPORTI CON SOCIETÀ SEGNALATE (dai documenti confermati): 0 società."):
            self.assertIn(atteso, testo)
        self.assertIn("la sola regola NEGOZI (Dettaglio)", classifica.racconta(utente, regola="negozi"))
        self.assertIn("Nessuna regola corrisponde", classifica.racconta(utente, regola="inesistente"))
        # dalla chat: senza esecuzioni nell'archivio l'analisi di rete è dichiarata non disponibile, il resto risponde
        interrogazione.chiudi()
        self.addCleanup(interrogazione.chiudi)
        servizio_mcp._chiamata.sessione = types.SimpleNamespace(utente=utente)
        self.addCleanup(setattr, servizio_mcp._chiamata, "sessione", None)
        risposta = servizio_mcp.classifica(n=2)
        self.assertIn("SOCIETÀ PIÙ RISCHIOSE, PER CRITERIO", risposta)
        self.assertIn("regole + scostamento", risposta)
        self.assertIn("CRITERIO 4 - ANALISI DI RETE (GNN): non disponibile", risposta)
        # "mostrami lo spazio degli indici": se il modello sbaglia e chiama indicatore, risponde comunque spazio
        for termine in ("indici", "spazio degli indici", "Indici di rischio", "regole"):
            self.assertIn("Regola COMMERCIO_SENZA_DIPENDENTI", servizio_mcp.indicatore(termine), termine)
        self.assertIn("/indici/spazio/?regola=COMMERCIO_SENZA_DIPENDENTI", servizio_mcp.indicatore("indici"))
        # un termine vero resta una ricerca fra gli indicatori (qui l'archivio dell'analisi di rete è vuoto)
        with self.assertRaises(contratto.ArchivioIncompatibile):
            servizio_mcp.indicatore("paesi offshore")

    def test_la_pagina_e_per_chi_puo_consultare_gli_indici(self):
        Utente = get_user_model()
        anna, bruno = Utente.objects.create_user("anna", password="x"), Utente.objects.create_user("bruno", password="x")
        anna.user_permissions.add(Permission.objects.get(content_type__app_label="indici", codename="view_regoladirischio"))
        self.client.force_login(bruno)
        self.assertEqual(self.client.get(reverse("indici:spazio")).status_code, 403)
        self.client.force_login(anna)
        RegolaDiRischio.objects.create(codice="ALTRA", descrizione="Altra regola", tipo="triangolazione", peso="0.10", classi_dipendenti="D7")
        # senza scelta, o con un codice che non esiste, vale la prima regola attiva
        for richiesta in ({}, {"regola": "inventata"}):
            self.assertEqual(self.client.get(reverse("indici:spazio"), richiesta).context["regola"].codice, "ALTRA")
        pagina = self.client.get(reverse("indici:spazio"), {"regola": "COMMERCIO_SENZA_DIPENDENTI"})
        self.assertEqual(pagina.context["regola"].codice, "COMMERCIO_SENZA_DIPENDENTI")
        self.assertContains(pagina, "Alfa S.r.l.")
        self.assertContains(pagina, 'value="2.5"')
        # la legenda nomina anche i rapporti presi dal grafo, e c'è il campo per cercare un COE
        self.assertContains(pagina, 'id="conta-rapporti"')
        self.assertContains(pagina, 'id="cerca-coe"')
        # senza il diritto di aprire le schede non ci sono collegamenti alle aziende
        self.assertTrue(all(p["scheda"] == "" for p in pagina.context["dati"]["punti"]))


class MigrazioniTest(TestCase):
    def test_la_migrazione_scritta_a_mano_coincide_con_i_modelli(self):
        try:
            call_command("makemigrations", "indici", check=True, dry_run=True, stdout=StringIO())
        except SystemExit:
            self.fail("models.py e migrations/ non coincidono: eseguire 'python manage.py makemigrations indici'.")
