"""Sync Odoslanej pošty — IMAP priečinok Sent/Odoslané každého účtu → tabuľka sent_emails (23. 10. 2026).

LEN ČÍTANIE IMAP (EXAMINE/readonly + BODY.PEEK, žiadne STORE/COPY/APPEND). Rovnaký mechanizmus ako INBOX sync
(src/pipeline/sync.py): okno SINCE <sent.window_days> dní, nové UID → hlavičky (telá lazy pri detaile),
reconcile zmazaných v okne, UIDVALIDITY zmena → plný resync, paperclip cez BODYSTRUCTURE.
Doplnok: maily odoslané aplikáciou, ktoré server do Sent neuložil (nameserver.sk/webglobe: SMTP bez IMAP APPEND)
→ import z msg_messages (kind='email', direction='out') ako source='app' (bez tela, len predmet + úryvok).
Zaradené do cyklu „Stiahni poštu" (pipeline/run._fetch_all) za INBOX sync každého účtu; nikdy nezhodí INBOX sync.

Usage:
  python3 -m src.pipeline.sync_sent               # všetky účty
  python3 -m src.pipeline.sync_sent --account example-org-gmail
"""
import argparse
import email
import json
import socket
from datetime import datetime, timezone, timedelta
from email.utils import getaddresses, parsedate_to_datetime

from src.store import db
from src.store import db_schema_sent as sent_db
from src.connectors import imap_client
from src.i18n import Tx, Txi

SENT_HEADER_FIELDS = "(FLAGS BODY.PEEK[HEADER.FIELDS (MESSAGE-ID FROM TO CC SUBJECT DATE REFERENCES IN-REPLY-TO)])"


def app_msgid_hosts():
    """Hostitelia v Message-ID, ktoré generuje email.utils.make_msgid() na tomto stroji (smtp_client.send_mail)."""
    hosts = set()
    for fn in (socket.gethostname, socket.getfqdn):
        try:
            h = (fn() or "").strip().lower()
        except OSError:
            h = ""
        if h:
            hosts.add(h)
    return hosts


def app_message_ids(conn, user_id):
    """Message-ID mailov odoslaných aplikáciou podľa Správ (msg_messages direction='out', ext_ref='<mid>#prípad')."""
    out = set()
    for r in conn.execute(
            """SELECT m.ext_ref FROM msg_messages m JOIN msg_threads t ON t.id=m.thread_id
               WHERE m.kind='email' AND m.direction='out' AND t.case_owner_user_id=?""", (user_id,)):
        mid = (r["ext_ref"] or "").split("#", 1)[0].strip()
        if mid.startswith("<"):
            out.add(mid)
    return out


def classify_origin(message_id, app_mids, hosts):
    mid = (message_id or "").strip()
    if mid in app_mids:
        return "app"
    host = mid.rstrip(">").rsplit("@", 1)[-1].strip().lower() if "@" in mid else ""
    return "app" if host and host in hosts else "client"


def _addr_list(msg, name):
    seen, out = set(), []
    for _, a in getaddresses(msg.get_all(name, [])):
        a = (a or "").strip().lower()
        if a and "@" in a and a not in seen:
            seen.add(a); out.append(a)
    return ", ".join(out)


