"""V6 F4 HTTP routy — API tokeny, priame akcie orchestrátora (MCP/CLI), údržba schránky + Bearer auth pomocníci pre app.py.

handle_get/handle_post vracajú True ak cestu obslúžili; volajú sa AŽ PO overení prihlásenia (cookie alebo Bearer).
  GET  /api/tokens                       zoznam tokenov usera (len cookie session)
  POST /api/tokens {label, scopes[]}     vytvorí token → plaintext RAZ (len cookie session)
  POST /api/tokens/revoke {id}           odvolá (prefix hashu ≥ 12 znakov)
  GET  /api/chat/actions                 register nástrojov (name, kind, inputSchema) — MCP tools/list
  POST /api/chat/action {name, args}     READ vykoná hneď; WRITE → návrh {token,label} (confirm cez /api/chat/confirm)
  GET  /api/maintenance/report?account_id=
  POST /api/maintenance/cleanup {account_id, dry_run=true, max_age_days?, confirm?}  ostré len admin + confirm:true (inak návrh/confirm)
  GET/POST /api/maintenance/config       {account_id, enabled, max_age_days, quota_warn_mb}
Bearer (api_tokens): scope read → GET + POST /api/chat/action s READ akciami; write → aj návrhy + /api/chat/confirm a ostatné POST.
Správa tokenov nikdy cez token. actor v audite: mcp (token) | ui / chat (session).
"""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import api_tokens, audit, maintenance
from src.ai import orchestrator_v6 as v6
from src.i18n import Tx

TOKEN_READ_POST = ("/api/chat/action",)          # POST cesty povolené s read scope (WRITE akciu vnútri odmietne 403)
TOKEN_TELEGRAM_POST = ("/api/chat/action", "/api/chat/confirm")   # F10 (12. 10. 2026): scope telegram = len tg_* WRITE akcie + ich confirm
TELEGRAM_ACTIONS = ("tg_in", "tg_outbox_ack", "tg_record_sent")   # F12 (12. 10. 2026): + archív odpovede mosta v režime local
TOKEN_NEVER = ("/api/tokens", "/api/tokens/revoke", "/api/auth/register", "/api/settings", "/api/accounts",
               "/api/accounts/delete", "/api/admin/modules", "/api/admin/grants",
               "/api/admin/users", "/api/admin/users/delete", "/api/ai_motor", "/api/centrala")   # F22 (8. 11. 2026): správa používateľov len zo session


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


# ── Bearer auth (volané z app.py Handler._auth_user / do_POST) ───────────────
def bearer_user(token):
    """Authorization: Bearer → dict ako auth.get_session_user + via='token', scopes; None = neplatný/odvolaný."""
    conn = db.get_conn()
    try:
        v = api_tokens.verify(conn, token)
        if not v:
            return None
        uid, scopes = v
        r = conn.execute("SELECT id, name, email, role FROM users WHERE id=?", (uid,)).fetchone()
        return {"id": r["id"], "name": r["name"], "email": r["email"], "role": r["role"], "via": "token", "scopes": scopes} if r else None
    finally:
        conn.close()


def is_token(user):
    return bool(user) and user.get("via") == "token"


def actor_of(user):
    return "mcp" if is_token(user) else "chat"


def token_forbids(h, path):
    """POST cez token: správa tokenov/účtov nikdy; read scope len TOKEN_READ_POST. True = 403 už odoslané."""
    u = h._auth_user()
    if not is_token(u):
        return False
    if path in TOKEN_NEVER:
        return _json(h, {"ok": False, "error": Tx("táto operácia je povolená len prihlásenej session (nie API tokenu)")}, 403)
    sc = u.get("scopes") or []
    if "telegram" in sc and "write" not in sc and path in TOKEN_TELEGRAM_POST:   # F10: most smie action (tg_*) + confirm
        return False
    if "write" not in sc and path not in TOKEN_READ_POST:
        return _json(h, {"ok": False, "error": Tx("token má len scope read — POST vyžaduje scope write")}, 403)
    return False


# ── GET ──────────────────────────────────────────────────────────────────────
def handle_get(h, path):
    user = h._auth_user()
    uid = user["id"]
    if path == "/api/tokens":
        if is_token(user):
            return _json(h, {"ok": False, "error": Tx("zoznam tokenov len cez prihlásenú session")}, 403)
        conn = db.get_conn()
        try:
            return _json(h, {"ok": True, "items": api_tokens.list_for_user(conn, uid), "scopes": list(api_tokens.SCOPES)})
        finally:
            conn.close()
    if path == "/api/chat/actions":
        return _json(h, {"ok": True, "items": v6.registry()})
    if path == "/api/maintenance/report":
        acc = (parse_qs(urlparse(h.path).query).get("account_id") or [""])[0].strip()
        if not acc:
            return _json(h, {"ok": False, "error": Tx("chýba account_id")}, 400)
        conn = db.get_conn()
        try:
            rep = maintenance.report(conn, uid, acc)
        finally:
            conn.close()
        return _json(h, rep, 200 if rep.get("ok") else 400)
    if path == "/api/maintenance/config":
        conn = db.get_conn()
        try:
            return _json(h, {"ok": True, "items": maintenance.list_config(conn, uid)})
        finally:
            conn.close()
    return False


