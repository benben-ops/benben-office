"""V6 F8 (30. 9. 2026) — modul „Správy" (chat-office): logika vlákien, správ, príloh, väzby na prípad a udalostí.
Nezávislý od mailového toku (emails/fetch/triage sa nemenia); spoločné body: cases (väzba), policy.resolve (verdikt
protistrany), cases_v6.emit_event (udalosť → web feed + Telegram), db.add_case_action (akcia „odpovedať" pre admina),
audit.log. Funkcie NEcommitujú (commit robí volajúci). Plán: plans/plan-chat-office-v1.md, rozhodnutia 30. 9. 2026:
peer-to-peer zapnutý (msg.peer_to_peer=1), Claude odpovedá len po „ok", mail „nová správa" po 30 min (msg.mail_unread_min),
prílohy 10 MB/súbor (msg.max_file_mb), 25 MB/správa, retencia 365 dní (msg.attach_retention_days)."""
import hashlib
import json
import os
import re
import zipfile
from datetime import datetime, timezone, timedelta

from src.store import db
from src.modules import audit, cases_v6, policy, spravca
from src.i18n import Tx, Txi

MODULE_KEY = "msg"
BODY_MAX = 20_000
RATE_PER_MIN = 30
MAX_FILE_MB_DEFAULT = 10
MAX_MSG_MB = 25
EVENT_CASE, EVENT_WATCH = "new_msg_case", "new_msg_watch"
NAHLAD_MAX = 120   # HARDCODED: najviac znakov náhľadu poslednej správy v zozname vlákien (značka stavu doručenia sa do neho nepočíta)
# značka stavu doručenia Telegramu = posledný odsek záznamu (messages_tg, tg_cesty); v údajoch slovensky, prekladá sa pri výpise
ZNACKA_RE = re.compile(r"\n\n(?:⏳|⚠️ nedoručené|🚫 zrušené|✖ nedoručené)[^\n]*$")
KINDS = ("text", "system", "claude", "email")   # email = záznam mailu (messages_mail), nie cez send()
# prípona → (MIME, kontrola obsahu)
_ZIP_OOXML = ("[Content_Types].xml",)
ALLOWED = {
    "pdf": ("application/pdf", lambda b: b.startswith(b"%PDF")),
    "png": ("image/png", lambda b: b.startswith(b"\x89PNG")),
    "jpg": ("image/jpeg", lambda b: b.startswith(b"\xff\xd8\xff")),
    "jpeg": ("image/jpeg", lambda b: b.startswith(b"\xff\xd8\xff")),
    "gif": ("image/gif", lambda b: b.startswith(b"GIF8")),
    "csv": ("text/csv", lambda b: _is_text(b)),
    "txt": ("text/plain", lambda b: _is_text(b)),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", lambda b: _zip_has(b, _ZIP_OOXML)),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", lambda b: _zip_has(b, _ZIP_OOXML)),
    "odt": ("application/vnd.oasis.opendocument.text", lambda b: _zip_has(b, ("mimetype",))),
    "ods": ("application/vnd.oasis.opendocument.spreadsheet", lambda b: _zip_has(b, ("mimetype",))),
    "xls": ("application/vnd.ms-excel", lambda b: b.startswith(b"\xd0\xcf\x11\xe0")),
    "doc": ("application/msword", lambda b: b.startswith(b"\xd0\xcf\x11\xe0")),
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _is_text(b):
    if b"\x00" in b[:4096]:
        return False
    try:
        b[:65536].decode("utf-8"); return True
    except UnicodeDecodeError:
        try:
            b[:65536].decode("cp1250"); return True
        except UnicodeDecodeError:
            return False


def _zip_has(b, names):
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            nl = set(z.namelist())
            return any(n in nl for n in names) and not any(x.lower().endswith((".exe", ".js", ".vbs", ".bat", ".ps1")) for x in nl)
    except Exception:  # noqa: BLE001
        return False


