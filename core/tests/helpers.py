"""Testovacia infraštruktúra V6 (docs/TESTING-PROTOCOL.md).

- Dočasná DB: tests/_tmp/<name>.db (kópia data/emailtasks.db alebo prázdna cez init_db);
  aktivuje sa cez env V6_DB_PATH (db.db_path() ju rešpektuje). Produkčná DB sa nikdy nemení.
- FakeIMAP: in-memory náhrada imaplib spojenia kompatibilná s volaniami v imap_client
  (select / uid STORE|FETCH|SEARCH|COPY|MOVE / expunge / logout / list); režim fail_uids.
- Audit log sa presmeruje do tests/_tmp/actions.log (nie logs/actions.log).
"""
import contextlib
import email
import imaplib
import os
import re
import shutil
import sqlite3
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
TMP_DIR = os.path.join(BASE_DIR, "tests", "_tmp")
PROD_DB = os.path.join(BASE_DIR, "data", "emailtasks.db")
TEST_ACCOUNT_ID = "test-example-org"       # jediný účet povolený pre live testy
TEST_USER_ID = 2

from src.store import db  # noqa: E402
from src.modules import audit  # noqa: E402
from src.modules import ai_motor_stav  # noqa: E402

# 19. 11. 2026: testy nikdy nezapisujú platnosť prihlásenia AI motora do priečinka skenov inštalácie (zápis robí ai_motor.status()
# v plnom režime; tu sa mu berie priečinok). tests/test_stroj_ukony.py si pre svoju skúšku dáva dočasný priečinok.
ai_motor_stav._priecinok_skenu = lambda: ""

# 25. 11. 2026: ak je tests/_tmp odkaz do pamäte (/dev/shm) a priečinok založil tento beh (alebo ho zanechal prerušený beh), zmaže sa
# pri skončení procesu – aj pri `python3 -m unittest discover` bez tests/run_tests.py (run_tests.prevezmi_pamat).
# 25. 11. 2026 (nález N4 opakovanej skúšky 0.18.11): v kópii aj samostatný beh jedného testu založí tests/_tmp ako odkaz do pamäte
# (run_tests.docasne_do_pamate – rovnaké pravidlá ako tests/run_tests.py), nie obyčajný priečinok na disku.
from tests import run_tests as _run_tests  # noqa: E402
if _run_tests.docasne_do_pamate() is None:
    _run_tests.prevezmi_pamat()


def redirect_audit_log(path=None):
    """Súborový audit → tests/_tmp/actions.log (unit testy nešpinia logs/)."""
    os.makedirs(TMP_DIR, exist_ok=True)
    audit.ACTIONS_LOG = path or os.path.join(TMP_DIR, "actions.log")
    audit._logger = None
    # 20. 11. 2026: zapisovač si drží súbor, ktorý otvoril ako prvý – bez jeho zatvorenia presmerovanie nič nezmenilo
    # (riadky testov končili v logs/actions.log inštalácie, ak ho skorší test otvoril tam)
    lg = audit.logging.getLogger("v6.actions")
    for h in list(lg.handlers):
        lg.removeHandler(h); h.close()


def prilohy_do_docasneho(test):
    """20. 11. 2026: prílohy, ktoré test uloží (messages.save_attachment, db.save_attachments), idú do
    tests/_tmp/prilohy-<trieda testu>/data/attachments – nie do data/attachments inštalácie. Na čas testu sa zmení koreň,
    od ktorého jadro počíta cesty príloh (db.BASE_DIR); po teste sa vráti. Databáza testu má vlastnú úplnú cestu (V6_DB_PATH).
    Volať až po príprave databázy; vráti dočasný koreň."""
    koren = os.path.join(TMP_DIR, "prilohy-" + type(test).__name__)
    shutil.rmtree(koren, ignore_errors=True)
    os.makedirs(koren)
    povodny = db.BASE_DIR
    db.BASE_DIR = koren
    test.addCleanup(setattr, db, "BASE_DIR", povodny)
    return koren


def use_db(path):
    os.environ["V6_DB_PATH"] = path
    return path


def tmp_db(name, from_prod=False):
    """Vytvorí (a aktivuje) dočasnú DB. from_prod=True → kópia data/emailtasks.db (read-only zdroj)."""
    os.makedirs(TMP_DIR, exist_ok=True)
    path = os.path.join(TMP_DIR, f"{name}.db")
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(path + suffix):
            os.remove(path + suffix)
    if from_prod:
        src = sqlite3.connect(f"file:{PROD_DB}?mode=ro", uri=True)
        dst = sqlite3.connect(path)
        src.backup(dst)          # konzistentná kópia aj počas behu servera
        dst.close(); src.close()
    return use_db(path)


