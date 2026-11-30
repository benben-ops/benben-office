"""IMAP účty — CRUD + správa secretov (owner-scoped). DB = zdroj pravdy.

Heslo (App Password) sa drží v config/secrets/{id} (chmod 600, gitignored), nikdy v DB.
Plné šifrovanie at-rest je odložené na 4A-6 (na jednom boxe bez KMS by kľúč ležal vedľa).
Žiadne Google API — čistý imaplib cez imap_client.
"""
import os
import re

from src.store import db
from src.connectors import imap_client
from src.i18n import Tx

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SECRETS_DIR = os.path.join(BASE_DIR, "config", "secrets")
# id účtu = krátky kód do názvu súboru secret-u → prísna whitelist (anti-traversal)
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,48}$")

# Presety známych poskytovateľov (UI ich predvyplní; user môže prepísať)
PRESETS = {
    "gmail": {"imap_host": "imap.gmail.com", "imap_port": 993, "smtp_host": "smtp.gmail.com", "smtp_port": 587},
}


def _secret_rel(account_id):
    """Relatívna cesta secretu (rovnaký tvar ako pôvodný secret_ref)."""
    return os.path.join("config", "secrets", account_id)


def list_for_user(user_id):
    """Účty usera pre UI (BEZ hesla — len indikátor has_secret)."""
    conn = db.get_conn()
    try:
        out = []
        for a in db.list_accounts(conn, user_id):
            sref = a["secret_ref"] or ""
            sp = sref if os.path.isabs(sref) else os.path.join(BASE_DIR, sref)
            out.append({
                "id": a["id"], "email": a["email"], "kind": a["kind"],
                "imap_host": a["imap"]["host"], "imap_port": a["imap"]["port"],
                "smtp_host": a["smtp"]["host"], "smtp_port": a["smtp"]["port"],
                "has_secret": bool(sref) and os.path.exists(sp),
            })
        return {"ok": True, "accounts": out}
    finally:
        conn.close()


def _validate(data):
    """Spoločná validácia + normalizácia form polí. Vracia (fields, error)."""
    aid = (data.get("id") or "").strip().lower()
    if not _ID_RE.match(aid):
        return None, Tx("neplatné id účtu (povolené: a-z 0-9 . _ - , 2–49 znakov)")
    email = (data.get("email") or "").strip()
    if "@" not in email:
        return None, Tx("neplatný e-mail")
    try:
        imap_port = int(data.get("imap_port") or 993)
        smtp_port = int(data.get("smtp_port") or 587)
    except (TypeError, ValueError):
        return None, Tx("porty musia byť čísla")
    imap_host = (data.get("imap_host") or "").strip()
    if not imap_host:
        return None, Tx("chýba IMAP host")
    return {
        "id": aid, "email": email, "kind": (data.get("kind") or "imap").strip(),
        "imap_host": imap_host, "imap_port": imap_port,
        "smtp_host": (data.get("smtp_host") or "").strip(), "smtp_port": smtp_port,
    }, None


def save(user_id, data):
    """Vytvorí/upraví účet (owner-scoped). Pri novom účte je App Password povinné;
    pri úprave prázdne heslo = nechať pôvodné."""
    fields, err = _validate(data)
    if err:
        return {"ok": False, "error": err}
    conn = db.get_conn()
    try:
        existing = conn.execute("SELECT user_id FROM accounts WHERE id=?", (fields["id"],)).fetchone()
        if existing and existing["user_id"] != user_id:
            return {"ok": False, "error": Tx("účet s týmto id už existuje (patrí inému užívateľovi)")}
        secret = "".join((data.get("secret") or "").split())  # App Password býva s medzerami
        sref = _secret_rel(fields["id"])
        if secret:
            if len(secret) < 6:
                return {"ok": False, "error": Tx("App Password musí mať aspoň 6 znakov")}
            os.makedirs(SECRETS_DIR, exist_ok=True)
            sp = os.path.join(BASE_DIR, sref)
            with open(sp, "w") as f:
                f.write(f"{fields['email']} {secret}\n")
            os.chmod(sp, 0o600)
        elif not existing:
            return {"ok": False, "error": Tx("pri novom účte treba zadať App Password")}
        fields.update({"user_id": user_id, "secret_ref": sref, "capabilities": {"email": True}})
        db.upsert_account_fields(conn, fields)
        return {"ok": True, "id": fields["id"]}
    finally:
        conn.close()


def delete(user_id, account_id):
    """Owner-scoped zmazanie účtu + jeho secretu. Pošta v DB ostáva (nemaže sa)."""
    account_id = (account_id or "").strip().lower()
    conn = db.get_conn()
    try:
        ok = db.delete_account(conn, account_id, user_id)
    finally:
        conn.close()
    if not ok:
        return {"ok": False, "error": Tx("účet nenájdený")}
    if _ID_RE.match(account_id):  # bezpečné zmazanie secret súboru
        sp = os.path.join(SECRETS_DIR, account_id)
        try:
            if os.path.exists(sp):
                os.remove(sp)
        except OSError:
            pass
    return {"ok": True}


def test(user_id, data):
    """Otestuje pripojenie. Dva režimy:
    - form-test (prišli email/imap_host) → test pred uložením, použijú sa zadané polia;
      bez hesla v body sa skúsi uložený secret (ak účet existuje a patrí userovi).
    - row-test (len id) → načíta uložený účet z DB (owner-scoped) + jeho uložený secret."""
    # ── row-test: iba id, bez form polí → uložený účet ──
    if not (data.get("email") or data.get("imap_host")):
        aid = (data.get("id") or "").strip().lower()
        if not _ID_RE.match(aid):
            return {"ok": False, "error": Tx("neplatné id účtu")}
        conn = db.get_conn()
        try:
            acct = db.get_account(conn, aid, user_id)
        finally:
            conn.close()
        if not acct:
            return {"ok": False, "error": Tx("účet nenájdený")}
        return imap_client.test_connection(acct, password=None)  # heslo zo secret_ref
    # ── form-test: plné polia (test pred uložením) ──
    fields, err = _validate(data)
    if err:
        return {"ok": False, "error": err}
    secret = "".join((data.get("secret") or "").split())
    password = secret or None
    if password is None:
        conn = db.get_conn()
        try:
            owned = conn.execute("SELECT 1 FROM accounts WHERE id=? AND user_id=?",
                                 (fields["id"], user_id)).fetchone()
        finally:
            conn.close()
        if not owned:
            return {"ok": False, "error": Tx("zadaj App Password (účet ešte neexistuje)")}
    acct = {
        "id": fields["id"], "email": fields["email"],
        "imap": {"host": fields["imap_host"], "port": fields["imap_port"]},
        "secret_ref": _secret_rel(fields["id"]),
    }
    return imap_client.test_connection(acct, password=password)
