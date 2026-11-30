"""Sender policy (V6 F1) — politika odosielateľa: resolve / set / list / sent-whitelist / hviezdička / návrhy / apply.

Zdroj pravdy: docs/V6-SPEC.md §3/F1. Tabuľka sender_policy (db_schema_v6). Kľúč = `email:<addr>` | `domain:<dom>`.
Priorita resolve(): email(me) › email(role) › domain force=1 › email(all) › domain › sent-whitelist › None.
Režimy per verdikt (DB settings `policy.mode.<verdict>`): list = len zobraz; label = zapíš policy_verdict;
auto = vykonaj (noise→archive, block→trash cez actions_flags IMAP-first; watch/case → nič).
Funkcie NEcommitujú (commit robí volajúci) — výnimka apply_verdict v režime auto (viď docstring).
"""
import email.utils
import json
import sqlite3
import time

from src.store import db
from src.connectors import imap_client
from src.i18n import Tx, Txi

VERDICTS = ("case", "watch", "normal", "noise", "block")
STRENGTH = {"case": 5, "watch": 4, "normal": 3, "noise": 2, "block": 1}   # „silnejší" = vyššie číslo
SOURCES = ("user", "star", "ai", "learned", "sent")
MODES = ("list", "label", "auto")
GATED_VERDICTS = ("noise", "block", "watch", "case")   # verdikty s režimom (normal nemá čo vykonať)
DEFAULT_MODE = "label"                                   # spec Q4
AUTO_ACTION = {"noise": "archive", "block": "trash"}     # čo urobí režim auto
SENT_FOLDER_CANDIDATES = ("Sent", "Sent Items", "Sent Messages", "INBOX.Sent", "Odoslané", "Odoslane", "[Gmail]/Sent Mail")
SENT_SCAN_LIMIT = 500
PROPOSAL_ACTION = "policy"                               # mail_proposals.action pre návrh policy (kind='policy')


def _now():
    return int(time.time())


# ── kľúče ────────────────────────────────────────────────────────────────────
def norm_key(key):
    """'email:Adr@Dom' / 'domain:Dom' → normalizovaný kľúč; holá adresa → email:, holá doména → domain:.
    ValueError pri neplatnom tvare."""
    k = (key or "").strip().lower()
    if not k:
        raise ValueError(Tx("prázdny kľúč"))
    if ":" not in k:
        k = ("email:" if "@" in k else "domain:") + k
    typ, _, val = k.partition(":")
    val = val.strip().strip("<>")
    if typ not in ("email", "domain") or not val or " " in val:
        raise ValueError(Tx("neplatný kľúč: {key} (očakávam email:<adresa> alebo domain:<doména>)", key=repr(key)))
    if typ == "email" and ("@" not in val or val.startswith("@") or val.endswith("@")):
        raise ValueError(Tx("neplatná e-mailová adresa v kľúči: {key}", key=repr(key)))
    if typ == "domain" and "@" in val:
        raise ValueError(Tx("doména nesmie obsahovať @: {key}", key=repr(key)))
    return f"{typ}:{val}"


def keys_for(from_addr, domain=None):
    """(email_key, domain_key) pre odosielateľa; domain sa odvodí z adresy ak chýba."""
    addr = (from_addr or "").strip().lower().strip("<>")
    dom = (domain or "").strip().lower() or (addr.split("@", 1)[1] if "@" in addr else "")
    return (f"email:{addr}" if addr else None), (f"domain:{dom}" if dom else None)


def user_roles(conn, user_id):
    """Role usera (F2 tabuľka user_roles). Pred F2 → ()."""
    try:
        return tuple(r[0] for r in conn.execute("SELECT role_id FROM user_roles WHERE user_id=?", (user_id,)))
    except sqlite3.OperationalError:
        return ()


# ── resolve ──────────────────────────────────────────────────────────────────
def _candidate_rows(conn, user_id, keys, roles):
    role_scopes = {f"role:{r}" for r in roles or ()}
    keys = [k for k in keys if k]
    if not keys:
        return []
    q = ",".join("?" * len(keys))
    rows = conn.execute(f"SELECT user_id, scope, key, verdict, source, force FROM sender_policy WHERE key IN ({q})",
                        keys).fetchall()
    out = []
    for r in rows:
        if (r["scope"] == "me" and r["user_id"] == user_id) or r["scope"] == "all" or r["scope"] in role_scopes:
            out.append(r)
    return out


