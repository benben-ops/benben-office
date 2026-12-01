"""Audit mutácií schránky (V6 F0.4) — tabuľka audit_log + logs/actions.log (RotatingFileHandler 2 MB × 5).

Použitie: audit.log(conn, user_id, actor, action, target, account_id, ok, detail)
actor ∈ ui|chat|telegram|mcp|timer|sync. Nikdy sa nelogujú telá mailov ani heslá — len identifikátory.
"""
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG_DIR = os.path.join(BASE_DIR, "logs")


def _actions_log():
    """Súbor záznamu akcií. 20. 11. 2026: pri behu testov (unittest) nikdy logs/actions.log inštalácie, ale tests/_tmp/actions.log;
    premenná OFFICE_ACTIONS_LOG sa nastaví aj pre podprocesy, ktoré testy spúšťajú (rovnaký vzor ako OFFICE_LOCAL_DEFAULTS v store/db.py).
    Živá služba unittest nenačíta a premennú nemá nastavenú → logs/actions.log ako doteraz."""
    cesta = os.environ.get("OFFICE_ACTIONS_LOG")
    if not cesta and "unittest" in sys.modules:
        cesta = os.path.join(BASE_DIR, "tests", "_tmp", "actions.log")
        os.environ["OFFICE_ACTIONS_LOG"] = cesta
    return cesta or os.path.join(LOG_DIR, "actions.log")


ACTIONS_LOG = _actions_log()
SERVER_LOG = os.path.join(LOG_DIR, "server.log")
ACTIONS_LOG_MAX_BYTES = 2_000_000
TARGET_MAX = 500   # A6 (1. 12. 2026): najväčšia dĺžka cieľa záznamu (rovnaká ako pri podrobnosti); bežné ciele (Message-ID, prípad, adresa) sú kratšie
ACTIONS_LOG_BACKUPS = 5
SERVER_LOG_MAX_BYTES = 5_000_000

_logger = None


def _get_logger():
    global _logger
    if _logger is not None:
        return _logger
    os.makedirs(os.path.dirname(ACTIONS_LOG), exist_ok=True)
    lg = logging.getLogger("v6.actions")
    lg.setLevel(logging.INFO)
    lg.propagate = False
    if not lg.handlers:
        h = RotatingFileHandler(ACTIONS_LOG, maxBytes=ACTIONS_LOG_MAX_BYTES,
                                backupCount=ACTIONS_LOG_BACKUPS, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        lg.addHandler(h)
    _logger = lg
    return lg


def rotation_config():
    """Pre testy/diagnostiku: aktuálna rotácia actions.log."""
    h = next((x for x in _get_logger().handlers if isinstance(x, RotatingFileHandler)), None)
    return {"path": ACTIONS_LOG, "max_bytes": getattr(h, "maxBytes", None),
            "backups": getattr(h, "backupCount", None)}


def log(conn, user_id, actor, action, target, account_id=None, ok=True, detail=None, commit=False):
    """Zapíše audit riadok (DB + súbor). commit=False → volajúci commitne spolu s vlastnou zmenou."""
    ts = int(time.time())
    det = None if detail is None else str(detail)[:500]
    target = None if target is None else str(target)[:TARGET_MAX]   # A6 (1. 12. 2026): cieľ býva vstup zvonka (e-mail pri prihlásení) → orezaný v databáze aj v súbore
    conn.execute(
        "INSERT INTO audit_log(ts, user_id, actor, action, target, account_id, ok, detail) VALUES (?,?,?,?,?,?,?,?)",
        (ts, user_id, actor, action, target, account_id, 1 if ok else 0, det))
    if commit:
        conn.commit()
    try:
        _get_logger().info("user=%s actor=%s action=%s target=%s account=%s ok=%d%s",
                           user_id, actor, action, target, account_id, 1 if ok else 0,
                           f" detail={det}" if det else "")
    except Exception:
        pass   # súborový log nikdy nezhodí akciu


def recent(conn, user_id, limit=50):
    rows = conn.execute(
        "SELECT id, ts, actor, action, target, account_id, ok, detail FROM audit_log "
        "WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, int(limit))).fetchall()
    return [dict(r) for r in rows]


def rotate_server_log(path=SERVER_LOG, max_bytes=SERVER_LOG_MAX_BYTES):
    """Pri štarte servera: ak logs/server.log > max_bytes → premenuj na .1 (prepíše starý .1).
    Pod systemd (StandardOutput=append:) stdout/stderr už ukazujú na starý inode → po premenovaní
    sa presmerujú (dup2) na nový súbor, inak by rotácia bola len kozmetická. Vracia True ak rotoval."""
    try:
        if not os.path.exists(path) or os.path.getsize(path) <= max_bytes:
            return False
        old_ino = os.stat(path).st_ino
        os.replace(path, path + ".1")
        redirect = []
        for fd in (1, 2):
            try:
                if os.fstat(fd).st_ino == old_ino:
                    redirect.append(fd)
            except OSError:
                pass
        if redirect:
            new_fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
            for fd in redirect:
                sys.stdout.flush() if fd == 1 else sys.stderr.flush()
                os.dup2(new_fd, fd)
            os.close(new_fd)
        return True
    except OSError:
        return False