def setting(conn, key, default):
    return db.get_setting(conn, key, 1) or default


# ── používatelia a oprávnenia ────────────────────────────────────────────────────────────────────────
def user_row(conn, uid):
    return conn.execute("SELECT id, name, email, role FROM users WHERE id=?", (uid,)).fetchone()


def is_admin(conn, uid):
    r = user_row(conn, uid); return bool(r and r["role"] == "admin")


def has_module(conn, uid):
    from src.modules import auth
    return auth.has_module(conn, uid, MODULE_KEY)


def peer_allowed(conn, uid, other):
    """admin ↔ každý; používateľ ↔ používateľ podľa msg.peer_to_peer (default 1 — rozhodnutie 30. 9. 2026)."""
    if uid == other:
        return False
    if is_admin(conn, uid) or is_admin(conn, other):
        return True
    return setting(conn, "msg.peer_to_peer", "1") == "1"


def users_for_picker(conn, uid):
    """Používatelia s modulom msg (okrem volajúceho), s ktorými smie písať."""
    rows = conn.execute("SELECT u.id, u.name, u.email, u.role FROM users u JOIN user_modules um ON um.user_id=u.id AND um.module_key=? AND um.granted=1 "
                        "WHERE u.pw_hash IS NOT NULL AND u.pw_hash!='' ORDER BY u.role='admin' DESC, u.name", (MODULE_KEY,)).fetchall()
    return [{"id": r["id"], "name": r["name"], "email": r["email"], "admin": r["role"] == "admin"} for r in rows if r["id"] != uid and peer_allowed(conn, uid, r["id"])]


# ── väzba na prípad ──────────────────────────────────────────────────────────────────────────────────
def resolve_case(conn, other_email):
    """Rovnaké pravidlo ako maily (cases.watch_from_mail): freemail doména → prípad podľa adresy, inak podľa domény → (case_id, kind)."""
    from src.modules import cases as cases_mod
    em = (other_email or "").strip().lower()
    if not em or "@" not in em:
        return None, None
    dom = em.split("@", 1)[1]
    return (em, "email") if dom in cases_mod._freemail_set(conn) else (dom, "domain")


def _verdict(conn, admin_uid, email):
    try:
        em = (email or "").lower(); dom = em.split("@", 1)[1] if "@" in em else None
        return policy.resolve(conn, admin_uid, em, dom, policy.user_roles(conn, admin_uid))[0]
    except Exception:  # noqa: BLE001
        return "normal"


# ── vlákna ───────────────────────────────────────────────────────────────────────────────────────────
def create_thread(conn, uid, member_ids, subject=None):
    members = sorted({int(uid), *[int(m) for m in member_ids or []]})
    if len(members) < 2:
        raise ValueError(Tx("vlákno potrebuje aspoň jedného ďalšieho člena"))
    for m in members:
        if m != uid and not user_row(conn, m):
            raise ValueError(Tx("používateľ {m} neexistuje", m=m))
        if m != uid and not peer_allowed(conn, uid, m):
            raise ValueError(Tx("s týmto používateľom nie je chat povolený"))
    admins = [m for m in members if is_admin(conn, m)]
    others = [m for m in members if m not in admins]
    case_owner = case_id = case_kind = None
    if admins and len(others) == 1:   # vlákno admin ↔ jedna osoba → prípad admina podľa e-mailu osoby
        case_owner = admins[0]
        case_id, case_kind = resolve_case(conn, user_row(conn, others[0])["email"])
        if case_id and _verdict(conn, case_owner, user_row(conn, others[0])["email"]) == "block":
            raise ValueError(Tx("komunikácia s touto osobou je zablokovaná (policy)"))
    now = _now()
    cur = conn.execute("INSERT INTO msg_threads(subject, created_by, created_at, last_msg_at, status, case_owner_user_id, case_id, case_kind) VALUES (?,?,?,?, 'open', ?,?,?)",
                       ((subject or "").strip()[:200] or None, uid, now, now, case_owner, case_id, case_kind))
    tid = cur.lastrowid
    for m in members:
        conn.execute("INSERT INTO msg_members(thread_id, user_id, joined_at) VALUES (?,?,?)", (tid, m, now))
    audit.log(conn, uid, "ui", "msg_thread_new", str(tid), None, ok=True, detail=f"members={members} case={case_id or '-'}")
    return tid


