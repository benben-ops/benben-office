"""Modul „MCP" (26. 11. 2026, krok 1 – skúška) — dlaždica 🔌 MCP: ktoré MCP pripojenia inštalácia má a či sú pripojené.

Len na čítanie a len pre správcu (src/modules/mcp_prehlad.py). Údaje sú z dvoch súborov mimo databázy: register pripojení bez kľúčov
a pohľad centrály na pripojenia, ktoré má naozaj k dispozícii (cesty: `mcp.register`, `mcp.stav` v config/local-defaults.json).
Obrazovka (ui/mcp.js) volá spoločnú cestu modulov POST /api/mod/mcp/prehlad (app.py – overí pridelenie modulu).

Evidencia modulov: synchronizácia (src/mods/__init__.py, sync_registry) riadok modulu založí vypnutý a nikomu ho nepridelí.
"""
from src.modules import mcp_prehlad
from src.i18n import Tx, Tx_

MANIFEST = {
    "key": "mcp",
    "name": Tx_("MCP"),
    "description": Tx_("MCP pripojenia inštalácie: ktoré sú zapísané v registri a ktoré má centrála naozaj k dispozícii."),
    "version": "1",
    "nav": {"ic": "🔌", "label": Tx_("MCP")},
    "mail_actions": [],
    "default_config": {},
}


def init_schema(conn):
    """Modul nemá vlastné tabuľky."""


def handle(action, payload, ctx):
    if action != "prehlad":
        return {"ok": False, "error": Tx("neznáma akcia")}
    return mcp_prehlad.prehlad(ctx["conn"], int(ctx.get("user_id") or 0))
