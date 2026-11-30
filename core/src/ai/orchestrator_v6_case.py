"""Orchestrátor V6 – obsluhy akcií prípadu: kontext, auto odpovede, lístok poistky, beh automatizácie, Telegram kanál, Správy (krok 12b, 16. 11. 2026: vyčlenené z orchestrator_v6.py bez zmeny logiky; register ACTIONS a spätný import mien ostávajú v orchestrator_v6.py)."""
import json   # A0 (9. 11. 2026): kroky akcie automation_run

from src.store import db
from src.ai.orchestrator_v6_core import _is_admin
from src.i18n import Tx


# ── F7 kontext prípadu (docs/plans/case-context-v2.md) ───────────────────────
def _read_case_context(conn, user_id, case_id=None, **_):
    from src.modules import case_context
    try:
        return case_context.get_context(conn, user_id, case_id)
    except ValueError as e:
        return {"error": str(e)}


def _v_case_ctx(conn, uid, a):
    from src.modules import case_context
    try:
        a["case_id"] = case_context.norm_case(a.get("case_id"))
        if "related_case_id" in a:
            a["related_case_id"] = case_context.norm_case(a.get("related_case_id"))
        if a.get("goals"):
            case_context._parse_goals(a["goals"])
    except ValueError as e:
        return False, str(e)
    return True, None


def _exec_ctx(fn):
    def run(uid, a, actor):
        from src.modules import case_context
        conn = db.get_conn()
        try:
            return {"ok": True, "result": fn(case_context, conn, uid, a, actor)}
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        finally:
            conn.close()
    return run


def _read_case_auto(conn, user_id, case_id=None, **_):
    """F9 (5. 10. 2026): kontrola pred automatickou odpoveďou — allowed/reason/count_today/limit/human_replied."""
    from src.modules import case_auto
    return case_auto.check(conn, str(case_id or "").strip().lower(), user_id)


def _exec_auto(fn):
    """F9: write akcie príznaku auto (vlastné spojenie + commit)."""
    def run(uid, a, actor):
        from src.modules import case_auto
        conn = db.get_conn()
        try:
            res = fn(case_auto, conn, uid, a, actor); conn.commit()
            return {"ok": True, "result": res}
        except ValueError as e:
            conn.rollback(); return {"ok": False, "error": str(e)}
        finally:
            conn.close()
    return run


def _v_admin_case(conn, uid, a):
    return (True, None) if _is_admin(conn, uid) else (False, Tx("len admin"))


def _exec_ticket(uid, a, actor):
    """F1 firewall (11. 11. 2026): ticket JEDNORAZOVO (comm.tickets) — vlastné spojenie, ticket_set commituje."""
    from src.modules import comm_firewall
    conn = db.get_conn()
    try:
        return {"ok": True, "result": comm_firewall.ticket_set(conn, uid, a["adresa"], a.get("dovod"), actor, hodiny=a.get("hodiny") or comm_firewall.TICKET_HOURS)}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    finally:
        conn.close()


# ── A0 AUTOMATIZÁCIA (9. 11. 2026, plán plan-automatizacia-v1 §2 bod 2): beh rutiny centrály/agenta → automation_runs ──
def _exec_automation_run(uid, a, actor):
    """Vzor _exec_auto: vlastné spojenie + commit; ValueError (neznámy key / zlý stav) → {ok:False}."""
    from src.modules import automatizacia
    conn = db.get_conn()
    try:
        kroky = a.get("kroky")
        if isinstance(kroky, str) and kroky.strip():
            try:
                kroky = json.loads(kroky)
            except ValueError:
                kroky = [k.strip() for k in kroky.split("→") if k.strip()]
        run_id = automatizacia.beh_jednorazovo(conn, a["key"], a["status"], vysledok=a.get("vysledok"), odkaz=a.get("odkaz"),
                                                chyba=a.get("chyba"), trigger_ref=a.get("trigger_ref"), actor=actor, user_id=uid,
                                                kroky=kroky if isinstance(kroky, list) else None)
        conn.commit()
        return {"ok": True, "result": {"run_id": run_id, "key": a["key"], "status": a["status"]}}
    except ValueError as e:
        conn.rollback(); return {"ok": False, "error": str(e)}
    finally:
        conn.close()


def _v_automation_key(conn, uid, a):
    from src.modules import automatizacia
    return (True, None) if automatizacia.get_automation(conn, a["key"]) else (False, Tx("neznáma automatizácia: {1}", **{"1": a['key']}))


# ── F10 (12. 10. 2026): Telegram kanál prípadu ──────────────────────────────
def _read_tg_lookup(conn, user_id, chat_id=None, **_):
    from src.modules import messages_tg
    return messages_tg.contact_case(conn, user_id, int(chat_id)) or {"case_id": None, "chat_id": int(chat_id)}


def _read_tg_outbox(conn, user_id, limit=None, **_):
    from src.modules import messages_tg
    return messages_tg.outbox_pull(conn, user_id, int(limit or 20))


def _exec_tg(fn):
    def run(uid, a, actor):
        from src.modules import messages_tg
        conn = db.get_conn()
        try:
            res = fn(messages_tg, conn, uid, a, actor); conn.commit()
            return {"ok": True, "result": res}
        except ValueError as e:
            conn.rollback(); return {"ok": False, "error": str(e)}
        finally:
            conn.close()
    return run


# ── F8 (30. 9. 2026): Správy (chat-office) — čítanie vlákien a odoslanie správy za admina (len po potvrdení tokenom) ──
def _read_msg_threads(conn, user_id, case_id=None, **_):
    from src.modules import messages as msg_mod
    cid = str(case_id or "").strip().lower()
    return {"case_id": cid or None, "threads": msg_mod.threads_for_case(conn, user_id, cid) if cid else msg_mod.list_threads(conn, user_id)}


def _read_msg_thread(conn, user_id, thread_id=None, after=0, **_):
    from src.modules import messages as msg_mod
    t = msg_mod.get_thread(conn, user_id, int(thread_id or 0), after=int(after or 0))
    return t if t else {"error": Tx("vlákno nenájdené")}


def _v_msg_thread(conn, uid, a):
    from src.modules import messages as msg_mod
    return (True, None) if msg_mod.is_member(conn, uid, int(a["thread_id"])) else (False, Tx("vlákno nenájdené alebo nie som členom"))


def _exec_msg_send(uid, a, actor):
    from src.modules import messages as msg_mod
    conn = db.get_conn()
    try:
        m = msg_mod.send(conn, uid, int(a["thread_id"]), a["body"], kind="claude", actor=actor, priznak=a.get("_navrh"))   # _navrh: len interne z auto_send (Výsledky krok 1)
        conn.commit()
        return {"ok": True, **m}
    except ValueError as e:
        conn.rollback()
        return {"ok": False, "error": str(e)}
    finally:
        conn.close()
