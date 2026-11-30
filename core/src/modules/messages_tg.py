"""V6 F10 (12. 10. 2026) — Telegram ako tretí kanál prípadu (plán telegram-business-most/docs/plan-tri-kanaly-v1-2026-10-12.md).
Správy z Telegram Business mosta (office-server) sa zapisujú do HLAVNÉHO VLÁKNA prípadu (msg_threads.kind='case') ako záznamy
msg_messages.kind='telegram' (direction in|out, ext_ref = tg:<chat_id>:<message_id> | tgout:<outbox id>), rovnako ako e-maily
(messages_mail). Odpoveď prípadu ide do fronty tg_outbox, ktorú most vyberá (tg_outbox_pull) a po odoslaní potvrdí (tg_outbox_ack).
Identita: case_parties.addresses obsahuje položku "tg:<chat_id>" → prípad. Prijatá správa spúšťa to isté, čo chat/e-mail:
udalosť prípadu (📱) → upozornenie centrále (🔎 / 🤖 Auto + pending). Model per prípad: setting cases.model.<case_id>."""
import json
from datetime import datetime, timezone

from src.store import db
from src.modules import spravca
from src.modules import audit, cases_v6, messages_mail
from src.i18n import Tx, Txi, Tx_

PREFIX = "tg:"
MODELS = ("fable", "opus", "sonnet", "haiku")
MODEL_KEY = "cases.model."
# F12 (12. 10. 2026, plán telegram-business-most/docs/plan-ziak-damius-v1): režim Telegram kanála prípadu
#   service (default) = odpovedá centrála (upozornenie 🔎 / Auto, odpoveď cez tg_send + fronta)
#   local = odpovedá most sám (rola, model per chat); služba len archivuje obe strany (tg_in bez udalosti, tg_record_sent)
TG_MODES = ("service", "local")
TG_MODE_KEY = "cases.tg_mode."
SNIPPET = 1200

SCHEMA_TG = """
CREATE TABLE IF NOT EXISTS tg_outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  case_id TEXT NOT NULL,
  chat_id INTEGER NOT NULL,
  text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  sent_at TEXT,
  message_id INTEGER,
  error TEXT,
  msg_id INTEGER
);
CREATE INDEX IF NOT EXISTS ix_tg_outbox_pending ON tg_outbox(user_id, sent_at);
"""


MEDIA_DIRS = ("data/tg_media", "data/attachments")   # F14 (15. 10. 2026): odkiaľ smie ísť obrázok do Telegramu
MEDIA_MAX = 5 * 1024 * 1024
SUBOR_MAX = 50 * 1024 * 1024   # krok 7 (16. 11. 2026): najväčší súbor, ktorý kanál osobného bota odošle (hranica Bot API)


def ensure(conn):
    conn.executescript(SCHEMA_TG)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(tg_outbox)")}
    for name, decl in (("media_name", "TEXT"), ("media_b64", "TEXT")):   # F14: fotka pre most (sendPhoto), base64 v položke fronty
        if name not in cols:
            conn.execute(f"ALTER TABLE tg_outbox ADD COLUMN {name} {decl}")
    for name in ("media_path", "media_typ"):   # Komunikácia v2 krok 7 (16. 11. 2026): príloha ako cesta k súboru (5 typov) pre kanál osobného bota vo v6
        if name not in cols:
            conn.execute(f"ALTER TABLE tg_outbox ADD COLUMN {name} TEXT")


def _media_b64(path):
    """F14: overí cestu (len data/tg_media, data/attachments; ≤ 5 MB; png/jpg/webp) → (názov, base64)."""
    import base64
    import os
    from src.store.db import BASE_DIR
    p = os.path.realpath(path if os.path.isabs(path) else os.path.join(BASE_DIR, path))
    if not any(p.startswith(os.path.realpath(os.path.join(BASE_DIR, d)) + os.sep) for d in MEDIA_DIRS):
        raise ValueError(Tx("obrázok musí byť v data/tg_media alebo data/attachments"))
    if not os.path.isfile(p):
        raise ValueError(Tx("obrázok nenájdený"))
    if os.path.splitext(p)[1].lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        raise ValueError(Tx("povolené sú len png/jpg/webp"))
    if os.path.getsize(p) > MEDIA_MAX:
        raise ValueError(Tx("obrázok je väčší ako 5 MB"))
    with open(p, "rb") as fh:
        return os.path.basename(p), base64.b64encode(fh.read()).decode("ascii")


