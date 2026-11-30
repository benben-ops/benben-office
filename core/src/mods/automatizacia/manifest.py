"""Modul „Automatizácia" (A0, 9. 11. 2026, plán plans/plan-automatizacia-v1-2026-11-09.md §2 bod 5, §3) — dlaždica 🤖 AUTOMATIZÁCIA.

Dáta = register `automations` + evidencia `automation_runs` (src/modules/automatizacia.py). Modul nemá vlastné tabuľky
(schéma je v db_schema_automatizacia, volaná z db.init_db); init_schema len zabezpečí tabuľky lazy.
API: POST /api/mod/automatizacia/<akcia> (app.py – ACL has_module, ctx = {user_id, conn, settings}, commit po handle):
  prehlad          karty: posledný beh, počty 7 dní (behy/chyby), režim, zapnutá, zdroj
  tok {key}        kroky z registra + stav krokov z posledného behu
  historia {key, limit?, len_chyby?}
  pravidla         zoznam mail_rules (A0 = len schéma; engine A2)
  prepnut {key, zapnuta}   len admin (users.role='admin'); audit actor 'ui' action automation_toggle
  obnov_adaptery   načíta behy z existujúcich zdrojov (group_automation_runs, reviews, reports, ekonomika, agenti, logy)
  zoznam           register (voliteľne {zdroj})
  kontroly / kontroly_poslat {kedy} / kontroly_nastav {enabled, rano, poobede}   A3 denné kontroly (len admin pre poslat/nastav)
UI (ui/automatizacia.js) a dlaždica portálu = fáza A1.
"""
from src.modules import audit, automatizacia, automatizacia_logy
from src.store import db
from src.i18n import Tx, Tx_

MANIFEST = {
    "key": "automatizacia",
    "name": Tx_("Automatizácia"),
    "description": Tx_("Register automatizácií (pošta, čas, signály, rutiny, cron, centrála, agenti): tok udalosť → kroky → výsledok, posledný beh, história a chyby."),
    "version": "1",
    "nav": {"ic": "🤖", "label": Tx_("AUTOMATIZÁCIA")},
    "mail_actions": [],
    "default_config": {},
}

ACTOR_UI = "ui"
HIST_MAX = 500


def init_schema(conn):
    automatizacia.ensure(conn)


def _is_admin(conn, uid):
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid),)).fetchone()
    return bool(r and r["role"] == "admin")


def _bool(v):
    return (str(v).strip().lower() in ("1", "true", "ano", "áno", "yes", "on")) if isinstance(v, str) else bool(v)


