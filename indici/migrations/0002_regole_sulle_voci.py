"""
Regole che si appoggiano a una voce del catalogo (DECISIONI.md, n. 107): la voce e il numero
minimo di altre società con cui il valore deve essere in comune. Le regole esistenti non
cambiano: senza voce valgono come prima.
Scritta a mano; la prova MigrazioniTest verifica che coincida con i modelli.
"""
import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("indici", "0001_iniziale"), ("elaborazione", "0004_nomi_in_italiano")]

    operations = [
        migrations.AddField(
            model_name="regoladirischio",
            name="voce",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+",
                to="elaborazione.vocecatalogo",
                help_text="Voce del catalogo delle entità. Se indicata, la regola scatta quando il valore di questa voce è lo stesso di altre società (stesso amministratore, stesso socio, stessa sede).",
            ),
        ),
        migrations.AddField(
            model_name="regoladirischio",
            name="minimo_altre",
            field=models.PositiveSmallIntegerField(
                default=1, validators=[django.core.validators.MinValueValidator(1)],
                help_text="Con quante ALTRE società, almeno, il valore deve essere in comune. Vale solo se è indicata una voce.",
            ),
        ),
    ]
