"""V6 F3 HTTP routy — prípady: followers, úroveň, owner rola, poznámka, udalosti (mimo app.py kvôli limitu 800 riadkov).

handle_get/handle_post vracajú True ak cestu obslúžili; volajú sa AŽ PO overení prihlásenia.
  GET  /api/case/followers?case_id=   owner alebo follower: {followers[], is_follower, level, owner_role_id}
  GET  /api/case/events?case_id=      posledných 20 udalostí prípadu z audit_log (len riadky volajúceho)
  POST /api/case/follow|unfollow      {case_id, user_id?} — sledovateľa pridá a odoberie len vlastník prípadu alebo správca (user_id = koho,
                                      bez neho seba); sledovateľ smie odobrať sám seba. Inak 404 (A8, 1. 12. 2026 – samoprihlásenie zrušené)
  POST /api/case/level                owner: {case_id, level 1|2}
  POST /api/case/owner_role           owner: {case_id, role_id} (prázdne = zrušiť)
  POST /api/case/note                 owner: {case_id, note} → udalosť `note` (owner + followers)
Owner-scoping: cases sú per (user_id, id) — cudzí prípad → 404 (neprezrádza existenciu). Každý zápis → audit.
Existujúci POST /api/case_action (watch/unwatch/resolve/…) ostáva v app.py.
Krok S3 (19. 11. 2026): POST /api/case_action {type: preskumat, id} sa tu obslúži LEN keď je prepínač `auto.preskumat` v polohe služba
(src/modules/preskumat_sluzba.py; inštalácia bez centrály) → {ok, case_id, sluzba: true, sprava}; inak cesta pokračuje do app.py (znamenie centrále).
25. 11. 2026: POST /api/case_action {type: create, value: adresa | @doména | doména, title?} = „＋ Založiť prípad“ (src/modules/cases_create.py);
→ {ok, id, kind, existed, title, mails, sprava}, chyba vstupu 400 {ok: false, error}.
"""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import audit, cases_v6
from src.i18n import Tx

POST_PATHS = ("/api/case/follow", "/api/case/unfollow", "/api/case/level", "/api/case/owner_role", "/api/case/note",
              "/api/case/auto")   # F9 (5. 10. 2026): {case_id, on} — len admin; príznak auto (plans/plan-chat-office-v4.md)


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _case_id(h, payload=None):
    if payload is not None:
        return (str(payload.get("case_id") or payload.get("id") or "")).strip().lower()
    q = parse_qs(urlparse(h.path).query)
    return (q.get("case_id") or [""])[0].strip().lower()


def _meta(conn, uid, cid):
    from src.modules import case_auto
    return {"ok": True, "case_id": cid, **cases_v6.case_meta(conn, uid, cid), "auto": case_auto.is_auto(conn, cid, uid),
            "followers_detail": cases_v6.followers_detail(conn, cid, uid) if db.get_case(conn, cid, uid) else []}


def handle_get(h, path):
    if path not in ("/api/case/followers", "/api/case/events"):
        return False
    uid = h._auth_user()["id"]
    cid = _case_id(h)
    if not cid:
        return _json(h, {"ok": False, "error": Tx("chýba case_id")}, 400)
    conn = db.get_conn()
    try:
        if not cases_v6.can_view(conn, uid, cid):
            return _json(h, {"ok": False, "error": Tx("prípad nenájdený")}, 404)
        if path == "/api/case/followers":
            return _json(h, _meta(conn, uid, cid))
        return _json(h, {"ok": True, "case_id": cid, "items": cases_v6.events(conn, uid, cid)})
    finally:
        conn.close()


