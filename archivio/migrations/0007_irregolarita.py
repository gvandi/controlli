"""
Le irregolarità prodotte da un'indagine (DECISIONI.md, n. 108): una riga per società e tipo,
con data, stato (in lavorazione, definitiva, annullata) e note.
Scritta a mano; la prova MigrazioniTest verifica che coincida con i modelli.
"""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("archivio", "0006_societa"),
        ("soggetti", "0005_societa"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Irregolarita",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("tipo", models.CharField(
                    choices=[
                        ("triangolazione", "Triangolazione"),
                        ("falsa_fatturazione", "Falsa fatturazione"),
                        ("fuori_oggetto_licenza", "Attività fuori dall'oggetto della licenza"),
                        ("prodotti_diversi_dal_pubblicizzato", "Prodotti diversi da quelli pubblicizzati"),
                    ],
                    max_length=60,
                )),
                ("data", models.DateField()),
                ("stato", models.CharField(
                    choices=[("in_lavorazione", "In lavorazione"), ("definitiva", "Definitiva"), ("annullata", "Annullata")],
                    default="in_lavorazione", max_length=20,
                )),
                ("note", models.TextField(blank=True, default="")),
                ("registrata_il", models.DateTimeField(auto_now_add=True)),
                ("aggiornata_il", models.DateTimeField(auto_now=True)),
                ("fascicolo", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name="irregolarita", to="archivio.fascicolo",
                )),
                ("registrata_da", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+",
                    to=settings.AUTH_USER_MODEL,
                )),
                ("soggetto", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="+", to="soggetti.soggetto",
                )),
            ],
            options={
                "verbose_name": "irregolarità",
                "verbose_name_plural": "irregolarità",
                "ordering": ["-data", "pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="irregolarita",
            constraint=models.UniqueConstraint(fields=("fascicolo", "soggetto", "tipo"), name="irregolarita_unica"),
        ),
    ]
