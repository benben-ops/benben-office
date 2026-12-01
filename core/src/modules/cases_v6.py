"""Prípady V6 F3 — úroveň (level 1/2), owner rola, sledovatelia (case_followers), udalosti prípadu.

Spec docs/V6-SPEC.md §2 (F3) a §3/F3. Rozšírenie src/modules/cases.py (V5 logika ostáva tam):
  - hviezdička (policy.on_star / actions_flags.flag) → ensure_case_from_star: prípad level 2, id podľa V5
    pravidla watch_from_mail (freemail doména → e-mail odosielateľa, inak doména), idempotentné;
  - owner_role_id = rola usera s najvyššou relevanciou mailu (mail_relevance), fallback prvá rola usera;
  - follow/unfollow/followers — sledovatelia dostávajú udalosti prípadu spolu s ownerom;
  - udalosti note | state_change → notify_matrix (owner + followers): kanál web = riadok v audit_log
    (feed „Udalosti" v Prípadoch), telegram = notify.send_telegram (len ak notify.enabled usera).
Funkcie NEcommitujú (commit robí volajúci) — konvencia V6 modulov.
"""
from src.store import db
from src.modules import audit, relevance, roles as roles_mod
from src.i18n import Tx, Txi, Tx_

LEVELS = (1, 2)                 # 1 = sledovaná doména/prípad, 2 = hviezdička
EVENT_NOTE = "note"
EVENT_STATE = "state_change"
EVENT_PREFIX = "event:"         # audit_log.action pre doručenú udalosť (web feed)
EVENTS_LIMIT = 20
ACTOR = "case"                  # audit actor pre udalosti prípadu
_STATUS_LABEL = {"accepted": Tx_("prijatá", _kontext="sluzba_pripady_ukony"), "done": Tx_("hotová"), "rejected": Tx_("zamietnutá"), "modified": Tx_("zmenená")}
_KIND_LABEL = {"reply": Tx_("odpovedať"), "task": Tx_("úloha"), "event": Tx_("udalosť"), "read": Tx_("prečítať"), "none": "info"}


def _get(row, key):
    try:
        return row[key] if key in row.keys() else None
    except (AttributeError, TypeError):
        return None


# ── kľúč prípadu (V5 pravidlo) ───────────────────────────────────────────────
def case_key_for(conn, from_addr, domain=None):
    """→ (case_id, kind) podľa cases.watch_from_mail: freemail doména → ('adresa', 'email'), inak ('doména', 'domain').
    Rovnaká logika bez vlastného DB spojenia (beží vnútri sync transakcie)."""
    from src.modules import cases as cases_mod
    from_addr = (from_addr or "").strip().lower().strip("<>")
    domain = (domain or "").strip().lower() or (from_addr.split("@", 1)[1] if "@" in from_addr else "")
    if not from_addr and not domain:
        return None, None
    if domain and domain in cases_mod._freemail_set(conn) and from_addr:
        return from_addr, "email"
    if domain:
        return domain, "domain"
    return from_addr, "email"


def owner_role_for(conn, user_id, email_id):
    """Rola usera s najvyššou relevanciou mailu (crit › high › act › info › noise); pri zhode prvá rola
    v poradí user_roles. Bez relevancie → prvá rola usera. Bez rolí → None."""
    user_roles = list(roles_mod.role_ids_for_user(conn, user_id))
    if not user_roles:
        return None
    rel = relevance.for_email(conn, user_id, email_id) if email_id else {}
    best, best_rank = None, None
    for rid in user_roles:
        lvl = relevance.norm_level((rel.get(rid) or {}).get("level"))
        if lvl is None:
            continue
        if best_rank is None or relevance.RANK[lvl] < best_rank:
            best, best_rank = rid, relevance.RANK[lvl]
    return best or user_roles[0]


