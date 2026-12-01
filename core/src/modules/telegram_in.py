"""Telegram prijímač príkazov (V6 F4) — long-poll `getUpdates` vo vlastnom vlákne (app.py main → start_from_settings).

Spec docs/V6-SPEC.md §1 Q3 a §3/F4 bod 2. Štartuje LEN ak (settings usera 1): notify.poll_enabled='1' A
notify.telegram_token_file je nastavený A jeho cesta NIE JE pod ~/.claude/channels/ (bot iného systému — ten už
getUpdates drží plugin Claude Code; druhý poller by ho odpojil). Inak sa zaloguje „poll vypnutý" a vlákno neštartuje.
Príkazy (case-insensitive, s/bez diakritiky): hotovo #N · zamietni #N · sum <kľúč> · sleduj <kľúč> · pripad <kľúč>
· report schranka [účet] · pomoc · ano #<token> · nie #<token>. Mapovanie 1:1 na orchestrátor akcie (orchestrator_v6.run_action):
READ sa vykoná hneď a odpovie; WRITE vytvorí chat_proposals návrh a odpovie „potvrď: ano #<token>" (TTL 30 min);
`ano` → orchestrator.confirm_action (rovnaká cesta ako POST /api/chat/confirm), actor=telegram.
Autorizácia: chat_id → user_id cez notify.telegram_chat_id (per user, hľadá sa cez všetkých); cudzí chat_id → bez odpovede
+ audit `telegram_denied`. Odpovede krátke, bez tiel mailov. Offset perzistentne v settings notify.poll_offset.
Sieťové chyby → exponenciálny backoff (2–60 s), vlákno nikdy nepadne. Všetky HTTP volania cez _api() (testy monkeypatchujú
urllib.request.urlopen — reálne Telegram API sa v testoch nevolá).
"""
import json
import os
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from src.store import db
from src.modules import audit, notify, povod
from src.i18n import Txi, Tx_

POLL_TIMEOUT = 25
BACKOFF_MIN, BACKOFF_MAX = 2, 60
HTTP_TIMEOUT = 10
FORBIDDEN_TOKEN_DIR = os.path.expanduser("~/.claude/channels")
ADMIN_USER_ID = 1          # poll_enabled / token_file / poll_offset sa čítajú z nastavení usera 1
ACTOR = "telegram"
API = "https://api.telegram.org/bot{token}/{method}"
HELP = (Tx_("Príkazy:\n• hotovo #N / zamietni #N — akcia prípadu\n• sum <adresa|doména> — policy šum\n"
        "• sleduj <adresa|doména> — sledovať odosielateľa\n• pripad <doména|adresa> — detail prípadu\n"
        "• report schranka [účet] — stav schránky\n• ano #token / nie #token — potvrdiť / zrušiť návrh\n• pomoc"))
_ALIASES = {"help": "pomoc", "start": "pomoc", "yes": "ano", "no": "nie", "done": "hotovo", "hotovo": "hotovo",
            "zamietni": "zamietni", "zamietnut": "zamietni", "sum": "sum", "sleduj": "sleduj", "pripad": "pripad",
            "report": "report", "pomoc": "pomoc", "ano": "ano", "nie": "nie"}
# nález R4 opakovanej skúšky 0.18.7: riadky do server.log pri štarte v jazyku inštalácie (Txi pri výpise; text v print register neberie)
RIADKY = {"vypnuty": Tx_("▸ Telegram poll vypnutý: {dovod}"), "vypnuty_koniec": Tx_("▸ Telegram poll vypnutý ({dovod}) — vlákno končí"),
          "zapnuty": Tx_("▸ Telegram poll zapnutý (getUpdates long-poll, actor=telegram)")}
_thread = None
_stop = threading.Event()
_state = {"last_error": None, "polls": 0, "handled": 0}


