"""F3 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §5 + §6 F3): automatické skupiny mailov.

Skupina = uložený filter (mail_groups.rules JSON) nad parametrami mailu — POHĽAD, nikdy nemení stav mailu ani nič nevykonáva
(invariant: AI/automatika len navrhuje). Prípad = práca s kontaktom, policy = verdikt odosielateľa; skupina je od oboch nezávislá.

  match(rules, mail)        jedna vyhodnocovacia funkcia v Pythone (bez SQL REGEXP; regex len nad načítanými riadkami)
  detect(conn, user_id)     detekcia nad 180 dňami: kľúč (odosielateľ, normalizovaný prefix predmetu), kandidát ≥ 20 mailov z ≥ 3 dní,
                            zlúčenie kandidátov rovnakého odosielateľa, názov z prefixu, bez duplicít (existujúca skupina — aj skrytá /
                            editovaná — mail pokrýva), limit 25 auto skupín, idempotentné, audit group_auto_create;
                            špeciálne pravidlo „Objednávky": predmet obsahuje „objednávk" (nie platba) od adresy s policy normal/watch
                            → JEDNA skupina pre všetky webshopy (adresy ∪ prefixy) s triage_hint="info" (plán §7 Q4)
  preview(conn, uid, rules) počet + 10 ukážok bez tela, nič nezapisuje
  merge / set_op / hide     úpravy (owner-scoped, audit group_set), counts (celkom / neprečítané / otvorené per skupina)
  mail_groups_map           {email_id: [group_id…]} pre serialize.mails (m.groups), learning_hints → {{LEARNING}} (veta pre triage)
  run_all                   hook po fetch (run.run_fetch za autoproc) — len ak groups.auto != 0
"""
import json
import re
import time
import uuid
from datetime import datetime

from src.store import db
from src.i18n import Tx, Txi, Tx_

WINDOW_DAYS = 180
MIN_MAILS = 20
MIN_DAYS = 3
MAX_AUTO = 25
MAX_PREFIX_WORDS = 4
SETTING_AUTO = "groups.auto"           # "1" (predvolene) | "0" = detekcia po fetch vypnutá
ORDER_WORD = "objednávk"
ORDER_EXCLUDE = ("platb", "úhrad", "uhrad")   # „Úspešná platba za objednávku" = platby, nie objednávky
ORDER_NAME = Tx_("Objednávky")   # krok 4d (23. 11. 2026): názov sa ukladá do mail_groups.name a POROVNÁVA (detect) – len označený, neprekladá sa ani pri použití
ORDER_POLICIES = ("normal", "watch")
TRIAGE_HINTS = ("info",)
DEFAULT_ACTIONS = ("mark_read", "archive", "done")
AI_KINDS = ("do", "wait", "info", "noise", "spam", "case")
RULE_KEYS = ("senders", "domains", "subject_prefixes", "subject_regex", "accounts", "ai_kind", "has_attachment", "case_id")
LIST_KEYS = ("senders", "domains", "subject_prefixes", "accounts", "ai_kind")
OPS = ("create", "update", "hide", "unhide", "merge", "delete")
PREVIEW_SAMPLES = 10
INBOX = "COALESCE(folder,'') NOT IN ('archived','trash')"

_RE_REPLY = re.compile(r"^\s*(?:(?:re|fwd?|fw|aw|wg|odp|tr)\s*:\s*)+", re.I)
_RE_BRACKET_NUM = re.compile(r"\[[^\]]*\d[^\]]*\]")
_RE_NUM = re.compile(r"\d+(?:[.,:/-]\d+)*")
_RE_SEP = re.compile(r"\s[-–—|]\s|:\s|\s#")
_STRIP = "[](){}.,;:!?\"'«»-–—=/\\#*_"


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ── normalizácia predmetu ────────────────────────────────────────────────────
def norm_subject(subject):
    """Predmet bez Re:/Fwd:, čísel, dátumov a [..] s číslom; medzery zlúčené. Zachováva veľkosť písmen."""
    s = (subject or "").replace("\r", " ").replace("\n", " ")
    s = _RE_REPLY.sub("", s)
    s = _RE_BRACKET_NUM.sub(" ", s)
    s = _RE_NUM.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _tokens(s):
    out = []
    for t in s.split():
        t = t.strip(_STRIP)
        if any(ch.isalpha() for ch in t):
            out.append(t)
    return out