def is_member(conn, uid, tid):
    return conn.execute("SELECT 1 FROM msg_members WHERE thread_id=? AND user_id=?", (tid, uid)).fetchone() is not None


def thread_row(conn, tid):
    return conn.execute("SELECT * FROM msg_threads WHERE id=?", (tid,)).fetchone()


def members(conn, tid):
    return conn.execute("SELECT m.user_id, m.last_read_msg_id, u.name, u.email, u.role FROM msg_members m JOIN users u ON u.id=m.user_id WHERE m.thread_id=? ORDER BY u.name", (tid,)).fetchall()


def list_threads(conn, uid, limit=100):
    rows = conn.execute(
        "SELECT t.*, m.last_read_msg_id, "
        "(SELECT COUNT(*) FROM msg_messages x WHERE x.thread_id=t.id AND x.id>m.last_read_msg_id AND x.sender_user_id!=? AND x.deleted_at IS NULL AND x.kind!='email') unread, "
        "(SELECT body FROM msg_messages x WHERE x.thread_id=t.id AND x.deleted_at IS NULL ORDER BY x.id DESC LIMIT 1) last_body, "
        "(SELECT sender_user_id FROM msg_messages x WHERE x.thread_id=t.id AND x.deleted_at IS NULL ORDER BY x.id DESC LIMIT 1) last_sender, "
        # F11 (12. 10. 2026): nedoriešené akcie prípadu (čakajúca odpoveď/úloha/udalosť) → farebné označenie vlákna v Správach
        "(SELECT COUNT(*) FROM case_actions a WHERE t.case_id IS NOT NULL AND a.user_id=t.case_owner_user_id AND a.case_id=t.case_id AND a.status='pending' AND a.kind IN ('reply','task','event')) open_actions, "
        "(SELECT c.state FROM cases c WHERE t.case_id IS NOT NULL AND c.user_id=t.case_owner_user_id AND c.id=t.case_id) case_state "
        "FROM msg_threads t JOIN msg_members m ON m.thread_id=t.id AND m.user_id=? ORDER BY COALESCE(t.last_msg_at, t.created_at) DESC LIMIT ?",
        (uid, uid, limit)).fetchall()
    out = []
    for t in rows:
        mem = members(conn, t["id"])
        out.append({"id": t["id"], "kind": t["kind"] if "kind" in t.keys() else "topic", "subject": t["subject"], "status": t["status"], "created_at": t["created_at"], "last_msg_at": t["last_msg_at"],
                    "case_id": t["case_id"], "case_kind": t["case_kind"], "unread": t["unread"], "last_preview": nahlad(t["last_body"]),
                    "open_actions": int(t["open_actions"] or 0), "case_state": t["case_state"],
                    "last_sender": t["last_sender"], "members": [{"id": r["user_id"], "name": r["name"], "admin": r["role"] == "admin"} for r in mem],
                    "title": t["subject"] or ", ".join(r["name"] for r in mem if r["user_id"] != uid) or Tx("Vlákno")})
    return out


def nahlad(body):
    """Náhľad poslednej správy do zoznamu vlákien: prvých NAHLAD_MAX znakov. Značka stavu doručenia na konci záznamu Telegramu
    (⏳ / ⚠️ nedoručené / 🚫 zrušené) sa pripojí celá aj za skrátený text (24. 11. 2026: bývala orezaná a v angličtine ostala slovenská)."""
    b = body or ""
    m = ZNACKA_RE.search(b) if len(b) > NAHLAD_MAX else None
    return b[:min(m.start(), NAHLAD_MAX)] + m.group(0) if m else b[:NAHLAD_MAX]