def resolve(conn, user_id, from_addr, domain=None, roles=()):
    """→ (verdict, source, key) alebo (None, None, None) pre neznámeho odosielateľa.
    Priorita (spec F1.1): email(me) › email(role) › domain force › email(all) › domain (me › role › all)
    › sent-whitelist (source=sent, min. normal) › None."""
    ek, dk = keys_for(from_addr, domain)
    rows = _candidate_rows(conn, user_id, (ek, dk), roles)
    if not rows:
        return None, None, None
    role_order = {f"role:{r}": i for i, r in enumerate(roles or ())}

    def _scope_rank(r):   # me < role (v poradí rolí) < all
        return 0 if r["scope"] == "me" else (1 + role_order.get(r["scope"], 99)) if r["scope"].startswith("role:") else 1000

    def pick(cands):
        cands = sorted(cands, key=_scope_rank)
        return cands[0] if cands else None

    regular = [r for r in rows if r["source"] != "sent"]
    email_rows = [r for r in regular if r["key"] == ek]
    domain_rows = [r for r in regular if r["key"] == dk]
    steps = (
        [r for r in email_rows if r["scope"] == "me"],
        [r for r in email_rows if r["scope"].startswith("role:")],
        [r for r in domain_rows if r["force"]],
        [r for r in email_rows if r["scope"] == "all"],
        domain_rows,
        [r for r in rows if r["source"] == "sent"],
    )
    for cands in steps:
        hit = pick(cands)
        if hit:
            return hit["verdict"], hit["source"], hit["key"]
    return None, None, None


# ── CRUD ─────────────────────────────────────────────────────────────────────
def get_policy(conn, user_id, key, scope="me"):
    r = conn.execute("SELECT * FROM sender_policy WHERE user_id=? AND scope=? AND key=?",
                     (user_id, scope, norm_key(key))).fetchone()
    return dict(r) if r else None


def set_policy(conn, user_id, key, verdict, source="user", scope="me", force=0, reason=None):
    """Upsert policy (bez commitu). Vracia riadok ako dict. ValueError pri neplatných vstupoch."""
    key = norm_key(key)
    if verdict not in VERDICTS:
        raise ValueError(Tx("neplatný verdikt: {verdict} (povolené: {1})", verdict=repr(verdict), **{"1": ', '.join(VERDICTS)}))
    if source not in SOURCES:
        raise ValueError(Tx("neplatný zdroj: {source}", source=repr(source)))
    if not (scope == "me" or scope == "all" or scope.startswith("role:")):
        raise ValueError(Tx("neplatný scope: {scope}", scope=repr(scope)))
    conn.execute(
        """INSERT INTO sender_policy(user_id, scope, key, verdict, source, force, reason, hits, updated_at)
           VALUES (?,?,?,?,?,?,?,0,?)
           ON CONFLICT(user_id, scope, key) DO UPDATE SET
             verdict=excluded.verdict, source=excluded.source, force=excluded.force,
             reason=excluded.reason, updated_at=excluded.updated_at""",
        (user_id, scope, key, verdict, source, 1 if force else 0, (reason or None), _now()))
    if verdict in ("watch", "case"):   # 25. 11. 2026: sledovaný odosielateľ nemá šum – existujúce správy sa prepočítajú (ochrana.py)
        from src.modules import ochrana
        ochrana.zdvihni_kluc(conn, key, user_id, scope)
    return get_policy(conn, user_id, key, scope)


def delete_policy(conn, user_id, key, scope="me"):
    cur = conn.execute("DELETE FROM sender_policy WHERE user_id=? AND scope=? AND key=?",
                       (user_id, scope, norm_key(key)))
    return cur.rowcount


def list_policies(conn, user_id, roles=(), include_sent=True):
    """Policy viditeľné userovi (me + all + jeho roly), najnovšie prvé."""
    role_scopes = tuple(f"role:{r}" for r in roles or ())
    q = ",".join("?" * len(role_scopes)) if role_scopes else "''"
    rows = conn.execute(
        f"""SELECT user_id, scope, key, verdict, source, force, reason, hits, updated_at FROM sender_policy
            WHERE (user_id=? AND scope='me') OR scope='all' OR scope IN ({q})
            ORDER BY updated_at DESC, key""", (user_id, *role_scopes)).fetchall()
    out = [dict(r) for r in rows]
    if not include_sent:
        out = [r for r in out if r["source"] != "sent"]
    return out


