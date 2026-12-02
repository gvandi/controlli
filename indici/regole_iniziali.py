"""
Una regola di partenza, da adattare con l'amministrazione.

(codice, descrizione, tipo, peso, prefissi dell'attività, classi di dipendenti, classi di fatturato)
"""
# Regole che si appoggiano a una voce del catalogo (DECISIONI.md, n. 107). Sono caricate SPENTE:
# le accende il Configuratore, dopo aver scelto peso e numero minimo con l'amministrazione.
# (codice, descrizione, tipo, peso, codice della voce del catalogo, minimo di altre società)
REGOLE_SULLE_VOCI = [
    (
        "STESSO_AMMINISTRATORE",
        "Stesso amministratore di almeno 2 altre società",
        "triangolazione", "0.50", "AMMINISTRATORE", 2,
    ),
]

REGOLE = [
    (
        "COMMERCIO_SENZA_DIPENDENTI",
        "Commercio con fatturato da 100.000 euro in su e nessun dipendente",
        "falsa_fatturazione", "0.60", "46.1, 47", "D0", "F1, F2, F3, F4, F5, F6, F7",
    ),
]
