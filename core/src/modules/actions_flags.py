"""Mutácie schránky IMAP-first (V6 F0.1): mark_read/unread, flag/unflag, archive, delete + hromadné.

Princíp: DB sa mení LEN pre UID, kde IMAP vrátil OK (mail_state.apply_db). Zlyhanie → riadok
v pending_writes (retry scheduler) + audit ok=0; DB ostáva v stave servera. Trvalé zlyhanie
(napr. archív bez \\All priečinka) sa do pending nedáva — vráti sa chyba userovi.
Hromadné funkcie vracajú {ok, applied:[rowid], failed:[{id,error}], affected, by_account}.
actions.py tieto funkcie re-exportuje (app.py / orchestrátor volajú actions.*).
"""
from src.store import db
from src.connectors import imap_client
from src.modules import audit, mail_state, pending
from src.i18n import Tx, Txi, Tx_

_PERM = "permanent:"


def _accounts():
    """Účty z DB (zdroj pravdy) ako {id: nested_dict}."""
    conn = db.get_conn()
    try:
        return {a["id"]: a for a in db.list_accounts(conn)}
    finally:
        conn.close()


def _row(conn, rowid, user_id):
    """Vlastníctvo vynútené priamo vo funkcii (defense-in-depth, nielen v route)."""
    return conn.execute("SELECT rowid, * FROM emails WHERE rowid=? AND user_id=?", (rowid, user_id)).fetchone()


def _imap_locations(conn, user_id, r):
    """Fyzické kópie mailu ako [(acc_dict, uid)] — PRIMÁRNY účet (emails.account_id) prvý.
    Zdroj = email_locations (catch-all doručuje 1 mail do N schránok); fallback = pár
    (account_id, raw_uid) priamo z emails riadku, ak location chýba (staré/archivované riadky).
    O4 (30. 11. 2026): len účty volajúceho – poloha v účte, ktorý mu nepatrí, sa preskočí (úkon sa cudzej schránky nedotkne)."""
    accs = {a["id"]: a for a in db.list_accounts(conn, user_id)}
    out, seen = [], set()
    for l in db.get_locations(conn, user_id, r["id"], primary_account_id=r["account_id"]):
        acc = accs.get(l["account_id"])
        if acc and l["raw_uid"] is not None:
            out.append((acc, l["raw_uid"]))
            seen.add(l["account_id"])
    if r["account_id"] not in seen and r["raw_uid"] is not None:
        acc = accs.get(r["account_id"])
        if acc:
            out.insert(0, (acc, r["raw_uid"]))
    return out


# ── jednotlivé akcie ─────────────────────────────────────────────────────────
# akcia → per-kópia IMAP funkcia (acc, uid) → bool
_SINGLE_IMAP = {
    "mark_read":   lambda acc, uid: imap_client.set_seen(acc, uid, seen=True),
    "mark_unread": lambda acc, uid: imap_client.set_seen(acc, uid, seen=False),
    "flag":        lambda acc, uid: imap_client.set_flagged(acc, uid, flagged=True),
    "unflag":      lambda acc, uid: imap_client.set_flagged(acc, uid, flagged=False),
    "archive":     imap_client.archive,
    "delete":      imap_client.delete_to_trash,
}
_PERMANENT_MSG = {"archive": Tx_("archív folder (\\All) nenájdený"), "delete": Tx_("presun do Koša zlyhal")}


