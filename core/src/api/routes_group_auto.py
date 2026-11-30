"""F5a + F5c (5. 11. 2026, plán plans/plan-skupiny-automatika-v1-2026-11-05.md §4) HTTP routy celej skupiny klikom a automatiky skupín —
mimo routes_groups.py (hook 2 + 2 riadky na začiatku handle_get / handle_post, po overení prihlásenia v app.py).

  GET  /api/groups/automation/runs?limit=20          posledné behy (Nastavenia) + dnes (riadok Dnes) + globálny vypínač + notify
  GET  /api/groups/<id>/automation                   pravidlo skupiny (alebo predvoľby) + posledných 5 behov skupiny
  POST /api/groups/<id>/automation {mode, scope, action, action2, action2_after_days, exceptions, policy_verdict?, daily_limit, reset_since?}
                                                     uloženie (validácia, audit group_automation_set); 403 cudzia, 404 neexistuje, 400 vstup
  POST /api/groups/<id>/automation/preview {…polia}  „čo by sa stalo dnes" — nič nezapisuje
  POST /api/groups/<id>/process {action, scope, confirm:true, policy_verdict?}   F5a: celá skupina klikom (server vyberie id)
Nastavenia groups.automation.enabled / groups.auto_notify idú cez existujúci POST /api/settings (data-set v UI).
"""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import groups_auto, groups_process
from src.i18n import Tx


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _group_code(conn, gid):
    exists = conn.execute("SELECT 1 FROM mail_groups WHERE id=?", (str(gid),)).fetchone()
    return ({"ok": False, "error": Tx("skupina je cudzia")}, 403) if exists else ({"ok": False, "error": Tx("skupina nenájdená")}, 404)


def handle_get(h, path):
    parts = path.split("/")          # ['', 'api', 'groups', '<id>', 'automation']
    from src.api import routes_group_suggest   # F5b (5. 11. 2026): GET /api/groups/<id>/suggest (odporúčanie, cache 24 h)
    if routes_group_suggest.handle_get(h, path): return True
    uid = h._auth_user()["id"]
    if path == "/api/groups/automation/runs":
        q = parse_qs(urlparse(h.path).query)
        try:
            limit = max(1, min(200, int(q.get("limit", ["20"])[0])))
        except ValueError:
            limit = 20
        conn = db.get_conn()
        try:
            return _json(h, {"ok": True, "enabled": groups_auto.enabled(conn, uid),
                             "notify": str(db.get_setting(conn, groups_auto.SETTING_NOTIFY, uid) or "0") == "1",
                             "today": groups_auto.today(conn, uid), "runs": groups_auto.recent_runs(conn, uid, limit),
                             "labels": groups_auto.nazvy(groups_auto.LABEL), "skip_labels": groups_auto.nazvy(groups_auto.SKIP_LABEL)})
        finally:
            conn.close()
    if len(parts) == 5 and parts[4] == "automation":
        conn = db.get_conn()
        try:
            from src.modules import groups
            if not groups.get_group(conn, uid, parts[3]):
                body, code = _group_code(conn, parts[3])
                return _json(h, body, code)
            a = groups_auto.get(conn, uid, parts[3]) or groups_auto.defaults(parts[3], uid)
            runs = [r for r in groups_auto.recent_runs(conn, uid, 50) if r["group_id"] == parts[3]][:5]
            return _json(h, {"ok": True, "automation": a, "enabled_global": groups_auto.enabled(conn, uid), "runs": runs,
                             "limits": {"max_per_run": groups_auto.MAX_PER_RUN, "default_daily": groups_auto.DEFAULT_DAILY_LIMIT},
                             "actions": list(groups_auto.ACTIONS), "actions2": list(groups_auto.ACTIONS2), "labels": groups_auto.nazvy(groups_auto.LABEL),
                             "skip_labels": groups_auto.nazvy(groups_auto.SKIP_LABEL)})
        finally:
            conn.close()
    return False


def handle_post(h, path, payload):
    parts = path.split("/")
    from src.api import routes_group_suggest   # F5b (5. 11. 2026): POST /api/groups/<id>/suggest {op: dismiss|accept|refresh}
    if routes_group_suggest.handle_post(h, path, payload): return True
    if not (len(parts) in (5, 6) and parts[4] in ("automation", "process")):
        return False
    uid = h._auth_user()["id"]
    payload = payload or {}
    gid = parts[3]
    if parts[4] == "process" and len(parts) == 5:
        if not payload.get("confirm"):
            return _json(h, {"ok": False, "error": Tx("chýba potvrdenie (confirm)")}, 400)
        res = groups_process.process_group(uid, gid, payload.get("action"), payload.get("scope") or "all", actor="ui",
                                           policy_verdict=payload.get("policy_verdict"))
        return _json(h, res, res.pop("code", 200) if not res.get("ok") else 200)
    if parts[4] != "automation":
        return False
    conn = db.get_conn()
    try:
        if len(parts) == 6 and parts[5] == "preview":
            try:
                res = groups_auto.preview(conn, uid, gid, payload)        # žiadny zápis, žiadny audit
            except ValueError as e:
                return _json(h, {"ok": False, "error": str(e)}, 400)
            if res is None:
                body, code = _group_code(conn, gid)
                return _json(h, body, code)
            return _json(h, {"ok": True, **res})
        if len(parts) == 5:
            try:
                a = groups_auto.set_automation(conn, uid, gid, payload, actor="ui")
            except ValueError as e:
                conn.rollback()
                return _json(h, {"ok": False, "error": str(e)}, 400)
            if a is None:
                body, code = _group_code(conn, gid)
                return _json(h, body, code)
            conn.commit()
            return _json(h, {"ok": True, "automation": a})
        return _json(h, {"ok": False, "error": Tx("neznáma cesta")}, 404)
    finally:
        conn.close()
