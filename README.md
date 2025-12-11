# AI Email Sorter (basis)

Een simpele OOP-Python applicatie met Tkinter-GUI als startpunt voor een email-sorter.

## Structuur

- `src/main.py` — entrypoint van de applicatie
- `src/gui.py` — Tkinter GUI (`EmailSorterApp`)
- `src/services/email_sorter.py` — OOP service (`EmailSorter`) voor eenvoudige categorie-indeling
- `tests/` — plek voor unittests

## Vereisten

- Python 3.10+ (aanbevolen)

## Installatie & draaien

In de projectmap:

```bash
cd /home/dev/projects/ai-email-sorter
python -m src.main
```

Hiermee start je de Tkinter GUI.

## Volgende stappen / ideeën

- Echte e-mail inladen (IMAP/POP3 of .eml-bestanden)
- AI-model integreren voor slimmere classificatie
- Categorieën configureerbaar maken via de GUI
- Resultaten opslaan in een database of CSV

## Categorieën aanpassen

De LLM-classifier leest alle categorieën uit `src/categories.json`. Elke entry heeft:

- `tag`: unieke naam (bij voorkeur hoofdletters/underscores). Deze wordt gebruikt in het LLM-prompt én als sleutel voor `.env` overrides.
- `description`: korte uitleg voor het model zodat het weet wanneer de tag gebruikt moet worden.
- `folder` (optioneel): standaard IMAP-mapnaam waar mails met deze tag naartoe verplaatst worden. Dit kan spaties of andere karakters bevatten.

Je kunt nieuwe categorieën toevoegen of bestaande vervangen door dit bestand te wijzigen. Als je voor een tag een andere map wilt gebruiken dan in `folder` staat, zet je in `.env` een variabele met exact die `tag` en als waarde de gewenste IMAP-map. De code hoeft niet aangepast te worden.