def prod_counts(tables=("emails", "accounts", "cases", "sessions", "users")):
    """Read-only baseline z produkčnej DB (V6 kópia V5 stavu)."""
    c = sqlite3.connect(f"file:{PROD_DB}?mode=ro", uri=True)
    try:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    finally:
        c.close()


def init_db_isolated():
    """init_db nad aktívnou dočasnou DB bez seedu účtov z config/accounts.json."""
    orig = db.migrate_accounts_from_json
    db.migrate_accounts_from_json = lambda conn: 0
    try:
        return db.init_db()
    finally:
        db.migrate_accounts_from_json = orig


def seed_account(conn, acc_id="acc-test", user_id=1, email="tester@example.test", host="imap.example.test"):
    db.sync_account_row(conn, {
        "id": acc_id, "user_id": user_id, "email": email, "kind": "imap",
        "imap": {"host": host, "port": 993}, "smtp": {"host": host, "port": 587},
        "secret_ref": "config/secrets/NEEXISTUJE-fake", "capabilities": {"email": True},
    })


def seed_mail(conn, acc_id, uid, user_id=1, flags="", unread=None, folder="INBOX", msg_id=None,
              subject=None, from_addr="sender@example.test", body="", ts=None):
    """Vloží mail + email_locations. Vracia rowid. body != "" → triage nefetchuje telo z IMAP (F2 testy)."""
    msg_id = msg_id or f"<test-{acc_id}-{uid}@example.test>"
    if unread is None:
        unread = 0 if "\\Seen" in flags else 1
    db.upsert_email(conn, {
        "id": msg_id, "user_id": user_id, "account_id": acc_id, "from_addr": from_addr,
        "from_name": "Tester", "domain": from_addr.split("@")[-1], "to_addr": "me@example.test",
        "subject": subject or f"Test {uid}", "date": "", "ts": ts or int(time.time()), "snippet": body[:120], "body": body,
        "folder": folder, "flags": flags, "raw_uid": uid, "unread": unread,
    })
    conn.commit()
    return conn.execute("SELECT rowid FROM emails WHERE id=? AND user_id=?", (msg_id, user_id)).fetchone()[0]


def mail_row(conn, rowid):
    return conn.execute("SELECT rowid, * FROM emails WHERE rowid=?", (rowid,)).fetchone()