def bump_hit(conn, user_id, key, scope="me"):
    conn.execute("UPDATE sender_policy SET hits=hits+1 WHERE user_id=? AND scope=? AND key=?", (user_id, scope, key))


# ── sent-whitelist ───────────────────────────────────────────────────────────
def _find_sent_folder(imapc):
    special = imap_client._special_folders(imapc)
    if special.get("\\Sent"):
        return special["\\Sent"]
    typ, data = imapc.list()
    names = set()
    for line in data or []:
        s = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line)
        names.add(s.rsplit(" ", 1)[-1].strip('"'))
    for cand in SENT_FOLDER_CANDIDATES:
        if cand in names:
            return cand
    return None


def _sent_addresses(imapc, folder, limit=SENT_SCAN_LIMIT):
    """Adresáti (To/Cc) posledných `limit` správ v Sent — read-only (EXAMINE + BODY.PEEK)."""
    typ, _ = imapc.select('"%s"' % folder, readonly=True)
    if typ != "OK":
        return []
    uids = imap_client._search(imapc, "ALL")[-int(limit):]
    if not uids:
        return []
    addrs = []
    for chunk in imap_client._chunked(uids, 200):
        typ, data = imapc.uid("FETCH", ",".join(map(str, chunk)), "(BODY.PEEK[HEADER.FIELDS (TO CC)])")
        if typ != "OK" or not data:
            continue
        for part in data:
            if not isinstance(part, tuple) or part[1] is None:
                continue
            msg = email.message_from_bytes(part[1])
            for _, a in email.utils.getaddresses(msg.get_all("To", []) + msg.get_all("Cc", [])):
                a = (a or "").strip().lower()
                if "@" in a:
                    addrs.append(a)
    return addrs


def sent_whitelist_refresh(conn, account, limit=SENT_SCAN_LIMIT):
    """Adresy z priečinka Sent/Odoslané účtu → sender_policy(verdict=normal, source=sent, scope me)
    pre account.user_id. Existujúce policy sa NEprepisujú (INSERT OR IGNORE). Bez commitu.
    → {ok, folder, scanned, added, error}."""
    user_id = account.get("user_id")
    own = (account.get("email") or "").strip().lower()
    imapc = imap_client.connect(account)
    try:
        folder = _find_sent_folder(imapc)
        if not folder:
            return {"ok": False, "folder": None, "scanned": 0, "added": 0, "error": Tx("priečinok Sent nenájdený")}
        addrs = _sent_addresses(imapc, folder, limit)
    finally:
        imap_client._safe_logout(imapc)
    added, now = 0, _now()
    for a in sorted(set(addrs) - {own}):
        cur = conn.execute(
            """INSERT OR IGNORE INTO sender_policy(user_id, scope, key, verdict, source, force, reason, hits, updated_at)
               VALUES (?, 'me', ?, 'normal', 'sent', 0, ?, 0, ?)""",
            (user_id, f"email:{a}", Txi("adresát v {folder}", folder=folder), now))
        added += cur.rowcount
    return {"ok": True, "folder": folder, "scanned": len(addrs), "added": added, "error": None}


# ── hviezdička ───────────────────────────────────────────────────────────────
def on_star(conn, user_id, email_row):
    """Prechod starred 0→1 (sync/fetch/UI flag): policy watch/star pre email:<from>, ak neexistuje `case`,
    + prípad úrovne 2 (F3, cases_v6.ensure_case_from_star). Odstránenie hviezdičky policy ani prípad neruší
    (volajúci túto funkciu pri 1→0 nevolá). → True ak bola zapísaná nová policy."""
    ek, _ = keys_for(email_row["from_addr"], None)
    if not ek:
        return False
    cur = get_policy(conn, user_id, ek)
    created = not (cur and (cur["verdict"] == "case" or (cur["verdict"] == "watch" and cur["source"] == "star")))
    if created:
        set_policy(conn, user_id, ek, "watch", source="star", reason=Txi("hviezdička (\\Flagged)"))
    from src.modules import cases_v6   # F3: hviezdička → prípad level 2 (idempotentné, aj keď policy už existuje)
    case = cases_v6.ensure_case_from_star(conn, user_id, email_row)
    if isinstance(case, dict) and case.get("ok"):   # 25. 11. 2026: správy prípadu (aj táto s hviezdičkou) nemajú šum – prepočet (ochrana.py); policy watch prepočíta set_policy
        from src.modules import ochrana
        ochrana.zdvihni_pripad(conn, user_id, case["id"], case.get("kind"))
    return created


