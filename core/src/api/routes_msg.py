"""V6 F8 (30. 9. 2026) — HTTP routy modulu „Správy" (chat-office), mimo app.py (limit 800 riadkov). Vzor: routes_cases.py.
handle_get/handle_post/handle_put vracajú True ak cestu obslúžili; volajú sa AŽ PO overení prihlásenia. Gate: modul msg pridelený.
  GET  /api/msg/threads                 moje vlákna (neprečítané, náhľad, členovia)
  GET  /api/msg/thread?id=&after=       správy vlákna (polling: after = posledné známe id)
  GET  /api/msg/unread                  {unread} pre badge
  GET  /api/msg/users                   používatelia, s ktorými smiem písať
  GET  /api/msg/attachment/<id>         stiahnutie prílohy (len člen vlákna; nosniff; obrázky inline)
  POST /api/msg/thread                  {members:[id], subject} → {thread_id}
  POST /api/msg/send                    {thread_id, body, reply_to, attachments:[id]} → {id}
  POST /api/msg/read                    {thread_id, last_id}
  POST /api/msg/close                   {thread_id, status: closed|open}
  POST /api/msg/tg_zrus                 {thread_id, outbox_id} → zruší čakajúcu Telegram správu vo fronte (len vlastník prípadu)
  /api/msg/send s poľom channel: chat | telegram (rozhovor – robot v profile; zamknutý rozhovor vráti zamknute=true, pole force ho prejde)
                                 | tg_oznam (oznam robota centrály s pätičkou) — src/modules/tg_cesty.py
  PUT  /api/msg/upload?thread_id=&filename=   raw telo súboru (limit msg.max_file_mb) → {id, filename, mime_type, size_bytes}
Každý zápis → audit (v messages.py)."""
import json
import os
from urllib.parse import urlparse, parse_qs, unquote

from src.store import db
from src.modules import comm_firewall, messages
from src.api import guards
from src.i18n import Tx, Txi

GET_PATHS = ("/api/msg/threads", "/api/msg/thread", "/api/msg/unread", "/api/msg/users")
POST_PATHS = ("/api/msg/thread", "/api/msg/send", "/api/msg/read", "/api/msg/close", "/api/msg/tg_zrus")
WIDGET_PREFIX = "/msgw/api/"   # E4 (5. 10. 2026): same-origin alias pre plávajúce okno na iných portoch (nginx location /msgw/ → 8770)


def alias(path):
    """/msgw/api/<x> → /api/msg/<x>; ostatné cesty nezmenené."""
    return "/api/msg/" + path[len(WIDGET_PREFIX):] if path.startswith(WIDGET_PREFIX) else path


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _q(h):
    return {k: v[0] for k, v in parse_qs(urlparse(h.path).query).items()}


def _gate(h, conn):
    uid = h._auth_user()["id"]
    if not messages.has_module(conn, uid):
        _json(h, {"ok": False, "error": Tx("modul Správy nie je pridelený")}, 403)
        return None
    return uid


def handle_get(h, path):
    path = alias(path)
    if path not in GET_PATHS and not path.startswith("/api/msg/attachment/"):
        return False
    conn = db.get_conn()
    try:
        uid = _gate(h, conn)
        if uid is None:
            return True
        if path == "/api/msg/threads":
            return _json(h, {"ok": True, "items": messages.list_threads(conn, uid), "unread": messages.unread_total(conn, uid)})
        if path == "/api/msg/unread":
            return _json(h, {"ok": True, "unread": messages.unread_total(conn, uid)})
        if path == "/api/msg/users":
            return _json(h, {"ok": True, "items": messages.users_for_picker(conn, uid), "me": uid})
        if path == "/api/msg/thread":
            q = _q(h)
            try:
                tid = int(q.get("id") or 0); after = int(q.get("after") or 0)
            except ValueError:
                return _json(h, {"ok": False, "error": Tx("neplatné id")}, 400)
            t = messages.get_thread(conn, uid, tid, after=after)
            if t is None:
                return _json(h, {"ok": False, "error": Tx("vlákno nenájdené")}, 404)
            return _json(h, {"ok": True, **t})
        # /api/msg/attachment/<id>
        aid = path.rsplit("/", 1)[-1]
        if not aid.isdigit():
            return _json(h, {"ok": False, "error": Tx("nenájdené")}, 404)
        a = messages.get_attachment(conn, uid, int(aid))
    finally:
        conn.close()
    if not a or not a["message_id"]:
        return _json(h, {"ok": False, "error": Tx("nenájdené")}, 404)
    fpath = a["file_path"] if os.path.isabs(a["file_path"]) else os.path.join(db.BASE_DIR, a["file_path"])
    real = os.path.realpath(fpath); allowed = os.path.realpath(os.path.join(db.BASE_DIR, "data", "attachments"))
    if not real.startswith(allowed + os.sep) or not os.path.isfile(real):
        return _json(h, {"ok": False, "error": Tx("nenájdené")}, 404)
    with open(real, "rb") as f:
        data = f.read()
    from src.api import prilohy_hlavicky   # O1 (30. 11. 2026): v okne len pevný zoznam obrázkov, bezpečný názov, odpoveď cez _send + sandbox
    ctype, hlavicky = prilohy_hlavicky.priloha(a["mime_type"], a["filename"])
    h._send(data, ctype, extra_headers=hlavicky)
    return True


