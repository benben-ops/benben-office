"""Sync pipeline — windowed incremental fetch z IMAP → SQLite. Žiadny Google.

Princíp (konzistencia s Gmailom v rámci okna):
  - UID-set okna = SINCE <window_days> ∪ UNSEEN (neprečítané sú zahrnuté vždy).
  - Metadáta (hlavičky+flagy) sa stiahnu len pre NOVÉ UID (telá sú lazy).
  - FLAGS celého okna sa resyncnú obojsmerne (read/unread parita s Gmailom).
  - Správy, ktoré opustili INBOX (archív/zmazané v Gmaile) → folder='archived'.
  - last_uid/uidvalidity → inkrementálny „stiahni nové".

Usage:
  python3 -m src.pipeline.sync               # všetky účty z config/accounts.json
  python3 -m src.pipeline.sync --account example-org-gmail
"""
import argparse
import json
import os

from src.store import db
from src.connectors import imap_client
from src.modules import automaty, overenie_odosielatela
from src.i18n import Tx

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load_accounts():
    """Účty z DB (zdroj pravdy, spravované cez UI). Núdzový fallback na JSON ak je DB prázdna."""
    conn = db.get_conn()
    try:
        accs = db.list_accounts(conn)
    finally:
        conn.close()
    if accs:
        return accs
    with open(os.path.join(BASE_DIR, "config", "accounts.json")) as f:
        return json.load(f)["accounts"]


def _resync_flags(conn, account_id, flags_map):
    """Obojsmerný flag resync podľa servera (unread + starred). read→unread = vyžiadať spracovanie
    (ai_done=0). V6 F0.3: maily s čakajúcim zápisom (pending_writes) sa PRESKOČIA — server ešte
    nemá náš stav, prepísali by sme rozhodnutie usera. Zmeny → audit (actor=sync)."""
    from src.modules import audit, pending, policy, autoproc
    skip = pending.pending_uids(conn, account_id)
    n = skipped = starred_new = 0
    for uid, flags in flags_map.items():
        if uid in skip:
            skipped += 1
            continue
        unread = 0 if "\\Seen" in flags else 1
        starred = 1 if "\\Flagged" in flags else 0
        cur = conn.execute(
            "SELECT rowid, id, user_id, from_addr, unread, starred FROM emails WHERE account_id=? AND raw_uid=?",
            (account_id, uid)).fetchone()
        if cur is None or (cur["unread"] == unread and (cur["starred"] or 0) == starred):
            continue
        if starred == 1 and not (cur["starred"] or 0):   # V6 F1.2: hviezdička 0→1 → policy watch/star
            if policy.on_star(conn, cur["user_id"], cur):
                starred_new += 1
        if cur["unread"] != unread and unread == 1:   # prečítaná → neprečítaná = znova spracovať
            conn.execute(
                "UPDATE emails SET unread=1, ai_done=0, starred=?, flags=? WHERE account_id=? AND raw_uid=?",
                (starred, flags, account_id, uid))
        else:
            conn.execute(
                "UPDATE emails SET unread=?, starred=?, flags=? WHERE account_id=? AND raw_uid=?",
                (unread, starred, flags, account_id, uid))
            if cur["unread"] == 1 and unread == 0:   # F1 (5. 11. 2026): prečítané na serveri → pending návrh 'none' zahodiť
                autoproc.dismiss_none(conn, cur["user_id"], cur["id"])
        n += 1
    if n or skipped:
        uid_row = conn.execute("SELECT user_id FROM accounts WHERE id=?", (account_id,)).fetchone()
        audit.log(conn, uid_row["user_id"] if uid_row else None, "sync", "resync_flags", account_id, account_id,
                  ok=True, detail=f"changed={n} skipped_pending={skipped} star_policies={starred_new}")
    conn.commit()
    return n


