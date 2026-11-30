"""V6 F1 HTTP routy — sender policy (mimo app.py kvôli limitu 800 riadkov).

handle_get/handle_post vracajú True ak cestu obslúžili; volajú sa AŽ PO overení prihlásenia.
Owner-scoping: všetko cez h._auth_user()["id"]; scope 'all' smie zapisovať len admin.
Každý zápis → audit (actor "ui").
"""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import audit, policy, policy_metrics
from src.i18n import Tx, Txi, Tx_

SIMULATE_DEFAULT = 50
# Dôvod pravidla ukladaný z obrazovky (krok 7 angličtiny, 23. 11. 2026): obrazovka posiela KÓD dôvodu (reason_kod), text sa ukladá v jazyku
# inštalácie – nie v jazyku toho, kto klikol. Slovenské znenie je to isté, aké predtým posielala obrazovka; staré uložené texty ostávajú.
DOVOD_KOD = {"bulk": Tx_("hromadne z výberu"), "group": Tx_("zo skupiny „{nazov}\"")}


def _dovod(payload):
    """Dôvod pravidla: kód z obrazovky → text v jazyku inštalácie; inak voľný text `reason` ako doteraz."""
    kod = payload.get("reason_kod")
    if isinstance(kod, str) and kod in DOVOD_KOD:
        return Txi(DOVOD_KOD[kod], nazov=str(payload.get("reason_nazov") or ""))
    return payload.get("reason")

SIMULATE_MAX = 500


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)


def _snapshot(conn, uid):
    roles = policy.user_roles(conn, uid)
    return {"ok": True, "items": policy.list_policies(conn, uid, roles), "modes": policy.get_modes(conn, uid),
            "metrics": policy_metrics.all_metrics(conn, uid), "proposals": policy.list_proposals(conn, uid),
            "roles": list(roles), "verdicts": list(policy.VERDICTS), "mode_options": list(policy.MODES)}


def handle_get(h, path):
    from src.api import routes_navrhy   # návrhy automatiky (19. 11. 2026): GET /api/navrhy – spojený zoznam, len čítanie
    if routes_navrhy.handle_get(h, path): return True
    uid = h._auth_user()["id"]
    if path == "/api/policy":
        conn = db.get_conn()
        try:
            _json(h, _snapshot(conn, uid))
        finally:
            conn.close()
        return True
    if path == "/api/policy/metrics":
        q = parse_qs(urlparse(h.path).query)
        try:
            days = max(1, min(365, int(q.get("days", [str(policy_metrics.DEFAULT_DAYS)])[0])))
        except ValueError:
            days = policy_metrics.DEFAULT_DAYS
        conn = db.get_conn()
        try:
            _json(h, {"ok": True, "days": days, "metrics": policy_metrics.all_metrics(conn, uid, days)})
        finally:
            conn.close()
        return True
    return False


def _scope_for(user, payload):
    scope = (payload.get("scope") or "me").strip()
    if scope != "me" and user.get("role") != "admin":
        return None, Tx("scope iný než 'me' môže nastaviť len admin")
    if not (scope == "me" or scope == "all" or scope.startswith("role:")):
        return None, Tx("neplatný scope")
    return scope, None


def handle_post(h, path, payload):
    if not path.startswith("/api/policy/"):
        return False
    user = h._auth_user()
    uid = user["id"]
    op = path[len("/api/policy/"):]
    conn = db.get_conn()
    try:
        if op == "set":
            scope, err = _scope_for(user, payload)
            if err:
                return _json(h, {"ok": False, "error": err}, 403) or True
            try:
                row = policy.set_policy(conn, uid, payload.get("key"), payload.get("verdict"), source="user",
                                        scope=scope, force=bool(payload.get("force")), reason=_dovod(payload))
            except ValueError as e:
                return _json(h, {"ok": False, "error": str(e)}, 400) or True
            audit.log(conn, uid, "ui", "policy_set", row["key"], None, ok=True,
                      detail=f"verdict={row['verdict']} scope={scope} force={row['force']}")
            conn.commit()
            _json(h, {"ok": True, "policy": row})
            return True
        if op == "delete":
            scope, err = _scope_for(user, payload)
            if err:
                return _json(h, {"ok": False, "error": err}, 403) or True
            try:
                key = policy.norm_key(payload.get("key"))
            except ValueError as e:
                return _json(h, {"ok": False, "error": str(e)}, 400) or True
            n = policy.delete_policy(conn, uid, key, scope)
            audit.log(conn, uid, "ui", "policy_delete", key, None, ok=bool(n), detail=f"scope={scope} deleted={n}")
            conn.commit()
            _json(h, {"ok": True, "deleted": n})
            return True
        if op == "mode":
            verdict, mode = payload.get("verdict"), payload.get("mode")
            if verdict not in policy.GATED_VERDICTS or mode not in policy.MODES:
                return _json(h, {"ok": False, "error": Tx("neplatný verdikt alebo režim")}, 400) or True
            if mode == "auto":
                m = policy_metrics.agreement(conn, uid, verdict)
                if not m["auto_allowed"]:
                    audit.log(conn, uid, "ui", "policy_mode", verdict, None, ok=False, detail=Txi("auto odmietnuté: {1}", **{"1": m['reason']}))
                    conn.commit()
                    return _json(h, {"ok": False, "error": m["reason"], "metrics": m}, 403) or True
            db.set_settings(conn, {f"policy.mode.{verdict}": mode}, uid)
            audit.log(conn, uid, "ui", "policy_mode", verdict, None, ok=True, detail=f"mode={mode}", commit=True)
            _json(h, {"ok": True, "verdict": verdict, "mode": mode, "modes": policy.get_modes(conn, uid)})
            return True
        if op == "simulate":
            try:
                limit = max(1, min(SIMULATE_MAX, int(payload.get("limit", SIMULATE_DEFAULT))))
            except (TypeError, ValueError):
                limit = SIMULATE_DEFAULT
            items = policy.simulate(conn, uid, limit)      # žiadny zápis, žiadny audit
            _json(h, {"ok": True, "limit": limit, "items": items})
            return True
        if op in ("confirm", "reject"):
            email_id = payload.get("email_id")
            if not email_id:
                return _json(h, {"ok": False, "error": Tx("chýba email_id")}, 400) or True
            res = policy.decide_proposal(conn, uid, email_id, accept=(op == "confirm"),
                                         verdict_override=payload.get("verdict") if op == "confirm" else None)
            audit.log(conn, uid, "ui", f"policy_proposal_{op}", email_id, None, ok=res.get("ok"),
                      detail=(res.get("error") or f"status={res.get('status')}"))
            conn.commit()
            _json(h, res, 200 if res.get("ok") else 404)
            return True
        if op == "sent_refresh":
            acc = db.get_account(conn, payload.get("account_id") or "", user_id=uid)
            if not acc:
                return _json(h, {"ok": False, "error": Tx("účet nenájdený")}, 404) or True
            try:
                res = policy.sent_whitelist_refresh(conn, acc)
            except Exception as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}", "added": 0, "scanned": 0, "folder": None}
            audit.log(conn, uid, "ui", "policy_sent_refresh", acc["id"], acc["id"], ok=res.get("ok"),
                      detail=f"folder={res.get('folder')} scanned={res.get('scanned')} added={res.get('added')} {res.get('error') or ''}".strip())
            conn.commit()
            _json(h, res, 200 if res.get("ok") else 400)
            return True
    finally:
        conn.close()
    return False