def subject_key(subject):
    """Celý normalizovaný predmet (malé písmená, len tokeny s písmenami) — na porovnanie s prefixom (startswith)."""
    return " ".join(_tokens(norm_subject(subject).lower()))


def prefix_of(subject, lower=True):
    """Prefix pre detekciu: text pred prvým oddeľovačom (: / - / – / | / #), max 4 slová."""
    n = norm_subject(subject)
    m = _RE_SEP.search(n)
    if m and m.start() >= 3:
        n = n[:m.start()]
    toks = _tokens(n.lower() if lower else n)
    return " ".join(toks[:MAX_PREFIX_WORDS])


def is_order_subject(subject):
    s = (subject or "").lower()
    return ORDER_WORD in s and not any(x in s for x in ORDER_EXCLUDE)


# ── pravidlá ────────────────────────────────────────────────────────────────
def _as_list(v, sep=","):
    if v is None:
        return []
    if isinstance(v, str):
        parts = re.split(r"[\n|]" if sep == "|" else r"[\n,;]", v)
    elif isinstance(v, (list, tuple, set)):
        parts = list(v)
    else:
        parts = [v]
    out = []
    for p in parts:
        p = str(p).strip()
        if p and p not in out:
            out.append(p)
    return out


def norm_rules(rules):
    """JSON/dict → úplný dict pravidiel (všetky kľúče, lowercase adresy/domény/prefixy). ValueError pri zlom regexe."""
    if isinstance(rules, str):
        try:
            rules = json.loads(rules or "{}")
        except (ValueError, TypeError):
            rules = {}
    rules = rules or {}
    out = {
        "senders": [x.lower().removeprefix("email:") for x in _as_list(rules.get("senders"))],
        "domains": [x.lower().removeprefix("domain:").lstrip("@") for x in _as_list(rules.get("domains"))],
        "subject_prefixes": [subject_key(x) for x in _as_list(rules.get("subject_prefixes"), sep="|") if subject_key(x)],
        "subject_regex": str(rules.get("subject_regex") or "").strip()[:200],
        "accounts": _as_list(rules.get("accounts")),
        "ai_kind": [x.lower() for x in _as_list(rules.get("ai_kind")) if x.lower() in AI_KINDS],
        "has_attachment": None,
        "case_id": str(rules.get("case_id") or "").strip().lower(),
    }
    ha = rules.get("has_attachment")
    if ha not in (None, "", "null", "any"):
        out["has_attachment"] = str(ha).lower() in ("1", "true", "yes", "ano", "áno") if isinstance(ha, str) else bool(ha)
    if out["subject_regex"]:
        try:
            re.compile(out["subject_regex"], re.I)
        except re.error as e:
            raise ValueError(Tx("zlý regex: {e}", e=e)) from e
    return out


def _compile(rules):
    rx = None
    if rules.get("subject_regex"):
        try:
            rx = re.compile(rules["subject_regex"], re.I)
        except re.error:
            rx = None
    return rx


def _is_empty(rules):
    return not any((rules["senders"], rules["domains"], rules["subject_prefixes"], rules["subject_regex"], rules["accounts"],
                    rules["ai_kind"], rules["case_id"])) and rules["has_attachment"] is None


def _g(mail, *keys):
    for k in keys:
        try:
            v = mail[k]
        except (KeyError, IndexError, TypeError):
            v = None
        if v is not None:
            return v
    return None


def match(rules, mail, _rx=None):
    """True, ak mail (dict / sqlite3.Row s from_addr, domain, subject, account_id|acct, ai_kind, has_attachment) spĺňa pravidlá.
    Klauzuly sa spájajú AND; vnútri klauzuly OR (adresa ALEBO doména; prefix ALEBO regex). Prázdne pravidlá = žiadna zhoda."""
    r = rules if isinstance(rules, dict) and "has_attachment" in rules and "senders" in rules else norm_rules(rules)
    if _is_empty(r):
        return False
    fa = (_g(mail, "from_addr") or "").lower()
    dom = (_g(mail, "domain") or "").lower()
    if r["senders"] or r["domains"]:
        if not (fa in r["senders"] or dom in r["domains"]):
            return False
    if r["subject_prefixes"] or r["subject_regex"]:
        subj = _g(mail, "subject", "subj") or ""
        ok = False
        if r["subject_prefixes"]:
            key = subject_key(subj)
            ok = any(key.startswith(p) for p in r["subject_prefixes"])
        if not ok and r["subject_regex"]:
            rx = _rx if _rx is not None else _compile(r)
            ok = bool(rx and rx.search(subj))
        if not ok:
            return False
    if r["accounts"] and (_g(mail, "account_id", "acct") or "") not in r["accounts"]:
        return False
    if r["ai_kind"] and (_g(mail, "ai_kind") or "info") not in r["ai_kind"]:
        return False
    if r["has_attachment"] is not None and bool(_g(mail, "has_attachment")) != r["has_attachment"]:
        return False
    if r["case_id"] and r["case_id"] not in (fa, dom):
        return False
    return True


