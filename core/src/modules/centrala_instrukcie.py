"""Zapnutie centrály – tri údaje do inštrukcií centrály (19. 11. 2026): názov inštalácie, oslovenie správcu, jazyk. Len správca.

Inštrukcie centrály (controller/CLAUDE.md) číta AI ako pokyny, preto sem smie ísť len krátky jednoriadkový text: písmená, číslice,
medzera a znaky z POVOLENE_ZNAKY. Nový riadok, riadiace a neviditeľné znaky, zložené zátvorky a značky formátovania sa odmietnu –
viacriadkový pokyn sa cez pole vložiť nedá. Hodnoty do súboru dopĺňa skript balíka (zapni-centralu.sh --priprav / --dopln-instrukcie),
ktorý ich kontroluje rovnakým pravidlom ešte raz; služba mu ich odovzdá v premenných prostredia.

  nevyplnene(cesta)   ktoré známe miesta {{…}} v súbore ešte ostali (prázdny zoznam = nič; súbor, ktorý nie je, = nič)
  over(payload)       → ({premenná: hodnota}, "") | (None, text chyby)
  navrh(actor)        predvolené hodnoty polí z toho, čo inštalácia vie; čo nevie alebo neprejde kontrolou, ostáva prázdne
"""
import re

from src.store import db
from src.i18n import Tx, Tx_

ZNACKA = re.compile(r"\{\{(NAZOV_INSTALACIE|OSLOVENIE_SPRAVCU|JAZYK|INSTALL_DIR|PAMAT)\b[^}\n]*\}\}")   # miesta šablóny balíka
POLIA = (("nazov", "CENTRALA_NAZOV", Tx_("názov inštalácie"), 80), ("oslovenie", "CENTRALA_OSLOVENIE", Tx_("oslovenie správcu"), 60),
         ("jazyk", "CENTRALA_JAZYK", Tx_("jazyk"), 40))   # pole z obrazovky, premenná pre skript balíka, popis, najviac znakov
POVOLENE_ZNAKY = " .,-–'&+/()"                       # okrem písmen a číslic; to isté pravidlo má skript balíka


def nevyplnene(cesta):
    try:
        with open(cesta, encoding="utf-8") as f:
            return sorted({m.group(1) for m in ZNACKA.finditer(f.read())})
    except (OSError, ValueError):
        return []


def chyba(hodnota, popis, najviac):
    """Prečo hodnota nevyhovuje; prázdny text = vyhovuje."""
    if not isinstance(hodnota, str) or not hodnota.strip(" "):
        return Tx("pole „%s“ je povinné") % popis
    h = hodnota.strip(" ")
    if len(h) > najviac:
        return Tx("pole „%s“ má najviac %d znakov") % (popis, najviac)
    if any(not (z.isalnum() or z in POVOLENE_ZNAKY) for z in h):
        return Tx("pole „%s“ smie obsahovať len písmená, číslice, medzeru a znaky . , - ' & + / ( ) – jeden riadok, bez ďalších znakov") % popis
    return ""


def over(p):
    p, env = p if isinstance(p, dict) else {}, {}
    for pole, premenna, popis, najviac in POLIA:
        zle = chyba(p.get(pole), Tx(popis), najviac)
        if zle:
            return None, zle
        env[premenna] = p[pole].strip(" ")
    return env, ""


def navrh(actor):
    # nález N3 čistej anglickej inštalácie 0.18.6: pole je „názov inštalácie“ → najprv instalacia.nazov, názov organizácie len náhradou
    zdroj = {"nazov": db.APP_DEFAULTS.get("instalacia.nazov") or db.APP_DEFAULTS.get("org.name") or "",
             "oslovenie": (actor or {}).get("name") or "",
             "jazyk": ""}   # nenavrhuje sa: pole je slovo pre centrálu (napr. „slovenčina“), nie kód jazyka inštalácie ui.language – vyplní správca
    return {pole: (str(zdroj[pole]).strip(" ") if not chyba(zdroj[pole], popis, najviac) else "") for pole, _, popis, najviac in POLIA}