# ── Fake IMAP ────────────────────────────────────────────────────────────────
class FakeIMAP:
    """In-memory IMAP schránka. msgs = {uid: set(flags)} v INBOXe; presunuté správy v .folders.
    fail_uids: STORE/MOVE/COPY na uid-set obsahujúci tieto uid vyhodí imaplib.IMAP4.error.
    fail_all: každý zápis zlyhá (simulácia výpadku)."""

    def __init__(self, flags=None, fail_uids=(), fail_all=False, with_all_folder=True, sent=None, meta=None,
                 fail_append=False):
        self.msgs = {int(u): set(f) for u, f in (flags or {}).items()}
        # 23. 10. 2026 (sent_append): APPEND do Sent — fail_append=True → imaplib.IMAP4.error; appended = [(mailbox, flags, ts, bytes)]
        self.fail_append = fail_append
        self.appended = []
        self.folders = {}
        # V6 F4 (maintenance): meta = {uid: {"size": int, "from": "adresa", "date": datetime|None, "raw": bytes}}
        self.meta = {int(u): dict(m) for u, m in (meta or {}).items()}
        # V6 F1: priečinok Sent (special-use \\Sent) = {uid: header_bytes (To/Cc riadky)}
        self.sent = {int(u): h for u, h in (sent or {}).items()}
        self.sent_name = "Sent"
        self.fail_uids = set(int(u) for u in fail_uids)
        self.fail_all = fail_all
        self.with_all_folder = with_all_folder
        self.calls = []
        self.selected, self.readonly, self.logged_out = None, None, False
        self.untagged_responses = {"UIDVALIDITY": [b"1"]}

    # -- pomocné --
    def _parse_uidset(self, uidset):
        out = []
        top = max(self.msgs) if self.msgs else 1
        for part in str(uidset).split(","):
            if ":" in part:
                a, b = part.split(":")
                a, b = (top if a == "*" else int(a)), (top if b == "*" else int(b))
                out.extend(range(a, b + 1))
            elif part.strip():
                out.append(int(part))
        return out

    def _m(self, u, key, default=None):
        return self.meta.get(u, {}).get(key, default)

    def _raw(self, u):
        raw = self._m(u, "raw")
        if raw is None:
            raw = (f"From: {self._m(u, 'from', 'sender@example.test')}\r\nSubject: Test {u}\r\n"
                   f"Message-ID: <fake-{u}@example.test>\r\n\r\nbody {u}\r\n").encode()
        return raw

    def _search_generic(self, crit):
        """V6 F4: UNFLAGGED / UNSEEN / FROM "x" / SUBJECT "x" / BEFORE|SINCE dd-Mon-yyyy nad INBOX (self.msgs + meta)."""
        from datetime import datetime as _dt
        found = list(self.msgs)
        i = 0
        while i < len(crit):
            c = str(crit[i]).upper()
            if c == "UNFLAGGED":
                found = [u for u in found if "\\Flagged" not in self.msgs[u]]
            elif c == "UNSEEN":
                found = [u for u in found if "\\Seen" not in self.msgs[u]]
            elif c in ("FROM", "SUBJECT"):
                needle = str(crit[i + 1]).strip('"').lower(); i += 1
                found = [u for u in found if needle in str(self._m(u, c.lower(), "")).lower()]
            elif c == "HEADER":                                   # HEADER <name> <value> (sent_append: Message-ID)
                hname, needle = str(crit[i + 1]), str(crit[i + 2]).strip('"'); i += 2
                found = [u for u in found if (email.message_from_bytes(self._raw(u)).get(hname) or "").strip() == needle]
            elif c in ("BEFORE", "SINCE"):
                d = _dt.strptime(str(crit[i + 1]).strip('"'), "%d-%b-%Y").date(); i += 1
                def _ok(u, c=c, d=d):
                    md = self._m(u, "date")
                    if md is None:
                        return False
                    md = md.date() if hasattr(md, "date") else md
                    return md < d if c == "BEFORE" else md >= d
                found = [u for u in found if _ok(u)]
            i += 1
        return found

    def _maybe_fail(self, cmd, uids):
        bad = [u for u in uids if u in self.fail_uids]
        if self.fail_all or bad:
            raise imaplib.IMAP4.error(f"{cmd} failed for uid {bad or 'ALL'}")

    # -- imaplib API --
    def select(self, folder="INBOX", readonly=False):
        self.selected, self.readonly = folder.strip('"'), readonly
        return "OK", [str(len(self.msgs)).encode()]

    def list(self):
        rows = [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Trash) "/" "Trash"']
        if self.with_all_folder:
            rows.append(b'(\\HasNoChildren \\All) "/" "All Mail"')
        if self.sent:
            rows.append(('(\\HasNoChildren \\Sent) "/" "%s"' % self.sent_name).encode())
        return "OK", rows

    def uid(self, cmd, *args):
        cmd = cmd.upper()
        self.calls.append((cmd,) + tuple(args))
        if cmd == "STORE":
            uidset, mode, spec = args[0], args[1], args[2]
            uids = self._parse_uidset(uidset)
            if self.readonly:
                raise imaplib.IMAP4.error("STORE on read-only mailbox")
            self._maybe_fail(cmd, uids)
            flags = set(re.findall(r"\\[A-Za-z]+", spec))
            for u in uids:
                if u in self.msgs:
                    (self.msgs[u].update if mode.startswith("+") else self.msgs[u].difference_update)(flags)
            return "OK", [b""]
        if cmd == "FETCH":
            uids = self._parse_uidset(args[0])
            if self.selected == self.sent_name and self.sent:   # header fetch v Sent (policy.sent_whitelist)
                out = []
                for i, u in enumerate(uids, 1):
                    if u in self.sent:
                        out.append((f"{i} (UID {u} BODY[HEADER.FIELDS (TO CC)] {{{len(self.sent[u])}}}".encode(), self.sent[u]))
                        out.append(b")")
                return "OK", out
            spec = str(args[1]) if len(args) > 1 else ""
            if "HEADER.FIELDS (MESSAGE-ID)" in spec:                            # 25. 11. 2026: maintenance._chranene_uids
                out = []
                for i, u in enumerate(uids, 1):
                    if u in self.msgs:
                        mid = email.message_from_bytes(self._raw(u)).get("Message-ID") or ""
                        hdr = (f"Message-ID: {mid}\r\n\r\n" if mid else "\r\n").encode()
                        out.append((f"{i} (UID {u} BODY[HEADER.FIELDS (MESSAGE-ID)] {{{len(hdr)}}}".encode(), hdr))
                        out.append(b")")
                return "OK", out
            if "RFC822.SIZE" in spec or "HEADER.FIELDS (FROM)" in spec:       # V6 F4 maintenance.report/cleanup
                out = []
                for i, u in enumerate(uids, 1):
                    if u not in self.msgs:
                        continue
                    size = int(self._m(u, "size", len(self._raw(u))))
                    if "HEADER.FIELDS (FROM)" in spec:
                        hdr = f"From: {self._m(u, 'from', 'sender@example.test')}\r\n\r\n".encode()
                        out.append((f"{i} (UID {u} RFC822.SIZE {size} BODY[HEADER.FIELDS (FROM)] {{{len(hdr)}}}".encode(), hdr))
                        out.append(b")")
                    else:
                        out.append(f"{i} (UID {u} RFC822.SIZE {size})".encode())
                return "OK", out
            if "BODY.PEEK[]" in spec or spec.strip("()") in ("RFC822", "BODY[]"):   # V6 F4 mbox záloha
                out = []
                for i, u in enumerate(uids, 1):
                    if u in self.msgs:
                        raw = self._raw(u)
                        out.append((f"{i} (UID {u} BODY[] {{{len(raw)}}}".encode(), raw))
                        out.append(b")")
                return "OK", out
            return "OK", [f"{i} (UID {u} FLAGS ({' '.join(sorted(self.msgs[u]))}))".encode()
                          for i, u in enumerate(uids, 1) if u in self.msgs]
        if cmd == "SEARCH":
            crit = [a for a in args if a]
            if self.selected == self.sent_name and self.sent:
                uids = sorted(self.sent)
                if crit and str(crit[0]).upper() == "HEADER":        # HEADER <name> <value> nad Sent (sent_append idempotencia)
                    hname, needle = str(crit[1]), str(crit[2]).strip('"')
                    uids = [u for u in uids if (email.message_from_bytes(self.sent[u]).get(hname) or "").strip() == needle]
                return "OK", [" ".join(str(u) for u in uids).encode()]
            found = self._search_generic(crit)
            return "OK", [" ".join(str(u) for u in sorted(found)).encode()]
        if cmd in ("MOVE", "COPY"):
            uidset, dest = args[0], args[1].strip('"')
            uids = self._parse_uidset(uidset)
            self._maybe_fail(cmd, uids)
            for u in uids:
                if u in self.msgs:
                    self.folders.setdefault(dest, {})[u] = set(self.msgs[u])
                    if cmd == "MOVE":
                        del self.msgs[u]
            return "OK", [b""]
        raise imaplib.IMAP4.error(f"FakeIMAP: nepodporovaný príkaz {cmd}")

    def append(self, mailbox, flags, date_time, message):
        """23. 10. 2026 (sent_append): APPEND do Sent → nový UID + [APPENDUID]; iný priečinok → NO [TRYCREATE]."""
        name = str(mailbox).strip('"')
        self.calls.append(("APPEND", name, flags, date_time))
        if self.fail_all or self.fail_append:
            raise imaplib.IMAP4.error("APPEND failed (simulated)")
        if name != self.sent_name:
            return "NO", [b"[TRYCREATE] Mailbox does not exist"]
        uid = max(list(self.sent) + [200]) + 1
        self.sent[uid] = bytes(message)
        self.appended.append((name, flags, date_time, bytes(message)))
        return "OK", [b"[APPENDUID 1 %d] Append completed." % uid]

    def expunge(self):
        for u in [u for u, f in self.msgs.items() if "\\Deleted" in f]:
            del self.msgs[u]
        return "OK", [b""]

    def logout(self):
        self.logged_out = True
        return "BYE", [b""]