def _star_hooks_for_new(conn, account, metas):
    """V6 F1.2: nové maily, ktoré prišli už s \\Flagged (upsert nastavil starred=1 prvýkrát) → policy.on_star.
    Vracia počet vytvorených policy."""
    from src.modules import policy
    n = 0
    for e in metas:
        if "\\Flagged" not in (e.get("flags") or ""):
            continue
        r = conn.execute("SELECT rowid, user_id, from_addr FROM emails WHERE id=? AND user_id=? AND account_id=?",
                         (e["id"], e.get("user_id", account.get("user_id", 1)), account["id"])).fetchone()
        if r and policy.on_star(conn, r["user_id"], r):
            n += 1
    return n


def _reconcile_archived(conn, account_id, current_uids, window_start_ts):
    """Riadky v okne (INBOX), ktoré už nie sú v aktuálnom IMAP UID-sete → archived (nič sa nemaže).
    Archivuje len riadky VLASTNENÉ týmto účtom (emails.account_id) — kópia v cudzej schránke
    stav logického mailu nemení. Navyše čistí stale email_locations tohto účtu."""
    rows = conn.execute(
        "SELECT id, raw_uid FROM emails WHERE account_id=? AND folder='INBOX' AND ts>=?",
        (account_id, window_start_ts)).fetchall()
    n = 0
    for r in rows:
        if r["raw_uid"] not in current_uids:
            conn.execute("UPDATE emails SET folder='archived' WHERE id=? AND account_id=?", (r["id"], account_id))
            n += 1
    # stale locations: kópia v tejto schránke už neexistuje (uid zmizol z okna-setu)
    stale = 0
    locs = conn.execute(
        """SELECT l.user_id, l.email_id, l.raw_uid FROM email_locations l
           JOIN emails e ON e.id = l.email_id AND e.user_id = l.user_id
           WHERE l.account_id=? AND e.ts>=?""",
        (account_id, window_start_ts)).fetchall()
    for l in locs:
        if l["raw_uid"] not in current_uids:
            db.delete_location(conn, l["user_id"], l["email_id"], account_id, l["raw_uid"])
            stale += 1
    if n or stale:
        conn.commit()
    return n


def sync_account(conn, account, settings):
    """Windowed incremental sync jedného účtu. Vracia súhrn počtov."""
    window_days = int(db.get_setting(conn, "sync.window_days"))
    db.sync_account_row(conn, account)
    state = db.get_sync_state(conn, account["id"])

    imapc = imap_client.open_inbox(account)
    try:
        print(f"▸ {account['id']} ({account['email']}) — IMAP {account['imap']['host']}, okno {window_days} dní")
        w = imap_client.search_window(imapc, window_days)
        full_resync = (state["uidvalidity"] is not None
                       and w["uidvalidity"] is not None
                       and int(state["uidvalidity"]) != int(w["uidvalidity"]))
        if full_resync:
            print(f"  ⚠️ UIDVALIDITY zmena ({state['uidvalidity']}→{w['uidvalidity']}) → plný resync okna")

        # NOVÉ UID = tie z okna, ktoré ešte nemáme v DB — union email_locations (fyzické
        # kópie vrátane catch-all duplicít) + emails (fallback pre riadky bez location)
        known = set()
        if not full_resync:
            known = {r["raw_uid"] for r in conn.execute(
                "SELECT raw_uid FROM email_locations WHERE account_id=?", (account["id"],))
                if r["raw_uid"] is not None}
            known |= {r["raw_uid"] for r in conn.execute(
                "SELECT raw_uid FROM emails WHERE account_id=? AND folder='INBOX'", (account["id"],))
                if r["raw_uid"] is not None}
        new_uids = [u for u in w["current_uids"] if u not in known]

        metas = imap_client.fetch_metas(imapc, new_uids, account)
        new = 0
        fresh = []
        for e in metas:
            exists = conn.execute("SELECT 1 FROM emails WHERE id=? AND account_id=?",
                                  (e["id"], account["id"])).fetchone()
            db.upsert_email(conn, e)
            automaty.oznac(conn, e)   # A11 (1. 12. 2026): príznak správy od automatu (emails.automat)
            overenie_odosielatela.oznac(conn, e)   # B1 (1. 12. 2026): výsledok overenia odosielateľa (emails.overenie)
            if not exists:
                new += 1
                fresh.append(e)
        _star_hooks_for_new(conn, account, fresh)   # V6 F1.2: nové maily s \\Flagged → policy watch/star
        conn.commit()

        # obojsmerný flag resync celého okna + reconcile archived
        flags_map = imap_client.fetch_flags(imapc, w["current_uids"])
        updated = _resync_flags(conn, account["id"], flags_map)
        archived = _reconcile_archived(conn, account["id"], w["current_uids"], w["window_start_ts"])

        # additívne: paperclip indikátor (BODYSTRUCTURE, neťahá telá) — nikdy nezhodí sync
        try:
            af = imap_client.fetch_attachment_flags(imapc, w["current_uids"])
            db.set_has_attachment_by_uid(conn, account["id"], af)
        except Exception as e:
            print(f"  ⚠️ attachment-flags preskočené: {type(e).__name__}: {e}")

        db.set_sync_state(conn, account["id"], w["max_uid"], w["uidvalidity"])
    finally:
        imap_client._safe_logout(imapc)

    print(f"  ✓ okno {w['win_count']} správ, {w['unseen_count']} neprečítaných | "
          f"nové: {new}, flag-zmeny: {updated}, archivované: {archived}")
    return {"new": new, "updated": updated, "archived": archived,
            "window": w["win_count"], "unseen": w["unseen_count"]}