def handle(action, payload, ctx):
    conn, uid = ctx["conn"], int(ctx.get("user_id") or 1)
    p = payload or {}
    if action == "prehlad":
        return {"ok": True, **automatizacia.prehlad(conn)}
    if action == "zoznam":
        polozky = automatizacia.list_automations(conn, zdroj=(p.get("zdroj") or None))
        for a in polozky:   # R3 (0.18.7): názov zabudovanej rutiny v jazyku prihláseného (vlastný názov správcu ostáva)
            a["nazov"] = automatizacia_logy.nazov(a["key"], a["nazov"])
        return {"ok": True, "polozky": polozky}
    if action == "tok":
        key = str(p.get("key") or "").strip()
        t = automatizacia.tok(conn, key) if key else None
        return {"ok": True, **t} if t else {"ok": False, "error": Tx("neznáma automatizácia: {1}", **{"1": key or '?'})}
    if action == "historia":
        key = str(p.get("key") or "").strip()
        if not automatizacia.get_automation(conn, key):
            return {"ok": False, "error": Tx("neznáma automatizácia: {1}", **{"1": key or '?'})}
        try:
            limit = max(1, min(int(p.get("limit") or 50), HIST_MAX))
        except (TypeError, ValueError):
            limit = 50
        return {"ok": True, "key": key, "behy": automatizacia.historia(conn, key, limit=limit, len_chyby=_bool(p.get("len_chyby")))}
    if action == "pravidla":
        return {"ok": True, "pravidla": automatizacia.list_mail_rules(conn, user_id=uid)}
    if action == "pravidla_test":   # A2 (9. 11. 2026): „Otestovať na posledných N dňoch“ – dry-run bez akcie a bez zápisu behov
        from src.modules import mail_rules
        try:
            dni = max(1, min(int(p.get("dni") or 30), 365))
        except (TypeError, ValueError):
            dni = 30
        return {"ok": True, "dni": dni, "pravidla": mail_rules.dry_run(conn, uid, dni=dni)}
    if action == "prepnut":
        if not _is_admin(conn, uid):
            return {"ok": False, "error": Tx("len admin")}
        key = str(p.get("key") or "").strip()
        if "zapnuta" not in p:
            return {"ok": False, "error": Tx("chýba zapnuta")}
        zap = _bool(p.get("zapnuta"))
        if not automatizacia.prepnut(conn, key, zap):
            return {"ok": False, "error": Tx("neznáma automatizácia: {1}", **{"1": key or '?'})}
        audit.log(conn, uid, ACTOR_UI, "automation_toggle", key, ok=True, detail=f"zapnuta={int(zap)}")
        return {"ok": True, "key": key, "zapnuta": int(zap)}
    if action == "obnov_adaptery":
        return {"ok": True, "adaptery": automatizacia.obnov_adaptery(conn)}
    # A3 (9. 11. 2026): denné kontroly úloh/kalendára – src/modules/denne_kontroly.py; nastavenia sú settings admina (reports.admin_uid), ako plánovač
    if action == "kontroly":   # stav: enabled, časy, posledné behy oboch kľúčov, náhľad textov ráno/poobede pre dnešok (len compose, bez odoslania)
        from src.modules import denne_kontroly, reports
        return {"ok": True, "admin": _is_admin(conn, uid), **denne_kontroly.stav(conn, reports.admin_uid(conn))}
    if action == "kontroly_poslat":   # „Poslať teraz“ {kedy}: skutočné odoslanie + beh, mimo dedup (dnešná plánovaná kontrola sa tým neruší)
        if not _is_admin(conn, uid):
            return {"ok": False, "error": Tx("len admin")}
        from src.modules import denne_kontroly, reports
        kedy = str(p.get("kedy") or "").strip()
        if kedy not in denne_kontroly.KEDY:
            return {"ok": False, "error": Tx("kedy: rano | poobede")}
        res = denne_kontroly.poslat(conn, reports.admin_uid(conn), kedy, actor=ACTOR_UI)
        popis = res["reason"] or (denne_kontroly.vysledok_text(res["pocty"], kedy) if res["pocty"] else "")
        audit.log(conn, uid, ACTOR_UI, "kontroly_poslat", denne_kontroly.KEYS[kedy], ok=bool(res["sent"]), detail=f"status={res['status']} {popis}")
        if not res["sent"]:
            return {"ok": False, "error": res["reason"] or Tx("neodoslané"), **res}
        return {"ok": True, **res}
    if action == "kontroly_nastav":   # {enabled, rano, poobede} – len admin, validácia HH:MM, zápis settings + audit (ako prepnut)
        if not _is_admin(conn, uid):
            return {"ok": False, "error": Tx("len admin")}
        from src.modules import denne_kontroly, reports
        upd = {}
        if "enabled" in p:
            upd[denne_kontroly.SETTING_ENABLED] = "1" if _bool(p.get("enabled")) else "0"
        for kedy in denne_kontroly.KEDY:
            if kedy in p and p.get(kedy) not in (None, ""):
                hm = denne_kontroly.parse_cas(p.get(kedy))
                if hm is None:
                    return {"ok": False, "error": Tx("{kedy}: čas musí byť HH:MM", kedy=kedy)}
                upd[denne_kontroly.SETTING_CAS[kedy]] = denne_kontroly.fmt_cas(hm)
        if not upd:
            return {"ok": False, "error": Tx("nič na uloženie (enabled, rano, poobede)")}
        auid = reports.admin_uid(conn)
        db.set_settings(conn, upd, auid)
        for kedy in denne_kontroly.KEDY:   # spúšťač v registri = aktuálny čas (len ak záznam už existuje; inak vznikne pri prvom ticku)
            if automatizacia.get_automation(conn, denne_kontroly.KEYS[kedy]) is not None:
                denne_kontroly.zaregistruj(conn, auid, kedy)
        audit.log(conn, uid, ACTOR_UI, "kontroly_nastav", "denne-kontroly", ok=True, detail=" ".join(f"{k}={v}" for k, v in upd.items()))
        return {"ok": True, **denne_kontroly.stav(conn, auid)}
    return {"ok": False, "error": Tx("modul automatizacia nemá akciu '{action}'", action=action)}