# ── konfigurácia / gating ────────────────────────────────────────────────────
def poll_config(conn):
    """→ (ok, reason, token). ok=False = poll vypnutý (dôvod do logu, token None)."""
    if (db.get_setting(conn, "notify.poll_enabled", ADMIN_USER_ID) or "0") != "1":
        return False, "notify.poll_enabled ≠ 1", None
    raw = (db.get_setting(conn, "notify.telegram_token_file", ADMIN_USER_ID) or "").strip()
    if not raw:
        return False, Txi("notify.telegram_token_file nie je nastavený"), None
    real = os.path.realpath(os.path.expanduser(raw))
    if real == os.path.realpath(FORBIDDEN_TOKEN_DIR) or real.startswith(os.path.realpath(FORBIDDEN_TOKEN_DIR) + os.sep):
        return False, Txi("token je bot iného systému (~/.claude/channels/) — polling zakázaný"), None
    token = notify._token(conn, ADMIN_USER_ID)
    if not token:
        return False, Txi("súbor tokenu neobsahuje TELEGRAM_BOT_TOKEN"), None
    return True, "ok", token


# ── Telegram HTTP (jediné miesto) ────────────────────────────────────────────
def _api(token, method, params, timeout=HTTP_TIMEOUT):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(API.format(token=token, method=method), data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


def get_updates(token, offset):
    body = _api(token, "getUpdates", {"offset": int(offset), "timeout": POLL_TIMEOUT, "allowed_updates": '["message"]'},
                timeout=POLL_TIMEOUT + HTTP_TIMEOUT)
    if not body.get("ok"):
        raise RuntimeError(Txi("getUpdates nie ok: {1}", **{"1": str(body.get('description', ''))[:120]}))
    return body.get("result") or []


def send(token, chat_id, text):
    try:
        body = _api(token, "sendMessage", {"chat_id": chat_id, "text": (text or "")[:4000], "disable_web_page_preview": "true"})
        return bool(body.get("ok"))
    except Exception as e:
        print(f"⚠️ telegram_in send: {type(e).__name__}: {str(e).replace(token, '***')[:120]}")
        return False


# ── parsovanie ───────────────────────────────────────────────────────────────
def normalize(text):
    """bez diakritiky, lower, jedna medzera."""
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.lower().split())


def parse(text):
    """→ (cmd | None, arg) — cmd normalizovaný (pomoc|hotovo|zamietni|sum|sleduj|pripad|report|ano|nie), arg z PÔVODNÉHO textu."""
    toks = str(text or "").split()
    if not toks:
        return None, ""
    head = normalize(toks[0]).lstrip("/")
    head = head.split("@", 1)[0]          # /pomoc@botname
    return _ALIASES.get(head), " ".join(toks[1:]).strip()


def _num(arg):
    a = (arg or "").strip().lstrip("#").strip()
    return int(a) if a.isdigit() else None


def _tok(arg):
    return (arg or "").split()[0].lstrip("#").strip() if (arg or "").strip() else ""


def user_for_chat(conn, chat_id):
    r = conn.execute("SELECT user_id FROM settings WHERE key='notify.telegram_chat_id' AND TRIM(value)=? ORDER BY user_id LIMIT 1",
                     (str(chat_id).strip(),)).fetchone()
    return int(r["user_id"]) if r else None


# ── formátovanie odpovedí (krátke, bez tiel) ─────────────────────────────────
def _fmt_case(d):
    if d.get("error"):
        return f"❌ {d['error']}"
    if d.get("follower"):
        return Txi("🗂 {1} (sledujem) · úroveň {2} · udalostí {3}", **{"1": d['id'], "2": d.get('level'), "3": len(d.get('events') or [])})
    lines = [Txi("🗂 {1} ({2}) · stav {3} · úroveň {4} · rola {5}", **{"1": d['id'], "2": d.get('kind'), "3": d.get('state'), "4": d.get('level'), "5": d.get('owner_role_id') or '-'})]
    opened = [a for a in d.get("actions") or [] if a.get("open")]
    if opened:
        lines.append(Txi("Otvorené akcie:"))
        lines += [f"• #{a['id']} {a['kind']} — {(a.get('subject') or Txi('(bez predmetu)'))[:50]} ({(a.get('from') or '?')[:30]})" for a in opened[:5]]
    mails = d.get("mails") or []
    if mails:
        lines.append(Txi("Posledné správy ({len(mails)}):", **{"len(mails)": len(mails)}))
        lines += [f"• {'●' if m['unread'] else '○'} {(m.get('from') or '?')[:30]}: {(m.get('subject') or Txi('(bez predmetu)'))[:50]}" for m in mails[:3]]
    return "\n".join(lines)