# ── návrhy policy (mail_proposals kind='policy') ─────────────────────────────
def propose_policy(conn, user_id, email_id, key, verdict, reason=None, confidence=0.0):
    """Návrh policy pre neznámeho odosielateľa (F1.3; AI triage ho volá od F2). Jeden pending návrh
    per kľúč: ak už existuje, vráti ho. Mail s pending návrhom AKCIE (autoproc) sa neprepisuje."""
    key = norm_key(key)
    if verdict not in VERDICTS:
        raise ValueError(Tx("neplatný verdikt: {verdict}", verdict=repr(verdict)))
    for p in list_proposals(conn, user_id):
        if p["key"] == key:
            return {"ok": True, "existing": True, "email_id": p["email_id"], "key": key, "verdict": p["verdict"]}
    cur = conn.execute("SELECT status, kind FROM mail_proposals WHERE user_id=? AND email_id=?",
                       (user_id, email_id)).fetchone()
    if cur and cur["status"] == "pending" and (cur["kind"] or "action") != "policy":
        return {"ok": False, "error": Tx("mail už má čakajúci návrh akcie")}
    params = json.dumps({"key": key, "verdict": verdict}, ensure_ascii=False)
    conn.execute(
        """INSERT INTO mail_proposals(user_id, email_id, action, params, confidence, reason, options, status, created_ts, decided_ts, kind)
           VALUES (?,?,?,?,?,?,NULL,'pending',?,NULL,'policy')
           ON CONFLICT(user_id, email_id) DO UPDATE SET action=excluded.action, params=excluded.params,
             confidence=excluded.confidence, reason=excluded.reason, options=NULL, status='pending',
             created_ts=excluded.created_ts, decided_ts=NULL, kind='policy'""",
        (user_id, email_id, PROPOSAL_ACTION, params, float(confidence or 0), reason, _now()))
    return {"ok": True, "existing": False, "email_id": email_id, "key": key, "verdict": verdict}


def list_proposals(conn, user_id):
    rows = conn.execute(
        """SELECT p.email_id, p.params, p.reason, p.confidence, p.created_ts, e.rowid AS mail_rowid,
                  e.subject, e.from_addr
           FROM mail_proposals p LEFT JOIN emails e ON e.id = p.email_id AND e.user_id = p.user_id
           WHERE p.user_id=? AND p.status='pending' AND p.kind='policy' ORDER BY p.created_ts DESC""",
        (user_id,)).fetchall()
    out = []
    for r in rows:
        try:
            prm = json.loads(r["params"] or "{}")
        except ValueError:
            prm = {}
        out.append({"email_id": r["email_id"], "key": prm.get("key"), "verdict": prm.get("verdict"),
                    "reason": r["reason"] or "", "confidence": r["confidence"] or 0, "created_ts": r["created_ts"],
                    "mail_rowid": r["mail_rowid"], "subject": r["subject"], "from_addr": r["from_addr"]})
    return out


def decide_proposal(conn, user_id, email_id, accept, verdict_override=None):
    """Potvrdí (→ policy source=user, reason 'ai→user') alebo zamietne návrh. Bez commitu."""
    p = next((x for x in list_proposals(conn, user_id) if x["email_id"] == email_id), None)
    if not p:
        return {"ok": False, "error": Tx("návrh nenájdený alebo už rozhodnutý")}
    status = "approved" if accept else "dismissed"
    row = None
    if accept:
        verdict = verdict_override or p["verdict"]
        row = set_policy(conn, user_id, p["key"], verdict, source="user",
                         reason=f"ai→user: {p['reason']}"[:300] if p["reason"] else "ai→user")
    conn.execute("UPDATE mail_proposals SET status=?, decided_ts=? WHERE user_id=? AND email_id=?",
                 (status, _now(), user_id, email_id))
    return {"ok": True, "status": status, "policy": row}