def _single(rowid, user_id, action, actor):
    """IMAP na VŠETKÝCH fyzických kópiách; rozhoduje PRIMÁRNA (emails.account_id).
    OK → DB + audit ok=1. Výnimka/False primárnej → pending_writes (ak nie trvalé) + audit ok=0."""
    op = mail_state.ACTION_TO_OP[action]
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        locs = _imap_locations(conn, user_id, r)
        if not locs:
            audit.log(conn, user_id, actor, action, r["id"], r["account_id"], ok=False,
                      detail=Txi("žiadna IMAP poloha (bez raw_uid)"), commit=True)
            return {"ok": False, "error": Tx("správa nemá IMAP polohu (uid) — spusti Stiahnuť/Sync")}
        ok, err, permanent = False, None, False
        for i, (acc, uid) in enumerate(locs):
            try:
                res = bool(_SINGLE_IMAP[action](acc, uid))
                e = None if res else (Tx(_PERMANENT_MSG[action]) if action in _PERMANENT_MSG else Tx("server nevrátil OK"))
                perm = (not res) and action in _PERMANENT_MSG
            except imap_client.PermanentError as ex:
                res, e, perm = False, str(ex), True
            except Exception as ex:
                res, e, perm = False, f"{type(ex).__name__}: {str(ex)[:120]}", False
            if i == 0:
                ok, err, permanent = res, e, perm
        if ok:
            mail_state.apply_db(conn, user_id, rowid, r["id"], op)
            audit.log(conn, user_id, actor, action, r["id"], r["account_id"], ok=True,
                      detail=f"uid={locs[0][1]} kópie={len(locs)}")
            if action == "flag" and not (r["starred"] or 0):   # V6 F1.2/F3: hviezdička 0→1 → policy watch/star + prípad level 2
                from src.modules import policy
                policy.on_star(conn, user_id, r)
            conn.commit()
            return {"ok": True}
        if not permanent:
            pending.enqueue(conn, user_id, r["id"], r["account_id"], op, err)
        audit.log(conn, user_id, actor, action, r["id"], r["account_id"], ok=False,
                  detail=("permanent: " if permanent else "pending: ") + (err or "?"))
        conn.commit()
        msg = err if permanent else Tx("IMAP zápis zlyhal ({err}) — zaradené na opakovanie, stav sa zmení po doručení", err=err)
        return {"ok": False, "error": msg, "pending": not permanent}
    finally:
        conn.close()


def seen_after_reply(conn, user_id, r, actor="reply"):
    """17. 11. 2026 (Bohuslav: zodpovedané maily ostávali v office.local neprečítané): po odoslaní odpovede sa pôvodná správa
    označí ako prečítaná AJ na serveri (IMAP \\Seen na všetkých kópiách) — dovtedy sa menil len riadok v DB a najbližšia
    synchronizácia ho vrátila na neprečítaný. Bez záznamu rozhodnutia (učenie už dostalo „reply“). Zlyhanie nič nezastaví:
    odpoveď už odišla, zapíše sa len audit ok=0 a správa ostane neprečítaná ako doteraz. Commit robí volajúci."""
    try:
        locs, ok = _imap_locations(conn, user_id, r), False
        for i, (acc, uid) in enumerate(locs):
            res = bool(imap_client.set_seen(acc, uid, seen=True))
            ok = res if i == 0 else ok
        audit.log(conn, user_id, actor, "mark_read", r["id"], r["account_id"], ok=ok,
                  detail=Txi("po odpovedi; kópie={len(locs)}", **{"len(locs)": len(locs)}) if locs else Txi("po odpovedi; žiadna IMAP poloha"))
        return ok
    except Exception as e:   # noqa: BLE001 — odoslaná odpoveď sa nesmie javiť ako chyba
        audit.log(conn, user_id, actor, "mark_read", r["id"], r["account_id"], ok=False, detail=Txi("po odpovedi: {type(e).__name__}: {str(e)[:120]}", **{"type(e).__name__": type(e).__name__, "str(e)[:120]": str(e)[:120]}))
        return False


def mark_read(rowid, user_id, actor="ui"):
    return _single(rowid, user_id, "mark_read", actor)


def mark_unread(rowid, user_id, actor="ui"):
    """Označí NEPREČÍTANÚ (IMAP -\\Seen) → unread=1 + ai_done=0 → triage ju nabudúce spracuje."""
    return _single(rowid, user_id, "mark_unread", actor)


def flag(rowid, user_id, actor="ui"):
    """Hviezdička (\\Flagged) → emails.starred=1."""
    return _single(rowid, user_id, "flag", actor)


def unflag(rowid, user_id, actor="ui"):
    return _single(rowid, user_id, "unflag", actor)


def archive(rowid, user_id, actor="ui"):
    return _single(rowid, user_id, "archive", actor)


def delete_mail(rowid, user_id, actor="ui"):
    """Presunie správu do Koša (vratné). Ownership vynútené v _row + route."""
    return _single(rowid, user_id, "delete", actor)