def _full_row(conn, user_id, email_row):
    """Sync hook posiela len časť stĺpcov (rowid, user_id, from_addr) → doplní id/domain podľa rowid."""
    if all(_get(email_row, k) is not None for k in ("id", "from_addr")) and "domain" in email_row.keys():
        return email_row
    rid = _get(email_row, "rowid")
    if rid is None:
        return email_row
    r = conn.execute("SELECT rowid, id, from_addr, domain FROM emails WHERE rowid=? AND user_id=?",
                     (rid, int(user_id))).fetchone()
    return r or email_row


# ── hviezdička → prípad level 2 ──────────────────────────────────────────────
def ensure_case_from_star(conn, user_id, email_row, actor="sync"):
    """Hviezdička na maile → prípad úrovne 2 (watched=1, blocked=0). Idempotentné: existujúci prípad level 2
    sa nemení (žiadny zápis ani audit); level 1 sa povýši na 2. owner_role_id sa nastaví len ak chýba.
    → {ok, id, kind, created, changed, owner_role_id}."""
    row = _full_row(conn, user_id, email_row)
    cid, kind = case_key_for(conn, _get(row, "from_addr"), _get(row, "domain"))
    if not cid:
        return {"ok": False, "error": Tx("neznámy odosielateľ")}
    now = db._now()
    cur = db.get_case(conn, cid, user_id)
    created = cur is None
    changed = created
    if created:
        conn.execute(
            """INSERT INTO cases(id, user_id, kind, title, watched, blocked, level, created_at, updated_at)
               VALUES (?,?,?,?,1,0,2,?,?)""", (cid, int(user_id), kind, cid, now, now))
    elif (cur["level"] or 1) < 2 or not cur["watched"] or cur["blocked"]:
        conn.execute("UPDATE cases SET level=2, watched=1, blocked=0, updated_at=? WHERE id=? AND user_id=?",
                     (now, cid, int(user_id)))
        changed = True
    cur = db.get_case(conn, cid, user_id)
    role = cur["owner_role_id"]
    if not role:
        role = owner_role_for(conn, user_id, _get(row, "id"))
        if role:
            conn.execute("UPDATE cases SET owner_role_id=? WHERE id=? AND user_id=?", (role, cid, int(user_id)))
            changed = True
    if changed:
        audit.log(conn, user_id, actor, "case_star", cid, None, ok=True,
                  detail=f"level=2 kind={kind} created={int(created)} owner_role={role or '-'}")
    return {"ok": True, "id": cid, "kind": kind, "created": created, "changed": changed, "owner_role_id": role}


# ── followers ────────────────────────────────────────────────────────────────
# A8 (1. 12. 2026): prípad je riadok (používateľ, id) – to isté id (doména, adresa) môže mať viac vlastníkov. Sledovateľ sa preto viaže na
# VLASTNÍKA, ktorý ho pridal (case_followers.owner_user_id): dostáva udalosti len jeho prípadu. Bez toho by si ktokoľvek založil vlastný
# prípad s rovnakým id, pridal sa k nemu a dostával udalosti cudzieho. Riadok bez vlastníka (spred zmeny) platí pre všetkých ako doteraz.
def _s_vlastnikom(conn, owner_user_id):
    """Podmienka SQL a hodnoty pre sledovateľov jedného vlastníka. Stĺpec dopĺňa migrácia pri štarte služby (db_schema_v6.COLUMNS_V6);
    skript centrály beží nad databázou aj pred reštartom → kým stĺpec nie je, platí pôvodné správanie (bez rozlíšenia vlastníka)."""
    if owner_user_id is None or "owner_user_id" not in db._columns(conn, "case_followers"):
        return "", ()
    return " AND (owner_user_id=? OR owner_user_id IS NULL)", (int(owner_user_id),)


def follow(conn, case_id, user_id, owner_user_id=None):
    """True = nový sledovateľ (opakované volanie = False). owner_user_id = vlastník prípadu, ktorého udalosti má sledovateľ dostávať."""
    if _s_vlastnikom(conn, owner_user_id)[0]:
        return conn.execute("INSERT OR IGNORE INTO case_followers(case_id, user_id, owner_user_id) VALUES (?,?,?)",
                            (case_id, int(user_id), int(owner_user_id))).rowcount > 0
    return conn.execute("INSERT OR IGNORE INTO case_followers(case_id, user_id) VALUES (?,?)",
                        (case_id, int(user_id))).rowcount > 0