def _media_subor(path):
    """Krok 7: príloha pre kanál osobného bota vo v6 — cesta len z MEDIA_DIRS, najviac SUBOR_MAX; typ podľa OBSAHU súboru
    (prilohy_typy.typ_suboru: obrazok | dokument | video | zvuk | ostatne) → (názov, skutočná cesta, typ)."""
    import os
    from src.store.db import BASE_DIR
    from src.modules import prilohy_typy
    p = os.path.realpath(path if os.path.isabs(path) else os.path.join(BASE_DIR, path))
    if not any(p.startswith(os.path.realpath(os.path.join(BASE_DIR, d)) + os.sep) for d in MEDIA_DIRS):
        raise ValueError(Tx("príloha musí byť v data/tg_media alebo data/attachments"))
    if not os.path.isfile(p):
        raise ValueError(Tx("príloha nenájdená"))
    if os.path.getsize(p) > SUBOR_MAX:
        raise ValueError(Tx("príloha je väčšia ako 50 MB (limit Telegramu)"))
    return os.path.basename(p), p, prilohy_typy.typ_suboru(p)


def _ma_cestu(conn):
    """Stĺpce kroku 7 vznikajú pri štarte služby (ensure) — nad DB bez nich sa kód správa ako pred krokom 7."""
    return "media_path" in {r[1] for r in conn.execute("PRAGMA table_info(tg_outbox)")}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _parse_addresses(raw):
    try:
        v = json.loads(raw or "[]")
    except (TypeError, ValueError):
        v = [x.strip() for x in str(raw or "").split(",")]
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def contact_case(conn, owner_uid, chat_id):
    """chat_id → {case_id, kind, name, party_id} podľa case_parties.addresses (položka tg:<chat_id>), inak None."""
    key = PREFIX + str(int(chat_id))
    for p in conn.execute("SELECT id, case_id, name, addresses FROM case_parties WHERE user_id=?", (int(owner_uid),)):
        if key in _parse_addresses(p["addresses"]):
            c = conn.execute("SELECT kind FROM cases WHERE user_id=? AND id=?", (int(owner_uid), p["case_id"])).fetchone()
            return {"case_id": p["case_id"], "kind": (c["kind"] if c else "email"), "name": p["name"], "party_id": p["id"]}
    return None


def chat_for_case(conn, owner_uid, case_id):
    """case_id → chat_id (prvá položka tg: medzi účastníkmi prípadu), inak None."""
    for p in conn.execute("SELECT addresses FROM case_parties WHERE user_id=? AND case_id=?", (int(owner_uid), case_id)):
        for a in _parse_addresses(p["addresses"]):
            if a.startswith(PREFIX) and a[len(PREFIX):].isdigit():
                return int(a[len(PREFIX):])
    return None


def _local(when_iso):
    """ISO (UTC alebo s offsetom) → miestny čas 'YYYY-MM-DD HH:MM' pre zobrazenie v Správach."""
    try:
        d = datetime.fromisoformat(when_iso)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone().strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return (when_iso or "")[:16].replace("T", " ")


def _record(direction, who, text, when_iso):
    arrow = "prijatá" if direction == "in" else "odoslaná"
    return f"📱 Telegram ({arrow}) · {_local(when_iso)}\n{'Od' if direction == 'in' else 'Komu'}: {who}\n\n{(text or '')[:SNIPPET]}"