# ── režimy + apply ───────────────────────────────────────────────────────────
def get_mode(conn, user_id, verdict):
    v = db.get_setting(conn, f"policy.mode.{verdict}", user_id)
    return v if v in MODES else DEFAULT_MODE


def get_modes(conn, user_id):
    return {v: get_mode(conn, user_id, v) for v in GATED_VERDICTS}


def would_do(verdict, mode):
    """Čo sa stane s mailom pri danom verdikte a režime (text pre simulate/UI)."""
    if verdict is None:
        return Tx("neznámy odosielateľ → návrh policy (F2)")
    if verdict == "normal":
        return Tx("nič (normal)")
    if mode == "list":
        return Tx("len zobraziť")
    if mode == "label":
        return Tx("označiť policy_verdict={verdict}", verdict=verdict)
    act = AUTO_ACTION.get(verdict)
    return Tx("vykonať: {act}", act=act) if act else Tx("nič, len notifikácia")


def apply_verdict(conn, user_id, email_row, verdict, source=None, key=None, actor="policy"):
    """Aplikuje verdikt podľa režimu. list → nič; label → emails.policy_verdict (+ ai_category pre noise/block);
    auto → label + IMAP-first akcia cez actions_flags (archive/trash). Pozor: actions_flags otvára VLASTNÉ
    DB spojenie, preto sa pred akciou volá conn.commit() (volajúci nesmie držať nedokončenú transakciu).
    → {verdict, mode, did, ok, error}."""
    out = {"verdict": verdict, "mode": None, "did": None, "ok": True, "error": None}
    if verdict is None or verdict == "normal":
        return out
    mode = get_mode(conn, user_id, verdict)
    out["mode"] = mode
    if mode == "list":
        return out
    conn.execute("UPDATE emails SET policy_verdict=? WHERE rowid=? AND user_id=?", (verdict, email_row["rowid"], user_id))
    chranena = None
    if verdict in ("noise", "block"):   # 25. 11. 2026: chránená správa (ochrana.py) nedostane šum a režim auto ju nepresunie
        from src.modules import ochrana
        chranena = ochrana.chranene(conn, user_id, [email_row["rowid"]]).get(int(email_row["rowid"]))
        conn.execute("UPDATE emails SET ai_category=? WHERE rowid=? AND user_id=?",
                     (ochrana.NAJMENEJ if chranena else "noise", email_row["rowid"], user_id))
    if key:
        bump_hit(conn, user_id, key)
    if mode != "auto":
        return out
    act = AUTO_ACTION.get(verdict)
    if not act:
        return out
    if chranena:
        out["chranena"] = chranena
        return out
    conn.commit()
    from src.modules import actions_flags
    fn = actions_flags.archive if act == "archive" else actions_flags.delete_mail
    res = fn(email_row["rowid"], user_id, actor=actor)
    out["did"], out["ok"], out["error"] = act, bool(res.get("ok")), res.get("error")
    return out


def simulate(conn, user_id, limit=50, roles=None):
    """Test mode (F1.5): čo by sa stalo pre posledných N mailov v Doručených — BEZ zápisu."""
    roles = user_roles(conn, user_id) if roles is None else roles
    modes = get_modes(conn, user_id)
    rows = conn.execute(
        """SELECT rowid, id, from_addr, from_name, domain, subject, starred, policy_verdict FROM emails
           WHERE user_id=? AND COALESCE(folder,'') NOT IN ('archived','trash')
           ORDER BY ts DESC LIMIT ?""", (user_id, int(limit))).fetchall()
    out = []
    for r in rows:
        verdict, source, key = resolve(conn, user_id, r["from_addr"], r["domain"], roles)
        out.append({"email_id": r["rowid"], "msg_id": r["id"], "from": r["from_addr"] or "", "from_name": r["from_name"] or "",
                    "subject": r["subject"] or "", "verdict": verdict, "source": source, "key": key,
                    "mode": modes.get(verdict) if verdict else None, "would_do": would_do(verdict, modes.get(verdict))})
    return out
