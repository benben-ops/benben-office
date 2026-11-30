"""Úlohy v zozname povolených akcií (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v2-2026-11-23.md, krok C.1) — aby centrála
na svoje úlohy (názov s predponou „🤖 AI-auto“) nepotrebovala priamy Python nad databázou služby. Samostatný súbor kvôli limitu 800 riadkov.

Registrácia: orchestrator_v6 na konci registra volá `ACTIONS.update(actions_ulohy.ACTIONS)` (vzor actions_comm).
  tasks_open {prefix?, due_do?, limit?}          čítanie: otvorené úlohy používateľa podľa predpony názvu a termínu (vrátane id úlohy)
  create_task_manual {title, due?, notes?}       zápis: ručná úloha (bez väzby na e-mail)
  update_task {task_id, title?, due?, notes?}    zápis: úprava názvu, termínu alebo poznámky
  set_task_status {task_id, status: open|done}   zápis: dokončenie / znovuotvorenie
Zápisy idú cez návrh a potvrdenie ako ostatné akcie; vykonanie volá tie isté funkcie ako obrazovka (src/modules/actions_tasks.py) a zapíše
audit (task_create / task_update / task_status s aktérom). Všetko je viazané na vlastníka úlohy – cudzia úloha = „úloha nenájdená“.
"""
import re
from datetime import date

from src.store import db
from src.modules import actions_tasks, audit
from src.i18n import Tx, Tx_

LIMIT_MAX = 200
_DATUM = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _datum(v, nazov):
    """'' | 'RRRR-MM-DD' → to isté; inak ValueError."""
    v = str(v or "").strip()
    if not v:
        return ""
    if not _DATUM.match(v):
        raise ValueError(Tx("{nazov} musí byť dátum v tvare RRRR-MM-DD", nazov=nazov))
    try:
        date.fromisoformat(v)
    except ValueError:
        raise ValueError(Tx("{nazov} nie je platný dátum", nazov=nazov)) from None
    return v


def _uloha(conn, uid, task_id):
    return conn.execute("SELECT id, title, due, status FROM tasks WHERE id=? AND user_id=?", (str(task_id or ""), int(uid))).fetchone()


# ── čítanie ──────────────────────────────────────────────────────────────────
def _read_open(conn, uid, prefix=None, due_do=None, limit=None, **_):
    """Otvorené úlohy používateľa. `prefix` = začiatok názvu (presne, vrátane veľkosti písmen); `due_do` = len úlohy s termínom najneskôr
    v tento deň (úlohy bez termínu sa pri ňom vynechajú). Zoradené podľa termínu (bez termínu na konci), potom podľa času vzniku."""
    try:
        due_do = _datum(due_do, "due_do")
    except ValueError as e:
        return {"error": str(e)}
    prefix = str(prefix or "")
    rows = conn.execute("SELECT id, title, due, notes, source, created_at FROM tasks WHERE user_id=? AND status != 'done' "
                        "ORDER BY (due IS NULL OR due = ''), due, created_at", (int(uid),)).fetchall()
    out = []
    for r in rows:
        if prefix and not str(r["title"] or "").startswith(prefix):
            continue
        d = str(r["due"] or "")[:10]
        if due_do and (not d or d > due_do):
            continue
        out.append({"id": str(r["id"]), "title": r["title"], "due": r["due"] or "", "notes": r["notes"] or "", "source": r["source"] or "",
                    "created_at": r["created_at"] or ""})
    n = min(int(limit or LIMIT_MAX), LIMIT_MAX)
    return {"pocet": len(out), "ulohy": out[:n]}


# ── zápis ────────────────────────────────────────────────────────────────────
def _v_create(conn, uid, a):
    if not str(a.get("title") or "").strip():
        return False, Tx("prázdny názov úlohy")
    try:
        a["due"] = _datum(a.get("due"), "due")
    except ValueError as e:
        return False, str(e)
    return True, None


def _v_update(conn, uid, a):
    if not _uloha(conn, uid, a.get("task_id")):
        return False, Tx("úloha nenájdená")
    if all(a.get(k) is None for k in ("title", "due", "notes")):
        return False, Tx("nič na úpravu")
    if a.get("title") is not None and not str(a["title"]).strip():
        return False, Tx("prázdny názov úlohy")
    try:
        if a.get("due") is not None:
            a["due"] = _datum(a["due"], "due")
    except ValueError as e:
        return False, str(e)
    return True, None