def unread_total(conn, uid):
    return conn.execute("SELECT COUNT(*) FROM msg_messages x JOIN msg_members m ON m.thread_id=x.thread_id AND m.user_id=? "
                        "WHERE x.id>m.last_read_msg_id AND x.sender_user_id!=? AND x.deleted_at IS NULL AND x.kind!='email'", (uid, uid)).fetchone()[0]


def get_thread(conn, uid, tid, after=0, limit=300):
    t = thread_row(conn, tid)
    if not t or not is_member(conn, uid, tid):
        return None
    msgs = conn.execute("SELECT x.*, COALESCE(u.name, x.sender_label, '?') sender_name FROM msg_messages x LEFT JOIN users u ON u.id=x.sender_user_id "
                        "WHERE x.thread_id=? AND x.id>? ORDER BY x.created_at, x.id LIMIT ?", (tid, int(after or 0), limit)).fetchall()
    viewer = user_row(conn, uid); vmail = ((viewer["email"] if viewer else "") or "").lower(); admin = bool(viewer and viewer["role"] == "admin")
    def _vis(m):   # E1b: e-mailový záznam vidí admin, alebo používateľ, ktorý je odosielateľ/príjemca
        if m["kind"] != "email" or admin:
            return True
        try:
            meta = json.loads(m["meta"] or "{}")
        except Exception:  # noqa: BLE001
            return False
        return bool(vmail) and (vmail in (meta.get("from") or "").lower() or vmail in (meta.get("to") or "").lower())
    msgs = [m for m in msgs if _vis(m)]
    atts = {}
    for a in conn.execute("SELECT id, message_id, filename, mime_type, size_bytes FROM msg_attachments WHERE thread_id=? AND message_id IS NOT NULL", (tid,)):
        atts.setdefault(a["message_id"], []).append({"id": a["id"], "filename": a["filename"], "mime_type": a["mime_type"], "size_bytes": a["size_bytes"]})
    tg_chat = None; open_actions = 0; case_state = None; tg_stav = None
    if t["case_id"] and t["case_owner_user_id"]:   # F11: Telegram kontakt prípadu (voľba „poslať aj do Telegramu") + nedoriešené akcie + stav prípadu
        try:
            from src.modules import messages_tg
            tg_chat = messages_tg.chat_for_case(conn, t["case_owner_user_id"], t["case_id"])
            if tg_chat and int(t["case_owner_user_id"]) == int(uid):   # 18. 11. 2026: stav ciest odoslania (zámok 24 h, oznam robota, čakajúce položky)
                from src.modules import tg_cesty
                tg_stav = tg_cesty.stav(conn, uid, t["case_id"])
            open_actions = conn.execute("SELECT COUNT(*) FROM case_actions WHERE user_id=? AND case_id=? AND status='pending' AND kind IN ('reply','task','event')",
                                        (t["case_owner_user_id"], t["case_id"])).fetchone()[0]
            cs = conn.execute("SELECT state FROM cases WHERE user_id=? AND id=?", (t["case_owner_user_id"], t["case_id"])).fetchone()
            case_state = cs["state"] if cs else None
        except Exception:  # noqa: BLE001
            pass
    return {"id": t["id"], "subject": t["subject"], "status": t["status"], "case_id": t["case_id"], "case_kind": t["case_kind"], "case_owner_user_id": t["case_owner_user_id"],
            "members": [{"id": r["user_id"], "name": r["name"], "admin": r["role"] == "admin", "last_read_msg_id": r["last_read_msg_id"]} for r in members(conn, tid)],
            "kind": t["kind"] if "kind" in t.keys() else "topic", "viewer_admin": admin, "tg_chat_id": tg_chat, "tg": tg_stav, "open_actions": int(open_actions or 0), "case_state": case_state,
            "messages": [{"id": m["id"], "sender_id": m["sender_user_id"], "sender": m["sender_name"], "kind": m["kind"], "reply_to_id": m["reply_to_id"],
                          "created_at": m["created_at"], "deleted": bool(m["deleted_at"]), "body": "" if m["deleted_at"] else _telo_na_vypis(m),
                          "direction": m["direction"], "meta": _meta_for(m, uid, admin), "attachments": atts.get(m["id"], [])} for m in msgs]}


