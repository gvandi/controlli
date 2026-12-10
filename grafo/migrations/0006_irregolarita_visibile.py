"""Schema 4.3: un'irregolarità accertata può non essere visibile ai lettori.

ESPANSIONE: una colonna con valore predefinito su grafo_irregolarita. Le righe esistenti
(dati simulati) restano visibili, com'erano. Un'irregolarità "in lavorazione" dei dati reali
entra nella fotografia con visibile = falso: serve all'addestramento, ma chat, mappa e pagine
non la mostrano (DECISIONI.md, n. 109). Per questo i lettori ora chiedono lo schema ~=4.3:
un lettore più vecchio la mostrerebbe.

Scritta a mano; la prova grafo.tests.MigrazioniTest verifica che coincida con models.py.
"""
from django.db import migrations, models

VERSIONE_SCHEMA = "4.3"
VERSIONE_PRECEDENTE = "4.2"


def avanti(apps, schema_editor):
    apps.get_model("grafo", "InfoArchivio").objects.update_or_create(
        chiave="versione_schema", defaults={"valore": VERSIONE_SCHEMA}
    )


def indietro(apps, schema_editor):
    apps.get_model("grafo", "InfoArchivio").objects.update_or_create(
        chiave="versione_schema", defaults={"valore": VERSIONE_PRECEDENTE}
    )


class Migration(migrations.Migration):

    dependencies = [
        ("grafo", "0005_societa"),
    ]

    operations = [
        migrations.AddField(
            model_name="irregolaritaaccertata",
            name="visibile",
            field=models.BooleanField(default=True),
        ),
        migrations.RunPython(avanti, indietro),
    ]
