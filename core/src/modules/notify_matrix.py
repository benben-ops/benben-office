"""Notifikačná matica (V6 F2) — notify_rules: rola × udalosť × kanál (+ min_level). Spec §3/F2 bod 4.

Seed per (user, rola): new_mail_case, new_mail_watch → telegram (min_level act); quota_warn, cleanup_report
→ telegram; reply_due → web. recipients() vráti komu (user, kanál, chat_id) sa má udalosť poslať.
chat_id = DB setting `notify.telegram_chat_id` per user (žiadny fallback na access.json — ten rieši notify._chat_id
len pre admina pri priamom send_telegram). Funkcie NEcommitujú (commit robí volajúci), okrem seed() volaného zo schémy.
"""
from src.store import db
from src.modules import relevance, roles as roles_mod
from src.i18n import Tx

EVENTS = ("new_mail_case", "new_mail_watch", "reply_due", "quota_warn", "cleanup_report",
          "note", "state_change", "new_msg_case", "new_msg_watch")   # F8: správy z chatu (30. 9. 2026)                    # F3: udalosti prípadu (bez seedu, default web)
CHANNELS = ("telegram", "web", "none")
DEFAULT_MIN_LEVEL = "act"
# spec F2.4: predvolený kanál per udalosť
SEED_RULES = {
    "new_mail_case": ("telegram", "act"),
    "new_mail_watch": ("telegram", "act"),
    "reply_due": ("web", "act"),
    "quota_warn": ("telegram", "noise"),        # systémová udalosť — úroveň sa nefiltruje (noise = prepustí všetko)
    "cleanup_report": ("telegram", "noise"),
}
# F3: udalosti prípadu — do matice sa neseedujú (F2 matica ostáva rola × 5), predvolený kanál web;
# user si ich môže nastaviť cez set_rule / POST /api/notify_rules.
EXTRA_RULES = {"note": ("web", "noise"), "state_change": ("web", "noise"),
               "new_msg_case": ("telegram", "act"), "new_msg_watch": ("telegram", "act")}   # F8: chat → Telegram adminovi
DEFAULT_RULES = {**SEED_RULES, **EXTRA_RULES}
LEVEL_EVENTS = ("new_mail_case", "new_mail_watch")   # udalosti, kde sa uplatňuje min_level voči relevancii


def ensure_defaults(conn, user_id, role_id):
    """Doplní chýbajúce riadky matice pre (user, rola) — INSERT OR IGNORE (existujúce nastavenie sa nemení)."""
    n = 0
    for ev, (ch, lvl) in SEED_RULES.items():
        n += conn.execute(
            """INSERT OR IGNORE INTO notify_rules(user_id, role_id, event, channel, min_level, quiet_from, quiet_to)
               VALUES (?,?,?,?,?,NULL,NULL)""", (int(user_id), role_id, ev, ch, lvl)).rowcount
    return n


def seed(conn):
    """Idempotentne doplní maticu pre všetky existujúce priradenia user_roles."""
    return sum(ensure_defaults(conn, uid, rid) for uid, rid in roles_mod.users_with_roles(conn))


def rules_for_user(conn, user_id):
    """Pravidlá usera (len pre jeho roly; chýbajúce sa doplnia zo seedu)."""
    for rid in roles_mod.role_ids_for_user(conn, user_id):
        ensure_defaults(conn, user_id, rid)
    return [dict(r) for r in conn.execute(
        """SELECT n.role_id, n.event, n.channel, n.min_level, n.quiet_from, n.quiet_to
           FROM notify_rules n JOIN user_roles u ON u.user_id = n.user_id AND u.role_id = n.role_id
           WHERE n.user_id=? ORDER BY n.role_id, n.event""", (int(user_id),))]


def set_rule(conn, user_id, role_id, event, channel=None, min_level=None, quiet_from=None, quiet_to=None):
    """Upsert jedného pravidla (len pre rolu, ktorú user má). ValueError pri neplatných hodnotách."""
    if event not in EVENTS:
        raise ValueError(Tx("neplatná udalosť: {event}", event=repr(event)))
    ch = (channel or DEFAULT_RULES[event][0])
    if ch not in CHANNELS:
        raise ValueError(Tx("neplatný kanál: {channel}", channel=repr(channel)))
    lvl = relevance.norm_level(min_level) or DEFAULT_RULES[event][1]
    if role_id not in roles_mod.role_ids_for_user(conn, user_id):
        raise ValueError(Tx("user nemá rolu {role_id}", role_id=repr(role_id)))
    conn.execute(
        """INSERT INTO notify_rules(user_id, role_id, event, channel, min_level, quiet_from, quiet_to) VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(user_id, role_id, event) DO UPDATE SET channel=excluded.channel, min_level=excluded.min_level,
             quiet_from=excluded.quiet_from, quiet_to=excluded.quiet_to""",
        (int(user_id), role_id, event, ch, lvl, quiet_from or None, quiet_to or None))
    return {"role_id": role_id, "event": event, "channel": ch, "min_level": lvl,
            "quiet_from": quiet_from or None, "quiet_to": quiet_to or None}


def chat_id_for(conn, user_id):
    return (db.get_setting(conn, "notify.telegram_chat_id", user_id) or "").strip() or None


def recipients(conn, event, level, roles_of_mail_relevance=None, user_ids=None):
    """→ [(user_id, channel, chat_id)] — komu udalosť doručiť.
    level: celková úroveň (použije sa, keď roles_of_mail_relevance je prázdne — mail bez relevancie);
    roles_of_mail_relevance: {role_id: level} z mail_relevance; rola, ktorá v ňom chýba = noise;
    user_ids: obmedzenie na userov (None = všetci s rolami). Jeden user max 1× (kanál telegram má prednosť
    pred web). Kanál 'none' a rola pod min_level sa vynechajú."""
    if event not in EVENTS:
        return []
    per_role = roles_of_mail_relevance or {}
    allow = {int(u) for u in user_ids} if user_ids is not None else None
    best = {}   # user_id → channel
    for uid, rid in roles_mod.users_with_roles(conn):
        if allow is not None and uid not in allow:
            continue
        r = conn.execute("SELECT channel, min_level FROM notify_rules WHERE user_id=? AND role_id=? AND event=?",
                         (uid, rid, event)).fetchone()
        channel, min_level = (r["channel"], r["min_level"]) if r else DEFAULT_RULES[event]   # bez zápisu (read-only)
        if channel == "none":
            continue
        if event in LEVEL_EVENTS:
            # per_role zadané → rola bez vlastnej relevancie = netýka sa jej (noise); prázdne → celková úroveň
            lvl = per_role.get(rid, "noise") if per_role else level
            if not relevance.at_least(lvl, min_level):
                continue
        cur = best.get(uid)
        if cur is None or (cur == "web" and channel == "telegram"):
            best[uid] = channel
    # telegram bez notify.telegram_chat_id → chat_id None; notify.send_telegram si dohľadá fallback
    # (allowFrom z access.json LEN pre admina) alebo odoslanie odmietne — správanie V5 sa zachová.
    return [(uid, ch, chat_id_for(conn, uid) if ch == "telegram" else None) for uid, ch in sorted(best.items())]