# ── hromadné akcie ───────────────────────────────────────────────────────────
# Skupiny pre hromadné mazanie (predikát nad emails). Spam/phishing = text vo verdikte.
_GROUP_SQL = {
    "noise": "ai_category='noise'",
    "spam": ("(lower(ai_verdict) LIKE '%phish%' OR lower(ai_verdict) LIKE '%spam%' "
             "OR lower(ai_verdict) LIKE '%podvod%' OR lower(ai_verdict) LIKE '%scam%')"),
}
# akcia → hromadná IMAP funkcia (acc, uids) → (applied, failed)
_BULK_IMAP = {
    "mark_read": lambda acc, uids: imap_client.bulk_store_detail(acc, uids, "\\Seen", True),
    "mark_unread": lambda acc, uids: imap_client.bulk_store_detail(acc, uids, "\\Seen", False),   # F2 (5. 11. 2026): hromadné ◐ ★ ☆
    "flag":      lambda acc, uids: imap_client.bulk_store_detail(acc, uids, "\\Flagged", True),
    "unflag":    lambda acc, uids: imap_client.bulk_store_detail(acc, uids, "\\Flagged", False),
    "archive":   imap_client.bulk_archive_detail,
    "delete":    imap_client.bulk_delete_detail,
}


def _batch_exec(user_id, rows, action, actor="ui"):
    """Jadro: pre-fetchnuté rows → bulk IMAP per účet (1 spojenie) → DB LEN pre riadky, ktorých
    PRIMÁRNY uid server potvrdil. Fan-out: uid-set per účet zahŕňa všetky fyzické kópie
    (email_locations); riadok sa účtuje pod primárnym účtom. Zlyhané primárne → pending_writes."""
    out = {"ok": True, "affected": 0, "by_account": {}, "applied": [], "failed": []}
    if not rows:
        return out
    op = mail_state.ACTION_TO_OP[action]
    conn = db.get_conn()
    try:
        plan = {}   # acc_id → {acc, uids:set, primary:{uid: [rows]}}
        for r in rows:
            for i, (acc, uid) in enumerate(_imap_locations(conn, user_id, r)):
                p = plan.setdefault(acc["id"], {"acc": acc, "uids": set(), "primary": {}})
                p["uids"].add(uid)
                if i == 0:
                    p["primary"].setdefault(uid, []).append(r)
    finally:
        conn.close()
    for acc_id, p in plan.items():
        try:
            applied, failed = _BULK_IMAP[action](p["acc"], sorted(p["uids"]))
        except Exception as e:   # login/sieť: celý účet zlyhal → všetky primárne do pending
            err = f"{type(e).__name__}: {str(e)[:120]}"
            applied, failed = set(), {u: err for u in p["uids"]}
        conn = db.get_conn()
        try:
            n_ok = 0
            for uid, prows in p["primary"].items():
                for r in prows:
                    if uid in applied:
                        mail_state.apply_db(conn, user_id, r["rowid"], r["id"], op)
                        audit.log(conn, user_id, actor, action, r["id"], acc_id, ok=True, detail=f"bulk uid={uid}")
                        out["applied"].append(r["rowid"])
                        n_ok += 1
                    else:
                        err = failed.get(uid, Tx("neznáma chyba"))
                        if not err.startswith(_PERM):
                            pending.enqueue(conn, user_id, r["id"], acc_id, op, err)
                        audit.log(conn, user_id, actor, action, r["id"], acc_id, ok=False, detail=f"bulk uid={uid}: {err}")
                        out["failed"].append({"id": r["rowid"], "error": err})
            conn.commit()
        finally:
            conn.close()
        out["affected"] += n_ok
        out["by_account"][acc_id] = n_ok if not failed else Tx("{n_ok} ok, {len(failed)} zlyhalo", n_ok=n_ok, **{"len(failed)": len(failed)})
    return out


def _select_inbox(user_id, where_sql, params):
    """Vyber INBOX (nie archived/trash) rows podľa predikátu, s raw_uid."""
    conn = db.get_conn()
    try:
        return conn.execute(
            f"""SELECT rowid, id, account_id, raw_uid FROM emails
                WHERE user_id=? AND COALESCE(folder,'') NOT IN ('archived','trash')
                  AND raw_uid IS NOT NULL AND {where_sql}""",
            (user_id, *params)).fetchall()
    finally:
        conn.close()


def _bez_chranenych(user_id, rows):
    """25. 11. 2026 (src/modules/ochrana.py): hromadné akcie podľa skupiny / návrhu AI nepresunú chránené správy (hviezdička,
    prípad, sledovaný odosielateľ, otvorená akcia prípadu alebo úloha). → (rows na vykonanie, počet vynechaných)."""
    if not rows:
        return rows, 0
    from src.modules import ochrana
    conn = db.get_conn()
    try:
        chr_ = ochrana.chranene(conn, user_id, [r["rowid"] for r in rows])
    finally:
        conn.close()
    return [r for r in rows if r["rowid"] not in chr_], sum(1 for r in rows if r["rowid"] in chr_)


