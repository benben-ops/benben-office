"""F22 (8. 11. 2026) — Správa používateľov (admin): zoznam + zmazanie používateľa.

Dôvod: účty (accounts) sú owner-scoped, admin v UI nevidel cudzí účet (test-example-org, user 2) a nemal
ako ho odstrániť. Zmazanie používateľa odstráni: users riadok, sessions, api_tokens, user_modules,
user_roles, settings (per user) a jeho IMAP účty vrátane uložených hesiel (config/secrets/<id>).
Pošta, prípady, úlohy a ostatné dáta OSTÁVAJÚ (user_id zostane ako historický odkaz).
Poistky: nikdy seba, nikdy posledného admina, len admin.
"""
import json
import os

from src.store import db
from src.modules import accounts as accounts_mod, audit
from src.i18n import Tx

# HARDCODED: tabuľky, ktorých riadky „patria používateľovi" (nie dáta) – mažú sa spolu s používateľom
USER_OWNED_TABLES = ("sessions", "api_tokens", "user_modules", "user_roles", "settings")


def _is_admin(user):
    return (user or {}).get("role") == "admin"


def list_users(conn):
    """Zoznam používateľov s počtami (účty, maily, moduly) – len pre admina (kontrola v route)."""
    rows = conn.execute(
        """SELECT u.id, u.name, u.email, u.role, u.created_at,
                  (u.pw_hash IS NOT NULL) AS has_password,
                  (SELECT COUNT(*) FROM accounts a WHERE a.user_id=u.id) AS accounts,
                  (SELECT COUNT(*) FROM emails e WHERE e.user_id=u.id) AS emails,
                  (SELECT COUNT(*) FROM user_modules m WHERE m.user_id=u.id AND m.granted=1) AS modules
           FROM users u ORDER BY u.id""").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["has_password"] = bool(d.get("has_password"))
        d["account_ids"] = [a["id"] for a in conn.execute(
            "SELECT id FROM accounts WHERE user_id=? ORDER BY id", (d["id"],))]
        out.append(d)
    return out


def delete_user(conn, actor, user_id):
    """Zmaže používateľa + jeho účty/heslá/sessions/tokeny/granty/roly/settings. Vracia {ok, deleted|error}."""
    if not _is_admin(actor):
        return {"ok": False, "error": "forbidden"}
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": Tx("chýba user_id")}
    if user_id == int(actor["id"]):
        return {"ok": False, "error": Tx("nemôžeš zmazať seba")}
    target = conn.execute("SELECT id, name, email, role FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        return {"ok": False, "error": Tx("používateľ nenájdený")}
    if target["role"] == "admin":
        admins = conn.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]
        if admins <= 1:
            return {"ok": False, "error": Tx("posledného admina nemožno zmazať")}

    acc_ids = [r["id"] for r in conn.execute("SELECT id FROM accounts WHERE user_id=?", (user_id,))]
    removed_secrets = []
    for aid in acc_ids:
        db.delete_account(conn, aid, user_id)
        if accounts_mod._ID_RE.match(aid):   # rovnaká whitelist ako accounts.delete (anti-traversal)
            sp = os.path.join(accounts_mod.SECRETS_DIR, aid)
            try:
                if os.path.exists(sp):
                    os.remove(sp)
                    removed_secrets.append(aid)
            except OSError:
                pass
    for t in USER_OWNED_TABLES:
        conn.execute(f"DELETE FROM {t} WHERE user_id=?", (user_id,))
    conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    conn.commit()
    deleted = {"user_id": user_id, "email": target["email"], "name": target["name"],
               "accounts": acc_ids, "secrets_removed": removed_secrets}
    audit.log(conn, actor["id"], "ui", "admin.user_delete", f"user:{user_id}",
              detail=json.dumps(deleted, ensure_ascii=False), commit=True)
    return {"ok": True, "deleted": deleted}