def record_in(conn, owner_uid, chat_id, message_id, text, ts=None, sender_name=None, from_owner=False, forma=None):
    """Prijatá správa z mosta → záznam do hlavného vlákna prípadu + udalosť (🔎 / 🤖 Auto). Idempotentné podľa ext_ref.
    K3 (19. 11. 2026): `forma` = hlas | text | priloha (forma vstupu; src/modules/hlas_odpoved.py) sa uloží do meta správy osoby – bez nej meta ostáva ako doteraz.
    from_owner=True = Bohuslav odpovedal v chate sám (most to vidí) → záznam out s meta.actor='owner' (prednosť človeka), bez udalosti.
    → {case_id, thread_id, msg_id, auto, duplicate} alebo {case_id: None} (chat bez prípadu)."""
    chat_id = int(chat_id)
    cc = contact_case(conn, owner_uid, chat_id)
    if not cc:
        return {"case_id": None, "chat_id": chat_id}
    when = ts or _now()
    ext = f"{PREFIX}{chat_id}:{int(message_id)}"
    tid = messages_mail.case_thread(conn, owner_uid, cc["case_id"], cc["kind"])
    if conn.execute("SELECT 1 FROM msg_messages WHERE ext_ref=?", (ext,)).fetchone():
        return {"case_id": cc["case_id"], "thread_id": tid, "duplicate": True}
    if from_owner:
        who = f"{cc['name']} (Telegram {chat_id})"
        cur = conn.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, created_at, ext_ref, direction, sender_label, meta) "
                           "VALUES (?,?,?,'telegram',?,?,?,?,?)",
                           (tid, int(owner_uid), _record("out", who, text, when), when, ext, "out", spravca.autor() + " (Telegram)",
                            json.dumps({"chat_id": chat_id, "message_id": int(message_id), "actor": "owner"}, ensure_ascii=False)))
        conn.execute("UPDATE msg_threads SET last_msg_at=MAX(COALESCE(last_msg_at,''), ?) WHERE id=?", (when, tid))
        audit.log(conn, owner_uid, "tg-most", "tg_in_owner", cc["case_id"], None, ok=True, detail=f"chat={chat_id} mid={message_id}")
        return {"case_id": cc["case_id"], "thread_id": tid, "msg_id": cur.lastrowid, "auto": False, "duplicate": False, "from_owner": True}
    who = f"{sender_name or cc['name']} (Telegram {chat_id})"
    cur = conn.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, created_at, ext_ref, direction, sender_label, meta) "
                       "VALUES (?,?,?,'telegram',?,?,?,?,?)",
                       (tid, 0, _record("in", who, text, when), when, ext, "in", who,
                        json.dumps({"chat_id": chat_id, "message_id": int(message_id), "sender": sender_name, **({"forma": forma} if forma else {})}, ensure_ascii=False)))
    mid = cur.lastrowid
    conn.execute("UPDATE msg_threads SET last_msg_at=MAX(COALESCE(last_msg_at,''), ?) WHERE id=?", (when, tid))
    audit.log(conn, owner_uid, "tg-most", "tg_in", cc["case_id"], None, ok=True, detail=f"chat={chat_id} mid={message_id} len={len(text or '')}")
    from src.modules import stit   # Komunikácia v2 krok 2 (16. 11. 2026): Štít vstupu — len záznam + značka, správa sa ukladá normálne
    podvrh = stit.skontroluj(conn, owner_uid, "tg", cc["case_id"], text, f"msg:{mid}")
    if get_tg_mode(conn, owner_uid, cc["case_id"]) == "local":   # F12: most odpovedá sám → len archív, bez udalosti a bez Auto
        return {"case_id": cc["case_id"], "thread_id": tid, "msg_id": mid, "auto": False, "duplicate": False, "mode": "local"}
    # upozornenie centrále — rovnaká cesta ako chat (messages._notify) a e-mail
    from src.modules import case_auto
    snippet = (text or "").replace("\n", " ")[:160]
    msg = Txi("📱 Telegram od {1} ({2}): {snippet}\nReakcia: {spravca.NAZOV} → Správy (vlákno {tid}) alebo tlačidlo Preskúmať.", snippet=snippet, tid=tid, **{"1": cc['name'], "2": cc['case_id'], "spravca.NAZOV": spravca.NAZOV})
    msg += spravca.riadok_detail(cc['case_id'])   # plán detail prípadu v1 (12. 10. 2026); adresa z nastavení inštalácie
    if podvrh:
        msg += "\n" + Txi(stit.ZNACKA)
    auto = case_auto.is_auto(conn, cc["case_id"], owner_uid)
    if auto:
        msg = case_auto.signal_text(cc["case_id"], msg, conn, owner_uid); case_auto.mark_pending(conn, cc["case_id"], owner_uid)   # K1: + riadok osoby
    # F12 (12. 10. 2026, TG): cases.tg_quiet.<prípad> = 1 → bez upozornenia vlastníkovi pri každej správe (žiak Damius: len večerný súhrn);
    # signál AUTO pre centrálu (pending) ostáva, strážca auto_watch ho číta z DB
    if (db.get_setting(conn, "cases.tg_quiet." + cc["case_id"], owner_uid) or "").strip() == "1":
        audit.log(conn, owner_uid, "tg-most", "tg_in_quiet", cc["case_id"], None, ok=True, detail=f"chat={chat_id} mid={message_id} auto={auto}")
        return {"case_id": cc["case_id"], "thread_id": tid, "msg_id": mid, "auto": auto, "duplicate": False, "mode": "service", "quiet": True}
    try:
        cases_v6.emit_event(conn, owner_uid, cc["case_id"], "new_msg_case", msg, level="act")
    except Exception as e:   # upozornenie nesmie zhodiť zápis správy
        audit.log(conn, owner_uid, "tg-most", "tg_in_notify", cc["case_id"], None, ok=False, detail=f"{type(e).__name__}: {str(e)[:160]}")
    return {"case_id": cc["case_id"], "thread_id": tid, "msg_id": mid, "auto": auto, "duplicate": False, "mode": "service"}