def _v_status(conn, uid, a):
    if not _uloha(conn, uid, a.get("task_id")):
        return False, Tx("úloha nenájdená")
    return True, None


def _zapis(uid, actor, akcia, ciel, res, detail):
    """Audit po vykonaní (vlastné spojenie – funkcie úloh si spojenie otvárajú a zatvárajú samy). Chyba zápisu výsledok akcie nemení."""
    try:
        conn = db.get_conn()
        try:
            audit.log(conn, int(uid), actor, akcia, str(ciel or "-")[:200], None, ok=bool(res.get("ok")), detail=detail[:300], commit=True)
        finally:
            conn.close()
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ audit úlohy: {type(e).__name__}: {e}")


def _exec_create(uid, a, actor):
    res = actions_tasks.create_task_manual(uid, a.get("title"), a.get("due") or None, a.get("notes") or None)
    _zapis(uid, actor, "task_create", res.get("task_id"), res, f"due={a.get('due') or '-'} nazov={str(a.get('title') or '')[:120]}")
    return res


def _exec_update(uid, a, actor):
    res = actions_tasks.update_task(a.get("task_id"), uid, title=a.get("title"), due=a.get("due"), notes=a.get("notes"))
    _zapis(uid, actor, "task_update", a.get("task_id"), res, "polia=" + ",".join(k for k in ("title", "due", "notes") if a.get(k) is not None))
    return res


def _exec_status(uid, a, actor):
    res = actions_tasks.set_task_status(a.get("task_id"), uid, a.get("status"))
    _zapis(uid, actor, "task_status", a.get("task_id"), res, f"status={a.get('status')}")
    return res


def _label_status(conn, uid, a):
    u = _uloha(conn, uid, a.get("task_id"))
    return (Tx("Úloha → hotová: ") if a.get("status") == "done" else Tx("Úloha → otvorená: ")) + str((u["title"] if u else "") or "")[:80]


def _label_update(conn, uid, a):
    u = _uloha(conn, uid, a.get("task_id"))
    return Tx("Upraviť úlohu: ") + str((u["title"] if u else "") or "")[:80]


def _label_create(conn, uid, a):
    return Tx("Vytvoriť úlohu: ") + str(a.get("title") or "")[:80]


_ID = {"task_id": {"type": "str", "required": True, "max": 64, "desc": "id úlohy (z tasks_open)"}}
_DUE = {"type": "str", "max": 10, "desc": "termín RRRR-MM-DD; prázdny reťazec = bez termínu"}

ACTIONS = {
    "tasks_open": {"kind": "read", "handler": _read_open,
                   "schema": {"prefix": {"type": "str", "max": 100, "desc": "začiatok názvu úlohy (napr. „🤖 AI-auto“)"},
                              "due_do": {"type": "str", "max": 10, "desc": "len úlohy s termínom najneskôr v tento deň (RRRR-MM-DD)"},
                              "limit": {"type": "int", "min": 1, "max": LIMIT_MAX}},
                   "desc": "Otvorené úlohy používateľa podľa predpony názvu a termínu: {pocet, ulohy[{id, title, due, notes, source, created_at}]}."},
    "create_task_manual": {"kind": "write", "destructive": False, "label": Tx_("Vytvoriť úlohu"), "label_fn": _label_create, "actor_arg": True,
                           "schema": {"title": {"type": "str", "required": True, "max": 200}, "due": _DUE, "notes": {"type": "str", "max": 4000}},
                           "validate": _v_create, "exec": _exec_create, "desc": "Ručná úloha bez väzby na e-mail."},
    "update_task": {"kind": "write", "destructive": False, "label": Tx_("Upraviť úlohu"), "label_fn": _label_update, "actor_arg": True,
                    "schema": {**_ID, "title": {"type": "str", "max": 200}, "due": _DUE, "notes": {"type": "str", "max": 4000}},
                    "validate": _v_update, "exec": _exec_update, "desc": "Zmení len uvedené polia úlohy (názov, termín, poznámka)."},
    "set_task_status": {"kind": "write", "destructive": False, "label": Tx_("Zmeniť stav úlohy"), "label_fn": _label_status, "actor_arg": True,
                        "schema": {**_ID, "status": {"type": "str", "required": True, "max": 10, "enum": ("open", "done")}},
                        "validate": _v_status, "exec": _exec_status, "desc": "done = úloha dokončená, open = znovu otvorená."},
}