# ── POST ─────────────────────────────────────────────────────────────────────
def handle_post(h, path, payload):
    user = h._auth_user()
    uid = user["id"]
    payload = payload or {}
    if path == "/api/tokens":
        conn = db.get_conn()
        try:
            try:
                t = api_tokens.create(conn, uid, payload.get("label"), payload.get("scopes") or ["read"])
            except ValueError as e:
                return _json(h, {"ok": False, "error": str(e)}, 400)
            audit.log(conn, uid, "ui", "token_create", t["token_hash"][:12], None, ok=True,
                      detail=f"label={t['label']} scopes={','.join(t['scopes'])}")
            conn.commit()
            return _json(h, {"ok": True, "token": t["token"], "id": t["token_hash"][:12], "label": t["label"],
                             "scopes": t["scopes"], "note": Tx("token sa zobrazuje len raz")})
        finally:
            conn.close()
    if path == "/api/tokens/revoke":
        conn = db.get_conn()
        try:
            ok = api_tokens.revoke(conn, uid, payload.get("id") or payload.get("token_hash"))
            audit.log(conn, uid, "ui", "token_revoke", str(payload.get("id") or "")[:12], None, ok=ok)
            conn.commit()
            return _json(h, {"ok": ok, **({} if ok else {"error": Tx("token nenájdený alebo už odvolaný")})}, 200 if ok else 404)
        finally:
            conn.close()
    if path == "/api/chat/action":
        name = str(payload.get("name") or "").strip()
        args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
        conn = db.get_conn()
        try:
            spec = __import__("src.ai.orchestrator", fromlist=["ALLOWED_ACTIONS"]).ALLOWED_ACTIONS.get(name)
            if spec and spec["kind"] == "write" and is_token(user) and "write" not in (user.get("scopes") or []):
                if not ("telegram" in (user.get("scopes") or []) and name in TELEGRAM_ACTIONS):   # F10: most len tg_in / tg_outbox_ack
                    return _json(h, {"ok": False, "error": Tx("WRITE akcia vyžaduje token so scope write")}, 403)
            res = v6.run_action(conn, uid, name, args, actor=actor_of(user))
        finally:
            conn.close()
        return _json(h, res, 200 if res.get("ok") else 400)
    if path == "/api/maintenance/cleanup":
        acc = str(payload.get("account_id") or "").strip()
        dry = payload.get("dry_run", True)
        dry = dry if isinstance(dry, bool) else str(dry).strip().lower() not in ("0", "false", "no", "nie")
        if not acc:
            return _json(h, {"ok": False, "error": Tx("chýba account_id")}, 400)
        if not dry and not (payload.get("confirm") is True and user.get("role") == "admin"):
            return _json(h, {"ok": False, "error": Tx("ostré čistenie len cez návrh + /api/chat/confirm (mailbox_cleanup) "
                                                   "alebo explicitné confirm:true ako admin")}, 403)
        conn = db.get_conn()
        try:
            res = maintenance.cleanup(conn, uid, acc, dry_run=dry, max_age_days=payload.get("max_age_days"),
                                      actor="mcp" if is_token(user) else "ui")
        finally:
            conn.close()
        return _json(h, res, 200 if res.get("ok") else 400)
    if path == "/api/maintenance/config":
        acc = str(payload.get("account_id") or "").strip()
        conn = db.get_conn()
        try:
            try:
                row = maintenance.set_config(conn, uid, acc, enabled=payload.get("enabled"),
                                             max_age_days=payload.get("max_age_days"), quota_warn_mb=payload.get("quota_warn_mb"))
            except (ValueError, TypeError) as e:
                conn.rollback()
                return _json(h, {"ok": False, "error": str(e)}, 400)
            audit.log(conn, uid, "mcp" if is_token(user) else "ui", "maintenance_config", acc, acc, ok=True,
                      detail=f"enabled={row['enabled']} days={row['max_age_days']} quota={row['quota_warn_mb']}")
            conn.commit()
            return _json(h, {"ok": True, "config": row})
        finally:
            conn.close()
    return False