def unfollow(conn, case_id, user_id, owner_user_id=None):
    kde, hodnoty = _s_vlastnikom(conn, owner_user_id)
    return conn.execute("DELETE FROM case_followers WHERE case_id=? AND user_id=?" + kde, (case_id, int(user_id)) + hodnoty).rowcount > 0


def followers(conn, case_id, owner_user_id=None):
    kde, hodnoty = _s_vlastnikom(conn, owner_user_id)
    return [int(r[0]) for r in conn.execute("SELECT user_id FROM case_followers WHERE case_id=?" + kde + " ORDER BY user_id", (case_id,) + hodnoty)]


def followers_detail(conn, case_id, owner_user_id=None):
    kde, hodnoty = _s_vlastnikom(conn, owner_user_id)
    return [{"user_id": int(r["user_id"]), "name": r["name"], "email": r["email"]} for r in conn.execute(
        """SELECT f.user_id, u.name, u.email FROM case_followers f LEFT JOIN users u ON u.id = f.user_id
           WHERE f.case_id=?""" + kde.replace("owner_user_id", "f.owner_user_id") + " ORDER BY f.user_id", (case_id,) + hodnoty)]


def is_follower(conn, case_id, user_id):
    return conn.execute("SELECT 1 FROM case_followers WHERE case_id=? AND user_id=?", (case_id, int(user_id))).fetchone() is not None


def notify_user_ids(conn, case_id, owner_user_id):
    """Owner + followers, dedup, owner prvý (pre notify_matrix.recipients user_ids)."""
    out = [int(owner_user_id)]
    for uid in followers(conn, case_id, owner_user_id):   # A8: len sledovatelia prípadu TOHTO vlastníka
        if uid not in out:
            out.append(uid)
    return out


def case_exists(conn, case_id):
    """Prípad sledovaný aspoň jedným userom (podmienka pre follow — bez prezradenia vlastníka)."""
    return conn.execute("SELECT 1 FROM cases WHERE id=? AND watched=1 LIMIT 1", (case_id,)).fetchone() is not None


def can_view(conn, user_id, case_id):
    """Owner alebo follower (followers/events endpoint)."""
    return db.get_case(conn, case_id, user_id) is not None or is_follower(conn, case_id, user_id)


# ── owner-only zmeny ─────────────────────────────────────────────────────────
def set_level(conn, user_id, case_id, level):
    """Owner-scoped. ValueError pri neplatnej úrovni; None ak prípad usera neexistuje; inak riadok."""
    try:
        level = int(level)
    except (TypeError, ValueError):
        raise ValueError(Tx("neplatná úroveň (1 alebo 2)"))
    if level not in LEVELS:
        raise ValueError(Tx("neplatná úroveň (1 alebo 2)"))
    if db.get_case(conn, case_id, user_id) is None:
        return None
    conn.execute("UPDATE cases SET level=?, updated_at=? WHERE id=? AND user_id=?", (level, db._now(), case_id, int(user_id)))
    return db.get_case(conn, case_id, user_id)


def set_owner_role(conn, user_id, case_id, role_id):
    """Owner-scoped. role_id musí existovať v mail_roles (prázdne = zrušiť). None ak prípad usera neexistuje."""
    rid = (role_id or "").strip().lower() or None
    if rid and not roles_mod.get_role(conn, rid):
        raise ValueError(Tx("neznáma rola: {rid}", rid=rid))
    if db.get_case(conn, case_id, user_id) is None:
        return None
    conn.execute("UPDATE cases SET owner_role_id=?, updated_at=? WHERE id=? AND user_id=?", (rid, db._now(), case_id, int(user_id)))
    return db.get_case(conn, case_id, user_id)