def batch_delete(user_id, group, min_conf=0.9, actor="ui"):
    """Hromadne presunie do Koša všetky maily skupiny (noise|spam) s istotou >= min_conf; chránené vynechá (chranene = počet)."""
    pred = _GROUP_SQL.get(group)
    if not pred:
        return {"ok": False, "error": Tx("neznáma skupina: {group}", group=group)}
    rows, n_chr = _bez_chranenych(user_id, _select_inbox(user_id, f"ai_confidence >= ? AND {pred}", (min_conf,)))
    res = _batch_exec(user_id, rows, "delete", actor)
    return {"ok": True, "deleted": res["affected"], "by_account": res["by_account"],
            "applied": res["applied"], "failed": res["failed"], "chranene": n_chr}


def batch_action(user_id, action, ids, actor="ui"):
    """Hromadná akcia (mark_read|archive|delete) nad EXPLICITNÝM zoznamom rowids (owner-scoped)."""
    if action not in _BULK_IMAP:
        return {"ok": False, "error": Tx("neznáma akcia: {action}", action=action)}
    try:
        ids = [int(x) for x in (ids or [])]
    except (TypeError, ValueError):
        return {"ok": False, "error": Tx("neplatné id v zozname")}
    if not ids:
        return {"ok": True, "affected": 0, "by_account": {}, "applied": [], "failed": []}
    conn = db.get_conn()
    try:
        qmarks = ",".join("?" * len(ids))
        rows = conn.execute(
            f"""SELECT rowid, id, account_id, raw_uid FROM emails
                WHERE user_id=? AND raw_uid IS NOT NULL AND rowid IN ({qmarks})""",
            (user_id, *ids)).fetchall()
    finally:
        conn.close()
    return _batch_exec(user_id, rows, action, actor)


def batch_proposals(user_id, ids, actor="ui"):
    """„Spracovať podľa návrhu AI": každý mail dostane SVOJU navrhnutú akciu (mark_read|archive|delete)."""
    try:
        ids = [int(x) for x in (ids or [])]
    except (TypeError, ValueError):
        return {"ok": False, "error": Tx("neplatné id v zozname")}
    if not ids:
        return {"ok": True, "affected": 0, "by_action": {}}
    conn = db.get_conn()
    try:
        qmarks = ",".join("?" * len(ids))
        rows = conn.execute(
            f"""SELECT e.rowid, p.action FROM emails e
                JOIN mail_proposals p ON p.email_id = e.id AND p.user_id = e.user_id
                WHERE e.user_id=? AND p.status='pending'
                  AND p.action IN ('mark_read','archive','delete')
                  AND e.rowid IN ({qmarks})""",
            (user_id, *ids)).fetchall()
    finally:
        conn.close()
    presun = [r for r in rows if r["action"] in ("archive", "delete")]   # 25. 11. 2026: chránené sa podľa návrhu AI nepresúvajú
    ostatne, n_chr = _bez_chranenych(user_id, presun)
    ponechat = {r["rowid"] for r in ostatne}
    rows = [r for r in rows if r["action"] not in ("archive", "delete") or r["rowid"] in ponechat]
    groups = {}
    for r in rows:
        groups.setdefault(r["action"], []).append(r["rowid"])
    total, by_action, failed = 0, {}, []
    for action, group_ids in groups.items():
        res = batch_action(user_id, action, group_ids, actor)
        n = res.get("affected", 0) if res.get("ok") else 0
        by_action[action] = n
        total += n
        failed += res.get("failed", [])
    return {"ok": True, "affected": total, "by_action": by_action, "failed": failed, "chranene": n_chr}