def _povod_meta(actor):
    """Overený pôvod aktéra (23. 11. 2026): správu doručuje iné vlákno (tg_kanal_von), preto sa značka pôvodu človeka uloží k položke už
    pri zaradení → {"povod": "relacia:<id>"} | {} (aktér nie je človek alebo požiadavka pôvod nemá)."""
    from src.modules import comm_firewall, povod
    z = povod.text() if actor in comm_firewall.HUMAN_ACTORS else None
    return {"povod": z} if z else {}


def send(conn, owner_uid, case_id, text, actor="chat", media_path=None, hlas=False, priznak=None):
    """Odpoveď prípadu cez Telegram: fronta tg_outbox (vyberá most) + záznam do hlavného vlákna. → {outbox_id, chat_id, thread_id, msg_id}.
    K3 (19. 11. 2026): `hlas=True` + zvuková príloha = hlasová verzia práve odoslanej textovej odpovede (src/modules/hlas_odpoved.py) – zapíše sa
    ako `tg_send_hlas`, aby sa jedna odpoveď nepočítala do limitu automatických odpovedí dvakrát; pri inej prílohe sa `hlas` neuplatní.
    F14 (15. 10. 2026): media_path = obrázok (png/jpg/webp z data/tg_media|attachments) → most pošle sendPhoto s textom ako popisom (≤ 1024 zn.)."""
    cid = (case_id or "").strip().lower()
    text = (text or "").strip()
    media_name = media_b64 = m_path = m_typ = None
    if media_path:
        try:
            media_name, media_b64 = _media_b64(media_path)
        except ValueError:
            # krok 7 (16. 11. 2026): iný typ / väčší súbor vie doručiť len kanál osobného bota vo v6 — kým je vypnutý, platí pôvodná chyba
            if (db.get_setting(conn, "tg_kanal.enabled", 1) or "0").strip() != "1" or not _ma_cestu(conn):
                raise
            media_name, m_path, m_typ = _media_subor(media_path)
        if len(text) > 1024:
            raise ValueError(Tx("popis k obrázku môže mať najviac 1024 znakov (limit Telegramu)"))
    if not text and not media_b64 and not m_path:
        raise ValueError(Tx("prázdna správa"))
    if len(text) > 4000:
        raise ValueError(Tx("správa je dlhšia ako 4000 znakov (limit Telegramu)"))
    chat_id = chat_for_case(conn, owner_uid, cid)
    if not chat_id:
        raise ValueError(Tx("prípad nemá Telegram kontakt (účastník s adresou tg:<chat_id>)"))
    c = conn.execute("SELECT kind FROM cases WHERE user_id=? AND id=?", (int(owner_uid), cid)).fetchone()
    tid = messages_mail.case_thread(conn, owner_uid, cid, c["kind"] if c else "email")
    now = _now()
    cur = conn.execute("INSERT INTO tg_outbox(user_id, case_id, chat_id, text, created_at, media_name, media_b64) VALUES (?,?,?,?,?,?,?)",
                       (int(owner_uid), cid, chat_id, text, now, media_name, media_b64))
    oid = cur.lastrowid
    if m_path:
        conn.execute("UPDATE tg_outbox SET media_path=?, media_typ=? WHERE id=?", (m_path, m_typ, oid))
    who = f"Telegram {chat_id}"
    shown = (Txi("📎 (príloha {media_name})\n", media_name=media_name) if m_path else Txi("🖼️ (obrázok {media_name})\n", media_name=media_name) if media_name else "") + text
    cur = conn.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, created_at, ext_ref, direction, sender_label, meta) "
                       "VALUES (?,?,?,'telegram',?,?,?,?,?)",
                       (tid, int(owner_uid), _record("out", who, shown, now) + Tx_("\n\n⏳ čaká na doručenie mostom"), now, f"tgout:{oid}", "out",
                        spravca.autor() + Txi(" (asistent)") if actor.startswith("claude") or actor == "sluzba-auto" else spravca.autor(),
                        json.dumps({"chat_id": chat_id, "outbox_id": oid, "actor": actor, "media": media_name, **({"hlas": True} if hlas and m_typ == "zvuk" else {}),
                                    **_povod_meta(actor)}, ensure_ascii=False)))
    mid = cur.lastrowid
    conn.execute("UPDATE tg_outbox SET msg_id=? WHERE id=?", (mid, oid))
    conn.execute("UPDATE msg_threads SET last_msg_at=? WHERE id=?", (now, tid))
    conn.execute("UPDATE msg_members SET last_read_msg_id=? WHERE thread_id=? AND user_id=?", (mid, tid, int(owner_uid)))
    audit.log(conn, owner_uid, actor, "tg_send_hlas" if hlas and m_typ == "zvuk" else "tg_send", cid, None, ok=True, detail=f"outbox={oid} chat={chat_id} len={len(text)}")
    from src.modules import vysledky_zapis as vz   # Výsledky krok 1 (19. 11. 2026): príznak odoslania; odpoveď je istá len pri odoslaní uloženého návrhu
    p_text, p_navrh = vz.z_navrhu(priznak)
    vz.odoslanie(conn, owner_uid, actor, "tg", vz.ODPOVED if priznak else vz.NEZNAME, p_text, f"outbox:{oid}", navrh=p_navrh, hlas=bool(hlas and m_typ == "zvuk"))
    return {"outbox_id": oid, "chat_id": chat_id, "thread_id": tid, "msg_id": mid}


