"""AI motor (17. 11. 2026) – HTTP cesty pre sekciu Nastavenia › AI motor; len správca, len prihlásená session.

  GET  /api/ai_motor            stav (zapnuté, režim len_stav | plny, nainštalovaný, verzia, prihlásený, rozrobené prihlásenie)
  POST /api/ai_motor            {action: login_start | login_code (+code) | login_cancel | logout | test
                                 | platba_nastav (+sposob: prihlasenie | kluc) | kluc_uloz (+hodnota, nahradit) | kluc_odstran}
Režim „len stav“ (beží centrála alebo sa to nedá zistiť): login_start, login_code a logout vracajú kód 409 – program claude sa nespustí.
Kód z prihlásenia sa neukladá a nezapisuje sa do auditu (audit zapisuje len druh akcie a výsledok).
Spôsob platby (19. 11. 2026): stav nesie pole `platba`; kľúč API sa v odpovedi nikdy nevracia a do auditu ide len druh úkonu,
výsledok a krátky údaj bez kľúča (zmena spôsobu: stará → nová). Pri vypnutej obrazovke (len zobrazenie) úkony platby vracajú 409.
"""
import json

from src.store import db
from src.modules import ai_motor, users_admin
from src.i18n import Tx

AKCIE = ("login_start", "login_code", "login_cancel", "logout", "test", "platba_nastav", "kluc_uloz", "kluc_odstran")


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def handle_get(h, path):
    if path != "/api/ai_motor":
        return False
    if not users_admin._is_admin(h._auth_user()):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    return _json(h, ai_motor.status())


def handle_post(h, path, payload):
    if path != "/api/ai_motor":
        return False
    actor = h._auth_user()
    if not users_admin._is_admin(actor):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    act = str((payload or {}).get("action") or "")
    if act not in AKCIE:
        return _json(h, {"ok": False, "error": Tx("neznáma akcia")}, 400)
    p = payload or {}
    if act == "login_code":
        res = ai_motor.login_code(p.get("code"))
    elif act == "platba_nastav":
        res = ai_motor.platba_nastav(p.get("sposob"))
    elif act == "kluc_uloz":
        res = ai_motor.kluc_uloz(p.get("hodnota"), p.get("nahradit"))
    else:
        res = getattr(ai_motor, act)()
    detail = str(res.pop("audit", "") or "")           # krátky údaj bez tajomstiev (nikdy hodnota z poľa)
    try:
        from src.modules import audit
        conn = db.get_conn()
        try:
            audit.log(conn, actor["id"], "http", "ai_motor_" + act, None, None, ok=bool(res.get("ok")), detail=detail, commit=True)
        finally:
            conn.close()
    except Exception:
        pass
    return _json(h, res, int(res.pop("http", 200)))
