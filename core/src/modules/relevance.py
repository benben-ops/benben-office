"""Relevancia mailu per rola (V6 F2) — tabuľka mail_relevance. Spec §3/F2 bod 2.

Úrovne (poradie od najsilnejšej): crit > high > act > info > noise.
ai_category mailu = max(level cez roly usera). Funkcie NEcommitujú (commit robí volajúci).
"""
import time

LEVELS = ("crit", "high", "act", "info", "noise")
RANK = {lvl: i for i, lvl in enumerate(LEVELS)}       # nižšie číslo = silnejšie
DEFAULT_LEVEL = "info"


def _now():
    return int(time.time())


def norm_level(level):
    l = str(level or "").strip().lower()
    return l if l in LEVELS else None


def max_level(levels, default=None):
    """Najsilnejšia úroveň zo zoznamu (None/neplatné ignoruje). Prázdne → default."""
    ok = [l for l in (norm_level(x) for x in (levels or ())) if l]
    return min(ok, key=lambda l: RANK[l]) if ok else default


def at_least(level, min_level):
    """True ak `level` je aspoň tak silná ako `min_level` (crit ≥ high ≥ act ≥ info ≥ noise)."""
    a, b = norm_level(level), norm_level(min_level)
    if a is None or b is None:
        return False
    return RANK[a] <= RANK[b]


def parse_ai(mapping, allowed_roles):
    """AI výstup `relevance` = {role_id: {level, reason}} (alebo {role_id: "level"}) → očistený dict
    len pre povolené roly a platné úrovne."""
    out = {}
    if not isinstance(mapping, dict):
        return out
    allowed = set(allowed_roles or ())
    for rid, val in mapping.items():
        rid = str(rid).strip().lower()
        if rid not in allowed:
            continue
        if isinstance(val, dict):
            lvl, reason = norm_level(val.get("level")), str(val.get("reason") or "")[:200]
        else:
            lvl, reason = norm_level(val), ""
        if lvl:
            out[rid] = {"level": lvl, "reason": reason}
    return out


def set_many(conn, email_id, user_id, mapping):
    """Upsert relevancie mailu ({role_id: {level, reason}}). Vracia počet zapísaných riadkov."""
    n, ts = 0, _now()
    for rid, v in (mapping or {}).items():
        lvl = norm_level(v.get("level") if isinstance(v, dict) else v)
        if not lvl:
            continue
        reason = (v.get("reason") if isinstance(v, dict) else "") or ""
        conn.execute(
            """INSERT INTO mail_relevance(email_id, user_id, role_id, level, reason, ts) VALUES (?,?,?,?,?,?)
               ON CONFLICT(email_id, user_id, role_id) DO UPDATE SET level=excluded.level, reason=excluded.reason, ts=excluded.ts""",
            (email_id, int(user_id), rid, lvl, str(reason)[:200], ts))
        n += 1
    return n


def for_email(conn, user_id, email_id):
    """{role_id: {level, reason, ts}} pre jeden mail usera (owner-scoped)."""
    return {r["role_id"]: {"level": r["level"], "reason": r["reason"] or "", "ts": r["ts"]}
            for r in conn.execute("SELECT role_id, level, reason, ts FROM mail_relevance WHERE user_id=? AND email_id=?",
                                  (int(user_id), email_id))}


def for_user(conn, user_id):
    """{email_id: {role_id: {level, reason}}} — všetky relevancie usera (serialize.mails)."""
    out = {}
    for r in conn.execute("SELECT email_id, role_id, level, reason FROM mail_relevance WHERE user_id=?", (int(user_id),)):
        out.setdefault(r["email_id"], {})[r["role_id"]] = {"level": r["level"], "reason": r["reason"] or ""}
    return out


def levels_for_emails(conn, user_id, email_ids):
    """{role_id: max level} cez zadané maily usera (notifikačná matica: úroveň prípadu per rola)."""
    ids = [i for i in (email_ids or ()) if i]
    if not ids:
        return {}
    out = {}
    for chunk in (ids[i:i + 400] for i in range(0, len(ids), 400)):
        q = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT role_id, level FROM mail_relevance WHERE user_id=? AND email_id IN ({q})",
                              (int(user_id), *chunk)):
            out[r["role_id"]] = max_level([out.get(r["role_id"]), r["level"]])
    return out


def delete_for_email(conn, user_id, email_id):
    return conn.execute("DELETE FROM mail_relevance WHERE user_id=? AND email_id=?", (int(user_id), email_id)).rowcount
