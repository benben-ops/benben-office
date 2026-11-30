"""Modul „Projekty" (19. 11. 2026, plán „modul Projekty v jadre“ v1, kroky 1 a 2) — dlaždica 🧭 Projekty: aké projekty
inštalácia má, v akom sú stave a či beží centrála.

Zoznam má dva zdroje (src/modules/projekty.py): register zo súboru, ak je jeho cesta v nastaveniach inštalácie (len na čítanie;
k nemu voliteľný súbor popisov jednou vetou),
a vlastnú evidenciu – tabuľku `projekty` v databáze jadra, ktorú init_schema zakladá (len pridáva, opakovane nič nemení).
Hlavné rozhranie obrazoviek (ui/projekty.js, ui/m/m_projekty.js) sú cesty /api/projekty a /api/projekty/<kľúč>
(src/api/routes_projekty.py). Cez spoločnú cestu modulov POST /api/mod/projekty/<akcia> (app.py – overí pridelenie modulu, commit
po handle) sú tie isté operácie dostupné iným častiam aplikácie: zoznam {stav} · detail {kluc, zdroj} · pridaj {kluc, nazov, …} ·
uprav {kluc, …polia} · archivuj {kluc} · obnov {kluc}. Číta každý, komu je modul pridelený; zapisuje len správca
(src/modules/projekty_zapis.py); každý zápis → audit. Nič sa nemaže.

Evidencia modulov: ak riadok s kľúčom `projekty` v inštalácii už existuje, synchronizácia (src/mods/__init__.py, sync_registry)
mu obnoví len názov, popis a verziu – povolenie modulu ani pridelenia používateľom nemení a nikomu nič neprideľuje.
"""
from src.modules import projekty, projekty_zapis
from src.i18n import Tx, Tx_

MANIFEST = {
    "key": "projekty",
    "name": Tx_("Projekty"),
    "description": Tx_("Projekty inštalácie: zoznam, stav a účel, stav centrály."),
    "version": "3",
    "nav": {"ic": "🧭", "label": Tx_("Projekty")},
    "mail_actions": [],
    "default_config": {},
}


def init_schema(conn):
    """Vlastná evidencia projektov: tabuľka `projekty` (založí sa, ak chýba; doplnia sa chýbajúce stĺpce)."""
    projekty.ensure(conn)


def handle(action, payload, ctx):
    conn, uid = ctx["conn"], int(ctx.get("user_id") or 0)
    p = payload if isinstance(payload, dict) else {}
    try:
        if action == "zoznam":
            return projekty.prehlad(conn, uid, p.get("stav") or "")
        if action == "detail":
            d = projekty.detail(conn, uid, p.get("kluc"), p.get("zdroj") or "")
            return {"ok": True, "projekt": d} if d else {"ok": False, "error": Tx("projekt neexistuje")}
        return projekty_zapis.akcia(conn, uid, action, p)
    except (ValueError, projekty_zapis.BezOpravnenia) as e:
        return {"ok": False, "error": str(e)}
