"""IMAP APPEND odoslaného mailu do priečinka Sent (23. 10. 2026, súhlas Bohuslava TG „Áno, aj spätne").

Prečo: nameserver.sk / webglobe účty po SMTP odoslaní správu do Sent NEuložia (Gmail áno). Maily odoslané aplikáciou
tak chýbali v poštovom klientovi aj v tabuľke sent_emails (len záznam source='app' bez tela).

Dva toky:
  1. append_after_send(account, msg, mid)  — hook zo smtp_client.send_mail PO úspešnom SMTP odoslaní. FAIL-OPEN:
     žiadna chyba (IMAP, DB, priečinok) nezhodí odoslanie ani sa nevráti volajúcemu — len audit + log.
     Gmail účet (imap/smtp host gmail.com|googlemail.com) → preskočené, audit `sent_append_skipped_gmail`.
     Názov Sent priečinka: nastavenie `sent.folder.<account_id>` (user usera účtu); ak chýba → IMAP LIST
     (policy._find_sent_folder) a uloží sa. Bez tichého fallbacku: nenájdený priečinok → audit `sent_append_failed`.
     Flag \\Seen, INTERNALDATE = hlavička Date. Audit `sent_append` (account, Message-ID, folder, uid z APPENDUID).
  2. backfill(conn, accounts, dry_run)  — spätné doplnenie historických mailov source='app' ne-Gmail účtov.
     Plný obsah (hlavičky + telo + prílohy) = prijatá kópia (Cc user_c5fea@gmail.com) v inom účte usera
     (tabuľka emails, rovnaký Message-ID) → BODY.PEEK[] (len čítanie) → odstránenie transportných hlavičiek
     (Received, Delivered-To, …) → APPEND do Sent cieľového účtu. Bez kópie / bez povinných hlavičiek → nič,
     len výpis dôvodu. Idempotentné: Message-ID už v Sent (UID SEARCH HEADER) → preskočené. Audit `sent_append_backfill`.

Jediný IMAP zápis v tomto module je APPEND (žiadne STORE/COPY/MOVE/DELETE/EXPUNGE, INBOX sa neotvára na zápis).

Usage:
  python3 -m src.pipeline.sent_append --backfill --dry-run [--account example-org-example-trade.example]
  python3 -m src.pipeline.sent_append --backfill
"""
import argparse
import email
import imaplib
import json
import re
from email.utils import parsedate_to_datetime

from src.store import db
from src.connectors import imap_client
from src.i18n import Tx, Txi

GMAIL_HOSTS = ("gmail.com", "googlemail.com")
SETTING_FOLDER_PREFIX = "sent.folder."            # sent.folder.<account_id> = názov Sent priečinka na serveri
APPEND_FLAGS = "\\Seen"
REQUIRED_HEADERS = ("Message-ID", "Date", "From", "To", "Subject")
# transportné hlavičky prijatej kópie — v Sent nemajú čo robiť (Cc je ponechané, DKIM tiež — nič sa neprepisuje)
HOP_HEADERS = ("Received", "Delivered-To", "Return-Path", "X-Received", "Received-SPF", "Authentication-Results",
               "ARC-Seal", "ARC-Message-Signature", "ARC-Authentication-Results", "X-Google-Smtp-Source",
               "X-Gm-Message-State", "X-Gm-Gg", "X-Gm-Features", "X-Original-To", "X-Envelope-To", "X-Spam-Status",
               "X-Spam-Score", "X-Spam-Level", "X-Spam-Checker-Version", "X-Spam-Flag", "X-Spam-Report")
_APPENDUID_RE = re.compile(rb"APPENDUID\s+(\d+)\s+(\d+)")


# ── pomocné ──────────────────────────────────────────────────────────────────
def is_gmail(account):
    """Gmail podľa hostiteľa IMAP/SMTP (nie podľa názvu účtu) — Gmail ukladá odoslané sám (APPEND = duplicita)."""
    hosts = [str(((account.get(k) or {}).get("host")) or "").strip().lower() for k in ("imap", "smtp")]
    return any(h.endswith(g) for h in hosts for g in GMAIL_HOSTS if h)