def _fmt_report(d):
    if d.get("error"):
        return f"❌ {d['error']}"
    ib = d.get("inbox") or {}
    lines = [Txi("📊 {1}: INBOX {2} správ / {3} MB (limit {4} MB)", **{"1": d.get('email'), "2": ib.get('count', '?'), "3": ib.get('mb', '?'), "4": d.get('quota_warn_mb')})
             + (Txi(" ⚠️ NAD LIMITOM") if d.get("over_quota") else ""),
             Txi("Priečinky: {1} · spolu {2} MB", **{"1": len(d.get('folders') or []), "2": d.get('total_mb')})]
    top = d.get("top_senders") or []
    if top:
        lines.append(Txi("Top odosielatelia: ") + ", ".join(f"{t['from'][:30]} {t['mb']} MB" for t in top[:5]))
    return "\n".join(lines)


def _propose(conn, user_id, name, args):
    from src.ai import orchestrator_v6 as v6
    res = v6.run_action(conn, user_id, name, args, actor=ACTOR)
    if not res.get("ok"):
        return f"❌ {res.get('error')}"
    p = res["proposal"]
    return Txi("📝 Návrh: {1}\npotvrď: ano #{2} (platí 30 min) · zrušiť: nie #{3}", **{"1": p['label'], "2": p['token'], "3": p['token']})


def _read(conn, user_id, name, args, fmt):
    from src.ai import orchestrator_v6 as v6
    res = v6.run_action(conn, user_id, name, args, actor=ACTOR)
    return fmt(res.get("result") if isinstance(res.get("result"), dict) else {"error": res.get("error") or "?"})


def handle_text(conn, user_id, text):
    """Jedna správa autorizovaného usera → text odpovede."""
    from src.ai import orchestrator as orch, orchestrator_v6 as v6
    # kroky S3 a S4 (19. 11. 2026): na inštalácii bez centrály texty tlačidiel „✅ Hotovo: <úloha>“ a „🔎 <prípad>“ spracuje služba sama;
    # s centrálou obe funkcie vrátia None a správa ide ďalej ako doteraz (src/modules/hotovo_sluzba.py, preskumat_sluzba.py)
    from src.modules import hotovo_sluzba, preskumat_sluzba
    for tlacidlo in (hotovo_sluzba.spracuj, preskumat_sluzba.z_telegramu):
        odp = tlacidlo(conn, user_id, text)
        if odp is not None:
            return odp
    cmd, arg = parse(text)
    if cmd in (None, "pomoc"):
        return Txi(HELP) if cmd or not text.strip() else Txi("Neznámy príkaz.\n") + Txi(HELP)
    if cmd == "ano":
        t = _tok(arg)
        if not t:
            return Txi("Použi: ano #token")
        res = orch.confirm_action(user_id, t, actor=ACTOR)
        _state["handled"] += 1
        return Txi("✅ vykonané: {1}", **{"1": res.get('action')}) if res.get("ok") else f"❌ {res.get('error')}"
    if cmd == "nie":
        res = v6.reject_proposal(conn, user_id, _tok(arg))
        return Txi("🗑 návrh zrušený") if res.get("ok") else f"❌ {res.get('error')}"
    if cmd in ("hotovo", "zamietni"):
        n = _num(arg)
        if n is None:
            return Txi("Použi: {cmd} #<id akcie>", cmd=cmd)
        return _propose(conn, user_id, "case_done" if cmd == "hotovo" else "case_reject", {"action_id": n})
    if cmd == "sum":
        return _propose(conn, user_id, "set_sender_policy", {"key": arg, "verdict": "noise", "reason": Txi("telegram: šum")}) if arg else Txi("Použi: sum <adresa|doména>")
    if cmd == "sleduj":
        return _propose(conn, user_id, "watch_sender", {"key": arg}) if arg else Txi("Použi: sleduj <adresa|doména>")
    if cmd == "pripad":
        if not arg:
            return Txi("Použi: pripad <doména|adresa>")
        cid = arg.strip().lower()
        cid = cid.partition(":")[2] if cid.startswith(("email:", "domain:")) else cid
        return _read(conn, user_id, "case_detail", {"case_id": cid}, _fmt_case)
    if cmd == "report":
        toks = arg.split()
        if not toks or normalize(toks[0]) not in ("schranka", "schranky", "mailbox"):
            return Txi("Použi: report schranka [účet]")
        acc = toks[1] if len(toks) > 1 else None
        if not acc:
            accs = db.list_accounts(conn, user_id)
            if not accs:
                return Txi("❌ nemáš žiadny účet")
            acc = accs[0]["id"]
        return _read(conn, user_id, "mailbox_report", {"account_id": acc}, _fmt_report)
    return Txi("Neznámy príkaz.\n") + Txi(HELP)


