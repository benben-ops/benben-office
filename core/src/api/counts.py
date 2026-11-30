"""F1 (5. 11. 2026, plán ux-audit §4 „jednotné počítadlá" + §6): COUNTS a USERS pre /data.js.

Volá serialize.build_data_js (3 riadky hooku) — držané mimo serialize.py (420 r.) podľa pravidla 800 riadkov.
Definície (každá sekcia = OTVORENÉ položky, rovnaké okno ako dnes — výber mailov sa NEMENÍ):
  triage            neprečítané v Doručených (triage_total = všetky, triage_noverdict = bez AI verdiktu)
  respond           ai_kind=do ∧ priorita ∉ {info, noise} ∧ !handled ∧ !replied   (respond_total = bez filtra handled/replied)
  waiting           ai_kind=wait ∧ !handled                                         (waiting_total)
  overdue_wait      waiting ∧ vek od prijatia > wait.days (F4, flow_wait.overdue_set); wait_days = lehota usera
  tasks             otvorené úlohy; shared = otvorené zdieľané (sekcia Zdieľané skrytá pri 0)
  cases / cases_open  všetky sledované / s otvorenými akčnými akciami
  archive / trash   počet v okne sync.window_days (rovnaké okno ako sťahovanie)
  sent              počet v okne sent.window_days (ako ui/sent.js)
"""
import time

from src.store import db
from src.store import db_schema_sent as sent_db
from src.i18n import Tx

USER_PALETTE = ["#FF4D6D", "#2EC4B6", "#7C5CFC", "#F76808", "#2563EB", "#30A46C"]


def _initials(name, email):
    nm = (name or "").strip() or (email or "").split("@")[0]
    parts = [p for p in nm.replace(".", " ").split() if p]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()


def users_map(conn, user_id):
    """USERS z tabuľky users: kľúč 'me' = prihlásený user, plus každý user pod svojím id (string)."""
    out = {}
    for i, r in enumerate(conn.execute("SELECT id, name, email FROM users ORDER BY id")):
        u = {"id": str(r["id"]), "name": r["name"] or (r["email"] or "").split("@")[0],
             "init": _initials(r["name"], r["email"]), "color": USER_PALETTE[i % len(USER_PALETTE)]}
        out[str(r["id"])] = u
        if r["id"] == user_id:
            out["me"] = dict(u, id="me")
    if "me" not in out:
        out["me"] = {"id": "me", "name": Tx("Ja"), "init": "?", "color": USER_PALETTE[0]}
    return out


def handled_replied(conn, user_id):
    """(handled: set email_id, replied: set email_id) — vstup pre serialize.mails (m.handled / m.replied)."""
    from src.modules import actions_done
    replied = {r["email_id"] for r in conn.execute(
        "SELECT DISTINCT email_id FROM decisions WHERE user_id=? AND type='reply'", (user_id,))}
    return actions_done.handled_map(conn, user_id), replied


RESPOND_DAYS_SETTING = "respond.max_age_days"   # 27. 11. 2026 (pokyn správcu): sekcia Treba odpovedať ukazuje len maily mladšie než N dní
RESPOND_DAYS_DEFAULT = 30                        # predvolená hodnota okna; 0 = bez okna (pôvodné správanie)


def respond_days(conn, user_id):
    v = db.get_setting(conn, RESPOND_DAYS_SETTING, user_id)
    try:
        return max(0, int(v)) if v not in (None, "") else RESPOND_DAYS_DEFAULT
    except (TypeError, ValueError):
        return RESPOND_DAYS_DEFAULT


def is_respond(m):
    return m["ai_kind"] == "do" and m["priority"] not in ("info", "noise")


def build(conn, ml, tk, cs, user_id):
    """COUNTS pre ľavé menu (ml/tk/cs = výstupy serialize.mails/tasks/cases)."""
    win = int(db.get_setting(conn, "sync.window_days", user_id) or db.APP_DEFAULTS["sync.window_days"])
    cutoff = int(time.time()) - win * 86400
    sent_win = db.get_setting(conn, sent_db.SETTING_WINDOW_DAYS)
    sent_win = int(sent_win) if sent_win not in (None, "") else win
    folder_n = lambda f: conn.execute(   # noqa: E731
        "SELECT COUNT(*) FROM emails WHERE user_id=? AND folder=? AND COALESCE(ts,0)>=?", (user_id, f, cutoff)).fetchone()[0]
    n_tasks = len(tk["today"]) + len(tk["week"]) + len(tk["later"])
    r_days = respond_days(conn, user_id)   # okno sekcie Treba odpovedať (0 = bez okna); príznak m.respond_old dáva serialize.mails
    n_shared = sum(1 for b in tk.values() for t in b if t.get("shared"))
    return {
        "window_days": win, "sent_window_days": sent_win,
        "triage": sum(1 for m in ml if m["unread"]),
        "triage_total": len(ml),
        "triage_noverdict": sum(1 for m in ml if m["ai_verdict"] == "—"),
        "respond": sum(1 for m in ml if is_respond(m) and not m["handled"] and not m["replied"] and not m.get("respond_old")),
        "respond_days": r_days,
        "respond_old": sum(1 for m in ml if is_respond(m) and not m["handled"] and not m["replied"] and m.get("respond_old")),
        "respond_total": sum(1 for m in ml if is_respond(m)),
        "waiting": sum(1 for m in ml if m["ai_kind"] == "wait" and not m["handled"]),
        "waiting_total": sum(1 for m in ml if m["ai_kind"] == "wait"),
        "overdue_wait": sum(1 for m in ml if m["ai_kind"] == "wait" and not m["handled"] and m["overdue_wait"]),   # F4
        "wait_days": __import__("src.modules.flow_wait", fromlist=["x"]).wait_days(conn, user_id),                  # F4
        "tasks": n_tasks, "shared": n_shared,
        "cases": len(cs), "cases_open": sum(1 for c in cs if c["actions"]["pending"] > 0),
        "archive": folder_n("archived"), "trash": folder_n("trash"),
        "sent": sent_db.count_sent(conn, user_id, int(time.time()) - sent_win * 86400)["total"],
    }