def _tg_vlakno(conn, uid, tid):
    """Vlákno prípadu, z ktorého smie prihlásený písať do Telegramu (len vlastník prípadu) → riadok vlákna | ValueError."""
    t = messages.thread_row(conn, tid)
    if not t or not messages.is_member(conn, uid, tid) or not t["case_id"] or int(t["case_owner_user_id"] or 0) != int(uid):
        raise ValueError(Tx("do Telegramu môže písať len vlastník prípadu z jeho vlákna"))
    return t


def handle_post(h, path, payload):
    path = alias(path)
    if path not in POST_PATHS:
        return False
    payload = payload or {}
    conn = db.get_conn()
    try:
        uid = _gate(h, conn)
        if uid is None:
            return True
        try:
            if path == "/api/msg/thread":
                mem = [int(x) for x in (payload.get("members") or [])]
                tid = messages.create_thread(conn, uid, mem, payload.get("subject"))
                conn.commit()
                return _json(h, {"ok": True, "thread_id": tid})
            tid = int(payload.get("thread_id") or 0)
            if path == "/api/msg/send":
                atts = [int(x) for x in (payload.get("attachments") or [])]
                kanal = payload.get("channel") or "chat"
                from src.api import routes_v6b
                user = h._auth_user()
                kluc = routes_v6b.is_token(user)   # A4 (1. 12. 2026): kľúč API tu obchádzal poistku (aktér natvrdo „ui“, zápis „odoslal človek“)
                if kluc and (kanal == "tg_oznam" or atts):   # oznam robota a prílohy len z prihlásenej relácie (akcie poistky ich nepoznajú)
                    return routes_v6b.len_relacia(h)
                if kanal in ("telegram", "tg_oznam"):   # F11 (12. 10. 2026): z vlákna prípadu rovno do Telegramu (fronta tg_outbox → most)
                    from src.modules import messages_tg, tg_cesty
                    t = _tg_vlakno(conn, uid, tid)
                    if atts:
                        raise ValueError(Tx("do Telegramu idú len textové správy"))
                    if kanal == "tg_oznam":   # 18. 11. 2026: oznam robota centrály (jednosmerný, s pätičkou)
                        r = tg_cesty.oznam(conn, uid, t["case_id"], payload.get("body") or "", actor="ui")
                        conn.commit()
                        comm_firewall.zapis_human(conn, uid, "tg", r.get("chat_id"), 0, "tg_oznam")
                        return _json(h, {"ok": True, "id": r["msg_id"], "thread_id": r["thread_id"], "channel": "tg_oznam"})
                    st = tg_cesty.stav(conn, uid, t["case_id"])
                    if st and st["rozhovor"]["stav"] != "otvorene" and not payload.get("force"):   # zámok vidno pred odoslaním; force = „odoslať aj tak"
                        return _json(h, {"ok": False, "zamknute": True, "error": Tx("rozhovor je zamknutý: ") + st["rozhovor"]["dovod"]}, 409)
                    if kluc:   # A4: kľúčom API tá istá kontrola a vykonanie ako akcia tg_send po potvrdení (poistka, aktér mcp), bez zápisu „odoslal človek“
                        res = routes_v6b.odoslanie_klucom(user, "tg_send", {"case_id": t["case_id"], "text": payload.get("body") or ""})
                        return _json(h, res, 200 if res.get("ok") else 403)
                    r = messages_tg.send(conn, uid, t["case_id"], payload.get("body") or "", actor="ui")
                    conn.commit()
                    comm_firewall.zapis_human(conn, uid, "tg", r.get("chat_id"), 0, "tg_send")   # krok 10a: len zápis do prehľadu poistky
                    return _json(h, {"ok": True, "id": r["msg_id"], "thread_id": r["thread_id"], "outbox_id": r["outbox_id"], "channel": "telegram"})
                if kluc:   # A4: správa do vlákna kľúčom API = akcia msg_send (poistka kanála chat, aktér mcp, správa označená ako od AI)
                    res = routes_v6b.odoslanie_klucom(user, "msg_send", {"thread_id": tid, "body": payload.get("body") or ""})
                    return _json(h, res, 200 if res.get("ok") else 403)
                m = messages.send(conn, uid, tid, payload.get("body") or "", payload.get("reply_to"), atts)
                conn.commit()
                return _json(h, {"ok": True, **m})
            if path == "/api/msg/tg_zrus":
                from src.modules import tg_cesty
                t = _tg_vlakno(conn, uid, tid)
                r = tg_cesty.zrus(conn, uid, t["case_id"], int(payload.get("outbox_id") or 0), actor="ui")
                conn.commit()
                return _json(h, {"ok": True, **r})
            if path == "/api/msg/read":
                ok = messages.mark_read(conn, uid, tid, payload.get("last_id") or 0); conn.commit()
                return _json(h, {"ok": ok, "unread": messages.unread_total(conn, uid)})
            ok = messages.close_thread(conn, uid, tid, payload.get("status") or "closed"); conn.commit()
            return _json(h, {"ok": ok})
        except ValueError as e:
            conn.rollback()
            return _json(h, {"ok": False, "error": str(e)}, 400)
    finally:
        conn.close()


