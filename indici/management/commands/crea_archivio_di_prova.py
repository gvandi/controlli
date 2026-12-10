"""
Crea un archivio di prova con dati SIMULATI (indici/prova.py; DECISIONI.md, n. 111): società,
fatture, visure, indagini con irregolarità e controlli senza rilievi. Va lanciato su un database
a parte, vuoto: su un database che contiene già delle società si rifiuta.

    CONTROLLI_DB_NAME=controlli_prova python manage.py crea_archivio_di_prova --assegna-a admin
"""
import pathlib

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from indici import prova


class Command(BaseCommand):
    help = "Crea un archivio di prova con dati simulati, in un database vuoto."

    def add_arguments(self, parser):
        parser.add_argument("--societa", type=int, default=600, help="Quante società (da 60 a 9000; predefinito 600).")
        parser.add_argument("--seme", type=int, default=1, help="Lo stesso seme dà lo stesso archivio (predefinito 1).")
        parser.add_argument(
            "--assegna-a", default="",
            help="Nome di un utente da assegnare a tutte le indagini di prova: senza, dalle pagine non le vede nessuno.",
        )
        parser.add_argument(
            "--verita", default="",
            help="File CSV in cui scrivere il comportamento piantato in ogni società (da tenere fuori dall'archivio).",
        )
        parser.add_argument("--solo-progetto", action="store_true", help="Dice che cosa creerebbe, senza scrivere nulla.")

    def handle(self, *args, **opzioni):
        try:
            progetto = prova.progetta(opzioni["societa"], opzioni["seme"])
        except ValueError as problema:
            raise CommandError(str(problema))
        for riga in prova.riassunto(progetto):
            self.stdout.write(riga)
        if opzioni["solo_progetto"]:
            return

        persona = None
        if opzioni["assegna_a"]:
            persona = get_user_model().objects.filter(username=opzioni["assegna_a"], is_active=True).first()
            if persona is None:
                raise CommandError(f"Utente «{opzioni['assegna_a']}» non trovato o non attivo.")
        # ciò che serve prima: decodifiche (tipi di identificativo, classi), catalogo delle voci, regole
        for comando in ("carica_decodifiche", "carica_catalogo", "carica_regole"):
            call_command(comando, stdout=self.stdout)
        try:
            esito = prova.scrivi(progetto, assegna_a=persona)
        except prova.NonVuoto as problema:
            raise CommandError(str(problema))

        self.stdout.write(
            f"Scritte: {esito['societa']} società, {esito['fatture']} fatture, {esito['indagini']} indagini."
        )
        for numero, motivo in esito["rifiutate"][:10]:
            self.stdout.write(f"  riga {numero} dell'anagrafica rifiutata: {motivo}")
        if opzioni["verita"]:
            pathlib.Path(opzioni["verita"]).write_text(prova.verita_in_csv(progetto), encoding="utf-8")
            self.stdout.write(f"Comportamenti piantati scritti in {opzioni['verita']}")
        if persona is None:
            self.stdout.write("Nessun utente assegnato alle indagini: dalle pagine non le vedrà nessuno (--assegna-a).")
        self.stdout.write("Ora: python manage.py calcola_indici   (fotografa i dati e calcola l'indice a regole)")