def parse_sent_headers(raw, uid, flags, account, folder):
    msg = email.message_from_bytes(raw)
    mid = (msg.get("Message-ID") or f"<no-id-sent-{account['id']}-{uid}>").strip()
    _, from_addr, _ = imap_client._addr_parts(msg.get("From"))
    ts = 0
    date_raw = msg.get("Date", "")
    try:
        dt = parsedate_to_datetime(date_raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = int(dt.timestamp())
    except Exception:  # noqa: BLE001 — chýbajúci/poškodený Date → ts 0 (riadok ostáva, len mimo okna)
        pass
    ref = (msg.get("In-Reply-To") or msg.get("References") or "").split()
    return {
        "user_id": int(account.get("user_id") or 1), "account_id": account["id"], "message_id": mid,
        "raw_uid": int(uid), "folder": folder, "thread_ref": ref[0].strip() if ref else None,
        "from_addr": from_addr or (account.get("email") or "").lower(),
        "to_addr": _addr_list(msg, "To"), "cc_addr": _addr_list(msg, "Cc"),
        "subject": imap_client._decode(msg.get("Subject")) or Txi("(bez predmetu)"),
        "date": date_raw, "ts": ts, "flags": flags or "",
    }


def fetch_sent_metas(imapc, uids, account, folder):
    out = []
    for chunk in imap_client._chunked(sorted(uids), 300):
        if not chunk:
            continue
        typ, data = imapc.uid("FETCH", ",".join(map(str, chunk)), SENT_HEADER_FIELDS)
        if typ != "OK" or not data:
            continue
        for part in data:
            if not isinstance(part, tuple) or part[1] is None:
                continue
            uid, flags = imap_client._uid_flags(part[0])
            if uid:
                out.append(parse_sent_headers(part[1], uid, flags, account, folder))
    return out


def find_sent_folder(imapc):
    from src.modules import policy
    return policy._find_sent_folder(imapc)


def window_days(conn):
    v = db.get_setting(conn, sent_db.SETTING_WINDOW_DAYS)
    if v is None or str(v).strip() == "":
        raise ValueError(Tx("chýba nastavenie {sent_db.SETTING_WINDOW_DAYS} (db.APP_DEFAULTS)", **{"sent_db.SETTING_WINDOW_DAYS": sent_db.SETTING_WINDOW_DAYS}))
    return int(v)


def sync_account_sent(conn, account, days=None):
    """Windowed sync Sent priečinka jedného účtu (len čítanie). Vracia súhrn.
    Výnimky spojenia/IMAP prepúšťa volajúcemu (sync_all ich loguje per účet)."""
    from src.modules import audit
    days = int(days if days is not None else window_days(conn))
    state = sent_db.get_state(conn, account["id"])
    user_id = int(account.get("user_id") or 1)
    imapc = imap_client.connect(account)
    try:
        folder = find_sent_folder(imapc)
        if not folder:
            sent_db.set_state(conn, account["id"], None, None, None, Txi("priečinok Sent nenájdený (LIST)"))
            conn.commit()
            return {"ok": False, "account": account["id"], "error": Tx("priečinok Sent nenájdený"), "folder": None}
        typ, _ = imapc.select('"%s"' % folder, readonly=True)
        if typ != "OK":
            sent_db.set_state(conn, account["id"], folder, None, None, Txi("EXAMINE {folder} zlyhal", folder=folder))
            conn.commit()
            return {"ok": False, "account": account["id"], "error": Tx("EXAMINE {folder} zlyhal", folder=folder), "folder": folder}
        uidv = imapc.untagged_responses.get("UIDVALIDITY")
        uidvalidity = int(uidv[0]) if uidv else None
        reset = 0
        if state["uidvalidity"] is not None and uidvalidity is not None and int(state["uidvalidity"]) != uidvalidity:
            reset = sent_db.reset_imap_rows(conn, account["id"])
        win = imap_client._search(imapc, "SINCE", imap_client._date_imap(days))
        current = set(win)
        window_start_ts = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
        known = sent_db.known_uids(conn, account["id"])
        new_uids = [u for u in win if u not in known]
        hosts, app_mids = app_msgid_hosts(), app_message_ids(conn, user_id)
        new = 0
        for e in fetch_sent_metas(imapc, new_uids, account, folder):
            e["origin"] = classify_origin(e["message_id"], app_mids, hosts)
            if sent_db.upsert_imap(conn, e):
                new += 1
        deleted = sent_db.delete_missing(conn, account["id"], current, window_start_ts)
        try:   # paperclip — nikdy nezhodí sync
            if new_uids:
                sent_db.set_has_attachment(conn, account["id"], imap_client.fetch_attachment_flags(imapc, new_uids))
        except Exception as ex:  # noqa: BLE001
            print(f"  ⚠️ sent attachment-flags preskočené: {type(ex).__name__}: {ex}")
        sent_db.set_state(conn, account["id"], folder, uidvalidity, len(current), None)
        if new or deleted or reset:
            audit.log(conn, user_id, "sync", "sync_sent", account["id"], account["id"], ok=True,
                      detail=f"folder={folder} window={len(current)} new={new} deleted={deleted} reset={reset}")
        conn.commit()
    finally:
        imap_client._safe_logout(imapc)
    print(f"  ✓ Sent {account['id']}: {folder} — okno {len(current)} správ, nové {new}, zmazané {deleted}")
    return {"ok": True, "account": account["id"], "folder": folder, "window": len(current),
            "new": new, "deleted": deleted, "reset": reset}


def import_app_sent(conn, user_id):
    """Doplnok: maily odoslané aplikáciou (Správy: msg_messages kind='email', direction='out') → source='app'
    pre účet podľa adresy odosielateľa (meta.from = accounts.email usera). Vracia počet nových riadkov."""
    accounts = {(a["email"] or "").lower(): a["id"] for a in db.list_accounts(conn, user_id)}
    n = 0
    for r in conn.execute(
            """SELECT m.ext_ref, m.meta, m.created_at FROM msg_messages m JOIN msg_threads t ON t.id=m.thread_id
               WHERE m.kind='email' AND m.direction='out' AND t.case_owner_user_id=? ORDER BY m.id""", (user_id,)):
        mid = (r["ext_ref"] or "").split("#", 1)[0].strip()
        if not mid.startswith("<"):
            continue
        try:
            meta = json.loads(r["meta"] or "{}")
        except ValueError:
            continue
        acc_id = accounts.get((meta.get("from") or "").strip().lower())
        if not acc_id:
            continue
        try:
            ts = int(datetime.fromisoformat(r["created_at"]).timestamp())
        except (TypeError, ValueError):
            ts = 0
        if sent_db.insert_app(conn, {
                "user_id": user_id, "account_id": acc_id, "message_id": mid, "from_addr": meta.get("from"),
                "to_addr": meta.get("to") or "", "cc_addr": "", "subject": meta.get("subject") or Txi("(bez predmetu)"),
                "date": r["created_at"], "ts": ts, "snippet": meta.get("snippet") or ""}):
            n += 1
    conn.commit()
    return n


def sync_all(conn, accounts, days=None):
    """Sent sync všetkých daných účtov + import app záznamov per user. Chyby per účet (nikdy nevyhodí)."""
    out = {}
    for acc in accounts:
        try:
            out[acc["id"]] = sync_account_sent(conn, acc, days)
        except Exception as e:  # noqa: BLE001
            msg = f"{type(e).__name__}: {str(e)[:160]}"
            print(f"  ❌ Sent {acc['id']}: {msg}")
            try:
                sent_db.set_state(conn, acc["id"], sent_db.get_state(conn, acc["id"]).get("folder"), None, None, msg)
                conn.commit()
            except Exception:  # noqa: BLE001
                conn.rollback()
            out[acc["id"]] = {"ok": False, "account": acc["id"], "error": msg}
    for uid in sorted({int(a.get("user_id") or 1) for a in accounts}):
        try:
            k = import_app_sent(conn, uid)
            if k:
                print(f"  ✓ Sent app-záznamy (user {uid}): +{k}")
            out[f"app:{uid}"] = k
        except Exception as e:  # noqa: BLE001
            conn.rollback()
            print(f"  ⚠️ Sent app-záznamy (user {uid}): {type(e).__name__}: {e}")
        from src.pipeline import reply_match   # F1 (5. 11. 2026): odpovede zo Sent → decisions reply (In-Reply-To/References)
        out[f"reply:{uid}"] = reply_match.run_safe(conn, uid)
    return out


PO_ODOSLANI_S = 6   # serveru chvíľu trvá, kým odoslanú správu uloží do priečinka Odoslané


def po_odoslani(account):
    """18. 11. 2026 (Bohuslav, TG): po odoslaní z aplikácie načítať priečinok Odoslané tohto účtu na pozadí, aby sa
    nová správa (aj s prílohami) ukázala v Odoslanej pošte hneď, nie až pri ďalšom sťahovaní pošty. Len čítanie; nikdy nevyhodí
    výnimku a odoslanie nezdržiava. Pri behoch bez vonkajších účinkov (testy, skúšobný server: OFFICE_AI_NOTIFY=0) sa nespúšťa."""
    import os
    import threading
    import time
    if os.environ.get("OFFICE_AI_NOTIFY") == "0" or not account:
        return False
    acc = dict(account)

    def beh():
        time.sleep(PO_ODOSLANI_S)
        try:
            conn = db.get_conn()
            try:
                sync_all(conn, [acc])
            finally:
                conn.close()
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ Sent po odoslaní {acc.get('id')}: {type(e).__name__}: {e}")

    threading.Thread(target=beh, daemon=True, name="sent-po-odoslani").start()
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", help=Tx("iba tento account id"))
    ap.add_argument("--days", type=int, help=Tx("okno dní (default nastavenie sent.window_days)"))
    args = ap.parse_args()
    conn = db.init_db()
    accounts = db.list_accounts(conn)
    if args.account:
        accounts = [a for a in accounts if a["id"] == args.account]
        if not accounts:
            print(f"❌ account '{args.account}' nenájdený v DB"); return
    res = sync_all(conn, accounts, args.days)
    print(json.dumps(res, ensure_ascii=False))
    conn.close()


if __name__ == "__main__":
    main()