def handle_put_tg_media(h, path):
    """F12b (12. 10. 2026): PUT /api/tg/media?chat_id=&message_id=&kind=voice|file&mime=&name= — raw telo média od mosta (Bearer scope telegram)
    → uloží do data/tg_inbox/<chat>/ a vráti {ok, text} = prepis hlasu / obsah prílohy cez Gemini (kľúč číta služba, most ho nemá)."""
    if path != "/api/tg/media":
        return False
    user = h._auth_user() or {}
    if "telegram" not in (user.get("scopes") or []) and user.get("role") != "admin":
        return _json(h, {"ok": False, "error": Tx("len token mosta (scope telegram) alebo admin")}, 403)
    from src.modules import media_gemini
    q = _q(h)
    try:
        chat_id = int(q.get("chat_id") or 0); message_id = int(q.get("message_id") or 0)
    except ValueError:
        return _json(h, {"ok": False, "error": Tx("neplatné chat_id/message_id")}, 400)
    kind = (q.get("kind") or "file").strip(); mime = (q.get("mime") or "application/octet-stream").strip().lower()
    length = int(h.headers.get("Content-Length", 0) or 0)
    if length <= 0 or length > media_gemini.MAX_BYTES:
        return _json(h, {"ok": False, "error": Tx("súbor chýba alebo presahuje 20 MB")}, 413)
    data = h.rfile.read(length)
    conn = db.get_conn()
    try:
        media_gemini.cleanup()
        p = media_gemini.save(chat_id, message_id, mime, data)
        try:
            text = media_gemini.transcribe(conn, kind, mime, data)
        except ValueError as e:
            return _json(h, {"ok": False, "error": str(e), "stored": p.name}, 400)
        except RuntimeError as e:
            return _json(h, {"ok": False, "error": str(e)[:300], "stored": p.name}, 502)
        from src.modules import audit
        audit.log(conn, user.get("id") or 1, "tg-most", "tg_media", str(chat_id), None, ok=True, detail=f"{kind} {mime} {len(data)} B → {len(text)} zn.")
        conn.commit()
        return _json(h, {"ok": True, "text": text, "stored": p.name, "size": len(data)})
    finally:
        conn.close()