def _telo_na_vypis(m):
    """Telo správy pre obrazovku: pri zázname Telegramu dôvod nedoručenia v jazyku požiadavky (tg_cesty.telo_na_vypis); inak bez zmeny."""
    if m["kind"] != "telegram":
        return m["body"]
    from src.modules import tg_cesty
    return tg_cesty.telo_na_vypis(m["body"])


def _meta_for(m, uid, admin):
    """Meta e-mailového záznamu pre UI: can_open = vlastník schránky (alebo admin) → odkaz „otvoriť mail"; inak poznámka o pripojení schránky."""
    if m["kind"] == "telegram":   # 18. 11. 2026: cesta odoslania a stav doručenia (značky a tlačidlá vo vlákne)
        from src.modules import tg_cesty
        return tg_cesty.meta_pre_ui(m)
    if m["kind"] != "email":
        return None
    try:
        meta = json.loads(m["meta"] or "{}")
    except Exception:  # noqa: BLE001
        meta = {}
    owner = meta.get("email_owner_user_id")
    return {"from": meta.get("from"), "to": meta.get("to"), "subject": meta.get("subject"), "attachments": meta.get("attachments") or [],
            "email_rowid": meta.get("email_rowid"), "can_open": bool(owner == uid or admin)}


def mark_read(conn, uid, tid, last_id):
    if not is_member(conn, uid, tid):
        return False
    conn.execute("UPDATE msg_members SET last_read_msg_id=MAX(last_read_msg_id, ?) WHERE thread_id=? AND user_id=?", (int(last_id or 0), tid, uid))
    return True


def close_thread(conn, uid, tid, status="closed"):
    if not is_member(conn, uid, tid):
        return False
    conn.execute("UPDATE msg_threads SET status=? WHERE id=?", ("open" if status == "open" else "closed", tid))
    audit.log(conn, uid, "ui", "msg_thread_" + ("reopen" if status == "open" else "close"), str(tid), None, ok=True)
    return True


# ── správy ───────────────────────────────────────────────────────────────────────────────────────────
def _rate_ok(conn, uid):
    since = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    n = conn.execute("SELECT COUNT(*) FROM msg_messages WHERE sender_user_id=? AND created_at>=?", (uid, since)).fetchone()[0]
    return n < RATE_PER_MIN


