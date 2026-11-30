"""Autonómne spracovanie pošty (v7 F3) — návrh akcie per mail + učenie z reakcií usera.

Tok: po fetch/sync/triage sa pre každý mail v Doručených bez návrhu vytvorí záznam
v mail_proposals. Zdroje návrhu v poradí:
  1. naučené pravidlo presného odosielateľa (sender_rules 'email:…')
  2. pravidlo domény ('domain:…')
  3. AI triage (spam → Kôš, šum → Archív, informačný s istotou ≥ 0.9 → prečítané)
  4. neznámy sender / nízka istota → multi-option (user vyberie, systém sa učí)

Užívateľova reakcia (zápis do decisions) návrh uzavrie (approved/changed) a aktualizuje
hits/misses pravidla; pravidlá sa navyše prepočítavajú z celej histórie decisions.
Návrhy sa NIKDY nevykonávajú automaticky — vykoná ich až user (UI / „Spracovať podľa
návrhu AI"). Kill-switch: settings autoproc.enabled = 0.
"""
import json
import time

from src.store import db
from src.i18n import Txi

# Akcie povolené v návrhu (F3): nedeštruktívne pre obsah schránky (delete = Kôš, vratné).
SUPPORTED = ("mark_read", "archive", "delete")
RULE_MIN_N = 3        # min. počet reakcií na vznik pravidla
RULE_MIN_SHARE = 0.7  # min. dominancia akcie


def _now():
    return int(time.time())


def _min_conf(conn, user_id):
    try:
        return float(db.get_setting(conn, "autoproc.min_conf", user_id) or 0.6)
    except (TypeError, ValueError):
        return 0.6


def sender_keys(from_addr, domain):
    """Kľúče pravidiel v poradí priority: presná adresa → doména."""
    out = []
    a = (from_addr or "").strip().lower()
    d = (domain or "").strip().lower()
    if a:
        out.append("email:" + a)
    if d:
        out.append("domain:" + d)
    return out


def refresh_rules(conn, user_id):
    """Prepočíta naučené pravidlá z celej histórie decisions (presná adresa aj doména).
    Ručné pravidlá (source='manual') sa nikdy neprepíšu."""
    rows = conn.execute(
        """SELECT LOWER(e.from_addr) a, LOWER(e.domain) d, d2.type t, COUNT(*) n
           FROM decisions d2 JOIN emails e ON d2.email_id = e.id AND d2.user_id = e.user_id
           WHERE d2.user_id=? AND d2.type IN ('mark_read','archive','delete')
           GROUP BY LOWER(e.from_addr), LOWER(e.domain), d2.type""", (user_id,)).fetchall()
    agg = {}
    for r in rows:
        keys = ([f"email:{r['a']}"] if r["a"] else []) + ([f"domain:{r['d']}"] if r["d"] else [])
        for key in keys:
            b = agg.setdefault(key, {})
            b[r["t"]] = b.get(r["t"], 0) + r["n"]
    n_rules = 0
    for key, counts in agg.items():
        total = sum(counts.values())
        best, best_n = max(counts.items(), key=lambda kv: kv[1])
        if total < RULE_MIN_N or best_n / total < RULE_MIN_SHARE:
            continue
        conf = round((best_n / total) * min(1.0, total / 6.0), 3)
        conn.execute(
            """INSERT INTO sender_rules(user_id, sender_key, action, confidence, hits, misses, source, updated_at)
               VALUES (?,?,?,?,?,?,'learned',?)
               ON CONFLICT(user_id, sender_key) DO UPDATE SET
                 action=excluded.action, confidence=excluded.confidence,
                 hits=excluded.hits, misses=excluded.misses, updated_at=excluded.updated_at
               WHERE sender_rules.source != 'manual'""",
            (user_id, key, best, conf, best_n, total - best_n, _now()))
        n_rules += 1
    conn.commit()
    return n_rules


def _rule(conn, user_id, key):
    return conn.execute("SELECT * FROM sender_rules WHERE user_id=? AND sender_key=?",
                        (user_id, key)).fetchone()