# ── DB ───────────────────────────────────────────────────────────────────────
def _has_table(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_groups'").fetchone() is not None


def _row(r):
    d = dict(r)
    d["rules"] = norm_rules(d.get("rules"))
    d["hidden"], d["edited"] = int(d.get("hidden") or 0), int(d.get("edited") or 0)
    return d


def list_groups(conn, user_id, include_hidden=True, include_merged=False):
    if not _has_table(conn):
        return []
    rows = conn.execute("SELECT * FROM mail_groups WHERE user_id=? ORDER BY sort, created_at", (user_id,)).fetchall()
    out = []
    for r in rows:
        d = _row(r)
        if d.get("merged_into") and not include_merged:
            continue
        if d["hidden"] and not include_hidden:
            continue
        out.append(d)
    return out


def get_group(conn, user_id, gid):
    if not gid or not _has_table(conn):
        return None
    r = conn.execute("SELECT * FROM mail_groups WHERE id=? AND user_id=?", (str(gid), user_id)).fetchone()
    return _row(r) if r else None


def _compiled(groups):
    return [(g, _compile(g["rules"])) for g in groups]


def _inbox_rows(conn, user_id, extra_cols=""):
    return conn.execute(
        f"""SELECT rowid, id, from_addr, domain, subject, account_id, ai_kind, ai_category, has_attachment, unread, ts{extra_cols}
            FROM emails WHERE user_id=? AND {INBOX}""", (user_id,)).fetchall()


def mail_groups_map(conn, user_id):
    """{email_id (Message-ID): [group_id…]} pre viditeľné skupiny (hidden=0, nezlúčené) nad Doručenými — vstup serialize.mails."""
    try:
        groups = list_groups(conn, user_id, include_hidden=False)
    except Exception:
        return {}
    if not groups:
        return {}
    comp = _compiled(groups)
    out = {}
    for m in _inbox_rows(conn, user_id):
        ids = [g["id"] for g, rx in comp if match(g["rules"], m, rx)]
        if ids:
            out[m["id"]] = ids
    return out


def counts(conn, user_id, groups=None):
    """Per skupina: total (Doručené) / unread / open (Treba odpovedať ∪ Čaká na mňa bez Hotovo/odpovede) / last_ts."""
    groups = list_groups(conn, user_id) if groups is None else groups
    if not groups:
        return []
    from src.api import counts as _counts
    handled, replied = _counts.handled_replied(conn, user_id)
    comp = _compiled(groups)
    stats = {g["id"]: {"total": 0, "unread": 0, "open": 0, "last_ts": 0} for g in groups}
    for m in _inbox_rows(conn, user_id):
        is_open = ((m["ai_kind"] == "do" and (m["ai_category"] or "info") not in ("info", "noise") and m["id"] not in handled
                    and m["id"] not in replied) or (m["ai_kind"] == "wait" and m["id"] not in handled))
        for g, rx in comp:
            if match(g["rules"], m, rx):
                s = stats[g["id"]]
                s["total"] += 1
                s["unread"] += 1 if m["unread"] else 0
                s["open"] += 1 if is_open else 0
                s["last_ts"] = max(s["last_ts"], m["ts"] or 0)
    out = []
    for g in groups:
        out.append({**g, **stats[g["id"]]})
    return out


def group_mails(conn, user_id, gid, state="all", limit=500):
    """rowid-y mailov skupiny v Doručených (najnovšie prvé). state: all|unread|read|open. None = skupina nie je usera."""
    g = get_group(conn, user_id, gid)
    if not g:
        return None
    rx = _compile(g["rules"])
    handled = replied = set()
    if state == "open":
        from src.api import counts as _counts
        handled, replied = _counts.handled_replied(conn, user_id)
    out = []
    for m in sorted(_inbox_rows(conn, user_id), key=lambda r: -(r["ts"] or 0)):
        if not match(g["rules"], m, rx):
            continue
        if state == "unread" and not m["unread"]:
            continue
        if state == "read" and m["unread"]:
            continue
        if state == "open":
            is_open = ((m["ai_kind"] == "do" and (m["ai_category"] or "info") not in ("info", "noise") and m["id"] not in handled
                        and m["id"] not in replied) or (m["ai_kind"] == "wait" and m["id"] not in handled))
            if not is_open:
                continue
        out.append(str(m["rowid"]))
        if len(out) >= int(limit or 500):
            break
    return out


def preview(conn, user_id, rules, samples=PREVIEW_SAMPLES):
    """Počet zhôd v Doručených + ukážky (bez tela). Žiadny zápis. ValueError pri zlom regexe."""
    r = norm_rules(rules)
    rx = _compile(r)
    n = u = 0
    out = []
    for m in sorted(_inbox_rows(conn, user_id), key=lambda x: -(x["ts"] or 0)):
        if not match(r, m, rx):
            continue
        n += 1
        u += 1 if m["unread"] else 0
        if len(out) < samples:
            out.append({"rowid": str(m["rowid"]), "from": m["from_addr"] or "", "subject": (m["subject"] or "")[:80],
                        "ts": m["ts"] or 0, "unread": bool(m["unread"])})
    return {"count": n, "unread": u, "samples": out, "rules": r}


# ── zápisy (owner-scoped, audit group_set) ───────────────────────────────────
def _audit(conn, user_id, actor, action, target, detail):
    from src.modules import audit
    audit.log(conn, user_id, actor, action, target, None, ok=True, detail=detail)


def create(conn, user_id, name, rules, icon=None, source="user", triage_hint=None, default_action=None, sort=0, hidden=0,
           actor="ui", audit_action="group_set"):
    r = norm_rules(rules)
    if not (name or "").strip():
        raise ValueError(Tx("chýba názov skupiny"))
    if _is_empty(r):
        raise ValueError(Tx("skupina musí mať aspoň jedno pravidlo"))
    if triage_hint and triage_hint not in TRIAGE_HINTS:
        raise ValueError(Tx("neplatné odporúčanie pre triage"))
    if default_action and default_action not in DEFAULT_ACTIONS:
        raise ValueError(Tx("neplatná predvolená akcia"))
    gid = str(uuid.uuid4())
    now = _now_iso()
    conn.execute(
        """INSERT INTO mail_groups(id, user_id, name, icon, sort, rules, source, edited, hidden, triage_hint, default_action, merged_into,
                                   created_at, updated_at) VALUES (?,?,?,?,?,?,?,0,?,?,?,NULL,?,?)""",
        (gid, user_id, name.strip()[:120], (icon or "🧩")[:8], int(sort or 0), json.dumps(r, ensure_ascii=False),
         source if source in ("auto", "user") else "user", int(bool(hidden)), triage_hint or None, default_action or None, now, now))
    _audit(conn, user_id, actor, audit_action, gid, f"op=create name={name.strip()[:60]} source={source} senders={len(r['senders'])} "
                                                   f"domains={len(r['domains'])} prefixes={len(r['subject_prefixes'])} hint={triage_hint or '-'}")
    return get_group(conn, user_id, gid)


def update(conn, user_id, gid, fields, actor="ui"):
    """Úprava názvu/ikony/pravidiel/hintu/akcie/hidden. Auto skupina → edited=1 (source ostáva auto). None = cudzia/neexistuje."""
    g = get_group(conn, user_id, gid)
    if not g:
        return None
    sets, vals = [], []
    if "name" in fields and (fields["name"] or "").strip():
        sets.append("name=?"); vals.append(str(fields["name"]).strip()[:120])
    if "icon" in fields:
        sets.append("icon=?"); vals.append((fields["icon"] or "🧩")[:8])
    if "sort" in fields:
        sets.append("sort=?"); vals.append(int(fields["sort"] or 0))
    if "rules" in fields:
        r = norm_rules(fields["rules"])
        if _is_empty(r):
            raise ValueError(Tx("skupina musí mať aspoň jedno pravidlo"))
        sets.append("rules=?"); vals.append(json.dumps(r, ensure_ascii=False))
    if "triage_hint" in fields:
        th = fields["triage_hint"] or None
        if th and th not in TRIAGE_HINTS:
            raise ValueError(Tx("neplatné odporúčanie pre triage"))
        sets.append("triage_hint=?"); vals.append(th)
    if "default_action" in fields:
        da = fields["default_action"] or None
        if da and da not in DEFAULT_ACTIONS:
            raise ValueError(Tx("neplatná predvolená akcia"))
        sets.append("default_action=?"); vals.append(da)
    if "hidden" in fields:
        sets.append("hidden=?"); vals.append(int(bool(fields["hidden"])))
    if not sets:
        return g
    edited = 1 if g["source"] == "auto" and any(s.startswith(("name", "rules", "icon")) for s in sets) else g["edited"]
    sets += ["edited=?", "updated_at=?"]; vals += [edited, _now_iso(), str(gid), user_id]
    conn.execute(f"UPDATE mail_groups SET {', '.join(sets)} WHERE id=? AND user_id=?", vals)
    _audit(conn, user_id, actor, "group_set", gid, "op=update " + " ".join(s.split("=")[0] for s in sets[:-2]))
    return get_group(conn, user_id, gid)


def hide(conn, user_id, gid, hidden=True, actor="ui"):
    g = get_group(conn, user_id, gid)
    if not g:
        return None
    conn.execute("UPDATE mail_groups SET hidden=?, updated_at=? WHERE id=? AND user_id=?", (int(bool(hidden)), _now_iso(), gid, user_id))
    _audit(conn, user_id, actor, "group_set", gid, f"op={'hide' if hidden else 'unhide'}")
    return get_group(conn, user_id, gid)


def merge(conn, user_id, into_id, from_id, actor="ui"):
    """from → into: pravidlá sa zjednotia (zoznamy ∪, regex OR), from dostane merged_into + hidden=1. None = cudzia; ValueError = rovnaká."""
    a, b = get_group(conn, user_id, into_id), get_group(conn, user_id, from_id)
    if not a or not b:
        return None
    if a["id"] == b["id"]:
        raise ValueError(Tx("skupinu nemožno zlúčiť samu so sebou"))
    r = dict(a["rules"])
    for k in LIST_KEYS:
        r[k] = list(dict.fromkeys(list(a["rules"][k]) + list(b["rules"][k])))
    ra, rb = a["rules"]["subject_regex"], b["rules"]["subject_regex"]
    r["subject_regex"] = ra if not rb or ra == rb else (rb if not ra else f"(?:{ra})|(?:{rb})")[:200]
    if r["has_attachment"] != b["rules"]["has_attachment"]:
        r["has_attachment"] = None
    if r["case_id"] != b["rules"]["case_id"]:
        r["case_id"] = ""
    now = _now_iso()
    conn.execute("UPDATE mail_groups SET rules=?, edited=CASE WHEN source='auto' THEN 1 ELSE edited END, updated_at=? WHERE id=? AND user_id=?",
                 (json.dumps(r, ensure_ascii=False), now, a["id"], user_id))
    conn.execute("UPDATE mail_groups SET merged_into=?, hidden=1, updated_at=? WHERE id=? AND user_id=?", (a["id"], now, b["id"], user_id))
    _audit(conn, user_id, actor, "group_set", a["id"], f"op=merge from={b['id']} name={b['name'][:40]}")
    return get_group(conn, user_id, a["id"])


def delete(conn, user_id, gid, actor="ui"):
    g = get_group(conn, user_id, gid)
    if not g:
        return None
    if g["source"] == "auto":
        raise ValueError(Tx("automatickú skupinu nemaž — skry ju (inak ju detekcia vytvorí znova)"))
    conn.execute("DELETE FROM mail_groups WHERE id=? AND user_id=?", (gid, user_id))
    _audit(conn, user_id, actor, "group_set", gid, f"op=delete name={g['name'][:40]}")
    return g


def _rules_from_payload(p, base=None):
    r = dict(base or {})
    for k in RULE_KEYS:
        if k in p:
            r[k] = p[k]
    if "rules" in p and isinstance(p["rules"], (dict, str)):
        r.update(norm_rules(p["rules"]))
    return r


def set_op(user_id, payload, actor="ui"):
    """create|update|hide|unhide|merge|delete → {ok, group?, code?}. Owner-scoped (cudzia skupina → 403), audit group_set."""
    p = dict(payload or {})
    op = p.get("op")
    if op not in OPS:
        return {"ok": False, "error": Tx("neznáma operácia: {op}", op=op), "code": 400}
    conn = db.get_conn()
    try:
        try:
            if op == "create":
                g = create(conn, user_id, p.get("name"), _rules_from_payload(p), icon=p.get("icon"), source="user",
                           triage_hint=p.get("triage_hint") or None, default_action=p.get("default_action") or None,
                           hidden=p.get("hidden") or 0, actor=actor)
            else:
                gid = str(p.get("group_id") or p.get("id") or "")
                cur = get_group(conn, user_id, gid)
                if not cur:
                    exists = conn.execute("SELECT 1 FROM mail_groups WHERE id=?", (gid,)).fetchone() if gid else None
                    return {"ok": False, "error": Tx("skupina je cudzia") if exists else Tx("skupina nenájdená"), "code": 403 if exists else 404}
                if op == "update":
                    fields = {k: p[k] for k in ("name", "icon", "sort", "triage_hint", "default_action", "hidden") if k in p}
                    if "rules" in p or any(k in p for k in RULE_KEYS):
                        fields["rules"] = _rules_from_payload(p, cur["rules"])
                    g = update(conn, user_id, gid, fields, actor=actor)
                elif op in ("hide", "unhide"):
                    g = hide(conn, user_id, gid, hidden=(op == "hide"), actor=actor)
                elif op == "merge":
                    into = str(p.get("merge_into") or p.get("into") or "")
                    if not get_group(conn, user_id, into):
                        return {"ok": False, "error": Tx("cieľová skupina nenájdená alebo cudzia"), "code": 403}
                    g = merge(conn, user_id, into, gid, actor=actor)
                else:
                    g = delete(conn, user_id, gid, actor=actor)
        except ValueError as e:
            conn.rollback()
            return {"ok": False, "error": str(e), "code": 400}
        conn.commit()
        return {"ok": True, "op": op, "group": g}
    finally:
        conn.close()


# ── detekcia ─────────────────────────────────────────────────────────────────
def _display_name(prefix_disp, domain):
    p = (prefix_disp or "").strip()
    if p:
        p = p[0].upper() + p[1:]
    return (f"{p} – {domain}" if p and domain else (p or domain or Txi("Skupina")))[:120]


def detect(conn, user_id, dry_run=False, actor="sync", now=None, window_days=WINDOW_DAYS):
    """Detekcia kandidátov + (ak nie dry_run) vytvorenie auto skupín. Vracia
    {"created":[…], "candidates":[…], "order": {...}|None, "existing": n, "room": n, "skipped_limit": n}.
    Dry-run číta len (vhodné pre ro DB bez tabuľky mail_groups)."""
    from src.modules import policy
    now = now or int(time.time())
    cutoff = now - int(window_days) * 86400
    existing = list_groups(conn, user_id) if _has_table(conn) else []
    comp = _compiled(existing)
    rows = conn.execute(
        """SELECT rowid, id, from_addr, domain, subject, account_id, ai_kind, has_attachment, ts FROM emails
           WHERE user_id=? AND COALESCE(ts,0)>=? ORDER BY ts DESC""", (user_id, cutoff)).fetchall()
    free = [m for m in rows if not any(match(g["rules"], m, rx) for g, rx in comp)]
    covered_n = len(rows) - len(free)
    out = {"created": [], "candidates": [], "order": None, "existing": len(existing), "mails": len(rows), "covered": covered_n,
           "auto_existing": sum(1 for g in existing if g["source"] == "auto"), "skipped_limit": 0, "dry_run": bool(dry_run)}
    room = max(0, MAX_AUTO - out["auto_existing"])
    created = []

    # 1) Objednávky — jedna skupina pre všetky webshopy (adresa s ≥ 20 „objednávk" mailmi z ≥ 3 dní + policy normal/watch)
    by_sender = {}
    for m in free:
        if is_order_subject(m["subject"]):
            fa = (m["from_addr"] or "").lower()
            if fa:
                b = by_sender.setdefault(fa, {"n": 0, "days": set(), "prefixes": {}, "domain": (m["domain"] or "").lower()})
                b["n"] += 1
                b["days"].add(time.strftime("%Y-%m-%d", time.localtime(m["ts"] or now)))
                pk = prefix_of(m["subject"])
                if pk:
                    b["prefixes"][pk] = b["prefixes"].get(pk, 0) + 1
    order_senders = {}
    for fa, b in by_sender.items():
        if b["n"] < MIN_MAILS or len(b["days"]) < MIN_DAYS:
            continue
        verdict = policy.resolve(conn, user_id, fa, b["domain"])[0]
        if verdict in ORDER_POLICIES:
            order_senders[fa] = b
    order_existing = next((g for g in existing if g["name"] == ORDER_NAME and g["source"] == "auto"), None)
    if order_senders:
        prefixes = sorted({p for b in order_senders.values() for p in b["prefixes"]})
        rules = {"senders": sorted(order_senders), "subject_prefixes": prefixes, "subject_regex": ORDER_WORD}
        info = {"name": ORDER_NAME, "n": sum(b["n"] for b in order_senders.values()), "senders": sorted(order_senders),
                "domains": sorted({b["domain"] for b in order_senders.values()}), "prefixes": prefixes, "triage_hint": "info",
                "per_sender": {fa: b["n"] for fa, b in order_senders.items()}}
        out["order"] = info
        if order_existing and not order_existing["edited"]:      # doplniť nové webshopy (needitovaná auto skupina)
            r = dict(order_existing["rules"])
            r["senders"] = sorted(set(r["senders"]) | set(order_senders))
            r["subject_prefixes"] = sorted(set(r["subject_prefixes"]) | set(prefixes))
            info["op"] = "update"
            if not dry_run:
                conn.execute("UPDATE mail_groups SET rules=?, updated_at=? WHERE id=? AND user_id=?",
                             (json.dumps(r, ensure_ascii=False), _now_iso(), order_existing["id"], user_id))
                _audit(conn, user_id, actor, "group_auto_create", order_existing["id"],
                       f"op=update name={ORDER_NAME} n={info['n']} senders={len(r['senders'])}")
                created.append({"id": order_existing["id"], **info})
        elif not order_existing:
            info["op"] = "create"
            if room > 0:
                if not dry_run:
                    g = create(conn, user_id, ORDER_NAME, rules, icon="🛒", source="auto", triage_hint="info", sort=-10,
                               actor=actor, audit_action="group_auto_create")
                    created.append({"id": g["id"], **info})
                room -= 1
            else:
                out["skipped_limit"] += 1
        else:
            info["op"] = "skip-edited"
        rx, nr = re.compile(ORDER_WORD, re.I), norm_rules(rules)
        free = [m for m in free if not match(nr, m, rx)]

    # 2) (odosielateľ, prefix) kandidáti ≥ MIN_MAILS z ≥ MIN_DAYS dní → zlúčenie per odosielateľ
    cand = {}
    for m in free:
        fa = (m["from_addr"] or "").lower()
        pk = prefix_of(m["subject"])
        if not fa or not pk:
            continue
        c = cand.setdefault((fa, pk), {"n": 0, "days": set(), "disp": prefix_of(m["subject"], lower=False),
                                       "domain": (m["domain"] or "").lower()})
        c["n"] += 1
        c["days"].add(time.strftime("%Y-%m-%d", time.localtime(m["ts"] or now)))
    per_sender = {}
    for (fa, pk), c in cand.items():
        if c["n"] >= MIN_MAILS and len(c["days"]) >= MIN_DAYS:
            per_sender.setdefault(fa, []).append((pk, c))
    groups = []
    for fa, items in per_sender.items():
        items.sort(key=lambda x: -x[1]["n"])
        top = items[0][1]
        groups.append({"name": _display_name(top["disp"], top["domain"]), "n": sum(c["n"] for _, c in items), "senders": [fa],
                       "domains": [top["domain"]], "prefixes": [pk for pk, _ in items],
                       "per_prefix": {pk: c["n"] for pk, c in items}, "days": len({d for _, c in items for d in c["days"]})})
    groups.sort(key=lambda g: -g["n"])
    out["candidates"] = groups
    for g in groups:
        if room <= 0:
            out["skipped_limit"] += 1
            continue
        g["op"] = "create"
        if not dry_run:
            row = create(conn, user_id, g["name"], {"senders": g["senders"], "subject_prefixes": g["prefixes"]}, icon="🧩", source="auto",
                         actor=actor, audit_action="group_auto_create")
            _audit(conn, user_id, actor, "group_auto_create", row["id"], f"n={g['n']} prefixes={len(g['prefixes'])} days={g['days']}")
            created.append({"id": row["id"], **g})
        room -= 1
    out["created"] = created
    out["room"] = room
    if not dry_run:
        conn.commit()
    return out


def auto_enabled(conn, user_id):
    v = db.get_setting(conn, SETTING_AUTO, user_id)
    return v is None or str(v).strip() != "0"


def run_all(user_id=None, actor="sync"):
    """Hook po fetch (run.run_fetch za autoproc): detekcia per user, len ak groups.auto != 0. Nikdy nezhodí beh."""
    conn = db.get_conn()
    try:
        stats = {}
        for (uid,) in conn.execute("SELECT id FROM users").fetchall():
            if user_id is not None and uid != user_id:
                continue
            if not auto_enabled(conn, uid):
                continue
            try:
                r = detect(conn, uid, actor=actor)
                stats[uid] = {"created": len(r["created"]), "candidates": len(r["candidates"]), "skipped_limit": r["skipped_limit"]}
                if r["created"]:
                    print(f"  · skupiny (user {uid}): +{len(r['created'])} ({', '.join(c['name'][:30] for c in r['created'])})")
            except Exception as e:   # noqa: BLE001
                conn.rollback()
                print(f"  ⚠️ groups detect (user {uid}): {type(e).__name__}: {e}")
        return stats
    finally:
        conn.close()


# ── triage {{LEARNING}} ──────────────────────────────────────────────────────
def learning_hints(conn, user_id, limit=5):
    """Vety pre prompt triage (hook v actions.get_learning_context): skupiny s triage_hint='info' — odporúčanie, AI rozhoduje."""
    try:
        groups = [g for g in list_groups(conn, user_id, include_hidden=False) if g.get("triage_hint") == "info"]
    except Exception:
        return []
    out = []
    for g in groups[:limit]:
        r = g["rules"]
        who = ", ".join(r["senders"][:4] + [f"@{d}" for d in r["domains"][:3]]) + (" …" if len(r["senders"]) > 4 else "")
        what = ", ".join(f"„{p}…“" for p in r["subject_prefixes"][:3]) or (f"regex /{r['subject_regex']}/" if r["subject_regex"] else "")
        out.append(f"- Maily zo skupiny „{g['name']}“ (odosielatelia {who or '—'}; predmet {what or '—'}) sú spravidla "
                   f"informačné (`info`), nie „treba odpovedať“ (`do`) — odporúčanie, rozhodni podľa obsahu.")
    return out


# ── orchestrátor (list_groups read, group_set write — vzor list_policies / set_sender_policy) ────────────────
GROUP_SET_SCHEMA = {
    "op": {"type": "str", "required": True, "enum": OPS, "desc": "create | update | hide | unhide | merge | delete (delete len user skupina)"},
    "group_id": {"type": "str", "max": 64, "desc": "id skupiny z list_groups (povinné okrem create)"},
    "name": {"type": "str", "max": 120}, "icon": {"type": "str", "max": 8},
    "senders": {"type": "str", "max": 2000, "desc": "adresy oddelené čiarkou"},
    "domains": {"type": "str", "max": 2000, "desc": "domény oddelené čiarkou"},
    "subject_prefixes": {"type": "str", "max": 2000, "desc": "prefixy predmetu oddelené |"},
    "subject_regex": {"type": "str", "max": 200}, "accounts": {"type": "str", "max": 500, "desc": "id účtov oddelené čiarkou"},
    "ai_kind": {"type": "str", "max": 100, "desc": "do,wait,info,noise,spam,case"},
    "triage_hint": {"type": "str", "enum": ("", "info"), "desc": "info = odporúčanie pre triage (AI stále rozhoduje)"},
    "default_action": {"type": "str", "enum": ("", "mark_read", "archive", "done")},
    "merge_into": {"type": "str", "max": 64, "desc": "op=merge: cieľová skupina (group_id sa do nej zlúči)"},
}


def orch_list_groups(conn, user_id, **_):
    items = counts(conn, user_id)
    return {"count": len(items), "auto": auto_enabled(conn, user_id), "groups": [
        {"id": g["id"], "name": g["name"], "source": g["source"], "edited": bool(g["edited"]), "hidden": bool(g["hidden"]),
         "triage_hint": g["triage_hint"], "default_action": g["default_action"], "rules": g["rules"],
         "total": g["total"], "unread": g["unread"], "open": g["open"]} for g in items[:100]]}


def orch_v_group(conn, uid, a):
    op = a.get("op")
    if op == "create":
        if not (a.get("name") or "").strip():
            return False, Tx("create vyžaduje name")
    else:
        if not get_group(conn, uid, a.get("group_id") or ""):
            return False, Tx("skupina nenájdená alebo cudzia")
        if op == "merge" and not get_group(conn, uid, a.get("merge_into") or ""):
            return False, Tx("merge_into nenájdená alebo cudzia")
    try:
        norm_rules({k: a.get(k) for k in RULE_KEYS if k in a})
    except ValueError as e:
        return False, str(e)
    return True, None


def orch_group_set(uid, a, actor):
    return set_op(uid, a, actor=actor)
