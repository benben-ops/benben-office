"""Metrika zhody policy (V6 F1.4): rozhodnutia usera (decisions) vs emails.policy_verdict za posledných N dní.

agreement(verdict) = súhlasné / (súhlasné + nesúhlasné). Režim `auto` je povolený až pri
agreement ≥ MIN_AGREEMENT a samples ≥ MIN_SAMPLES (spec Q4: ≥ 90 % za 7 dní, min. 20 vzoriek).
Neutrálne akcie (napr. create_task pri noise sa počíta ako nesúhlas, mark_read pri watch neutrálne) — viď tabuľky.
"""
from datetime import datetime, timedelta, timezone

from src.modules import policy
from src.i18n import Tx

MIN_AGREEMENT = 0.9
MIN_SAMPLES = 20
DEFAULT_DAYS = 7

# verdikt → akcie usera, ktoré s verdiktom SÚHLASIA / NESÚHLASIA (ostatné = neutrálne, nepočítajú sa)
AGREE = {
    "noise": {"archive", "delete", "mark_read"},
    "block": {"delete"},
    "watch": {"flag", "create_task", "reply", "send_reply", "create_event"},
    "case":  {"flag", "create_task", "reply", "send_reply", "create_event"},
}
DISAGREE = {
    "noise": {"flag", "mark_unread", "create_task", "reply", "send_reply", "create_event"},
    "block": {"flag", "mark_unread", "create_task", "reply", "send_reply", "create_event", "mark_read"},
    "watch": {"delete"},
    "case":  {"delete"},
}


def agreement(conn, user_id, verdict, days=DEFAULT_DAYS):
    """→ {verdict, agreement (0..1), samples, agree, disagree, days, auto_allowed, reason}."""
    since = (datetime.now(timezone.utc) - timedelta(days=int(days))).isoformat()
    rows = conn.execute(
        """SELECT d.type FROM decisions d JOIN emails e ON e.id = d.email_id AND e.user_id = d.user_id
           WHERE d.user_id=? AND e.policy_verdict=? AND d.recorded_at >= ?""",
        (user_id, verdict, since)).fetchall()
    ag = sum(1 for r in rows if r["type"] in AGREE.get(verdict, ()))
    dis = sum(1 for r in rows if r["type"] in DISAGREE.get(verdict, ()))
    samples = ag + dis
    rate = (ag / samples) if samples else 0.0
    allowed = rate >= MIN_AGREEMENT and samples >= MIN_SAMPLES
    reason = None
    if not allowed:
        parts = []
        if samples < MIN_SAMPLES:
            parts.append(Tx("vzoriek {samples} < {MIN_SAMPLES}", samples=samples, MIN_SAMPLES=MIN_SAMPLES))
        if rate < MIN_AGREEMENT:
            parts.append(Tx("zhoda {rate} < {MIN_AGREEMENT}", rate=format(rate, ".0%"), MIN_AGREEMENT=format(MIN_AGREEMENT, ".0%")))
        reason = Tx("auto režim zatiaľ nepovolený: ") + ", ".join(parts) + Tx(" (za {days} dní)", days=days)
    return {"verdict": verdict, "agreement": round(rate, 3), "samples": samples, "agree": ag, "disagree": dis,
            "days": int(days), "auto_allowed": allowed, "reason": reason}


def all_metrics(conn, user_id, days=DEFAULT_DAYS):
    modes = policy.get_modes(conn, user_id)
    out = {}
    for v in policy.GATED_VERDICTS:
        m = agreement(conn, user_id, v, days)
        m["mode"] = modes[v]
        out[v] = m
    return out
