"""Modul „Dokumenty" (18. 11. 2026, plans/plan-modul-dokumenty-implementacia-v1-2026-11-18.md) — dlaždica 📎 Dokumenty: archív dokladov.

Údaje NIE sú v databáze jadra: register `<koreň>/data/archiv.db` a súbory `<koreň>/archiv/` (src/modules/dokumenty.py — koreň
z nastavenia `archiv.root`, inak susedný projekt `archiv.projekt`, inak vlastný priečinok jadra). init_schema preto nič nezakladá.
Hlavné rozhranie obrazovky (ui/dokumenty.js) sú cesty /api/dokumenty* a /api/dok/* (src/api/routes_dokumenty.py).
Cez spoločnú cestu modulov POST /api/mod/dokumenty/<akcia> (app.py – overí pridelenie modulu, commit po handle) sú dostupné
tie isté operácie pre iné časti aplikácie: zoznam {q, firma, rok, typ, vyziadal, stav} · facety {stav} · detail {id} ·
pridaj {…údaje} · poznamka {id, text} · uprav {id, …polia}. Zápis: správca alebo autor záznamu; každý zápis → audit.
"""
from src.modules import dokumenty, dokumenty_zapis
from src.i18n import Tx, Tx_

MANIFEST = {
    "key": "dokumenty",
    "name": Tx_("Dokumenty"),
    "description": Tx_("Archív dokladov: údaje, poznámky a súbory na jednom mieste, hľadanie a filtre, trvalý odkaz na doklad. Nič sa nemaže."),
    "version": "1",
    "nav": {"ic": "📎", "label": Tx_("Dokumenty")},
    "mail_actions": [],
    "default_config": {},
}


def init_schema(conn):
    """Modul nemá tabuľky v databáze jadra (register archívu je samostatný súbor a zakladá sa až pri prvom použití)."""
    return None


def handle(action, payload, ctx):
    conn, uid = ctx["conn"], int(ctx.get("user_id") or 0)
    p = payload if isinstance(payload, dict) else {}
    try:
        if action in ("zoznam", "facety", "detail"):
            k = dokumenty.koren(conn)
            if action == "zoznam":
                return {"ok": True, "dokumenty": dokumenty.list_docs(k, p.get("q") or "", p.get("firma") or "", p.get("rok") or "", p.get("typ") or "",
                                                                     p.get("vyziadal") or "", p.get("stav") or "aktivny")}
            if action == "facety":
                return {"ok": True, "facety": dokumenty.facets(k, conn, p.get("stav") or "aktivny")}
            did = str(p.get("id") or "")
            d = dokumenty.get(k, did) if dokumenty.ID_RE.fullmatch(did) else None
            if not d:
                return {"ok": False, "error": Tx("dokument neexistuje")}
            return {"ok": True, "dokument": d | {"smie_zapisovat": dokumenty_zapis.smie_zapisovat(dokumenty_zapis.pouzivatel(conn, uid), d)}}
        return dokumenty_zapis.akcia(conn, uid, action, p)
    except (ValueError, dokumenty_zapis.BezOpravnenia) as e:
        return {"ok": False, "error": str(e)}