def folder_setting_key(account_id):
    return SETTING_FOLDER_PREFIX + str(account_id)


def _user_id(account):
    return int(account.get("user_id") or 1)


def resolve_sent_folder(conn, imapc, account, store=True):
    """Názov Sent priečinka: nastavenie sent.folder.<id>; ak chýba → LIST (special-use \\Sent / kandidáti) a uloženie.
    Vracia (folder|None, 'setting'|'list'). Žiadny tichý fallback na INBOX."""
    key = folder_setting_key(account["id"])
    v = db.get_setting(conn, key, _user_id(account))
    if v and str(v).strip():
        return str(v).strip(), "setting"
    from src.modules import policy
    folder = policy._find_sent_folder(imapc)
    if folder and store:
        db.set_settings(conn, {key: folder}, _user_id(account))
        conn.commit()
    return folder, "list"


def message_ts(msg):
    """Unix timestamp z hlavičky Date (pre INTERNALDATE); None ak chýba/poškodená → server dá aktuálny čas."""
    try:
        return parsedate_to_datetime(msg.get("Date", "")).timestamp()
    except Exception:  # noqa: BLE001
        return None


def parse_appenduid(data):
    """UID z odpovede APPEND ([APPENDUID uidvalidity uid], RFC 4315) alebo None."""
    for part in data or []:
        if isinstance(part, (bytes, bytearray)):
            m = _APPENDUID_RE.search(part)
            if m:
                return int(m.group(2))
    return None


def append_message(imapc, folder, raw_bytes, ts):
    """APPEND bajtov správy do priečinka s \\Seen a INTERNALDATE=ts. Vracia uid (alebo None, ak server APPENDUID
    nevráti). imaplib.IMAP4.error pri NO/BAD."""
    typ, data = imapc.append('"%s"' % folder, APPEND_FLAGS, ts, raw_bytes)
    if typ != "OK":
        raise imaplib.IMAP4.error(f"APPEND {folder}: {typ} {data!r}"[:200])
    return parse_appenduid(data)


def _audit(conn, account, action, ok, detail, actor="system"):
    from src.modules import audit
    audit.log(conn, _user_id(account), actor, action, account["id"], account["id"], ok=ok, detail=detail, commit=True)


# ── 1. hook po odoslaní ───────────────────────────────────────────────────────
def append_after_send(account, msg, message_id):
    """Po úspešnom SMTP odoslaní: APPEND tej istej správy do Sent účtu (ne-Gmail). Fail-open — nikdy nevyhodí výnimku.
    Vracia dict {ok, skipped, folder, uid, error} (len na logovanie/testy, send_mail ho ignoruje)."""
    res = {"ok": False, "skipped": False, "folder": None, "uid": None, "error": None}
    conn = None
    try:
        conn = db.get_conn()
        if is_gmail(account):
            res.update(skipped=True, ok=True)
            _audit(conn, account, "sent_append_skipped_gmail", True, Txi("mid={message_id} (Gmail ukladá odoslané sám)", message_id=message_id))
            return res
        raw = msg.as_bytes() if hasattr(msg, "as_bytes") else bytes(msg)
        ts = message_ts(msg) if hasattr(msg, "get") else None
        imapc = imap_client.connect(account)
        try:
            folder, how = resolve_sent_folder(conn, imapc, account)
            res["folder"] = folder
            if not folder:
                res["error"] = Tx("priečinok Sent nenájdený (LIST)")
                _audit(conn, account, "sent_append_failed", False, f"mid={message_id} {res['error']}")
                return res
            uid = append_message(imapc, folder, raw, ts)
            res.update(ok=True, uid=uid)
            _audit(conn, account, "sent_append", True, f"mid={message_id} folder={folder} uid={uid} folder_src={how}")
            print(f"  ✓ Sent APPEND {account['id']}: {folder} uid={uid}")
        finally:
            imap_client._safe_logout(imapc)
    except Exception as e:  # noqa: BLE001 — fail-open
        res["error"] = f"{type(e).__name__}: {str(e)[:160]}"
        print(f"  ⚠️ Sent APPEND {account.get('id')}: {res['error']}")
        try:
            if conn is not None:
                _audit(conn, account, "sent_append_failed", False, f"mid={message_id} folder={res['folder']} {res['error']}")
        except Exception:  # noqa: BLE001
            pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
    return res