def backfill_attachment_flags(conn=None, account=None):
    """Jednorazovo (alebo CLI) doplní emails.has_attachment cez BODYSTRUCTURE pre všetky
    INBOX maily s raw_uid. Neťahá telá. Vracia počet aktualizovaných."""
    own = conn is None
    if own:
        conn = db.init_db()
    accounts = [account] if account else load_accounts()
    total = 0
    for acc in accounts:
        rows = conn.execute(
            "SELECT raw_uid FROM emails WHERE account_id=? AND folder='INBOX' AND raw_uid IS NOT NULL",
            (acc["id"],)).fetchall()
        uids = [r["raw_uid"] for r in rows]
        if not uids:
            continue
        imapc = imap_client.open_inbox(acc)
        try:
            af = imap_client.fetch_attachment_flags(imapc, uids)
        finally:
            imap_client._safe_logout(imapc)
        n = db.set_has_attachment_by_uid(conn, acc["id"], af)
        withatt = sum(1 for v in af.values() if v)
        print(f"  ✓ {acc['id']}: {n} mailov skontrolovaných, {withatt} s prílohou")
        total += withatt
    if own:
        conn.close()
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", help=Tx("iba tento account id"))
    ap.add_argument("--attach-backfill", action="store_true",
                    help=Tx("len doplniť has_attachment (BODYSTRUCTURE), bez plného syncu"))
    args = ap.parse_args()

    if args.attach_backfill:
        print("▸ Backfill paperclip indikátora (BODYSTRUCTURE)…")
        backfill_attachment_flags()
        return

    settings = db.load_settings()
    conn = db.init_db()
    accounts = load_accounts()
    if args.account:
        accounts = [a for a in accounts if a["id"] == args.account]
        if not accounts:
            print(f"❌ account '{args.account}' nenájdený v config/accounts.json")
            return

    for acc in accounts:
        try:
            sync_account(conn, acc, settings)
        except Exception as e:
            print(f"  ❌ {acc['id']} zlyhal: {type(e).__name__}: {e}")

    print(f"--- Sync hotový, DB spolu {db.count_emails(conn)} správ ---")
    conn.close()


if __name__ == "__main__":
    main()
