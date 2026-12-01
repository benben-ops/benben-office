"""V6 HTTP server — stdlib http.server (žiadna závislosť).

Servuje schválené UI (nezmenené) + dynamický /data.js z DB + /api/* JSON.
Host/port z config/settings.json (server.host: 127.0.0.1 = len tento počítač; prístup odinakiaľ len cez webový server pred službou).

Usage:  python3 -m src.api.app
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src.store import db
from src.modules import spravca   # 18. 11. 2026: názov inštalácie v textoch mailov
from src.api import serialize
from src.api import routes_v6
from src.api import routes_policy
from src.api import routes_roles
from src.api import routes_ai_motor   # AI motor (17. 11. 2026): /api/ai_motor (správca)
from src.api import routes_portal   # Portál (18. 11. 2026): GET /api/portal (dlaždice prihláseného)
from src.api import routes_dokumenty   # Dokumenty (18. 11. 2026): /api/dokumenty*, /api/dok/<id>/<n> (archív dokladov)
from src.api import routes_vysledky   # Výsledky (20. 11. 2026): GET /api/vysledky?pohlad=moje|system&obdobie= (system len správca)
from src.api import routes_projekty   # Projekty (19. 11. 2026): GET /api/projekty, /api/projekty/<kľúč>; POST /api/projekty (zápis len správca)
from src.api import routes_centrala   # Centrála (18. 11. 2026): GET /api/centrala (správca, len na čítanie)
from src.api import routes_stroj   # Hardvér a systém (19. 11. 2026): GET/POST /api/stroj (len správca)
from src.api import routes_users   # F22 (8. 11. 2026): /api/admin/users, /api/admin/users/delete
from src.api import routes_cases
from src.api import routes_v6b
from src.api import routes_msg   # V6 F8 (30. 9. 2026): Správy (chat-office)
from src.api import routes_sent  # Odoslaná pošta (23. 10. 2026): /api/sent* (tabuľka sent_emails, len čítanie IMAP Sent)
from src.modules import case_auto   # V6 F9 (5. 10. 2026): príznak auto (scheduler fallback)
from src.api import routes_static   # V6 F5b: statické UI (vyčlenené)
from src.api import routes_i18n     # jazyková vrstva (22. 11. 2026): jazyk požiadavky, slovník obrazovky /i18n/…, POST /api/i18n/jazyk
from src.i18n import Tx, Txi, Tx_
from src.api import guards          # V6 F5b: Origin kontrola, login lockout, admin gating
from src.modules import auth, telegram_in
from src.modules import povod   # overený pôvod aktéra (23. 11. 2026): značka len po overení relácie prehliadača

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── Bezpečnostné limity ──
MAX_BODY = 2_000_000          # max veľkosť POST body (JSON je malé; poistka proti DoS)
PENDING_RETRY_SEC = 300       # V6 F0.2: retry pending_writes každých 5 min
# F10 (6. 10. 2026): základ odkazu v maile na obnovu hesla — verejná login plocha office.local (nginx 443 proxuje /login a /api/auth/).
# HARDCODED (zámerne, rovnako ako „https://office.local:8443/" v messages.py); prepísať env V6_PUBLIC_BASE, ak sa adresa portálu zmení.
RESET_LINK_BASE = (os.environ.get("V6_PUBLIC_BASE") or "").rstrip("/")   # 17. 11. 2026: adresa portálu je údaj inštalácie (server.public_base), nie kódu


def reset_link(token):
    """Odkaz na nastavenie hesla. Základ: env V6_PUBLIC_BASE → nastavenie server.public_base → táto služba na tomto počítači.
    Zámerne NIE z hlavičky Host požiadavky (podvrhnutá hlavička by poslala platný odkaz na cudziu adresu)."""
    base = RESET_LINK_BASE or (db.APP_DEFAULTS.get("server.public_base") or "").rstrip("/")
    if not base:
        base = "http://127.0.0.1:%d" % int(db.load_settings().get("server", {}).get("port", 8770))
    return base + (db.APP_DEFAULTS.get("server.reset_path") or "/?reset=") + token


class Handler(BaseHTTPRequestHandler):
    timeout = 30   # A6 (1. 12. 2026): časový limit čítania a zápisu na spojení (s) – nedokončená požiadavka nedrží vlákno neobmedzene

    def handle_one_request(self):
        """Overený pôvod aktéra (23. 11. 2026): každá požiadavka začína aj končí BEZ značky pôvodu – vlákno spojenia môže obslúžiť
        viac požiadaviek po sebe a značka z jednej nesmie platiť v ďalšej. Nastaví ju až `_auth_user` po overení relácie."""
        povod.zrus()
        try:
            return super().handle_one_request()
        finally:
            povod.zrus()

    def _is_https(self):
        """Požiadavka prišla cez HTTPS (nginx ju fronuje a posiela X-Forwarded-Proto)."""
        return (self.headers.get("X-Forwarded-Proto", "") or "").lower() == "https"

    def _sec_headers(self):
        """Bezpečnostné HTTP hlavičky pre každú odpoveď. HSTS len cez HTTPS."""
        h = [
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy",
             "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
             "script-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"),
        ]
        if self._is_https():
            h.append(("Strict-Transport-Security", "max-age=31536000; includeSubDomains"))
        return h

    def _client_ip(self):
        # Rate-limit kľúč: nginx appenduje reálnu IP ako POSLEDNÝ prvok X-Forwarded-For.
        # Ľavé prvky posiela klient a sú podvrhnuteľné (rotáciou by obišiel throttle) →
        # berieme pravý (nginx-appended) prvok. App je bind 127.0.0.1, k nemu chodí len nginx.
        xff = self.headers.get("X-Forwarded-For", "")
        if xff:
            return xff.split(",")[-1].strip()
        return self.client_address[0] if self.client_address else "?"

    def _send(self, body, ctype="text/plain; charset=utf-8", code=200, extra_headers=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in self._sec_headers():
            self.send_header(k, v)
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    # ── Autentifikácia ──
    def _cookie(self, name):
        for part in (self.headers.get("Cookie", "") or "").split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                if k == name:
                    return v
        return None

    def _auth_user(self):
        """Aktuálny prihlásený user zo session cookie (cache per request)."""
        if getattr(self, "_user_cache", "MISS") != "MISS":
            return self._user_cache
        authz = self.headers.get("Authorization", "") or ""
        if authz.startswith("Bearer "):          # V6 F4: API token (MCP/CLI) popri cookie — scope sa vynúti v do_POST
            self._user_cache = routes_v6b.bearer_user(authz[7:].strip())
            return self._user_cache
        conn = db.get_conn()
        try:
            self._user_cache = auth.get_session_user(conn, self._cookie("sid"))
        finally:
            conn.close()
        if self._user_cache:   # overený pôvod aktéra (23. 11. 2026): relácia prehliadača = človek; API token (vetva vyššie) značku nedostane
            povod.ludsky_povod("relacia", self._user_cache["id"])
        return self._user_cache

    def _session_cookie(self, token, max_age=auth.SESSION_DAYS * 24 * 3600):
        sec = "; Secure" if self._is_https() else ""   # Secure cez HTTPS (nginx); lokálny http test ostáva funkčný
        if not token:
            return ("Set-Cookie", f"sid=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0{sec}")
        return ("Set-Cookie", f"sid={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{sec}")

    def _lazy_full(self, conn, detail, need_body, need_atts):
        """On-demand stiahne telo a/alebo prílohy — cez všetky fyzické kópie mailu
        (email_locations) + Message-ID self-heal (actions.fetch_full_with_heal)."""
        try:
            from src.modules import actions
            user_id = self._auth_user()["id"]
            r = {"id": detail["msg_id"], "account_id": detail["acct"], "raw_uid": detail["raw_uid"]}
            res = actions.fetch_full_with_heal(conn, user_id, r)
            if not res:
                return
            if need_body:
                db.set_body(conn, detail["msg_id"], res["body"], res["snippet"], detail["acct"])
            if need_atts:
                db.save_attachments(conn, detail["msg_id"], user_id, res.get("attachments") or [],
                                    dir_key=detail["id"], account_id=detail["acct"])
        except Exception:
            return

    def do_GET(self):
        self._user_cache = "MISS"   # fresh auth na každý request (aj pri keep-alive)
        routes_i18n.nastav(self)
        path = self.path.split("?", 1)[0]
        if routes_static.handle_get(self, path):   # V6 F5b: UI súbory, login.html, favicon, /assets/
            return
        if path == "/api/health":
            return self._send(json.dumps({"ok": True}), "application/json")
        if path == "/api/auth/invite":   # overenie pozvánky pre login obrazovku (bez session, bez user_id)
            from urllib.parse import urlparse, parse_qs
            tok = (parse_qs(urlparse(self.path).query).get("token") or [""])[0]
            conn = db.get_conn()
            try:
                res = auth.invite_lookup(conn, tok)
            finally:
                conn.close()
            return self._send(json.dumps({k: v for k, v in res.items() if k != "user_id"}, ensure_ascii=False), "application/json; charset=utf-8", code=200 if res.get("ok") else 404)
        if path == "/api/auth/reset":   # F10 (6. 10. 2026): overenie odkazu na obnovu hesla pre login obrazovku (verejné)
            from urllib.parse import urlparse, parse_qs
            tok = (parse_qs(urlparse(self.path).query).get("token") or [""])[0]
            conn = db.get_conn()
            try:
                res = auth.reset_lookup(conn, tok)
            finally:
                conn.close()
            return self._send(json.dumps({k: v for k, v in res.items() if k != "user_id"}, ensure_ascii=False), "application/json; charset=utf-8", code=200 if res.get("ok") else 404)
        if path == "/api/auth/me":
            u = self._auth_user()
            return self._send(json.dumps({"ok": bool(u), "user": u, "needs_bootstrap": auth.needs_bootstrap()},
                                         ensure_ascii=False), "application/json; charset=utf-8")
        # ── Tokenizovaný kalendárový feed (VEREJNÝ — Google ho ťahá bez session) ──
        # Token v URL = autentifikácia; scoped na usera podľa tokenu (read-only, jednosmerne).
        if path.startswith("/calendar/") and path.endswith(".ics"):
            token = path[len("/calendar/"):-len(".ics")]
            # token = secrets.token_urlsafe → len [A-Za-z0-9_-], rozumná dĺžka (poistka)
            if not token or len(token) < 16 or not all(c.isalnum() or c in "-_" for c in token):
                return self._send("404", code=404)
            from src.modules import ical
            conn = db.get_conn()
            try:
                row = conn.execute(
                    "SELECT user_id FROM settings WHERE key='cal.ics_token' AND value=?", (token,)).fetchone()
                if not row:
                    return self._send("404", code=404)
                evs = serialize.events(conn, row["user_id"])
                return self._send(ical.build_ics(evs), "text/calendar; charset=utf-8")
            finally:
                conn.close()
        # ── od tohto bodu VŠETKO vyžaduje prihlásenie ──
        if not self._auth_user():
            return self._send(json.dumps({"error": "unauthorized"}), "application/json", code=401)
        if routes_v6.handle_get(self, path):   # V6: /api/pending_writes, /api/audit
            return
        if routes_policy.handle_get(self, path):   # V6 F1: /api/policy, /api/policy/metrics
            return
        if routes_roles.handle_get(self, path):   # V6 F2: /api/roles, /api/relevance, /api/notify_rules
            return
        if routes_ai_motor.handle_get(self, path): return
        if routes_centrala.handle_get(self, path): return
        if routes_stroj.handle_get(self, path): return   # Hardvér a systém (19. 11. 2026): stav tohto počítača (len správca)
        if routes_portal.handle_get(self, path): return
        if routes_dokumenty.handle_get(self, path): return   # Dokumenty (18. 11. 2026): zoznam, facety, detail, súbor
        if routes_vysledky.handle_get(self, path): return   # Výsledky (20. 11. 2026): moje výsledky; výsledky systému len správcovi
        if routes_projekty.handle_get(self, path): return   # Projekty (19. 11. 2026): zoznam, detail
        if routes_users.handle_get(self, path):   # F22: /api/admin/users (admin)
            return
        if routes_cases.handle_get(self, path):   # V6 F3: /api/case/followers, /api/case/events
            return
        if routes_v6b.handle_get(self, path):     # V6 F4: /api/tokens, /api/chat/actions, /api/maintenance/*
            return
        if routes_msg.handle_get(self, path):     # V6 F8: /api/msg/*
            return
        if routes_sent.handle_get(self, path):    # Odoslaná pošta: /api/sent, /api/sent/<id>, /api/sent/<id>/attachment/<n>
            return
        from src.api import routes_hladanie   # 25. 11. 2026: GET /api/hladaj – hľadanie vo všetkých priečinkoch, výsledok po sekciách
        if routes_hladanie.handle_get(self, path): return
        from src.api import routes_bulk   # F2 (5. 11. 2026): /api/bulk/<id>, /api/audit/recent, /api/tasks
        if routes_bulk.handle_get(self, path): return
        from src.api import routes_groups   # F3 (5. 11. 2026): /api/groups, /api/groups/<id>/mails
        if routes_groups.handle_get(self, path): return
        from src.api import routes_reports   # F1 ranný súhrn (6. 11. 2026): /api/reports/overview|preview|history
        if routes_reports.handle_get(self, path): return
        from src.api import routes_comm   # F3 komunikačný firewall (11. 11. 2026): GET /api/comm/stav (len admin) → karta 🛡 Komunikácia
        if routes_comm.handle_get(self, path): return
        if path == "/api/accounts":
            from src.modules import accounts as accounts_mod
            res = accounts_mod.list_for_user(self._auth_user()["id"])
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/data.js":
            conn = db.get_conn()
            try:
                return self._send(serialize.build_data_js(conn, self._auth_user()["id"]),
                                  "application/javascript; charset=utf-8")
            finally:
                conn.close()
        if path == "/api/modules":
            # Moduly dostupné prihlásenému userovi (enabled + granted) — pre nav + mail_actions v UI.
            from src import mods
            uid = self._auth_user()["id"]
            conn = db.get_conn()
            try:
                out = [mods.pre_obrazovku(key, man)       # krok 4c: názov modulu a položky menu v jazyku požiadavky
                       for key, man in mods.all_manifests().items()
                       if auth.has_module(conn, uid, key)]
            finally:
                conn.close()
            return self._send(json.dumps(out, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/admin/modules":
            actor = self._auth_user()
            if not actor or actor.get("role") != "admin":
                return self._send(json.dumps({"error": "forbidden"}), "application/json", code=403)
            conn = db.get_conn()
            try:
                from src import mods as _mods
                modules = [_mods.pre_spravu(dict(r)) for r in conn.execute(      # krok 4c: názov a popis modulu z manifestu v jazyku požiadavky
                    "SELECT key, name, description, enabled, config, version FROM modules ORDER BY key")]
                users = [dict(r) for r in conn.execute(
                    "SELECT id, name, email, role FROM users ORDER BY id")]
                grants = {}
                for r in conn.execute("SELECT user_id, module_key, granted FROM user_modules"):
                    grants.setdefault(str(r["user_id"]), {})[r["module_key"]] = r["granted"]
            finally:
                conn.close()
            return self._send(json.dumps({"modules": modules, "users": users, "grants": grants},
                                         ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/mails":
            from urllib.parse import urlparse, parse_qs
            folder = parse_qs(urlparse(self.path).query).get("folder", [None])[0]
            if folder not in (None, "archived", "trash"):
                return self._send(json.dumps({"error": Tx("neznámy folder")}), "application/json", code=400)
            conn = db.get_conn()
            try:
                return self._send(json.dumps(serialize.mails_json(conn, self._auth_user()["id"], folder=folder), ensure_ascii=False),
                                  "application/json; charset=utf-8")
            finally:
                conn.close()
        if path == "/api/drafts":
            from src.modules import actions
            return self._send(json.dumps(actions.list_reply_drafts(self._auth_user()["id"]),
                                         ensure_ascii=False), "application/json; charset=utf-8")
        if path.startswith("/api/draft/"):
            from src.modules import actions
            did = path.rsplit("/", 1)[-1]
            return self._send(json.dumps(actions.get_reply_draft(self._auth_user()["id"], did),
                                         ensure_ascii=False), "application/json; charset=utf-8")
        if path.startswith("/api/mail/"):
            rid = path.rsplit("/", 1)[-1]
            conn = db.get_conn()
            try:
                detail = serialize.mail_detail(conn, rid, self._auth_user()['id']) if rid.isdigit() else None
                if detail is None:
                    return self._send(json.dumps({"error": "not found"}), "application/json", code=404)
                need_body = not detail.get("body_fetched")
                need_atts = not detail.get("attachments_fetched")
                if (need_body or need_atts) and detail.get("raw_uid"):
                    self._lazy_full(conn, detail, need_body, need_atts)
                    detail = serialize.mail_detail(conn, rid, self._auth_user()['id'])  # re-query s telom + prílohami
                return self._send(json.dumps(detail, ensure_ascii=False), "application/json; charset=utf-8")
            finally:
                conn.close()
        if path.startswith("/api/attachment/"):
            aid = path.rsplit("/", 1)[-1]
            if not aid.isdigit():
                return self._send("404", code=404)
            conn = db.get_conn()
            try:
                a = db.get_attachment(conn, int(aid))
                owned = a and a["user_id"] == self._auth_user()["id"]  # príloha patrí prihlásenému userovi
            finally:
                conn.close()
            if not a or not owned:   # neexistuje alebo patrí inému užívateľovi
                return self._send("404", code=404)
            fpath = a["file_path"]
            if not os.path.isabs(fpath):
                fpath = os.path.join(BASE_DIR, fpath)
            real = os.path.realpath(fpath)
            allowed = os.path.realpath(os.path.join(BASE_DIR, "data", "attachments"))
            if not real.startswith(allowed + os.sep) or not os.path.isfile(real):
                return self._send("404", code=404)
            with open(real, "rb") as f:
                data = f.read()
            # O1 (30. 11. 2026): typ a názov prílohy určuje odosielateľ e-mailu → v okne len pevný zoznam obrázkov, ostatné na stiahnutie
            # ako binárny súbor; odpoveď ide cez _send (bezpečnostné hlavičky služby) + sandbox (src/api/prilohy_hlavicky.py)
            from src.api import prilohy_hlavicky
            ctype, hlavicky = prilohy_hlavicky.priloha(a["mime_type"], a["filename"])
            return self._send(data, ctype, extra_headers=hlavicky)
        if path == "/api/chat/threads":
            from src.ai import orchestrator
            res = orchestrator.list_threads(self._auth_user()["id"])
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/chat/history":
            from urllib.parse import urlparse, parse_qs
            tid = parse_qs(urlparse(self.path).query).get("thread_id", [""])[0]
            from src.ai import orchestrator
            res = orchestrator.chat_history(self._auth_user()["id"], tid)
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/calendar.ics":
            from src.modules import ical
            conn = db.get_conn()
            try:
                evs = serialize.events(conn, self._auth_user()['id'])
                return self._send(ical.build_ics(evs), "text/calendar; charset=utf-8")
            finally:
                conn.close()
        if path == "/api/briefing":
            from src.modules import actions
            try:
                res = actions.briefing(self._auth_user()["id"])
            except Exception as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/run_status":
            from src.pipeline import run
            return self._send(json.dumps(run.status()), "application/json")
        return self._send("404 Not Found", code=404)

    def do_PUT(self):   # V6 F8: upload prílohy Správ (auth + raw telo rieši routes_msg.do_put)
        routes_i18n.nastav(self)
        routes_msg.do_put(self)

    def do_POST(self):
        self._user_cache = "MISS"   # fresh auth na každý request (aj pri keep-alive)
        routes_i18n.nastav(self)
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length < 0 or length > MAX_BODY:   # A6 (1. 12. 2026): záporná dĺžka by čítala telo do konca spojenia (bez stropu, pred prihlásením)
            return self._send(json.dumps({"error": "payload too large"}), "application/json", code=413)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except Exception:
            payload = {}
        if not guards.check_origin(self, path):   # V6 F5b: Origin/Referer (T6.4) — 403 {error:'origin'} + audit
            return
        # ── Auth endpointy (verejné: login/register; register vnútorne gated) ──
        if path == "/api/auth/invite_set":   # pozvánka (28. 9. 2026): prvé prihlásenie = vytvorenie hesla; verejné, throttle per IP
            ip = self._client_ip()
            if not guards.login_allowed(ip, "__invite__"):
                return self._send(json.dumps({"ok": False, "error": Tx(guards.THROTTLE_ERROR)}, ensure_ascii=False), "application/json", code=429)
            conn = db.get_conn()
            try:
                res = auth.invite_set_password(conn, payload.get("token"), payload.get("password"))
            finally:
                conn.close()
            if res.get("ok"):
                guards.login_ok(ip, "__invite__")
                return self._send(json.dumps({"ok": True, "user": res["user"]}, ensure_ascii=False), "application/json", extra_headers=[self._session_cookie(res["token"])])
            guards.login_failed(ip, "__invite__")
            return self._send(json.dumps(res, ensure_ascii=False), "application/json", code=400)
        if path == "/api/auth/reset_request":   # F10 (6. 10. 2026): „Zabudol som heslo" — verejné, throttle per IP, odpoveď vždy rovnaká
            ip = self._client_ip()
            if not guards.login_allowed(ip, "__reset__"):
                return self._send(json.dumps({"ok": False, "error": Tx(guards.THROTTLE_ERROR)}, ensure_ascii=False), "application/json", code=429)
            guards.login_failed(ip, "__reset__")      # každá žiadosť sa počíta do okna 5/5 min (ochrana pred spamom odkazov)
            conn = db.get_conn()
            try:
                res = auth.create_reset(conn, payload.get("email"))
                if res.get("sent"):
                    from src.connectors import smtp_client
                    from src.modules import audit
                    acct = routes_msg.mail_from_account(conn)
                    link = reset_link(res["token"])
                    # krok 4a (22. 11. 2026): jedna veta so zástupnými miestami (v angličtine meno patrí pred čiarku); e-mail odchádza držiteľovi účtu → jazyk inštalácie
                    body = Txi("Dobrý deň, {meno},\n\nniekto (pravdepodobne Vy) požiadal o obnovenie hesla do {aplikacia} pre účet {email}.\n\n"
                               "Nové heslo si nastavíte na tomto odkaze (platí {minut} minút, dá sa použiť raz):\n{odkaz}\n\n"
                               "Ak ste o obnovenie nežiadali, tento e-mail ignorujte — heslo ostáva nezmenené.\n\nToto je automatická správa systému {aplikacia}.",
                               meno=str(res["name"] or res["email"]), aplikacia=spravca.NAZOV, email=res["email"], minut=str(auth.RESET_MINUTES), odkaz=link)
                    if acct:
                        from src.modules import comm_firewall   # krok 10a: len zápis do prehľadu poistky — obnova hesla sa nikdy nezastavuje
                        comm_firewall.posud_system(conn, "v6", "email", res["email"], "reset_hesla")
                        smtp_client.send_mail(acct, res["email"], spravca.NAZOV + Txi(" – obnovenie hesla"), body, cc=db.APP_DEFAULTS.get("admin.cc_email") or None)
                    audit.log(conn, res["user_id"], "http", "pw_reset_request", res["email"], None, ok=bool(acct), detail=f"ip={ip} mail={'sent' if acct else 'NO_ACCOUNT'}", commit=True)
                conn.commit()
            finally:
                conn.close()
            return self._send(json.dumps({"ok": True, "message": Tx("Ak e-mail existuje, poslali sme naň odkaz na nastavenie nového hesla.")}, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/auth/reset_set":   # F10: nastavenie nového hesla z odkazu — verejné, throttle per IP
            ip = self._client_ip()
            if not guards.login_allowed(ip, "__reset__"):
                return self._send(json.dumps({"ok": False, "error": Tx(guards.THROTTLE_ERROR)}, ensure_ascii=False), "application/json", code=429)
            conn = db.get_conn()
            try:
                res = auth.reset_set_password(conn, payload.get("token"), payload.get("password"))
                if res.get("ok"):
                    from src.modules import audit
                    audit.log(conn, res["user"]["id"], "http", "pw_reset_done", res["user"]["email"], None, ok=True, detail=f"ip={ip}", commit=True)
            finally:
                conn.close()
            if res.get("ok"):
                guards.login_ok(ip, "__reset__")
                return self._send(json.dumps({"ok": True, "user": res["user"]}, ensure_ascii=False), "application/json", extra_headers=[self._session_cookie(res["token"])])
            guards.login_failed(ip, "__reset__")
            return self._send(json.dumps(res, ensure_ascii=False), "application/json", code=400)
        if path == "/api/auth/invite":   # admin: užívateľ bez hesla + jednorazový odkaz (7 dní); granty modulov cez /api/admin/grants
            actor = self._auth_user()
            if not actor or actor.get("role") != "admin":
                return self._send(json.dumps({"ok": False, "error": "forbidden"}), "application/json", code=403)
            conn = db.get_conn()
            try:
                res = auth.create_invite(conn, payload.get("name"), payload.get("email"), actor["id"]); conn.commit()
            finally:
                conn.close()
            return self._send(json.dumps(res, ensure_ascii=False), "application/json", code=200 if res.get("ok") else 400)
        if path == "/api/auth/login":
            ip, email = self._client_ip(), str(payload.get("email") or "").strip().lower()[:254]   # A6: e-mail je kľúč v pamäti aj cieľ v denníku → najviac 254 znakov
            if not guards.login_allowed(ip, email):   # V6 F5b: okno 5/5 min per IP+e-mail + lockout per účet
                return self._send(json.dumps({"ok": False, "error": Tx(guards.THROTTLE_ERROR)}, ensure_ascii=False),
                                  "application/json", code=429)
            res = auth.login(email, payload.get("password"))
            if res.get("ok"):
                guards.login_ok(ip, email)
                return self._send(json.dumps({"ok": True, "user": res["user"]}, ensure_ascii=False),
                                  "application/json", extra_headers=[self._session_cookie(res["token"])])
            guards.login_failed(ip, email)            # audit login_failed (+ login_locked pri prekročení)
            return self._send(json.dumps({"ok": False, "error": Tx(guards.GENERIC_LOGIN_ERROR)}, ensure_ascii=False),
                              "application/json", code=401)
        if path == "/api/auth/register":
            actor = self._auth_user()  # ak je prihlásený admin → pridáva užívateľa
            res = auth.register(payload.get("name"), payload.get("email"), payload.get("password"),
                                by_admin_user_id=(actor["id"] if actor else None))
            if not res.get("ok"):
                return self._send(json.dumps(res, ensure_ascii=False), "application/json", code=400)
            headers = []
            if not actor:  # bootstrap prvého admina → rovno prihlás
                conn = db.get_conn()
                try:
                    headers = [self._session_cookie(auth.create_session(conn, res["user_id"]))]
                finally:
                    conn.close()
            return self._send(json.dumps({"ok": True, "role": res["role"]}), "application/json", extra_headers=headers)
        if path == "/api/auth/logout":
            conn = db.get_conn()
            try:
                auth.delete_session(conn, self._cookie("sid"))
            finally:
                conn.close()
            return self._send(json.dumps({"ok": True}), "application/json",
                              extra_headers=[self._session_cookie(None)])
        # ── od tohto bodu VŠETKO vyžaduje prihlásenie ──
        if not self._auth_user():
            return self._send(json.dumps({"error": "unauthorized"}), "application/json", code=401)
        if routes_v6b.token_forbids(self, path):   # V6 F4: Bearer scope read → len READ akcie; tokeny/účty nikdy cez token
            return
        if routes_v6b.handle_post(self, path, payload):   # V6 F4: /api/tokens*, /api/chat/action, /api/maintenance/*
            return
        if routes_v6.handle_post(self, path, payload):   # V6: /api/pending_retry, /api/proposals_dismiss_old
            return
        if routes_policy.handle_post(self, path, payload):   # V6 F1: /api/policy/set|delete|mode|simulate|confirm|reject
            return
        if routes_roles.handle_post(self, path, payload):   # V6 F2: /api/roles/save|delete|assign, /api/notify_rules
            return
        if routes_ai_motor.handle_post(self, path, payload): return
        if routes_portal.handle_post(self, path, payload): return   # Portál (18. 11. 2026): výber úvodnej stránky
        if routes_i18n.handle_post(self, path, payload): return   # jazyk účtu (22. 11. 2026)
        if routes_dokumenty.handle_post(self, path, payload): return   # Dokumenty (18. 11. 2026): pridaj, poznamka, uprav
        if routes_projekty.handle_post(self, path, payload): return   # Projekty (19. 11. 2026): pridaj, uprav, archivuj, obnov (len správca)
        if routes_centrala.handle_post(self, path, payload): return   # krok 2 centrály (18. 11. 2026): zrušenie čakajúceho znamenia (správca)
        if routes_stroj.handle_post(self, path, payload): return   # Hardvér a systém (19. 11. 2026): „Skenovať teraz“ (len správca)
        if routes_users.handle_post(self, path, payload):   # F22: /api/admin/users/delete (admin)
            return
        if routes_cases.handle_post(self, path, payload):   # V6 F3: /api/case/follow|unfollow|level|owner_role|note
            return
        if routes_msg.handle_post(self, path, payload):   # V6 F8: /api/msg/thread|send|read|close
            return
        if routes_sent.handle_post(self, path, payload):  # Odoslaná pošta: /api/sent/sync (len čítanie IMAP Sent)
            return
        from src.api import routes_bulk   # F2 (5. 11. 2026): /api/batch (všetky akcie + Späť), /api/audit/revert, bulk prípady/úlohy/drafty
        if routes_bulk.handle_post(self, path, payload): return
        from src.api import routes_groups   # F3 (5. 11. 2026): /api/groups (create/update/hide/merge), /preview, /detect
        if routes_groups.handle_post(self, path, payload): return
        from src.api import routes_reports   # F1 ranný súhrn (6. 11. 2026): POST /api/reports/send (len admin)
        if routes_reports.handle_post(self, path, payload): return
        from src.modules import actions_done   # F1 (5. 11. 2026): ✔ Hotovo — done|undone v /api/action a /api/batch, DB-only (bez IMAP)
        if actions_done.handle_post(self, path, payload): return
        if path == "/api/action":
            from src.modules import actions
            atype = payload.get("type")
            try:
                rid = int(payload.get("id"))
            except (TypeError, ValueError):
                return self._send(json.dumps({"ok": False, "error": Tx("zlé id")}), "application/json", code=400)
            # ownership: akcia len na vlastnej správe
            uid = self._auth_user()["id"]
            conn = db.get_conn()
            try:
                owns = conn.execute("SELECT 1 FROM emails WHERE rowid=? AND user_id=?",
                                    (rid, uid)).fetchone()
            finally:
                conn.close()
            if not owns:
                return self._send(json.dumps({"ok": False, "error": Tx("správa nenájdená")}), "application/json", code=404)
            kluc = routes_v6b.is_token(self._auth_user())
            try:
                if atype == "mark_read":
                    res = actions.mark_read(rid, uid)
                elif atype == "mark_unread":
                    res = actions.mark_unread(rid, uid)
                elif atype == "archive":
                    res = actions.archive(rid, uid)
                elif atype == "delete":
                    res = actions.delete_mail(rid, uid)
                elif atype == "flag":
                    res = actions.flag(rid, uid)
                elif atype == "unflag":
                    res = actions.unflag(rid, uid)
                elif atype == "create_task":
                    res = actions.create_task(rid, uid, payload.get("title"))
                elif atype == "gen_reply":
                    res = actions.gen_reply(rid, uid)
                elif atype == "send_reply" and kluc:   # O5 (30. 11. 2026): kľúč API → komunikačná poistka a aktér mcp (routes_v6b.odoslanie_klucom)
                    res = routes_v6b.odoslanie_klucom(self._auth_user(), "send_reply", {"rowid": rid, "body": payload.get("body", ""), "subject": payload.get("subject")})
                elif atype == "forward" and kluc:
                    res = routes_v6b.odoslanie_klucom(self._auth_user(), "forward", {"rowid": rid, "to_addr": payload.get("to_addr", ""), "note": payload.get("note", "")})
                elif atype == "send_reply":
                    res = actions.send_reply(rid, uid, payload.get("body", ""), payload.get("subject"), actor="ui")
                elif atype == "forward":
                    res = actions.forward_mail(rid, uid, payload.get("to_addr", ""), payload.get("note", ""), actor="ui")
                elif atype == "gen_event":
                    res = actions.gen_event(rid, uid)
                elif atype in ("verdict_ok", "verdict_wrong"):   # F13 (14. 10. 2026): potvrdenie / vyvrátenie AI verdiktu → vzor
                    from src.modules import triage_examples
                    conn = db.get_conn()
                    try:
                        row = conn.execute("SELECT rowid, * FROM emails WHERE rowid=? AND user_id=?", (rid, uid)).fetchone()
                        res = triage_examples.add(conn, uid, row, correct=(atype == "verdict_ok"), note=payload.get("note"))
                    finally:
                        conn.close()
                elif atype == "create_event":
                    res = actions.create_event(rid, uid, payload.get("summary", ""), payload.get("date", ""),
                                               payload.get("time", ""), payload.get("duration_min", 60),
                                               payload.get("location", ""))
                elif atype == "mail_chat":
                    res = actions.mail_chat(rid, uid, payload.get("question", ""))
                elif atype == "mail_chat_history":
                    res = actions.mail_chat_history(rid, uid)
                else:
                    res = {"ok": False, "error": Tx("neznáma akcia: {atype}", atype=atype)}
            except Exception as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
            if atype in ("send_reply", "forward") and not kluc:   # krok 10a: ručné odoslanie z aplikácie — len zápis do prehľadu poistky (po odoslaní); kľúč API nie je človek
                from src.modules import comm_firewall; comm_firewall.zapis_human_vysledok(uid, "email", res, atype)
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/settings":
            updates, skipped = guards.filter_settings(self._auth_user(), payload.get("updates", {}))  # V6 F5b: globálne kľúče len admin
            if skipped and not updates:
                return self._send(json.dumps({"ok": False, "error": "forbidden", "skipped": skipped}), "application/json", code=403)
            conn = db.get_conn()
            try:
                db.set_settings(conn, updates, self._auth_user()["id"])
                return self._send(json.dumps({"ok": True, "skipped": skipped}), "application/json")
            finally:
                conn.close()
        if path in ("/api/accounts", "/api/accounts/delete", "/api/accounts/test"):
            from src.modules import accounts as accounts_mod
            uid = self._auth_user()["id"]
            if path == "/api/accounts":
                res = accounts_mod.save(uid, payload)
            elif path == "/api/accounts/delete":
                res = accounts_mod.delete(uid, payload.get("id"))
            else:
                res = accounts_mod.test(uid, payload)
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/validate_core":
            from src.modules import sync as sync_mod
            user = self._auth_user()
            if payload.get("core_path") and not guards.is_admin(user):   # A1 (1. 12. 2026): ľubovoľnú cestu na serveri smie skúšať len správca
                return self._send(json.dumps({"valid": False, "error": Tx("len admin")}, ensure_ascii=False), "application/json; charset=utf-8", code=403)
            conn = db.get_conn()
            cp = payload.get("core_path") or db.get_settings(conn, user["id"]).get("sync.core_path", "")
            conn.close()
            return self._send(json.dumps(sync_mod.validate_core(cp), ensure_ascii=False),
                              "application/json; charset=utf-8")
        if path == "/api/case_action":
            from src.modules import cases as cases_mod
            uid = self._auth_user()["id"]
            ctype = payload.get("type")
            if ctype == "watch_mail":  # smart pridanie z e-mailu (freemail→email, inak→doména)
                try:
                    res = cases_mod.watch_from_mail(payload.get("from_addr"), payload.get("domain"), uid)
                except Exception as e:
                    res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
                return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
            if ctype == "action_status":  # rozhodnutie o vyžadovanej akcii (case_actions): accepted|done|rejected|modified(+kind)
                try:
                    res = cases_mod.set_case_action_status(uid, payload.get("action_id"), payload.get("status"),
                                                           note=payload.get("note"), kind=payload.get("kind"))
                except Exception as e:
                    res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
                return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8",
                                  code=200 if res.get("ok") else 400)
            cid = payload.get("id")
            if not cid:
                return self._send(json.dumps({"ok": False, "error": Tx("chýba id")}), "application/json", code=400)
            if ctype == "preskumat":   # F11 (12. 10. 2026): „🔎 Preskúmať" z UI (Prípady, Správy) → signál centrále (auto_watch.py číta cases.preskumat_pending.*)
                from src.modules import audit as _audit
                import time as _time
                conn = db.get_conn()
                try:
                    cidn = str(cid).strip().lower()
                    db.set_settings(conn, {"cases.preskumat_pending." + cidn: str(int(_time.time()))}, uid)
                    _audit.log(conn, uid, "ui", "case_preskumat", cidn, None, ok=True, detail=Txi("signál centrále z obrazovky"))
                    conn.commit()
                finally:
                    conn.close()
                return self._send(json.dumps({"ok": True, "case_id": cidn, "note": Tx("odovzdané asistentovi — odpoveď príde do Telegramu a do Správ")}, ensure_ascii=False), "application/json; charset=utf-8")
            fn = {"watch": cases_mod.watch_case, "unwatch": cases_mod.unwatch_case,
                  "resolve": cases_mod.resolve_case, "reopen": cases_mod.reopen_case,
                  "block": cases_mod.block_domain, "unblock": cases_mod.unblock_domain,
                  "analyze": cases_mod.analyze_case}.get(ctype)
            try:
                res = fn(cid, uid) if fn else {"ok": False, "error": Tx("neznáma akcia: {ctype}", ctype=ctype)}
            except Exception as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/task_action":
            from src.modules import actions
            uid = self._auth_user()["id"]
            ttype = payload.get("type")
            try:
                if ttype == "create":
                    res = actions.create_task_manual(uid, payload.get("title"),
                                                     payload.get("due"), payload.get("notes"))
                elif ttype in ("done", "reopen"):
                    res = actions.set_task_status(payload.get("id"), uid,
                                                  "done" if ttype == "done" else "open")
                elif ttype == "update":
                    res = actions.update_task(payload.get("id"), uid, title=payload.get("title"),
                                              due=payload.get("due"), notes=payload.get("notes"))
                else:
                    res = {"ok": False, "error": Tx("neznáma akcia: {ttype}", ttype=ttype)}
            except Exception as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/event_action":
            from src.modules import actions
            uid = self._auth_user()["id"]
            etype = payload.get("type")
            try:
                if etype == "update":
                    res = actions.update_event(payload.get("id"), uid, summary=payload.get("summary"),
                                               start=payload.get("start"), end=payload.get("end"),
                                               location=payload.get("location"), notes=payload.get("notes"))
                elif etype == "delete":
                    res = actions.delete_event(payload.get("id"), uid)
                else:
                    res = {"ok": False, "error": Tx("neznáma akcia: {etype}", etype=etype)}
            except Exception as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path.startswith("/api/mod/"):
            parts = [p for p in path[len("/api/mod/"):].split("/") if p]
            if len(parts) != 2:
                return self._send(json.dumps({"ok": False, "error": Tx("zlá cesta modulu")}), "application/json", code=404)
            key, action = parts
            from src import mods
            uid = self._auth_user()["id"]
            conn = db.get_conn()
            try:
                if not auth.has_module(conn, uid, key):
                    return self._send(json.dumps({"ok": False, "error": Tx("modul nie je povolený")}),
                                      "application/json", code=403)
                m = mods.get(key)
                if not m or not hasattr(m, "handle"):
                    return self._send(json.dumps({"ok": False, "error": Tx("modul neexistuje")}), "application/json", code=404)
                ctx = {"user_id": uid, "conn": conn, "settings": db.get_settings(conn, uid)}
                try:
                    res = m.handle(action, payload, ctx)
                    conn.commit()
                except Exception as e:
                    res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
            finally:
                conn.close()
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/admin/modules":
            actor = self._auth_user()
            if not actor or actor.get("role") != "admin":
                return self._send(json.dumps({"ok": False, "error": "forbidden"}), "application/json", code=403)
            key = payload.get("key")
            if not key:
                return self._send(json.dumps({"ok": False, "error": Tx("chýba key")}), "application/json", code=400)
            conn = db.get_conn()
            try:
                if "enabled" in payload:
                    conn.execute("UPDATE modules SET enabled=?, updated_at=? WHERE key=?",
                                 (1 if payload["enabled"] else 0, db._now(), key))
                if "config" in payload:
                    cfg = payload["config"]
                    cfg = cfg if isinstance(cfg, str) else json.dumps(cfg, ensure_ascii=False)
                    conn.execute("UPDATE modules SET config=?, updated_at=? WHERE key=?", (cfg, db._now(), key))
                conn.commit()
            finally:
                conn.close()
            return self._send(json.dumps({"ok": True}), "application/json")
        if path == "/api/admin/grants":
            actor = self._auth_user()
            if not actor or actor.get("role") != "admin":
                return self._send(json.dumps({"ok": False, "error": "forbidden"}), "application/json", code=403)
            uid = payload.get("user_id"); key = payload.get("key")
            if not uid or not key:
                return self._send(json.dumps({"ok": False, "error": Tx("chýba user_id alebo key")}), "application/json", code=400)
            granted = 1 if payload.get("granted") else 0
            conn = db.get_conn()
            try:
                conn.execute(
                    """INSERT INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,?,?)
                       ON CONFLICT(user_id, module_key) DO UPDATE SET granted=excluded.granted, granted_at=excluded.granted_at""",
                    (uid, key, granted, db._now()))
                conn.commit()
            finally:
                conn.close()
            return self._send(json.dumps({"ok": True, "granted": bool(granted)}), "application/json")
        if path == "/api/cal_token":
            # Vygeneruje/obnoví per-user token pre verejný .ics feed (Google „Pridať z URL").
            import secrets
            uid = self._auth_user()["id"]
            token = secrets.token_urlsafe(24)
            conn = db.get_conn()
            try:
                db.set_settings(conn, {"cal.ics_token": token}, uid)
            finally:
                conn.close()
            return self._send(json.dumps({"ok": True, "token": token, "url": f"/calendar/{token}.ics"}),
                              "application/json; charset=utf-8")
        if path in ("/api/fetch", "/api/sync"):
            from src.pipeline import run
            if run.status()["running"]:
                return self._send(json.dumps({"ok": False, "error": Tx("beh už prebieha: ") + run.status()["running"]}), "application/json")
            fn = run.run_fetch if path == "/api/fetch" else run.run_sync
            scope = guards.scope_user_id(self._auth_user())   # V6 F5b (T6.2): ne-admin → len vlastné účty
            threading.Thread(target=povod.bez(fn), kwargs={"user_id": scope}, daemon=True).start()   # ďalej koná služba sama – bez značky pôvodu
            return self._send(json.dumps({"ok": True, "started": True}), "application/json")
        if path == "/api/batch_delete":
            from src.pipeline import run
            group = payload.get("group")
            if group not in ("noise", "spam"):
                return self._send(json.dumps({"ok": False, "error": Tx("neznáma skupina")}), "application/json", code=400)
            if run.status()["running"]:
                return self._send(json.dumps({"ok": False, "error": Tx("beh už prebieha: ") + run.status()["running"]}), "application/json")
            uid = self._auth_user()["id"]
            threading.Thread(target=povod.vlakno(run.run_batch_delete), args=(uid, group), daemon=True).start()   # hromadný úkon človeka nesie značku pôvodu
            return self._send(json.dumps({"ok": True, "started": True}), "application/json")
        if path == "/api/batch":
            from src.pipeline import run
            action = payload.get("action")
            ids = payload.get("ids") or []
            if action not in ("mark_read", "archive", "delete"):
                return self._send(json.dumps({"ok": False, "error": Tx("neznáma akcia")}), "application/json", code=400)
            if not isinstance(ids, list) or not ids:
                return self._send(json.dumps({"ok": False, "error": Tx("prázdny zoznam správ", _kontext="sluzba_rozhranie")}), "application/json", code=400)
            if run.status()["running"]:
                return self._send(json.dumps({"ok": False, "error": Tx("beh už prebieha: ") + run.status()["running"]}), "application/json")
            uid = self._auth_user()["id"]
            threading.Thread(target=povod.vlakno(run.run_batch_action), args=(uid, action, ids), daemon=True).start()
            return self._send(json.dumps({"ok": True, "started": True}), "application/json")
        if path == "/api/draft_action":
            from src.modules import actions
            uid = self._auth_user()["id"]
            did = payload.get("id") or ""
            act = payload.get("action") or ""
            if act == "send" and routes_v6b.is_token(self._auth_user()):   # O5 (30. 11. 2026): kľúč API → poistka a aktér mcp, bez zápisu „odoslal človek“
                res = routes_v6b.koncept_klucom(self._auth_user(), did)
            elif act == "send":
                res = actions.send_reply_draft(uid, did)      # jediné odoslanie = user klik v UI
                from src.modules import comm_firewall; comm_firewall.zapis_human_vysledok(uid, "email", res, "draft_send")   # krok 10a: len zápis
            elif act == "dismiss":
                res = actions.dismiss_reply_draft(uid, did)
            elif act == "update":
                res = actions.update_reply_draft(uid, did, payload.get("to_addr"),
                                                 payload.get("subject"), payload.get("body"),
                                                 attach=payload.get("attach") if isinstance(payload.get("attach"), list) else None)
            else:
                res = {"ok": False, "error": Tx("neznáma akcia")}
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/proposals_execute":
            from src.pipeline import run
            ids = payload.get("ids") or []
            if not isinstance(ids, list) or not ids:
                return self._send(json.dumps({"ok": False, "error": Tx("prázdny zoznam správ", _kontext="sluzba_rozhranie")}), "application/json", code=400)
            if run.status()["running"]:
                return self._send(json.dumps({"ok": False, "error": Tx("beh už prebieha: ") + run.status()["running"]}), "application/json")
            uid = self._auth_user()["id"]
            threading.Thread(target=povod.vlakno(run.run_batch_proposals), args=(uid, ids), daemon=True).start()
            return self._send(json.dumps({"ok": True, "started": True}), "application/json")
        if path == "/api/batch_approve":
            from src.pipeline import run
            if run.status()["running"]:
                return self._send(json.dumps({"ok": False, "error": Tx("beh už prebieha: ") + run.status()["running"]}), "application/json")
            uid = self._auth_user()["id"]
            threading.Thread(target=povod.vlakno(run.run_batch_approve), args=(uid,), daemon=True).start()
            return self._send(json.dumps({"ok": True, "started": True}), "application/json")
        if path == "/api/empty_trash":
            from src.pipeline import run
            if run.status()["running"]:
                return self._send(json.dumps({"ok": False, "error": Tx("beh už prebieha: ") + run.status()["running"]}), "application/json")
            uid = self._auth_user()["id"]
            threading.Thread(target=povod.vlakno(run.run_empty_trash), args=(uid,), daemon=True).start()
            return self._send(json.dumps({"ok": True, "started": True}), "application/json")
        if path == "/api/chat":
            from src.ai import orchestrator
            uid = self._auth_user()["id"]
            res = orchestrator.chat_turn(uid, payload.get("thread_id"), payload.get("question", ""))
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/chat/confirm":
            from src.ai import orchestrator
            uid = self._auth_user()["id"]
            akter = routes_v6b.actor_of(self._auth_user())
            # 26. 11. 2026: zápis potvrdený slovom „potvrdzujem“ v hovore s hlasovou asistentkou (hlasová služba volá túto cestu s reláciou
            # používateľa) nesie v audite aktéra „hlas“; platí len pre prihlásenú reláciu, nie pre prístup tokenom
            z_hovoru = akter == "chat" and payload.get("actor") == "hlas"
            res = orchestrator.confirm_action(uid, payload.get("token", ""), actor="hlas" if z_hovoru else akter)
            if z_hovoru:   # každé potvrdenie hlasom má vlastný riadok auditu – aj pri akcii, ktorá aktéra do auditu nezapisuje
                try:
                    from src.modules import audit
                    conn = db.get_conn()
                    try:
                        audit.log(conn, uid, "hlas", "potvrdenie_hlasom", res.get("action") or "", ok=bool(res.get("ok")), commit=True)
                    finally:
                        conn.close()
                except Exception as e:   # noqa: BLE001 – akcia už prebehla; chyba auditu jej výsledok nemení
                    print(f"⚠️ audit potvrdenia hlasom: {type(e).__name__}: {e}", flush=True)
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/chat/delete_thread":   # server nemá do_DELETE → mazanie vlákna cez POST
            from src.ai import orchestrator
            uid = self._auth_user()["id"]
            res = orchestrator.delete_thread(uid, payload.get("thread_id", ""))
            return self._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        return self._send(json.dumps({"error": "not found"}), "application/json", code=404)

    def log_message(self, fmt, *args):
        pass  # tichý server (žiadny spam do konzoly)


def _scheduler():
    """In-app scheduler — automatické intervaly zo settings (rovnaký Linux/Mac).
    Číta auto.fetch_interval_min / auto.sync_interval_min každých 30 s.
    V6 F0.2: každých PENDING_RETRY_SEC spracuje pending_writes (IMAP zápisy na opakovanie)."""
    import time
    from src.pipeline import run
    from src.modules import pending, maintenance, reports, denne_kontroly
    last_fetch = last_sync = last_retry = time.time()  # prvý auto-beh až po uplynutí intervalu
    last_purge = 0                                     # V6 F5b: neplatné sessions — prvý tick, potom 1× denne
    while True:
        time.sleep(30)
        try:
            routes_msg.scheduler_tick()               # V6 F8: mail „nová správa“ po msg.mail_unread_min (vlastné časovanie 5 min)
            case_auto.scheduler_tick()                # V6 F9 (5. 10. 2026): auto prípad — fallback 60 min bez automatickej odpovede
            if time.time() - last_purge >= 86400:
                last_purge = time.time()
                conn = db.get_conn()
                try:
                    n = auth.purge_expired(conn)
                finally:
                    conn.close()
                if n:
                    print(f"⏱ sessions purge: {n}")
            if time.time() - last_retry >= PENDING_RETRY_SEC:
                last_retry = time.time()
                st = pending.retry_all()
                if st["processed"]:
                    print(f"⏱ pending retry: {st}")
            conn = db.get_conn()
            s = db.get_settings(conn)
            conn.close()
            fi = int(s.get("auto.fetch_interval_min", "0") or 0)
            si = int(s.get("auto.sync_interval_min", "0") or 0)
            now = time.time()
            if fi > 0 and now - last_fetch >= fi * 60:
                print("⏱ auto-fetch")
                run.run_fetch(); last_fetch = time.time()
            if si > 0 and now - last_sync >= si * 60:
                print("⏱ auto-sync")
                run.run_sync(); last_sync = time.time()
            maintenance.quota_tick(now)               # V6 F4: kvóta schránky 1× denne (mailbox_maintenance.enabled=1), loguje sám
            reports.daily_tick(now)                   # F1 ranný súhrn (6. 11. 2026): 1× denne po report.time, len report.enabled=1, dedup report.last_day
            denne_kontroly.tick(now)                  # A3 denné kontroly (9. 11. 2026): kontroly.rano/poobede → TG s tlačidlami, dedup kontroly.last_*_day, vlastný try/except (B11)
        except Exception as e:
            print(f"scheduler err: {type(e).__name__}: {e}")


# 22. 11. 2026 (nález 5 čistej inštalácie 0.18.3): veta pri štarte nesmie radiť proti návodu (INSTALL.md C11 – adresu služby nemeniť)
# krok 4a (22. 11. 2026): veta sa vypisuje raz pri štarte do terminálu → jazyk inštalácie už pri načítaní modulu (riadok s print stráži test nálezov čistej inštalácie)
VETA_LEN_TENTO_POCITAC = (Txi("(len tento počítač – služba počúva na 127.0.0.1; prístup odinakiaľ len cez verejné meno s certifikátom "
                          "na webovom serveri pred službou, adresu služby nemeň)"))
# nález N8 čistej anglickej inštalácie 0.18.6: ostatné štartové riadky tiež v jazyku inštalácie (Txi pri výpise; text v print register neberie – preto konštanty)
STARTOVE_RIADKY = {"bezi": Tx_("▸ V6 server beží na http://{host}:{port}/  (DB: {db})"), "lan": Tx_("LAN prístup: "),
                   "lan_adresa": Tx_("http://<adresa tohto počítača>:{port}/"), "koniec": Tx_("Ctrl+C na ukončenie."),
                   # nález R4 opakovanej skúšky 0.18.7: aj ostatné riadky pri štarte služby
                   "log_rotovany": Tx_("▸ logs/server.log rotovaný → server.log.1"), "migracia": Tx_("▸ komunikácia K0 migrácia: {vysledok}"),
                   "migracia_preskocena": Tx_("▸ komunikácia: migrácia preskočená (osoby: {pocet})"),
                   "relacie": Tx_("▸ relácie: odtlačky zapnuté (pri štarte prevedené: {pocet})"),
                   "relacie_chyba": Tx_("⚠️ relácie – prevod na odtlačky: {chyba}"),
                   "skusobny": Tx_("▸ skúšobný režim (V6_TEST_PORT): plánovač, Telegram príkazy ani kanál osobného bota sa nespúšťajú")}


def main():
    settings = db.load_settings()
    srv = settings.get("server", {})
    host = srv.get("host", "127.0.0.1")
    port = int(srv.get("port", 8770))
    test_port = os.environ.get("V6_TEST_PORT")   # 17. 11. 2026: skúšobný server testov – vlastný port, len tento počítač, bez plánovača a kanálov
    if test_port:
        if not os.environ.get("V6_DB_PATH"):
            raise SystemExit(Tx("V6_TEST_PORT vyžaduje V6_DB_PATH (dočasná databáza testu) – nad ostrou databázou sa skúšobný server nespúšťa"))
        host, port = "127.0.0.1", int(test_port)
    import sys
    for stream in (sys.stdout, sys.stderr):   # systemd append: → riadkovo bufrovaný log (inak sa print stratí do reštartu)
        try:
            stream.reconfigure(line_buffering=True)
        except (AttributeError, ValueError):
            pass
    from src.modules import audit
    R = STARTOVE_RIADKY   # štartové riadky do terminálu / server.log v jazyku inštalácie (nález N8, R4)
    if not test_port and audit.rotate_server_log():          # V6 F0.4: logs/server.log > 5 MB → .1
        print(Txi(R["log_rotovany"]))
    db.init_db()
    try:   # K0 KOMUNIKÁCIA (12. 11. 2026): idempotentná migrácia users/cases.auto/case_parties/accounts → osoby (nič nemaže; src/modules/komunikacia_migracia.py)
        from src.modules import komunikacia_migracia
        _c = db.get_conn()
        try:   # v3.1 (16. 11. 2026, plán v3.1 Z8): migrácia len raz — nad prázdnou tabuľkou osôb (pri každom štarte znovu zapínala osoby.auto)
            _n_osob = int(_c.execute("SELECT COUNT(*) FROM osoby").fetchone()[0])
        finally:
            _c.close()
        if _n_osob == 0:
            print(Txi(R["migracia"], vysledok=komunikacia_migracia.run_standalone()))
        else:
            print(Txi(R["migracia_preskocena"], pocet=_n_osob))
    except Exception as e:
        print(f"⚠️ komunikacia_migracia: {type(e).__name__}: {e}")
    try:   # krok B (23. 11. 2026): pri zapnutých odtlačkoch relácií sa pri štarte prevedú riadky, ktoré medzitým zapísal proces so starým kódom
        _c = db.get_conn()
        try:
            if auth.odtlacky_zapnute(_c):
                _n = auth.preved_relacie(_c)
                _c.commit()
                print(Txi(R["relacie"], pocet=_n))
        finally:
            _c.close()
    except Exception as e:
        print(Txi(R["relacie_chyba"], chyba=f"{type(e).__name__}: {e}"))
    from src.modules import case_auto as _case_auto
    _case_auto.PREDPRIPRAVA = True   # Komunikácia v2 krok 1b: návrh automatickej odpovede píše služba hneď po signáli (AI motor bez nástrojov)
    if test_port:
        print(Txi(R["skusobny"]))
    else:
        threading.Thread(target=_scheduler, daemon=True).start()
        telegram_in.start_from_settings()      # V6 F4: Telegram príkazy — len ak notify.poll_enabled=1 + vlastný token V6
        from src.modules import tg_kanal; tg_kanal.start_from_settings()   # Komunikácia v2 krok 7: kanál osobného bota — predvolene vypnutý (tg_kanal.enabled)
    httpd = ThreadingHTTPServer((host, port), Handler)
    lan = "0.0.0.0" == host
    print(Txi(R["bezi"], host=host, port=port, db=db.db_path()))
    if lan:
        hint = db.APP_DEFAULTS.get("server.lan_hint") or ""   # P1b: adresa v sieti je údaj inštalácie
        print("  " + Txi(R["lan"]) + (hint.format(port=port) if hint else Txi(R["lan_adresa"], port=port)))
    else:
        print("  " + VETA_LEN_TENTO_POCITAC)
    print("  " + Txi(R["koniec"]))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()