def set_note(conn, user_id, case_id, note):
    """Owner-scoped poznámka prípadu (cases.notes) + udalosť `note` pre owner + followers. None ak prípad neexistuje."""
    if db.get_case(conn, case_id, user_id) is None:
        return None
    text = " ".join(str(note or "").split())[:1000]
    conn.execute("UPDATE cases SET notes=?, updated_at=? WHERE id=? AND user_id=?", (text or None, db._now(), case_id, int(user_id)))
    emit_event(conn, user_id, case_id, EVENT_NOTE, Txi("📝 {case_id}: poznámka — {1}", case_id=case_id, **{"1": text[:200] or Txi('(zmazaná)')}))
    return db.get_case(conn, case_id, user_id)


# ── udalosti ─────────────────────────────────────────────────────────────────
def record_web_event(conn, user_id, case_id, event, text, commit=False):
    """Kanál web = riadok v audit_log (actor=case, action=event:<event>, target=case_id) — feed v Prípadoch."""
    audit.log(conn, user_id, ACTOR, EVENT_PREFIX + event, case_id, None, ok=True, detail=text, commit=commit)


def emit_event(conn, owner_user_id, case_id, event, text, level="act"):
    """Udalosť prípadu → notify_matrix.recipients (event × roly × kanál) pre owner + followers.
    web → record_web_event; telegram → notify.send_telegram (len ak notify.enabled usera) + web záznam.
    → [(user_id, channel)]. Bez commitu."""
    from src.modules import notify, notify_matrix
    rcpts = notify_matrix.recipients(conn, event, level, None, user_ids=notify_user_ids(conn, case_id, owner_user_id))
    out = []
    for uid, channel, chat_id in rcpts:
        record_web_event(conn, uid, case_id, event, text)
        if channel == "telegram" and notify.enabled(conn, uid):
            notify.send_telegram(text, uid, conn, chat_id=chat_id)
        out.append((uid, channel))
    return out


def on_state_change(conn, user_id, case_id, action_row, state):
    """Hook z cases.set_case_action_status: zmena stavu vyžadovanej akcie → udalosť state_change."""
    kind, status = _get(action_row, "kind"), _get(action_row, "status")     # názvy v jazyku inštalácie (text udalosti sa ukladá); „info“ je v oboch jazykoch rovnaké
    kind = (_KIND_LABEL[kind] if kind == "none" else Txi(_KIND_LABEL[kind])) if kind in _KIND_LABEL else (kind or "?")
    status = Txi(_STATUS_LABEL[status], _kontext="sluzba_pripady_ukony") if status in _STATUS_LABEL else (status or "?")
    text = Txi("🔁 {case_id}: akcia #{1} ({kind}) → {status} · stav prípadu {state}", case_id=case_id, kind=kind, status=status, state=state, **{"1": _get(action_row, 'id')})
    return emit_event(conn, user_id, case_id, EVENT_STATE, text)


def events(conn, user_id, case_id, limit=EVENTS_LIMIT):
    """Posledných N riadkov audit_log usera k prípadu (target=case_id): doručené udalosti + vlastné zásahy."""
    rows = conn.execute(
        "SELECT id, ts, actor, action, ok, detail FROM audit_log WHERE user_id=? AND target=? ORDER BY id DESC LIMIT ?",
        (int(user_id), case_id, int(limit))).fetchall()
    return [{"id": r["id"], "ts": r["ts"], "actor": r["actor"], "action": r["action"], "ok": bool(r["ok"]),
             "event": r["action"][len(EVENT_PREFIX):] if (r["action"] or "").startswith(EVENT_PREFIX) else None,
             "detail": r["detail"] or ""} for r in rows]


def case_meta(conn, user_id, case_id):
    """Pre serialize/UI: level, owner_role_id, followers (owner vidí zoznam), is_follower."""
    c = db.get_case(conn, case_id, user_id)
    return {"level": int((c["level"] if c else None) or 1), "owner_role_id": c["owner_role_id"] if c else None,
            "notes": c["notes"] if c else None,
            "followers": followers(conn, case_id, user_id if c else None), "is_follower": is_follower(conn, case_id, user_id)}