def record_sent(conn, owner_uid, chat_id, text, message_id=None, label="", actor="system", ts=None, sender_label=None):
    """Už doručená správa mimo fronty (ranný súhrn ekonomiky botom centrály; F12: odpoveď mosta v režime local) → záznam out
    do vlákna prípadu kontaktu. Idempotentné podľa message_id (ext_ref tgout:<chat>:<message_id>), bez message_id podľa času.
    → msg_id alebo None (chat bez prípadu)."""
    chat_id = int(chat_id)
    cc = contact_case(conn, owner_uid, chat_id)
    if not cc:
        return None
    now = ts or _now()
    ext = f"tgout:{chat_id}:{int(message_id)}" if message_id else f"tgsys:{chat_id}:{now}"
    dup = conn.execute("SELECT id FROM msg_messages WHERE ext_ref=?", (ext,)).fetchone()
    if dup:
        return dup["id"]
    tid = messages_mail.case_thread(conn, owner_uid, cc["case_id"], cc["kind"])
    body = _record("out", f"{cc['name']} (Telegram {chat_id})", (f"[{label}]\n" if label else "") + (text or ""), now)
    cur = conn.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, created_at, ext_ref, direction, sender_label, meta) "
                       "VALUES (?,?,?,'telegram',?,?,?,?,?)",
                       (tid, int(owner_uid), body, now, ext, "out", sender_label or spravca.autor() + Txi(" (asistent)"),
                        json.dumps({"chat_id": chat_id, "message_id": message_id, "actor": actor, "label": label}, ensure_ascii=False)))
    conn.execute("UPDATE msg_threads SET last_msg_at=MAX(COALESCE(last_msg_at,''), ?) WHERE id=?", (now, tid))
    audit.log(conn, owner_uid, actor, "tg_record_sent", cc["case_id"], None, ok=True, detail=f"chat={chat_id} {label} len={len(text or '')}")
    return cur.lastrowid