@contextlib.contextmanager
def patched_imap(fake=None, connect_error=None):
    """Nahradí imap_client.connect → vracia fake (alebo vyhodí connect_error)."""
    from src.connectors import imap_client
    orig = imap_client.connect

    def _connect(account):
        if connect_error:
            raise connect_error
        return fake
    imap_client.connect = _connect
    try:
        yield fake
    finally:
        imap_client.connect = orig


def audit_rows(conn, action=None, target=None):
    sql, args = "SELECT * FROM audit_log WHERE 1=1", []
    if action:
        sql += " AND action=?"; args.append(action)
    if target:
        sql += " AND target=?"; args.append(target)
    return conn.execute(sql + " ORDER BY id", args).fetchall()


def potvrd_ako_clovek(user_id, token, actor="chat"):
    """30. 11. 2026 (bezpečnostné opravy – vlna 1, O6): potvrdenie návrhu tak, ako ho dá človek – s overeným pôvodom (relácia prehliadača).
    Bez neho `orchestrator.confirm_action` nevykoná akcie meniace hranice komunikačnej poistky a návrh potvrdí len aktér, ktorý ho vytvoril.
    Testy, ktoré skúšajú samotnú akciu (jej overenia, zápis, audit), potvrdzujú tadiaľto; meno aktéra ide do akcie bez zmeny."""
    from src.ai import orchestrator
    from src.modules import povod
    with povod.s_povodom("relacia", user_id):
        return orchestrator.confirm_action(user_id, token, actor=actor)