# ── 2. spätné doplnenie ──────────────────────────────────────────────────────
def strip_hop_headers(raw):
    """Prijatá kópia → správa pre Sent: bez transportných hlavičiek. Telo, prílohy, Message-ID, Date, From/To/Cc ostávajú."""
    msg = email.message_from_bytes(raw)
    for h in HOP_HEADERS:
        del msg[h]
    return msg, msg.as_bytes()


def missing_headers(msg):
    return [h for h in REQUIRED_HEADERS if not (msg.get(h) or "").strip()]


def _search_mid(imapc, folder, message_id):
    """UID správ s daným Message-ID v priečinku (EXAMINE, len čítanie)."""
    typ, _ = imapc.select('"%s"' % folder, readonly=True)
    if typ != "OK":
        return None
    return imap_client._search(imapc, "HEADER", "Message-ID", str(message_id))


def _fetch_raw(imapc, uids, message_id):
    """BODY.PEEK[] prvej správy, ktorej Message-ID naozaj sedí (obrana proti voľnému SEARCH)."""
    for uid in uids or []:
        typ, data = imapc.uid("FETCH", str(int(uid)), "(BODY.PEEK[])")
        if typ != "OK":
            continue
        for part in data or []:
            if isinstance(part, tuple) and part[1]:
                m = email.message_from_bytes(part[1])
                if (m.get("Message-ID") or "").strip() == message_id:
                    return part[1]
    return None


def _copy_folder_name(src_conn, folder_state):
    """emails.folder (INBOX/archived/trash) → skutočný IMAP priečinok zdrojového účtu."""
    if folder_state in (None, "", "INBOX"):
        return "INBOX"
    special = imap_client._special_folders(src_conn)
    if folder_state == "trash":
        return special.get("\\Trash") or imap_client._trash_folder(src_conn)
    return special.get("\\All") or "INBOX"      # archived


def candidates(conn, accounts, account_id=None):
    """Riadky sent_emails source='app' ne-Gmail účtov + prijatá kópia (emails, rovnaký Message-ID, ten istý user)."""
    by_id = {a["id"]: a for a in accounts}
    out = []
    for r in conn.execute("SELECT * FROM sent_emails WHERE source='app' ORDER BY ts, id"):
        acc = by_id.get(r["account_id"])
        if not acc or (account_id and acc["id"] != account_id):
            continue
        item = {"row": dict(r), "account": acc, "copy": None, "reason": None}
        if is_gmail(acc):
            item["reason"] = Tx("Gmail účet — ukladá odoslané sám, APPEND by bol duplicita")
        else:
            cp = conn.execute(
                "SELECT rowid, account_id, folder, raw_uid FROM emails WHERE user_id=? AND id=? ORDER BY rowid DESC LIMIT 1",
                (r["user_id"], r["message_id"])).fetchone()
            if cp and by_id.get(cp["account_id"]):
                item["copy"] = dict(cp)
            else:
                item["reason"] = Tx("bez plného obsahu: aplikácia uložila len úryvok (msg_messages) a prijatá kópia (Cc) nie je v žiadnom účte")
        out.append(item)
    return out


