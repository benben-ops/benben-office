"""F4 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §4 „Detail prípadu – konzistencia Vyriešené" + §6 F4):
stav prípadu vs. vyžadované akcie + ✔ Hotovo mailu uzatvára akciu `task`.

  resolved_state   hook v cases.compute_case_state (1 riadok): prípad explicitne `resolved`, ale AI analýza PO resolved_at pridala
                   otvorené akčné akcie (reply/task/event, proposed_at > resolved_at) → stav `action_pending` (nie `resolved`)
                   + JEDNA udalosť state_change (cases_v6.emit_event: owner + sledovatelia podľa matice) — idempotentne:
                   settings kľúč flow.late_actions_notified.<case_id> = resolved_at, o ktorom už bola udalosť (vzor notify.last_remind.<id>).
                   Nové „✓ Vyriešené" zapíše nový resolved_at → pri ďalších neskorších akciách sa udalosť pošle znova (raz).
  case_flow        pre serialize.cases → c.flow {explicit_resolved, resolved_at, late_actions} (ui/flow.js: banner + „↩ Znova otvoriť").
  mail_handled     hook v cases.reconcile_case_actions (1 riadok): akcia `task` → done aj keď je mail ✔ Hotovo (decisions done bez undone).
Žiadne nové stĺpce: resolved_at zapisuje cases.resolve_case (existujúci stĺpec cases.resolved_at), proposed_at zapisuje db.add_case_action.
"""
from src.store import db
from src.i18n import Txi

ACTION_KINDS = ("reply", "task", "event")
FLAG_KEY = "flow.late_actions_notified."   # + case_id → hodnota = resolved_at, pre ktorý už bola udalosť


def late_actions(conn, user_id, case_id, resolved_at):
    """Počet otvorených akčných akcií navrhnutých PO resolved_at (ISO reťazce z db._now() → porovnateľné lexikograficky)."""
    if not resolved_at:
        return 0
    return conn.execute(
        f"SELECT COUNT(*) FROM case_actions WHERE user_id=? AND case_id=? AND kind IN ({','.join('?' * len(ACTION_KINDS))}) "
        f"AND status IN ({','.join('?' * len(db.CASE_ACTION_OPEN))}) AND COALESCE(proposed_at,'') > ?",
        (user_id, case_id, *ACTION_KINDS, *db.CASE_ACTION_OPEN, resolved_at)).fetchone()[0]


def _notify_once(conn, user_id, case_id, resolved_at, n):
    key = FLAG_KEY + case_id
    if (db.get_setting(conn, key, user_id) or "") == (resolved_at or ""):
        return False
    from src.modules import cases_v6   # lazy (cases_v6 importuje notify → bez kruhu pri importe cases)
    text = (Txi("🔁 {case_id}: prípad bol vyriešený ({1}), AI analýza odvtedy pridala {n} akčných akcií → stav action_pending (Znova otvoriť alebo ✓ Vyriešené znova)", case_id=case_id, n=n, **{"1": (resolved_at or '')[:16]}))
    try:   # fail-open: notifikácia nikdy nezhodí výpočet stavu
        cases_v6.emit_event(conn, user_id, case_id, cases_v6.EVENT_STATE, text)
    except Exception as e:   # noqa: BLE001
        print(f"  ⚠️ late_actions event {case_id}: {type(e).__name__}: {str(e)[:120]}")
    db.set_settings(conn, {key: resolved_at or ""}, user_id)   # commit (aj udalosť v audit_log)
    return True


def resolved_state(conn, case, kind, user_id):
    """Hook z compute_case_state pre explicitne vyriešený prípad: 'resolved' | 'action_pending' (+ udalosť raz)."""
    n = late_actions(conn, user_id, case["id"], case["resolved_at"])
    if not n:
        return "resolved"
    _notify_once(conn, user_id, case["id"], case["resolved_at"], n)
    return "action_pending"


def case_flow(conn, user_id, case_id, case_row):
    """Pre serialize.cases: {explicit_resolved, resolved_at, late_actions} (UI banner v detaile prípadu)."""
    explicit = bool(case_row and case_row["state"] == "resolved")
    ra = case_row["resolved_at"] if case_row else None
    return {"explicit_resolved": explicit, "resolved_at": ra,
            "late_actions": late_actions(conn, user_id, case_id, ra) if explicit else 0}


def mail_handled(conn, user_id, email_id):
    """True, ak posledné rozhodnutie z dvojice done/undone pre mail je 'done' (✔ Hotovo, aj auto_wait)."""
    r = conn.execute("SELECT type FROM decisions WHERE user_id=? AND email_id=? AND type IN ('done','undone') "
                     "ORDER BY recorded_at DESC, rowid DESC LIMIT 1", (user_id, email_id)).fetchone()
    return bool(r and r["type"] == "done")