def record_sent_result(conn, owner_uid, chat_id, text, message_id=None, label="", actor="tg-most", ts=None):
    """Akcia tg_record_sent pre most (F12): → {case_id, msg_id} alebo {case_id: None}."""
    cc = contact_case(conn, owner_uid, int(chat_id))
    if not cc:
        return {"case_id": None, "chat_id": int(chat_id)}
    mid = record_sent(conn, owner_uid, chat_id, text, message_id=message_id, label=label, actor=actor, ts=ts)
    return {"case_id": cc["case_id"], "msg_id": mid}


# ── režim Telegram kanála prípadu (F12) ──────────────────────────────────────
def get_tg_mode(conn, owner_uid, case_id):
    """service (default) | local — viď TG_MODES."""
    v = (db.get_setting(conn, TG_MODE_KEY + (case_id or "").strip().lower(), owner_uid) or "").strip().lower()
    return v if v in TG_MODES else "service"


def set_tg_mode(conn, owner_uid, case_id, mode, actor="ui"):
    cid = (case_id or "").strip().lower(); m = (mode or "service").strip().lower()
    if m not in TG_MODES:
        raise ValueError(Tx("neznámy režim '{mode}' (povolené: {1})", mode=mode, **{"1": ', '.join(TG_MODES)}))
    db.set_settings(conn, {TG_MODE_KEY + cid: "" if m == "service" else m}, owner_uid)
    audit.log(conn, owner_uid, actor, "case_tg_mode_set", cid, None, ok=True, detail=f"mode={m}")
    return {"case_id": cid, "tg_mode": m}


def outbox_pull(conn, owner_uid, limit=20, kanal=False):
    """Nevybavené správy pre most (bez chyby alebo s chybou staršou než 10 min sa skúšajú znova).
    Krok 7: položky s prílohou ako cestou k súboru (bez base64) most nedostane — doručí ich len kanál osobného bota vo v6
    (`kanal=True`: všetky položky vrátane media_path / media_typ). Volanie bez `kanal` vracia rovnaké polia ako pred krokom 7."""
    cesta = _ma_cestu(conn)
    if kanal and cesta:
        rows = conn.execute("SELECT id, case_id, chat_id, text, created_at, error, media_name, media_b64, media_path, media_typ FROM tg_outbox "
                            "WHERE user_id=? AND sent_at IS NULL ORDER BY id LIMIT ?", (int(owner_uid), int(limit))).fetchall()
        return {"items": [{k: v for k, v in dict(r).items() if v is not None or not k.startswith("media_")} for r in rows]}
    rows = conn.execute("SELECT id, case_id, chat_id, text, created_at, error, media_name, media_b64 FROM tg_outbox WHERE user_id=? AND sent_at IS NULL "
                        + ("AND (media_path IS NULL OR media_b64 IS NOT NULL) " if cesta else "") +
                        "ORDER BY id LIMIT ?", (int(owner_uid), int(limit))).fetchall()
    return {"items": [{k: v for k, v in dict(r).items() if v is not None or k not in ("media_name", "media_b64")} for r in rows]}