def handle_post(h, path, payload):
    if path == "/api/case_action" and isinstance(payload, dict) and payload.get("type") == "preskumat" and payload.get("id"):
        from src.modules import preskumat_sluzba   # krok S3: návrh pripraví služba; None = rieši centrála (doterajšia cesta v app.py)
        res = preskumat_sluzba.stlacene(h._auth_user()["id"], payload["id"])
        return _json(h, res) if res else False
    if path == "/api/case_action" and isinstance(payload, dict) and payload.get("type") == "create":
        from src.modules import cases_create   # 25. 11. 2026: „＋ Založiť prípad“ – adresa alebo doména aj bez prijatej správy
        res = cases_create.zaloz(h._auth_user()["id"], payload.get("value"), payload.get("title"), actor="ui")
        return _json(h, res, 200 if res.get("ok") else 400)
    if path not in POST_PATHS:
        return False
    uid = h._auth_user()["id"]
    payload = payload or {}
    cid = _case_id(h, payload)
    if not cid:
        return _json(h, {"ok": False, "error": Tx("chýba case_id")}, 400)
    op = path[len("/api/case/"):]
    conn = db.get_conn()
    try:
        if op in ("follow", "unfollow"):
            # A8 (1. 12. 2026): sledovateľ dostáva udalosti prípadu (zhrnutia novej pošty, poznámky) → pridať ho smie len vlastník prípadu
            # alebo správca; predtým sa k cudziemu prípadu prihlásil ktokoľvek sám. Odobrať seba smie sledovateľ vždy.
            vlastnik = db.get_case(conn, cid, uid) is not None
            spravca = (h._auth_user().get("role") or "") == "admin" and cases_v6.case_exists(conn, cid)
            try:
                koho = int(payload.get("user_id") or uid)
            except (TypeError, ValueError):
                return _json(h, {"ok": False, "error": Tx("používateľ nenájdený")}, 400)
            sam_seba_von = op == "unfollow" and koho == int(uid) and cases_v6.is_follower(conn, cid, uid)
            if not (vlastnik or spravca or sam_seba_von):
                return _json(h, {"ok": False, "error": Tx("prípad nenájdený")}, 404)
            if op == "follow" and not conn.execute("SELECT 1 FROM users WHERE id=?", (koho,)).fetchone():
                return _json(h, {"ok": False, "error": Tx("používateľ nenájdený")}, 400)
            # vlastník, ku ktorému sa sledovateľ viaže: volajúci vlastník; správca bez vlastného prípadu = payload.owner_user_id alebo prvý vlastník
            ciho = uid if vlastnik else None
            if not vlastnik and spravca:
                try:
                    ciho = int(payload.get("owner_user_id") or 0) or None
                except (TypeError, ValueError):
                    ciho = None
                if ciho is None or db.get_case(conn, cid, ciho) is None:
                    r = conn.execute("SELECT user_id FROM cases WHERE id=? AND watched=1 ORDER BY user_id LIMIT 1", (cid,)).fetchone()
                    ciho = int(r["user_id"]) if r else None
            changed = cases_v6.follow(conn, cid, koho, ciho) if op == "follow" else cases_v6.unfollow(conn, cid, koho, None if sam_seba_von else ciho)
            audit.log(conn, uid, "ui", f"case_{op}", cid, None, ok=True, detail=f"changed={int(changed)} user={koho}")
            if koho != int(uid) and changed:   # dotknutý používateľ to vidí vo svojich udalostiach prípadu
                audit.log(conn, koho, "ui", f"case_{op}", cid, None, ok=True, detail=f"by={uid}")
            conn.commit()
            return _json(h, {**_meta(conn, uid, cid), "changed": changed})
        # owner-only
        if db.get_case(conn, cid, uid) is None:
            return _json(h, {"ok": False, "error": Tx("prípad nenájdený")}, 404)
        if op == "auto":   # F9: len admin
            from src.modules import case_auto
            if (h._auth_user().get("role") or "") != "admin":
                return _json(h, {"ok": False, "error": Tx("len admin")}, 403)
            try:
                case_auto.set_auto(conn, uid, cid, bool(payload.get("on")), actor="ui")
            except ValueError as e:
                conn.rollback()
                return _json(h, {"ok": False, "error": str(e)}, 400)
            conn.commit()
            return _json(h, _meta(conn, uid, cid))
        try:
            if op == "level":
                row = cases_v6.set_level(conn, uid, cid, payload.get("level"))
                detail = f"level={row['level']}"
            elif op == "owner_role":
                row = cases_v6.set_owner_role(conn, uid, cid, payload.get("role_id"))
                detail = f"owner_role={row['owner_role_id'] or '-'}"
            else:
                row = cases_v6.set_note(conn, uid, cid, payload.get("note"))
                detail = f"note_len={len(row['notes'] or '')}"
        except ValueError as e:
            conn.rollback()
            return _json(h, {"ok": False, "error": str(e)}, 400)
        audit.log(conn, uid, "ui", f"case_{op}", cid, None, ok=True, detail=detail)
        conn.commit()
        return _json(h, {**_meta(conn, uid, cid), "notes": row["notes"]})
    finally:
        conn.close()