def propose_new(conn, user_id):
    """Vytvorí návrh pre každý mail v Doručených, ktorý ho ešte nemá."""
    min_conf = _min_conf(conn, user_id)
    mails = conn.execute(
        """SELECT e.id, e.from_addr, e.domain, e.ai_kind, e.ai_confidence, e.unread
           FROM emails e
           WHERE e.user_id=? AND COALESCE(e.folder,'') NOT IN ('archived','trash')
             AND NOT EXISTS (SELECT 1 FROM mail_proposals p
                             WHERE p.user_id=e.user_id AND p.email_id=e.id)""",
        (user_id,)).fetchall()
    n = 0
    from src.modules import groups_auto as _ga; _cov = _ga.covered_ids(conn, user_id)   # F5c (5. 11. 2026): mail pod zapnutou automatikou skupiny → bez návrhu
    for m in mails:
        if m["id"] in _cov: continue   # F5c
        action = reason = options = None
        conf = 0.0
        for key in sender_keys(m["from_addr"], m["domain"]):
            r = _rule(conn, user_id, key)
            if r and r["action"] in SUPPORTED and r["confidence"] >= min_conf:
                action, conf = r["action"], r["confidence"]
                # krok 4a (22. 11. 2026): dve celé vety namiesto vety s vloženým úlomkom (v angličtine iný slovosled); text sa ukladá → jazyk inštalácie
                reason = (Txi("Naučené: {n}× si takto spracoval maily od odosielateľa", n=r['hits']) if key.startswith("email:")
                          else Txi("Naučené: {n}× si takto spracoval maily od domény {domena}", n=r['hits'], domena=key[7:]))
                break
        if not action:
            kind, aconf = m["ai_kind"] or "", m["ai_confidence"] or 0.0
            if kind == "spam" and aconf >= min_conf:
                action, conf, reason = "delete", aconf, Txi("AI triage: spam ({round(aconf * 100)} %)", **{"round(aconf * 100)": round(aconf * 100)})
            elif kind == "noise" and aconf >= min_conf:
                action, conf, reason = "archive", aconf, Txi("AI triage: šum/newsletter ({round(aconf * 100)} %)", **{"round(aconf * 100)": round(aconf * 100)})
            elif kind == "info" and aconf >= 0.9 and m["unread"]:
                action, conf, reason = "mark_read", aconf, Txi("AI triage: informačný mail ({round(aconf * 100)} %)", **{"round(aconf * 100)": round(aconf * 100)})
        if not action and not m["unread"]:
            continue   # F1 (5. 11. 2026): prečítaný mail bez pravidla → žiadny návrh 'none' (mŕtve návrhy, plán ux-audit §2)
        if not action:
            action = "none"
            options = [{"action": "mark_read", "label": Txi("Označiť prečítané")},
                       {"action": "archive", "label": Txi("Archivovať")},
                       {"action": "delete", "label": Txi("Do Koša")}]
            reason = Txi("Neznámy odosielateľ / nízka istota — vyber akciu, nabudúce navrhnem sám")
        conn.execute(
            """INSERT OR IGNORE INTO mail_proposals(user_id, email_id, action, confidence, reason,
                                                    options, status, created_ts)
               VALUES (?,?,?,?,?,?, 'pending', ?)""",
            (user_id, m["id"], action, conf, reason,
             json.dumps(options, ensure_ascii=False) if options else None, _now()))
        n += 1
    conn.commit()
    return n


def dismiss_none(conn, user_id, email_id):
    """F1 (5. 11. 2026): mail prečítaný na serveri (sync \\Seen, nie akcia usera) → pending návrh 'none' zahodiť.
    Rovnaký zápis ako „Zahodiť staré návrhy" (routes_v6 proposals_dismiss_old: status='dismissed' + decided_ts),
    len pre jeden mail; audit zapisuje volajúci (sync resync_flags changed=N). Prečítanie z UI uzatvára on_decision."""
    return conn.execute(
        "UPDATE mail_proposals SET status='dismissed', decided_ts=? "
        "WHERE user_id=? AND email_id=? AND status='pending' AND action='none'",
        (_now(), user_id, email_id)).rowcount


def on_decision(conn, user_id, email_id, atype):
    """Po KAŽDEJ user akcii nad mailom: uzavrie návrh + hits/misses pravidla.
    Beží na conn volajúceho (commit robí volajúci). Učenie nesmie zhodiť akciu."""
    try:
        p = conn.execute("SELECT action, status FROM mail_proposals WHERE user_id=? AND email_id=?",
                         (user_id, email_id)).fetchone()
        if p and p["status"] == "pending" and p["action"] != "policy":   # V6 F1: návrh policy (kind=policy) rieši /api/policy/confirm
            status = "approved" if p["action"] == atype else "changed"
            conn.execute("UPDATE mail_proposals SET status=?, decided_ts=? WHERE user_id=? AND email_id=?",
                         (status, _now(), user_id, email_id))
        if atype not in SUPPORTED:
            return
        m = conn.execute("SELECT from_addr, domain FROM emails WHERE id=? AND user_id=?",
                         (email_id, user_id)).fetchone()
        if not m:
            return
        for key in sender_keys(m["from_addr"], m["domain"]):
            r = _rule(conn, user_id, key)
            if not r:
                continue
            if r["action"] == atype:
                conn.execute("UPDATE sender_rules SET hits=hits+1, last_used_ts=?, updated_at=? "
                             "WHERE user_id=? AND sender_key=?", (_now(), _now(), user_id, key))
            else:
                conn.execute("UPDATE sender_rules SET misses=misses+1, "
                             "confidence=MAX(0, confidence-0.15), updated_at=? "
                             "WHERE user_id=? AND sender_key=?", (_now(), user_id, key))
    except Exception:
        pass


def run_all(user_id=None):
    """Hook po fetch/sync (za triage): prepočet pravidiel + návrhy pre nové maily, per user
    (user_id → len tento user; V6 F5b)."""
    conn = db.get_conn()
    try:
        stats = {}
        for (uid,) in conn.execute("SELECT id FROM users").fetchall():
            if user_id is not None and uid != user_id:
                continue
            if db.get_setting(conn, "autoproc.enabled", uid) == "0":
                continue
            stats[uid] = {"rules": refresh_rules(conn, uid), "proposals": propose_new(conn, uid)}
        return stats
    finally:
        conn.close()
