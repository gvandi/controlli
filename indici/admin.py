from django import forms
from django.contrib import admin

from grafo import contratto

from .models import RegolaDiRischio


class RegolaForm(forms.ModelForm):
    tipo = forms.ChoiceField(choices=[(tipo, tipo) for tipo in contratto.TIPI_IRREGOLARITA])

    class Meta:
        model = RegolaDiRischio
        fields = "__all__"


@admin.register(RegolaDiRischio)
class RegolaDiRischioAdmin(admin.ModelAdmin):
    form = RegolaForm
    list_display = (
        "codice", "descrizione", "tipo", "peso", "prefissi_attivita", "classi_dipendenti", "classi_fatturato",
        "voce", "minimo_altre", "attiva",
    )
    fieldsets = (
        (None, {"fields": ("codice", "descrizione", "tipo", "peso", "attiva")}),
        ("Condizioni sull'anagrafica (classi statistiche)", {
            "fields": ("prefissi_attivita", "classi_dipendenti", "classi_fatturato"),
            "description": "Dall'anagrafica importata da CSV. Lasciare vuoto ciò che non serve.",
        }),
        ("Condizione su una voce del catalogo (valore in comune con altre società)", {
            "fields": ("voce", "minimo_altre"),
            "description": (
                "Dai documenti letti: contano solo le entità confermate da una persona nella revisione. "
                "Le condizioni compilate valgono tutte insieme."
            ),
        }),
        ("Note", {"fields": ("note",)}),
    )
    list_filter = ("tipo", "attiva")
    search_fields = ("codice", "descrizione")
