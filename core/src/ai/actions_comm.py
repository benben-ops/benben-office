"""Komunikácia v2 – krok 10a (16. 11. 2026, plans/plan-komunikacia-v2-krok10a-2026-11-16.md) — akcia správcu pre režim poistky
systémového odosielania (orchestrator_v6).

Registrácia: orchestrator_v6 na konci registra volá `ACTIONS.update(actions_comm.ACTIONS)` (vzor actions_tg_kanal).
  comm_system_rezim_set {rezim: zapisuj | vynucuj}   zápis: LEN správca, návrh → potvrdenie tokenom, audit comm_system_rezim_set;
                                                     režim AUTO (actor claude-auto) ju vykonať nesmie
`zapisuj` (predvolené) = systémové správy a moduly sa len posudzujú a zapisujú do prehľadu, nič sa nezastaví;
`vynucuj` = adresát mimo pravidiel správu nedostane (comm_firewall.posud_system). Obrazovka má režim len na čítanie (záložka Poistka).

Overený pôvod aktéra (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v1-2026-11-23.md):
  comm_povod_rezim_set {rezim: zapisuj | vynucuj}    zápis: LEN správca, návrh → potvrdenie, audit comm_povod_rezim_set; režim AUTO nesmie.
                                                     Na `vynucuj` len s overeným pôvodom (prepínač v záložke Poistka); späť na `zapisuj` každý správca.
"""
from src.store import db
from src.modules import comm_firewall
from src.i18n import Tx, Tx_

AI_AUTO_ACTOR = "claude-auto"
AI_AUTO_ACTORS = (AI_AUTO_ACTOR, "sluzba-auto")   # krok 3 (18. 11. 2026): aktér služby sa posudzuje rovnako ako claude-auto


def _admin(conn, uid):
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid),)).fetchone()
    return bool(r and r["role"] == "admin")


def _v_rezim(conn, uid, a):
    if not _admin(conn, uid):
        return False, Tx("len admin")
    if str(a.get("rezim") or "").strip().lower() not in comm_firewall.REZIMY:
        return False, Tx("režim musí byť jeden z: {1}", **{"1": ', '.join(comm_firewall.REZIMY)})
    return True, None


def _exec_rezim(uid, a, actor):
    if actor in AI_AUTO_ACTORS:
        return {"ok": False, "error": Tx("zmena režimu poistky nie je v režime AUTO povolená (len správca)")}
    conn = db.get_conn()
    try:
        if not _admin(conn, uid):
            return {"ok": False, "error": Tx("len admin")}
        return {"ok": True, "result": comm_firewall.system_rezim_set(conn, uid, a.get("rezim"), actor)}
    except ValueError as e:
        conn.rollback()
        return {"ok": False, "error": str(e)}
    finally:
        conn.close()


def _exec_povod_rezim(uid, a, actor):
    if actor in AI_AUTO_ACTORS:
        return {"ok": False, "error": Tx("zmena režimu poistky nie je v režime AUTO povolená (len správca)")}
    conn = db.get_conn()
    try:
        if not _admin(conn, uid):
            return {"ok": False, "error": Tx("len admin")}
        return {"ok": True, "result": comm_firewall.povod_rezim_set(conn, uid, a.get("rezim"), actor)}
    except ValueError as e:
        conn.rollback()
        return {"ok": False, "error": str(e)}
    finally:
        conn.close()


ACTIONS = {
    "comm_povod_rezim_set": {"kind": "write", "destructive": False, "label": Tx_("Zmeniť režim overeného pôvodu aktéra (len admin)"), "actor_arg": True,
                             "schema": {"rezim": {"type": "str", "required": True, "max": 10, "enum": comm_firewall.REZIMY,
                                                  "desc": "zapisuj = rozhodnutie ako doteraz, len zápis | vynucuj = ľudské meno bez overeného pôvodu sa posúdi ako AI"}},
                             "validate": _v_rezim, "exec": _exec_povod_rezim,
                             "desc": "Overený pôvod aktéra: režim pre ľudské meno aktéra bez značky pôvodu. Na `vynucuj` prepína len správca "
                                     "z obrazovky (Komunikácia › Poistka); centrála smie len späť na `zapisuj` na výslovný pokyn správcu."},
    "comm_system_rezim_set": {"kind": "write", "destructive": False, "label": Tx_("Zmeniť režim poistky systémového odosielania (len admin)"), "actor_arg": True,
                              "schema": {"rezim": {"type": "str", "required": True, "max": 10, "enum": comm_firewall.REZIMY,
                                                   "desc": "zapisuj = len zápis do prehľadu, nič sa nezastaví | vynucuj = zamietnuté sa neodošle"}},
                              "validate": _v_rezim, "exec": _exec_rezim,
                              "desc": "Krok 10a: režim kontroly systémových správ a modulov (ranný súhrn, report zálohy, monitor). LEN na výslovný "
                                      "pokyn správcu; na `vynucuj` až po vyhodnotení prehľadu v záložke Poistka."},
}
