"""Private-core synchronizácia — DB ↔ JSON ↔ git (medzi strojmi).

Synchronizujú sa ODVODENÉ dáta (nie telá mailov — tie sa sťahujú z IMAP per stroj):
  - tasks, events       → last-write-wins podľa updated_at / created_at
  - decisions           → append-only union (podľa UUID id)
  - email triage-stav   → per Message-ID (ai_* + unread + folder), LWW podľa synced_at
  - learning            → neexportuje sa, prepočíta sa z decisions po importe

Tok sync(): git pull → import JSON→DB → export DB→JSON → git add/commit/push.
"""
import json
import os
import subprocess
from datetime import datetime, timezone

from src.store import db
from src.modules import ochrana   # 25. 11. 2026: import stavu nevráti chránenej správe šum
from src.i18n import Tx, Txi


def _now():
    return datetime.now(timezone.utc).isoformat()


def _git(core_path, args, timeout=90):
    r = subprocess.run(["git", "-C", core_path] + args,
                       capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _dump(core_path, fname, rows):
    with open(os.path.join(core_path, fname), "w", encoding="utf-8") as f:
        json.dump([dict(r) for r in rows], f, ensure_ascii=False, indent=2)


def validate_core(core_path):
    """Overí, či je core_path funkčný git repo s remote. Gating pre sync.
    Hláška pre neexistujúci priečinok a nie-git-repo je ZLÚČENÁ (L-A) — autentifikovaný
    user tak nemôže cez rozdielne chyby zisťovať existenciu ľubovoľných ciest na serveri."""
    if not core_path:
        return {"valid": False, "error": Tx("cesta ku core repu nie je zadaná")}
    if not (os.path.isdir(core_path) and os.path.isdir(os.path.join(core_path, ".git"))):
        return {"valid": False, "error": Tx("nie je to platný git core repo (priečinok s .git) — naklonuj …-core repo")}
    rc, out = _git(core_path, ["remote", "get-url", "origin"])
    if rc != 0:
        return {"valid": False, "error": Tx("core repo nemá remote 'origin'")}
    return {"valid": True}   # A1 (1. 12. 2026): adresa vzdialeného repozitára sa nevracia – býva v nej meno aj prístupový kľúč


def export_to_core(core_path, user_id, enabled_accounts=None):
    """Export LEN dát daného usera (každý user = vlastný core repo). Scope user_id."""
    conn = db.get_conn()
    try:
        os.makedirs(core_path, exist_ok=True)
        _dump(core_path, "tasks.json", conn.execute("SELECT * FROM tasks WHERE user_id=?", (user_id,)).fetchall())
        _dump(core_path, "events.json", conn.execute("SELECT * FROM events WHERE user_id=?", (user_id,)).fetchall())
        _dump(core_path, "decisions.json", conn.execute("SELECT * FROM decisions WHERE user_id=?", (user_id,)).fetchall())
        # email triage-stav: vždy scope user_id; navyše per-účet gating (sync zapnutý)
        if enabled_accounts:
            ph = ",".join("?" * len(enabled_accounts))
            es = conn.execute(
                f"""SELECT id, ai_category, ai_verdict, ai_kind, ai_confidence, ai_analysis,
                       ai_done, unread, folder, synced_at FROM emails
                       WHERE user_id=? AND account_id IN ({ph})""",
                [user_id] + list(enabled_accounts)).fetchall()
        else:
            es = conn.execute(
                """SELECT id, ai_category, ai_verdict, ai_kind, ai_confidence, ai_analysis,
                       ai_done, unread, folder, synced_at FROM emails WHERE user_id=?""", (user_id,)).fetchall()
        _dump(core_path, "email_state.json", es)
        with open(os.path.join(core_path, "README.md"), "w", encoding="utf-8") as f:
            f.write(Txi("# {repo}\n\nDátový repo (JSON snapshoty DB) jedného užívateľa. Generované appkou. Necommituj ručne.\n", repo="projekt_1f469"))
    finally:
        conn.close()


def _upsert(conn, table, row):
    # A1 (1. 12. 2026): kľúče riadku sú zo súboru v repozitári používateľa a stávajú sa názvami stĺpcov → prepustia sa len stĺpce,
    # ktoré tabuľka naozaj má (kľúč s vloženým SQL medzi nimi nie je); názov tabuľky je pevný z volajúceho
    stlpce = db._columns(conn, table)
    cols = [c for c in row.keys() if c in stlpce]
    conn.execute(f"INSERT OR REPLACE INTO {table}({','.join(cols)}) VALUES ({','.join('?'*len(cols))})",
                 [row[c] for c in cols])


def _load(core_path, fname):
    path = os.path.join(core_path, fname)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _import_lww(conn, core_path, fname, table, ts, user_id):
    n = 0
    for row in _load(core_path, fname):
        row = dict(row); row["user_id"] = user_id  # repo patrí tomuto userovi → vynúť vlastníka
        local = conn.execute(f"SELECT {ts} FROM {table} WHERE id=? AND user_id=?",
                             (row["id"], user_id)).fetchone()
        if local is None or (row.get(ts) or "") > (local[0] or ""):
            _upsert(conn, table, row)
            n += 1
    return n


def _import_union(conn, core_path, fname, table, user_id):
    n = 0
    for row in _load(core_path, fname):
        row = dict(row); row["user_id"] = user_id  # repo patrí tomuto userovi
        if not conn.execute(f"SELECT 1 FROM {table} WHERE id=? AND user_id=?",
                            (row["id"], user_id)).fetchone():
            _upsert(conn, table, row)
            n += 1
    return n


def _import_email_state(conn, core_path, user_id):
    n = 0
    for row in _load(core_path, "email_state.json"):
        uid = user_id  # repo patrí tomuto userovi (composite PK (user_id, id))
        local = conn.execute("SELECT synced_at, rowid, ai_kind FROM emails WHERE id=? AND user_id=?",
                             (row["id"], uid)).fetchone()
        if local is None:
            continue  # mail nie je lokálne stiahnutý → preskoč (re-fetchne sa z IMAP)
        if (row.get("synced_at") or "") > (local[0] or ""):
            # 25. 11. 2026: import nesmie chránenej správe ani správe s konaním (ai_kind do|wait – importovaný alebo miestny) vrátiť šum
            kategoria = ochrana.kategoria_mailu(conn, uid, local["rowid"], row["ai_category"],
                                                local["ai_kind"] if (local["ai_kind"] or "") in ochrana.KONANIE else row["ai_kind"])
            conn.execute(
                """UPDATE emails SET ai_category=?, ai_verdict=?, ai_kind=?, ai_confidence=?,
                       ai_analysis=?, ai_done=?, unread=?, folder=?, synced_at=? WHERE id=? AND user_id=?""",
                (kategoria, row["ai_verdict"], row["ai_kind"], row["ai_confidence"],
                 row["ai_analysis"], row["ai_done"], row["unread"], row["folder"], row["synced_at"],
                 row["id"], uid))
            n += 1
    return n


def import_from_core(core_path, user_id):
    """Import do dát daného usera (každý user = vlastný core repo)."""
    conn = db.get_conn()
    try:
        stats = {
            "tasks": _import_lww(conn, core_path, "tasks.json", "tasks", "updated_at", user_id),
            "events": _import_lww(conn, core_path, "events.json", "events", "created_at", user_id),
            "decisions": _import_union(conn, core_path, "decisions.json", "decisions", user_id),
            "email_state": _import_email_state(conn, core_path, user_id),
        }
        conn.commit()
    finally:
        conn.close()
    from src.modules import actions
    actions.update_learning(user_id)  # learning prepočítaný z decisions — len tento user
    return stats


def sync(core_path, user_id, enabled_accounts=None):
    """Plný sync cyklus s remote pre JEDNÉHO usera (jeho vlastný core repo). Vracia súhrn alebo chybu."""
    val = validate_core(core_path)
    if not val["valid"]:
        return {"ok": False, "error": val["error"]}
    rc, out = _git(core_path, ["pull", "--no-rebase", "-q"])
    pull_note = None if rc == 0 else f"pull: {out.strip()[:120]}"
    imported = import_from_core(core_path, user_id)
    export_to_core(core_path, user_id, enabled_accounts)
    _git(core_path, ["add", "-A"])
    _git(core_path, ["commit", "-q", "-m", f"sync {_now()}"])  # rc=1 ak niet zmien — OK
    rc_push, out_push = _git(core_path, ["push", "-q", "-u", "origin", "HEAD"])
    return {"ok": True, "imported": imported,
            "push": "ok" if rc_push == 0 else out_push.strip()[:160],
            "pull_note": pull_note}