def outbox_ack(conn, owner_uid, outbox_id, message_id=None, error=None):
    """Most potvrdí odoslanie (message_id) alebo nahlási chybu (text ostáva vo fronte, error sa zapíše)."""
    r = conn.execute("SELECT id, msg_id, case_id FROM tg_outbox WHERE id=? AND user_id=?", (int(outbox_id), int(owner_uid))).fetchone()
    if not r:
        raise ValueError(Tx("položka fronty nenájdená"))
    now = _now()
    if error:
        conn.execute("UPDATE tg_outbox SET error=? WHERE id=?", (str(error)[:300], r["id"]))
        audit.log(conn, owner_uid, "tg-most", "tg_outbox_error", r["case_id"], None, ok=False, detail=f"outbox={r['id']} {str(error)[:200]}")
        return {"id": r["id"], "sent": False, "error": str(error)[:300]}
    conn.execute("UPDATE tg_outbox SET sent_at=?, message_id=?, error=NULL WHERE id=?", (now, int(message_id) if message_id else None, r["id"]))
    if r["msg_id"]:
        conn.execute("UPDATE msg_messages SET body=REPLACE(body, '\n\n⏳ čaká na doručenie mostom', ''), meta=json_set(COALESCE(meta,'{}'), '$.message_id', ?, '$.sent_at', ?) WHERE id=?",
                     (int(message_id) if message_id else None, now, r["msg_id"]))
    audit.log(conn, owner_uid, "tg-most", "tg_outbox_ack", r["case_id"], None, ok=True, detail=f"outbox={r['id']} message_id={message_id}")
    return {"id": r["id"], "sent": True, "sent_at": now}


# ── model per prípad ─────────────────────────────────────────────────────────
def get_model(conn, owner_uid, case_id):
    """Model Claude na písanie odpovedí prípadu (fable | opus | sonnet | haiku); prázdne = model centrály.
    v3.1 (16. 11. 2026, plán v3.1 Z5): osoba prípadu s vyplneným `osoby.model` má prednosť, inak setting cases.model.<prípad>."""
    cid = (case_id or "").strip().lower()
    try:
        from src.modules import komunikacia
        o = komunikacia.osoba_for_case(conn, owner_uid, cid)
        m = ((o or {}).get("model") or "").strip().lower()
        if m in MODELS:
            return m
    except Exception as e:   # DB bez tabuliek osôb → len nastavenie prípadu
        print(f"⚠️ messages_tg.get_model → osoby: {type(e).__name__}: {e}")
    v = (db.get_setting(conn, MODEL_KEY + cid, owner_uid) or "").strip().lower()
    return v if v in MODELS else None


def set_model(conn, owner_uid, case_id, model, actor="ui"):
    cid = (case_id or "").strip().lower(); m = (model or "").strip().lower()
    if m and m not in MODELS:
        raise ValueError(Tx("neznámy model '{model}' (povolené: {1} alebo prázdne)", model=model, **{"1": ', '.join(MODELS)}))
    db.set_settings(conn, {MODEL_KEY + cid: m}, owner_uid)
    try:   # v3.1: zrkadlo — model prípadu sa zapíše aj osobe prípadu (get_model číta najprv osobu)
        from src.modules import komunikacia
        o = komunikacia.osoba_for_case(conn, owner_uid, cid)
        if o:
            komunikacia.uprav_osobu(conn, o["id"], model=m or None)
    except Exception as e:
        print(f"⚠️ messages_tg.set_model → osoby: {type(e).__name__}: {e}")
    audit.log(conn, owner_uid, actor, "case_model_set", cid, None, ok=True, detail=f"model={m or '-'}")
    return {"case_id": cid, "model": m or None}
