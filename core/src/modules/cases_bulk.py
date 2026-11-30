"""F2 (5. 11. 2026, plán ux-audit §4 „Detail prípadu — hromadné akcie" + §6): hromadná zmena stavu akcií prípadu.

POST /api/case_action {type:'action_status_bulk', ids:[case_actions.id…], status: done|rejected|modified|accepted, kind}
→ action_status_bulk: cyklus UPDATE v JEDNEJ transakcii (bez commitu po každej), potom per prípad JEDEN reconcile,
jeden compute_case_state a JEDNA udalosť state_change (cases_v6.emit_event — owner + followers), audit
action=case_action_<status> target=<case_id> detail="bulk n=…". Cudzie/neexistujúce id → code 403 (celý beh odmietnutý).
Jednotlivá cesta cases.set_case_action_status ostáva nezmenená.
"""
from src.store import db
from src.modules import audit, cases as cases_mod, cases_v6
from src.i18n import Tx, Txi, Tx_

STATUSES = ("accepted", "done", "rejected", "modified")
_STATUS_LABEL = {"accepted": Tx_("prijaté"), "done": Tx_("hotové"), "rejected": Tx_("zamietnuté"), "modified": Tx_("zmenené")}


def action_status_bulk(user_id, ids, status, kind=None, note=None, actor="ui"):
    if status not in STATUSES:
        return {"ok": False, "error": Tx("neplatný stav: {status}", status=status), "code": 400}
    if status == "modified" and kind not in db.CASE_ACTION_KINDS:
        return {"ok": False, "error": Tx("pri zmene uveď nový druh (reply|task|event|read|none)"), "code": 400}
    if status != "modified":
        kind = None
    try:
        ids = sorted({int(x) for x in (ids or [])})
    except (TypeError, ValueError):
        return {"ok": False, "error": Tx("neplatné id"), "code": 400}
    if not ids:
        return {"ok": False, "error": Tx("prázdny výber"), "code": 400}
    conn = db.get_conn()
    try:
        qm = ",".join("?" * len(ids))
        rows = {r["id"]: r for r in conn.execute(f"SELECT * FROM case_actions WHERE id IN ({qm})", ids)}
        foreign = [i for i in ids if i not in rows or int(rows[i]["user_id"] or 0) != int(user_id)]
        if foreign:
            return {"ok": False, "error": Tx("cudzia alebo neexistujúca akcia: {foreign[:5]}", **{"foreign[:5]": foreign[:5]}), "code": 403}
        applied, failed, by_case = [], [], {}
        now = db._now()
        for i in ids:
            cur = rows[i]
            if kind and kind == cur["kind"]:
                failed.append({"id": i, "error": Tx("akcia už má tento druh")})
                continue
            sets, args = ["status=?", "updated_at=?"], [status, now]
            if note is not None:
                sets.append("note=?"); args.append(note)
            if kind:
                sets.append("kind=?"); args.append(kind)
            args += [i, user_id]
            try:   # UNIQUE (rovnaká správa už má akciu tohto druhu): zlyhá len tento UPDATE, transakcia beží ďalej
                conn.execute(f"UPDATE case_actions SET {', '.join(sets)} WHERE id=? AND user_id=?", args)
            except Exception as e:   # noqa: BLE001
                failed.append({"id": i, "error": Tx("duplicitný druh pre túto správu? ({type(e).__name__})", **{"type(e).__name__": type(e).__name__})})
                continue
            applied.append(i)
            by_case.setdefault(cur["case_id"], 0)
            by_case[cur["case_id"]] += 1
        states = {}
        for cid, n in by_case.items():
            cases_mod.reconcile_case_actions(user_id, cid, conn)              # jeden reconcile per prípad
            case = db.get_case(conn, cid, user_id)
            ckind = (case["kind"] if case else None) or ("email" if "@" in cid else "domain")
            state = cases_mod.compute_case_state(conn, cid, ckind, user_id)
            states[cid] = {"n": n, "state": state}
            try:   # JEDNA udalosť state_change per prípad (owner + followers podľa matice); fail-open
                # krok 4a (22. 11. 2026): celá veta so zástupnými miestami namiesto troch úlomkov; text udalosti sa ukladá a odchádza sledujúcim → jazyk inštalácie
                stav = Txi(_STATUS_LABEL[status])
                text = (Txi("🔁 {cid}: hromadne {n} akcií → {stav} ({kind}) · stav prípadu {state}", cid=cid, n=n, stav=stav, kind=kind, state=state) if kind
                        else Txi("🔁 {cid}: hromadne {n} akcií → {stav} · stav prípadu {state}", cid=cid, n=n, stav=stav, state=state))
                cases_v6.emit_event(conn, user_id, cid, cases_v6.EVENT_STATE, text)
            except Exception as e:   # noqa: BLE001
                print(f"  ⚠️ bulk state_change {cid}: {type(e).__name__}: {str(e)[:120]}")
            audit.log(conn, user_id, actor, f"case_action_{status}", cid, None, ok=True,
                      detail=f"bulk n={n}" + (f" kind={kind}" if kind else "") + f" ids={[i for i in applied if rows[i]['case_id'] == cid][:40]}")
        conn.commit()
        return {"ok": True, "affected": len(applied), "applied": applied, "failed": failed, "by_case": states}
    finally:
        conn.close()
