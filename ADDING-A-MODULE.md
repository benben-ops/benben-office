# Adding a module or a text in Slovak and English

BenBen Office is bilingual: every screen, notice and stored text exists in Slovak and English. A new module or text must be created in both
languages at once. The Slovak text stays in the program and is the **translation key**; in Slovak the translation function returns its input
unchanged, in English it looks the text up in the dictionary `core/src/i18n/en/<area>.json`. A missing translation shows as `[Slovak text]` –
nothing is replaced silently.

> The dictionaries shipped with the product are generated from the translation register of the source project and are overwritten by every
> update. Do not edit them. The register and its tools are not part of the product.

## 1. Who reads the text and where it ends up

| | Text | Function |
|---|---|---|
| a | an answer to the person at the screen (error, message, label, button) | `Tx` / `Txn` – the person's language |
| b | a text that is stored (database, audit, file) or sent to another person (email, Telegram, report) | `Txi` – the installation's language |
| c | a text the program recognises things by (keywords, states, markers in data, compared values) | not wrapped – stays Slovak |
| d | an instruction or a tool description for the AI | not wrapped – AI instructions stay Slovak |

When in doubt, do not wrap. Keys, codes, technical values, log lines and comments are not translated.

## 2. Service (Python, `core/src/`)

```python
from src.i18n import Tx, Txn, Txi, Tx_
from src import i18n

return {"ok": False, "error": Tx("správa nenájdená")}                 # (a)
Tx("Prípad {cid}: {n} správ", cid=cid, n=len(a))                      # placeholders {name}
Txn(n, ("doklad", "doklady", "dokladov"))                             # plural forms (1 / 2–4 / other)
detail=Txi("pravidlo uložené")                                        # (b) stored → installation language
NAZVY = {"done": Tx_("hotovo")}; Tx(NAZVY[k]) if k in NAZVY else k    # constant: Tx_ at definition, Tx at output
```
Build whole sentences with placeholders, never pieces joined with `+`. Dates and percentages: `i18n.den(d, "%d.%m.")`,
`i18n.den_rok(d, "%d. %m. %Y")`, `i18n.percent(n)` (the format string is the Slovak one; English gets its own form).

## 3. Screen (`core/ui/`)

```js
el.textContent = Tx('Uložiť');
`<button title="${Tx('Zavrieť')}">${Tx('Uložiť')}</button>`
Tx('Úvod: <b>${meno}</b>', {meno: esc(m)});  Txn(n, ['doklad', 'doklady', 'dokladov']);
d.toLocaleString(I18N.loc, …) · I18N.den(d) · I18N.percent(n)
```
In `.html`: `data-i18n` on an element with plain text, `data-i18n-attr="title placeholder"` for attributes. A page loads the dictionary areas
named in `<script src="/assets/i18n.js" data-oblasti="…">`; a screen file must be loaded after that tag.

## 4. A module (`core/src/mods/<key>/manifest.py`)

The service finds every folder `core/src/mods/<key>/` with a `manifest.py` by itself. The file defines `MANIFEST = {key, name, description,
version, nav?, …}`, `init_schema(conn)` and `handle(action, payload, ctx)` – look at a shipped module (for example `core/src/mods/automatizacia/`).
`name`, `description` and `nav.label` are Slovak texts marked `Tx_("…")`; the program translates them when it shows them. The module key
and the view `mod:<key>` are never translated. Module names are translated; the only proper name is “BenBen Office”.
Use only lowercase letters, digits and `_` in the key – the dictionary file names below are built from it, and a screen area with other
characters is refused.

**Turning it on.** The service looks for modules only when it starts: after adding (or changing) `manifest.py` restart the core
(`systemctl --user restart benben-office-core.service`). At the start it writes the module into the list of modules in the database
**turned off and granted to nobody**. The administrator turns it on and grants it to the accounts in Settings › Modules; until then it has
no tile and its actions are refused. A later start keeps what the administrator set there (it only updates the name, description and version).

**Removing it.** Delete the folder `core/src/mods/<key>/` and your files `core/src/i18n/en/sluzba_vlastne_<key>.json` and
`ui_vlastne_<key>.json`, then restart the core. The module disappears from the tiles and from the list of modules, and its address answers
“module does not exist”. What stays in the database: its row in the list of modules, the grants to accounts and any tables its
`init_schema` created. They do no harm (nothing shows them); the product has no button that deletes them.

## 5. English texts of your own module

- Put them into **your own** dictionary files, never into the shipped ones:
  `core/src/i18n/en/sluzba_vlastne_<key>.json` (service) and `core/src/i18n/en/ui_vlastne_<key>.json` (screen), in the same form as the shipped files:
  ```json
  {"oblast": "ui_vlastne_<key>", "jazyk": "en", "texty": {"Uložiť": "Save"}, "kontext": {}, "pocet": {"doklad": ["document", "documents"], "doklady": ["document", "documents"], "dokladov": ["document", "documents"]}}
  ```
  Every Slovak plural form gets the pair [one, other]. The service reads every file in the folder by itself (a changed file is picked up within 5 seconds).
- Do not repeat a Slovak text that the shipped dictionaries already translate – your file would override it.
- British English, the same terms as the rest of the application (look the Slovak word up in the shipped dictionaries).
- **Screen:** the page has to name your area in `data-oblasti`. Today that means changing a shipped page (`core/ui/index.html`, `core/ui/m/index.html`), and
  `install/update.sh` (`git pull --ff-only`) stops as soon as an update changes that file. Until the product has an extension point for own areas, add a module to the
  source project (both languages, register, review) rather than to an installation.

## 6. Checks before you use it

```
cd core
python3 scripts/i18n_kontrola.py          # (from version 0.18.5) every wrapped text has a translation; without the register parts (b) and (c) are skipped
OFFICE_AI_NOTIFY=0 python3 tests/run_tests.py
```
Then try the screen in both languages (Settings → language, or “More” on mobile): no `[…]` and no Slovak words of the program in English,
the same text as before in Slovak, at full width and on a phone.
