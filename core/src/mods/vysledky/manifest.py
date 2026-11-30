"""Modul „Výsledky" (20. 11. 2026, plán modulu Výsledky v1, kroky 2 až 5) — dlaždica 📊 Výsledky: čo kancelária spravila.

Používateľ s prideleným modulom vidí svoje výsledky (pohľad „moje"); správca s prideleným modulom navyše výsledky celej
inštalácie (pohľad „system"). Len počty – žiadny obsah správ, adresy ani mená kontaktov (src/modules/vysledky.py);
rozpad po ľuďoch (zobrazované mená účtov) dostane len správca a len pri zapnutom vypínači v nastaveniach inštalácie.
Čísla za skončené dni sú v dennom súhrne (tabuľky vysledky_den a vysledky_dni, src/store/db_schema_vysledky.py), ktorý raz denne
dopĺňa skript scripts/vysledky_den.py; init_schema tabuľky zakladá (len pridáva, opakovane nič nemení), sám nič nepočíta.
Hlavné rozhranie obrazoviek (ui/vysledky.js, ui/m/m_vysledky.js) je GET /api/vysledky (src/api/routes_vysledky.py). Cez spoločnú
cestu modulov POST /api/mod/vysledky/prehlad {pohlad, obdobie} (app.py – overí pridelenie modulu) je ten istý prehľad dostupný
iným častiam aplikácie; používateľ sa berie z prihlásenej relácie, nikdy z požiadavky.

Evidencia modulov: synchronizácia (src/mods/__init__.py, sync_registry) riadok modulu založí vypnutý a nikomu ho nepridelí;
existujúcemu riadku obnoví len názov, popis a verziu.
"""
from src.store import db_schema_vysledky
from src.modules import vysledky
from src.i18n import Tx, Tx_

MANIFEST = {
    "key": "vysledky",
    "name": Tx_("Výsledky"),
    "description": Tx_("Čo kancelária spravila: spracované e-maily, navrhnuté a odoslané odpovede, automaticky vyriešené veci."),
    "version": "1",
    "nav": {"ic": "📊", "label": Tx_("Výsledky")},
    "mail_actions": [],
    "default_config": {},
}


def init_schema(conn):
    """Tabuľky denného súhrnu (založia sa, ak chýbajú)."""
    db_schema_vysledky.ensure_suhrn(conn)


def handle(action, payload, ctx):
    conn, uid = ctx["conn"], int(ctx.get("user_id") or 0)
    p = payload if isinstance(payload, dict) else {}
    if action != "prehlad":
        return {"ok": False, "error": Tx("neznáma akcia")}
    try:
        return vysledky.prehlad(conn, uid, p.get("pohlad") or vysledky.MOJE, p.get("obdobie") or vysledky.OBDOBIA[0])
    except (ValueError, vysledky.BezOpravnenia) as e:
        return {"ok": False, "error": str(e)}