def backfill(conn, accounts, dry_run=True, account_id=None, log=print):
    """Spätné doplnenie. dry_run=True → len výpis, žiadny APPEND/audit/zmena nastavení.
    Vracia {"appended": [...], "skipped": [...], "errors": [...]} (každá položka: date, subject, account, reason/uid)."""
    by_id = {a["id"]: a for a in accounts}
    res = {"appended": [], "skipped": [], "errors": []}
    src_conns, dst_conns, dst_folders = {}, {}, {}

    def _src(acc_id):
        if acc_id not in src_conns:
            src_conns[acc_id] = imap_client.connect(by_id[acc_id])
        return src_conns[acc_id]

    def _dst(acc):
        if acc["id"] not in dst_conns:
            c = imap_client.connect(acc)
            dst_conns[acc["id"]] = c
            dst_folders[acc["id"]] = resolve_sent_folder(conn, c, acc, store=not dry_run)[0]
        return dst_conns[acc["id"]], dst_folders[acc["id"]]

    try:
        for it in candidates(conn, accounts, account_id):
            r, acc = it["row"], it["account"]
            tag = {"date": r["date"], "subject": r["subject"], "account": acc["id"], "message_id": r["message_id"]}
            if it["reason"]:
                res["skipped"].append({**tag, "reason": it["reason"]}); continue
            try:
                dst, folder = _dst(acc)
                if not folder:
                    res["errors"].append({**tag, "reason": Tx("priečinok Sent nenájdený (LIST)")}); continue
                if _search_mid(dst, folder, r["message_id"]):
                    res["skipped"].append({**tag, "reason": Tx("už je v {folder}", folder=folder)}); continue
                cp = it["copy"]
                src = _src(cp["account_id"])
                src_folder = _copy_folder_name(src, cp["folder"])
                uids = _search_mid(src, src_folder, r["message_id"]) if src_folder else None
                raw = _fetch_raw(src, uids, r["message_id"])
                if not raw:
                    res["skipped"].append({**tag, "reason": Tx("prijatá kópia už nie je na serveri ({1}:{src_folder}, stav {2})", src_folder=src_folder, **{"1": cp['account_id'], "2": cp['folder']})})
                    continue
                msg, clean = strip_hop_headers(raw)
                miss = missing_headers(msg)
                if miss:
                    res["skipped"].append({**tag, "reason": Tx("chýbajú hlavičky: ") + ", ".join(miss)}); continue
                if dry_run:
                    res["appended"].append({**tag, "uid": None, "folder": folder, "bytes": len(clean), "dry_run": True,
                                            "source": f"{cp['account_id']}:{src_folder}"})
                    continue
                uid = append_message(dst, folder, clean, message_ts(msg))
                _audit(conn, acc, "sent_append_backfill", True,
                       f"mid={r['message_id']} folder={folder} uid={uid} src={cp['account_id']}:{src_folder} bytes={len(clean)}")
                res["appended"].append({**tag, "uid": uid, "folder": folder, "bytes": len(clean), "dry_run": False,
                                        "source": f"{cp['account_id']}:{src_folder}"})
                log(f"  ✓ backfill {acc['id']} {folder} uid={uid} {r['date'][:16]} {r['subject'][:50]}")
            except Exception as e:  # noqa: BLE001 — jeden mail nikdy nezastaví beh
                err = f"{type(e).__name__}: {str(e)[:160]}"
                res["errors"].append({**tag, "reason": err})
                if not dry_run:
                    try:
                        _audit(conn, acc, "sent_append_failed", False, f"backfill mid={r['message_id']} {err}")
                    except Exception:  # noqa: BLE001
                        pass
    finally:
        for c in list(src_conns.values()) + list(dst_conns.values()):
            imap_client._safe_logout(c)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", action="store_true", help=Tx("spätné doplnenie app záznamov do IMAP Sent"))
    ap.add_argument("--dry-run", action="store_true", help=Tx("len výpis, žiadny APPEND"))
    ap.add_argument("--account", help=Tx("iba tento account id"))
    args = ap.parse_args()
    if not args.backfill:
        ap.print_help(); return
    conn = db.init_db()
    res = backfill(conn, db.list_accounts(conn), dry_run=args.dry_run, account_id=args.account)
    conn.close()
    mode = "DRY-RUN" if args.dry_run else Tx("OSTRÝ BEH")
    print(f"== backfill {mode}: doplnené {len(res['appended'])}, preskočené {len(res['skipped'])}, chyby {len(res['errors'])} ==")
    for k in ("appended", "skipped", "errors"):
        for x in res[k]:
            print(f"  [{k}] {x['account']} {str(x['date'])[:16]} | {x['subject'][:60]} | "
                  + (f"uid={x['uid']} {x['folder']} {x['bytes']} B ← {x['source']}" if k == "appended" else x["reason"]))
    print(json.dumps({k: len(v) for k, v in res.items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
