"""F2 (5. 11. 2026, plán ux-audit §4 „Navrhnuté odpovede — hromadne" + §6): hromadné zahodenie / odoslanie draftov.

POST /api/draft_action {action:'bulk_dismiss'|'bulk_send', ids:[reply_drafts.id…]}
  bulk_dismiss: status draft → dismissed (len vlastné drafty; cudzie → code 403).
  bulk_send:    sekvenčne existujúca cesta actions.send_reply_draft (idempotentná, len status='draft', SMTP len po
                kliku usera — tu po potvrdení v stránke). Bezpečnostné hranice: max MAX_SEND naraz; draft s
                recipient_changed (iný príjemca než odosielateľ originálu) sa hromadne NEODOŠLE → failed, treba
                jednotlivo v modale. Žiadne nové SMTP volanie — len cyklus nad existujúcim.
Audit draft_<op> detail="bulk n=…".
"""
from src.store import db
from src.modules import audit, comm_firewall
from src.i18n import Tx

MAX_SEND = 20


def _own(conn, user_id, ids):
    qm = ",".join("?" * len(ids))
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT id, user_id, status, recipient_changed FROM reply_drafts WHERE id IN ({qm})", ids)}
    foreign = [i for i in ids if i not in rows or int(rows[i]["user_id"] or 0) != int(user_id)]
    return rows, foreign


def bulk_dismiss(user_id, ids, actor="ui"):
    ids = [str(x) for x in (ids or []) if str(x).strip()]
    if not ids:
        return {"ok": False, "error": Tx("prázdny výber"), "code": 400}
    conn = db.get_conn()
    try:
        rows, foreign = _own(conn, user_id, ids)
        if foreign:
            return {"ok": False, "error": Tx("cudzí alebo neexistujúci draft: {foreign[:3]}", **{"foreign[:3]": foreign[:3]}), "code": 403}
        applied, failed = [], []
        for i in ids:
            if rows[i]["status"] != "draft":
                failed.append({"id": i, "error": Tx("draft už je v stave {1}", **{"1": rows[i]['status']})})
                continue
            conn.execute("UPDATE reply_drafts SET status='dismissed' WHERE id=? AND user_id=? AND status='draft'", (i, user_id))
            applied.append(i)
        audit.log(conn, user_id, actor, "draft_dismiss", "bulk", None, ok=True, detail=f"bulk n={len(applied)}")
        conn.commit()
        return {"ok": True, "affected": len(applied), "applied": applied, "failed": failed}
    finally:
        conn.close()


def bulk_send(user_id, ids, actor="ui"):
    from src.modules import actions
    ids = [str(x) for x in (ids or []) if str(x).strip()]
    if not ids:
        return {"ok": False, "error": Tx("prázdny výber"), "code": 400}
    if len(ids) > MAX_SEND:
        return {"ok": False, "error": Tx("naraz najviac {MAX_SEND} odpovedí", MAX_SEND=MAX_SEND), "code": 400}
    conn = db.get_conn()
    try:
        rows, foreign = _own(conn, user_id, ids)
    finally:
        conn.close()
    if foreign:
        return {"ok": False, "error": Tx("cudzí alebo neexistujúci draft: {foreign[:3]}", **{"foreign[:3]": foreign[:3]}), "code": 403}
    applied, failed = [], []
    for i in ids:
        if rows[i]["recipient_changed"]:
            failed.append({"id": i, "error": Tx("iný príjemca než odosielateľ originálu — odošli jednotlivo")})
            continue
        try:
            res = actions.send_reply_draft(user_id, i)
        except Exception as e:   # noqa: BLE001 — jedno zlyhanie SMTP nezastaví ostatné
            res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"}
        try:   # krok 10a: len zápis do prehľadu poistky (po odoslaní); chyba zápisu nesmie zastaviť ďalšie odpovede
            comm_firewall.zapis_human_vysledok(user_id, "email", res, "draft_send")
        except Exception as e:   # noqa: BLE001
            print(f"  ⚠️ zápis do prehľadu poistky: {type(e).__name__}: {e}")
        (applied if res.get("ok") else failed).append(i if res.get("ok") else {"id": i, "error": res.get("error", "?")})
    conn = db.get_conn()
    try:
        audit.log(conn, user_id, actor, "draft_send", "bulk", None, ok=bool(applied),
                  detail=f"bulk n={len(applied)}" + (f" zlyhalo={len(failed)}" if failed else ""), commit=True)
    finally:
        conn.close()
    return {"ok": True, "affected": len(applied), "applied": applied, "failed": failed}