def handle_put(h, path):
    """PUT /api/msg/upload?thread_id=&filename= — raw telo súboru; vlastný limit (nie MAX_BODY app.py)."""
    path = alias(path)
    if handle_put_tg_media(h, path):
        return True
    if path != "/api/msg/upload":
        return False
    if not guards.check_origin(h, path):
        return True
    q = _q(h)
    try:
        tid = int(q.get("thread_id") or 0)
    except ValueError:
        return _json(h, {"ok": False, "error": Tx("neplatné thread_id")}, 400)
    fname = unquote(q.get("filename") or "")
    length = int(h.headers.get("Content-Length", 0) or 0)
    conn = db.get_conn()
    try:
        uid = _gate(h, conn)
        if uid is None:
            return True
        limit = messages.max_file_bytes(conn)
        if length <= 0 or length > limit:
            return _json(h, {"ok": False, "error": Tx("súbor chýba alebo presahuje {limit // (1024 * 1024)} MB", **{"limit // (1024 * 1024)": limit // (1024 * 1024)})}, 413)
        data = h.rfile.read(length)
        try:
            a = messages.save_attachment(conn, uid, tid, fname, data)
            conn.commit()
            return _json(h, {"ok": True, **a})
        except ValueError as e:
            conn.rollback()
            return _json(h, {"ok": False, "error": str(e)}, 400)
    finally:
        conn.close()


def mail_from_account(conn):
    """SMTP účet admina pre systémové maily (upozornenie na správu, F10 obnova hesla): msg.mail_from_account,
    inak účet s e-mailom msg.mail_from_email (nastavenie inštalácie), inak prvý účet usera 1; None bez účtov."""
    accts = [dict(a) for a in db.list_accounts(conn, 1)]
    if not accts:
        return None
    pref_id = db.get_setting(conn, "msg.mail_from_account", 1); pref_mail = db.get_setting(conn, "msg.mail_from_email", 1) or ""
    return next((a for a in accts if a.get("id") == pref_id), None) or next((a for a in accts if pref_mail and (a.get("email") or "") == pref_mail), None) or accts[0]


def mail_unread_tick():
    """Scheduler (každých 5 min): mail „máte novú správu" cez SMTP účet admina (mail_from_account). Vlastné spojenie + commit."""
    from src.connectors import smtp_client
    conn = db.get_conn()
    try:
        acct = mail_from_account(conn)
        if not acct:
            return 0

        def send_fn(to, subject, body):
            # krok 10a: posúdenie poistkou + zápis do prehľadu; režim `zapisuj` (predvolené) nič nezastaví, chyba kontroly = odoslať
            p = comm_firewall.posud_system(conn, "v6", "email", to, "mail_unread_tick")
            if not p["allowed"]:
                raise RuntimeError(Txi("poistka: ") + str(p.get("reason") or Txi("zamietnuté")))   # messages.mail_unread_tick zapíše msg_mail_error a pokračuje
            smtp_client.send_mail(acct, to, subject, body, cc=db.APP_DEFAULTS.get("admin.cc_email") or None)

        n = messages.mail_unread_tick(conn, send_fn)
        conn.commit()
        return n
    finally:
        conn.close()


_LAST_TICK = [0.0]


def scheduler_tick(interval=300):
    """Volané zo schedulera app.py každých 30 s; mail_unread_tick najviac raz za `interval` s. Chyba sa vypíše, nikdy nevyhodí."""
    import time
    if time.time() - _LAST_TICK[0] < interval:
        return 0
    _LAST_TICK[0] = time.time()
    try:
        return mail_unread_tick()
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ msg mail tick: {type(e).__name__}: {e}")
        return 0


def do_put(h):
    """Handler.do_PUT → auth + routing (mimo app.py kvôli limitu riadkov)."""
    h._user_cache = "MISS"
    path = h.path.split("?", 1)[0]
    if not h._auth_user():
        return _json(h, {"error": "unauthorized"}, 401)
    from src.api import routes_v6b   # O5 (30. 11. 2026): kľúč API bez rozsahu write cez PUT nezapisuje (výnimka: most Telegramu a /api/tg/media)
    if routes_v6b.put_forbids(h, alias(path)):
        return
    from src.api import routes_draft_prilohy   # 18. 11. 2026: súbor z počítača k navrhnutej odpovedi
    if routes_draft_prilohy.handle_put(h, path):
        return
    from src.api import routes_dokumenty   # 18. 11. 2026: súbor z počítača k dokladu archívu (modul Dokumenty)
    if routes_dokumenty.handle_put(h, path):
        return
    if not handle_put(h, path):
        _json(h, {"error": "not found"}, 404)