def batch_approve(user_id, min_conf=0.9, actor="ui"):
    """„Schváliť odporúčané": Spam/Phishing→Kôš, Šum→Archív, ostatné high-conf neprečítané→Prečítané.
    25. 11. 2026: chránené správy (ochrana.py) sa do Koša ani Archívu nepresunú – chranene = ich počet."""
    noise_pred, spam_pred = _GROUP_SQL["noise"], _GROUP_SQL["spam"]
    by_acc, failed, chr_ = {}, [], [0]

    def _run(rows, action):
        if action in ("delete", "archive"):
            rows, n = _bez_chranenych(user_id, rows)
            chr_[0] += n
        res = _batch_exec(user_id, rows, action, actor)
        for k, v in res["by_account"].items():
            by_acc.setdefault(k, []).append(v)
        failed.extend(res["failed"])
        return res["affected"]

    deleted = _run(_select_inbox(user_id, f"ai_confidence>=? AND {spam_pred}", (min_conf,)), "delete")
    archived = _run(_select_inbox(user_id, f"ai_confidence>=? AND {noise_pred}", (min_conf,)), "archive")
    marked = _run(_select_inbox(user_id, f"ai_confidence>=? AND unread=1 AND NOT ({noise_pred}) AND NOT ({spam_pred})",
                                (min_conf,)), "mark_read")
    return {"ok": True, "deleted": deleted, "archived": archived, "marked": marked,
            "by_account": by_acc, "failed": failed, "chranene": chr_[0]}


def mark_all_read(user_id, scope="inbox", actor="ui"):
    """Označí VŠETKY neprečítané v Doručených ako prečítané (bulk IMAP + DB len pre potvrdené)."""
    res = _batch_exec(user_id, _select_inbox(user_id, "unread=1", ()), "mark_read", actor)
    return {"ok": True, "affected": res["affected"], "by_account": res["by_account"], "failed": res["failed"]}


def empty_trash(user_id, actor="ui"):
    """NATRVALO vyprázdni Kôš pre všetky účty usera (s trash mailmi) + vyčistí DB. NEZVRATNÉ.
    25. 11. 2026: chránené správy (ochrana.py – hviezdička, prípad, sledovaný odosielateľ, otvorená akcia/úloha) ostanú v Koši:
    účet s chránenou správou sa nevyprázdni celý, natrvalo sa vymažú len ostatné jeho správy Koša podľa Message-ID
    (actions_bulk.batch_purge). Výsledok nesie chranene = počet a sprava = ochrana.veta_kos (obrazovka, akcia AI/centrály)."""
    from src.modules import ochrana
    conn = db.get_conn()
    try:
        v_kosi = conn.execute("SELECT rowid, account_id FROM emails WHERE user_id=? AND folder='trash'", (user_id,)).fetchall()
        acc_ids = list(dict.fromkeys(r["account_id"] for r in v_kosi))
        chranene = ochrana.chranene(conn, user_id, [r["rowid"] for r in v_kosi])
    finally:
        conn.close()
    accs = _accounts()
    purged, per = 0, {}
    for acc_id in acc_ids:
        acc = accs.get(acc_id)
        if not acc:
            per[acc_id] = Tx("účet nenájdený")
            continue
        chr_uctu = [r["rowid"] for r in v_kosi if r["account_id"] == acc_id and r["rowid"] in chranene]
        if chr_uctu:
            from src.modules import actions_bulk
            ostatne = [r["rowid"] for r in v_kosi if r["account_id"] == acc_id and r["rowid"] not in chranene]
            res = actions_bulk.batch_purge(user_id, ostatne, actor) if ostatne else {"applied": [], "failed": []}
            n = len(res["applied"])
            conn = db.get_conn()
            try:
                audit.log(conn, user_id, actor, "empty_trash", "trash", acc_id, ok=not res["failed"],
                          detail=f"purged={n} chranene={len(chr_uctu)}" + (f" zlyhalo={len(res['failed'])}" if res["failed"] else ""))
                conn.commit()
            finally:
                conn.close()
            purged += n
            per[acc_id] = n
            continue
        conn = db.get_conn()
        try:
            try:
                n = imap_client.empty_trash(acc)
            except Exception as e:
                per[acc_id] = f"err: {type(e).__name__}: {str(e)[:120]}"
                audit.log(conn, user_id, actor, "empty_trash", "trash", acc_id, ok=False, detail=per[acc_id], commit=True)
                continue
            conn.execute("DELETE FROM emails WHERE user_id=? AND account_id=? AND folder='trash'", (user_id, acc_id))
            audit.log(conn, user_id, actor, "empty_trash", "trash", acc_id, ok=True, detail=f"purged={n}")
            conn.commit()
        finally:
            conn.close()
        purged += n
        per[acc_id] = n
    out = {"ok": True, "purged": purged, "by_account": per, "chranene": len(chranene)}
    if chranene:
        out["sprava"] = ochrana.veta_kos(len(chranene))
    return out