def process_update(conn, upd):
    """→ (chat_id, reply) alebo None (nie správa / cudzí chat_id → audit telegram_denied, bez odpovede)."""
    msg = (upd or {}).get("message") or (upd or {}).get("edited_message")
    if not msg or not isinstance(msg, dict):
        return None
    chat_id = str(((msg.get("chat") or {}).get("id")) or "").strip()
    text = (msg.get("text") or "").strip()
    if not chat_id or not text:
        return None
    uid = user_for_chat(conn, chat_id)
    # A11 (1. 12. 2026): príkazy (aj „ano #kľúč“, ktoré dostane ľudský pôvod) len zo súkromného rozhovoru – v skupine by ich smel dať každý
    # jej člen. Skupina má záporné číslo rozhovoru; typ rozhovoru posiela Telegram v každej správe (chýbajúci typ = staršia náhrada v testoch).
    if uid is not None and (chat_id.startswith("-") or str((msg.get("chat") or {}).get("type") or "private").lower() != "private"):
        uid = None
    if uid is None:
        audit.log(conn, None, ACTOR, "telegram_denied", chat_id, None, ok=False,
                  detail=Txi("cudzí chat_id, from={1} len={len(text)}", **{"1": (msg.get('from') or {}).get('id'), "len(text)": len(text)}), commit=True)
        return None
    try:
        with povod.s_povodom("telegram", uid):   # overený pôvod aktéra (23. 11. 2026): chat patrí používateľovi služby → príkaz dal človek
            reply = handle_text(conn, uid, text)
    except Exception as e:
        reply = Txi("❌ chyba: {type(e).__name__}: {str(e)[:120]}", **{"type(e).__name__": type(e).__name__, "str(e)[:120]": str(e)[:120]})
    _state["handled"] += 1
    return chat_id, reply


def process_updates(conn, updates):
    """→ (replies [(chat_id, text)], next_offset | None)."""
    replies, next_off = [], None
    for upd in updates or []:
        try:
            uid_ = int(upd.get("update_id"))
            next_off = uid_ + 1 if next_off is None else max(next_off, uid_ + 1)
        except (TypeError, ValueError, AttributeError):
            continue
        out = process_update(conn, upd)
        if out:
            replies.append(out)
    return replies, next_off


def run_once(conn, token):
    """Jeden poll: getUpdates(offset) → spracuj → odpovede → ulož offset. → počet spracovaných updates."""
    offset = int(db.get_setting(conn, "notify.poll_offset", ADMIN_USER_ID) or 0)
    updates = get_updates(token, offset)
    _state["polls"] += 1
    if not updates:
        return 0
    replies, next_off = process_updates(conn, updates)
    for chat_id, text in replies:
        send(token, chat_id, text)
    if next_off is not None:
        db.set_settings(conn, {"notify.poll_offset": str(next_off)}, ADMIN_USER_ID)
    return len(updates)


def _loop():
    backoff = BACKOFF_MIN
    while not _stop.is_set():
        conn = db.get_conn()
        try:
            ok, reason, token = poll_config(conn)
            if not ok:
                print(Txi(RIADKY["vypnuty_koniec"], dovod=reason))
                return
            run_once(conn, token)
            backoff = BACKOFF_MIN
        except Exception as e:
            _state["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            print(f"⚠️ telegram_in: {_state['last_error']} — backoff {backoff}s")
            _stop.wait(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)
        finally:
            conn.close()


def start_from_settings():
    """Volané z app.py main(). Vráti vlákno alebo None (dôvod v logu)."""
    global _thread
    conn = db.get_conn()
    try:
        ok, reason, _ = poll_config(conn)
    finally:
        conn.close()
    if not ok:
        print(Txi(RIADKY["vypnuty"], dovod=reason))
        return None
    if _thread and _thread.is_alive():
        return _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="telegram-poll", daemon=True)
    _thread.start()
    print(Txi(RIADKY["zapnuty"]))
    return _thread


def stop():
    _stop.set()


def status():
    return {"running": bool(_thread and _thread.is_alive()), **_state}