def send(conn, uid, tid, body, reply_to=None, attachment_ids=(), kind="text", actor="ui", priznak=None):
    """Vloží správu, naviaže prílohy, označí prečítané odosielateľovi, vytvorí udalosť pre admina/prípad a akciu „odpovedať".
    → dict správy. ValueError pri porušení pravidiel."""
    t = thread_row(conn, tid)
    if not t or not is_member(conn, uid, tid):
        raise ValueError(Tx("vlákno nenájdené"))
    if t["status"] != "open":
        raise ValueError(Tx("vlákno je uzavreté"))
    body = (body or "").strip()
    if not body and not attachment_ids:
        raise ValueError(Tx("prázdna správa"))
    if len(body) > BODY_MAX:
        raise ValueError(Tx("správa je dlhšia ako {BODY_MAX} znakov", BODY_MAX=BODY_MAX))
    if kind not in KINDS:
        kind = "text"
    if not _rate_ok(conn, uid):
        raise ValueError(Tx("príliš veľa správ za minútu"))
    now = _now()
    cur = conn.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, reply_to_id, created_at) VALUES (?,?,?,?,?,?)",
                       (tid, uid, body, kind, int(reply_to) if reply_to else None, now))
    mid = cur.lastrowid
    total = 0
    for aid in attachment_ids or ():
        a = conn.execute("SELECT id, size_bytes FROM msg_attachments WHERE id=? AND thread_id=? AND user_id=? AND message_id IS NULL", (int(aid), tid, uid)).fetchone()
        if not a:
            raise ValueError(Tx("neplatná príloha"))
        total += a["size_bytes"] or 0
        if total > MAX_MSG_MB * 1024 * 1024:
            raise ValueError(Tx("prílohy správy presahujú {MAX_MSG_MB} MB", MAX_MSG_MB=MAX_MSG_MB))
        conn.execute("UPDATE msg_attachments SET message_id=? WHERE id=?", (mid, a["id"]))
    conn.execute("UPDATE msg_threads SET last_msg_at=? WHERE id=?", (now, tid))
    conn.execute("UPDATE msg_members SET last_read_msg_id=? WHERE thread_id=? AND user_id=?", (mid, tid, uid))
    audit.log(conn, uid, actor, "msg_send", f"{tid}/{mid}", None, ok=True, detail=f"len={len(body)} att={len(attachment_ids or ())} kind={kind}")
    from src.modules import vysledky_zapis as vz   # Výsledky krok 1 (19. 11. 2026): príznak odoslania; odpoveď je istá len pri citovanej správe alebo návrhu
    p_text, p_navrh = vz.z_navrhu(priznak)
    vz.odoslanie(conn, uid, actor, "chat", vz.ODPOVED if (reply_to or priznak) else vz.NEZNAME, p_text, f"{tid}/{mid}", navrh=p_navrh)
    _notify(conn, t, uid, mid, body)
    return {"id": mid, "thread_id": tid, "created_at": now}


def _notify(conn, t, sender_uid, mid, body):
    """Udalosť pre vlastníka prípadu (admina) + akcia „odpovedať", ak píše niekto iný než admin.
    Bez prípadu (vlákno user–user) → len badge/mail (žiadna udalosť prípadu)."""
    owner = t["case_owner_user_id"]; cid = t["case_id"]
    if not owner or not cid or sender_uid == owner:
        return
    s = user_row(conn, sender_uid)
    verdict = _verdict(conn, owner, s["email"] if s else "")
    if verdict in ("block",):
        return
    event = EVENT_WATCH if verdict in ("watch", "case") else EVENT_CASE
    snippet = body.replace("\n", " ")[:160]
    text = Txi("💬 {1} ({cid}): {snippet}\nReakcia: {spravca.NAZOV} → Správy (vlákno {2}) alebo tlačidlo Preskúmať.", cid=cid, snippet=snippet, **{"1": s['name'] if s else sender_uid, "spravca.NAZOV": spravca.NAZOV, "2": t['id']})
    text += spravca.riadok_detail(cid)   # plán detail prípadu v1 (12. 10. 2026); adresa z nastavení inštalácie
    from src.modules import stit   # Komunikácia v2 krok 2 (16. 11. 2026): Štít vstupu — len záznam + značka, správa je už uložená
    if stit.skontroluj(conn, owner, "chat", cid, body, f"msg:{mid}"):
        text += "\n" + Txi(stit.ZNACKA)
    try:
        from src.modules import case_auto   # F9 (5. 10. 2026): auto prípad → prefix „🤖 Auto:" (centrála odpovie bez „ok") + pending pre fallback
        if case_auto.is_auto(conn, cid, owner):
            text = case_auto.signal_text(cid, text, conn, owner); case_auto.mark_pending(conn, cid, owner)   # K1: + riadok osoby
        cases_v6.emit_event(conn, owner, cid, event, text, level="act")
    except Exception as e:  # noqa: BLE001 — notifikácia nesmie zhodiť odoslanie
        audit.log(conn, owner, "system", "msg_notify_error", cid, None, ok=False, detail=str(e)[:200])
    if verdict in ("watch", "case") or db.get_case(conn, cid, owner):
        db.add_case_action(conn, owner, cid, None, "reply", note=f"msg:{mid} {snippet[:120]}")


