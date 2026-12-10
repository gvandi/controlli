"""
L'esito del controllo su una società di un'indagine (DECISIONI.md, n. 110): vuoto = in corso,
"senza_rilievi" = chiuso senza rilievi, con la data. Le righe esistenti restano "in corso".
Scritta a mano; la prova MigrazioniTest verifica che coincida con i modelli.
"""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("archivio", "0007_irregolarita")]

    operations = [
        migrations.AddField(
            model_name="soggettoinindagine",
            name="esito",
            field=models.CharField(
                blank=True, choices=[("", "Controllo in corso"), ("senza_rilievi", "Chiuso senza rilievi")],
                default="", max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="soggettoinindagine",
            name="esito_il",
            field=models.DateField(blank=True, null=True),
        ),
    ]