# ── prílohy ──────────────────────────────────────────────────────────────────────────────────────────
def max_file_bytes(conn):
    try:
        return int(setting(conn, "msg.max_file_mb", str(MAX_FILE_MB_DEFAULT))) * 1024 * 1024
    except ValueError:
        return MAX_FILE_MB_DEFAULT * 1024 * 1024


def validate_file(filename, data, limit):
    name = os.path.basename((filename or "").strip()) or "subor"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED:
        raise ValueError(Tx("nepovolený typ súboru .{1} (povolené: {2})", **{"1": ext or '?', "2": ', '.join(sorted(ALLOWED))}))
    if not data:
        raise ValueError(Tx("prázdny súbor"))
    if len(data) > limit:
        raise ValueError(Tx("súbor presahuje {limit // (1024 * 1024)} MB", **{"limit // (1024 * 1024)": limit // (1024 * 1024)}))
    mime, check = ALLOWED[ext]
    if not check(data):
        raise ValueError(Tx("obsah súboru nezodpovedá jeho prípone"))
    return name, mime


def save_attachment(conn, uid, tid, filename, data):
    if not is_member(conn, uid, tid):
        raise ValueError(Tx("vlákno nenájdené"))
    name, mime = validate_file(filename, data, max_file_bytes(conn))
    folder = os.path.join(db.BASE_DIR, "data", "attachments", str(uid), f"msg-{tid}")
    os.makedirs(folder, exist_ok=True); os.chmod(folder, 0o700)
    n = conn.execute("SELECT COUNT(*) FROM msg_attachments WHERE thread_id=?", (tid,)).fetchone()[0]
    safe = db._safe_name(name, "subor"); fpath = os.path.join(folder, f"{n + 1}_{safe}")
    with open(fpath, "wb") as f:
        f.write(data)
    os.chmod(fpath, 0o600)
    rel = os.path.relpath(fpath, db.BASE_DIR)
    cur = conn.execute("INSERT INTO msg_attachments(thread_id, message_id, user_id, filename, mime_type, size_bytes, sha256, file_path, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                       (tid, None, uid, name, mime, len(data), hashlib.sha256(data).hexdigest(), rel, _now()))
    audit.log(conn, uid, "ui", "msg_upload", f"{tid}/{cur.lastrowid}", None, ok=True, detail=f"{name} {len(data)} B {mime}")
    return {"id": cur.lastrowid, "filename": name, "mime_type": mime, "size_bytes": len(data)}


def get_attachment(conn, uid, aid):
    a = conn.execute("SELECT * FROM msg_attachments WHERE id=?", (aid,)).fetchone()
    if not a or not is_member(conn, uid, a["thread_id"]):
        return None
    return a


# ── pre Claude / prípady ─────────────────────────────────────────────────────────────────────────────
def threads_for_case(conn, owner_uid, case_id, limit_msgs=20):
    """Vlákna viazané na prípad vlastníka + posledné správy (pre claude_case read a detail prípadu)."""
    out = []
    for t in conn.execute("SELECT id, subject, status, last_msg_at FROM msg_threads WHERE case_owner_user_id=? AND case_id=? ORDER BY COALESCE(last_msg_at, created_at) DESC LIMIT 10", (owner_uid, case_id)):
        msgs = conn.execute("SELECT x.id, x.sender_user_id, COALESCE(u.name, x.sender_label, '?') name, x.kind, x.body, x.created_at FROM msg_messages x "
                            "LEFT JOIN users u ON u.id=x.sender_user_id WHERE x.thread_id=? AND x.deleted_at IS NULL ORDER BY x.created_at DESC, x.id DESC LIMIT ?", (t["id"], limit_msgs)).fetchall()
        out.append({"thread_id": t["id"], "subject": t["subject"], "status": t["status"], "last_msg_at": t["last_msg_at"],
                    "messages": [{"id": m["id"], "from": m["name"], "kind": m["kind"], "at": m["created_at"], "body": m["body"][:2000]} for m in reversed(msgs)]})
    return out


# ── mail „máte novú správu" (rozhodnutie 3: po 30 min neprečítania) ─────────────────────────────────
def mail_unread_tick(conn, send_fn=None):
    """Pre každého člena s neprečítanou správou staršou ako msg.mail_unread_min (default 30) pošle 1 mail za vlákno a označí
    správy mailed_at. send_fn(to_email, subject, body) → vloží sa z app (smtp_client cez účet msg.mail_from_account/1. účet admina).
    → počet mailov. Bez commitu."""
    try:
        mins = int(setting(conn, "msg.mail_unread_min", "30"))
    except ValueError:
        mins = 30
    if mins <= 0 or send_fn is None:
        return 0
    limit = (datetime.now(timezone.utc) - timedelta(minutes=mins)).isoformat()
    # len chat správy (kind != email — e-mailové záznamy sú zrkadlá pošty, o tých upozorňuje mailový tok) a len ne-admin príjemcom
    # (admin dostáva Telegram). Oprava 30. 9. 2026 po tom, čo tick po nasadení E1b poslal adminovi 12 mailov o zrkadlených e-mailoch.
    rows = conn.execute("SELECT x.id, x.thread_id, x.sender_user_id, x.sender_label, x.body, m.user_id rcpt FROM msg_messages x JOIN msg_members m ON m.thread_id=x.thread_id "
                        "JOIN users u ON u.id=m.user_id WHERE x.mailed_at IS NULL AND x.deleted_at IS NULL AND x.kind!='email' AND u.role!='admin' "
                        "AND x.created_at<=? AND m.user_id!=x.sender_user_id AND x.id>m.last_read_msg_id ORDER BY x.id", (limit,)).fetchall()
    by = {}
    for r in rows:
        by.setdefault((r["rcpt"], r["thread_id"]), []).append(r)
    sent = 0
    for (rcpt, tid), items in by.items():
        u = user_row(conn, rcpt)
        if not u or not u["email"]:
            continue
        snd = user_row(conn, items[0]["sender_user_id"])
        who = snd["name"] if snd else (items[0]["sender_label"] or "?")
        # krok 4e (23. 11. 2026): e-mail odchádza používateľovi → jazyk inštalácie; jedna veta so zástupnými miestami (slovensky znak po znaku ako doteraz)
        body = Txi("Dobrý deň, {meno},\n\nv {nazov} máte {n} novú správu (vlákno {tid}) od {who}:\n\n„{text}“\n\nOtvorte: {odkaz} → Správy.\n\n"
                   "Toto je automatické upozornenie systému {nazov}.", meno=str(u["name"]), nazov=spravca.NAZOV, n=len(items), tid=tid, who=who,
                   text=items[0]["body"][:300], odkaz=spravca.odkaz("/") or spravca.NAZOV)
        try:
            send_fn(u["email"], Txi("Nová správa v {spravca.NAZOV} od {1}", **{"spravca.NAZOV": spravca.NAZOV, "1": snd['name'] if snd else '?'}), body)
            sent += 1
        except Exception as e:  # noqa: BLE001
            audit.log(conn, rcpt, "system", "msg_mail_error", str(tid), None, ok=False, detail=str(e)[:200]); continue
        ids = [r["id"] for r in items]
        conn.execute(f"UPDATE msg_messages SET mailed_at=? WHERE id IN ({','.join('?' * len(ids))})", (_now(), *ids))
        audit.log(conn, rcpt, "system", "msg_mail_unread", str(tid), None, ok=True, detail=f"n={len(ids)}")
    return sent
