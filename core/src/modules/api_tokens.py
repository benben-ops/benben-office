"""API tokeny (V6 F4) — Bearer autentifikácia pre MCP (scripts/v6_mcp.py) a CLI popri cookie session.

Spec docs/V6-SPEC.md §2 (api_tokens) a §3/F4 bod 3. Plaintext token sa vráti LEN raz pri vytvorení;
DB drží SHA-256 hash. scopes: `read` (GET + READ akcie orchestrátora) | `write` (aj návrhy + confirm; zahŕňa read).
Tokeny sa spravujú výhradne cez prihlásenú session (UI Settings › API tokeny), nikdy cez iný token.
Funkcie NEcommitujú (commit robí volajúci) — výnimka verify() (last_used).
"""
import hashlib
import secrets
import time
from src.i18n import Tx

SCOPES = ("read", "write", "telegram")   # telegram (F10, 12. 10. 2026): len tg_* akcie + /api/chat/confirm — token Telegram Business mosta
PREFIX = "v6_"            # rozpoznateľný tvar (v logoch/secret scanneroch), plaintext = PREFIX + 43 znakov urlsafe
TOKEN_BYTES = 32
LABEL_MAX = 80


def _now():
    return int(time.time())


def _hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def norm_scopes(scopes):
    """'read,write' | ['write'] → zoradený zoznam platných scope; write implikuje read; prázdne → ['read'].
    ValueError pri neznámom scope."""
    if isinstance(scopes, str):
        scopes = scopes.replace(";", ",").split(",")
    s = {str(x).strip().lower() for x in (scopes or []) if str(x).strip()}
    bad = s - set(SCOPES)
    if bad:
        raise ValueError(Tx("neznámy scope: {1} (povolené: {2})", **{"1": ', '.join(sorted(bad)), "2": ', '.join(SCOPES)}))
    if not s:
        s = {"read"}
    if "write" in s or "telegram" in s:   # F10 (12. 10. 2026): telegram = most (tg_* akcie + confirm), implikuje read
        s.add("read")
    return sorted(s, key=SCOPES.index)


def create(conn, user_id, label, scopes=("read",)):
    """Vytvorí token. → {token (PLAINTEXT, zobraz raz), token_hash, label, scopes, created_at}."""
    label = " ".join(str(label or "").split())[:LABEL_MAX] or "token"
    sc = norm_scopes(scopes)
    token = PREFIX + secrets.token_urlsafe(TOKEN_BYTES)
    h, now = _hash(token), _now()
    conn.execute(
        "INSERT INTO api_tokens(token_hash, user_id, label, scopes, created_at, last_used, revoked) VALUES (?,?,?,?,?,NULL,0)",
        (h, int(user_id), label, ",".join(sc), now))
    return {"token": token, "token_hash": h, "label": label, "scopes": sc, "created_at": now}


def verify(conn, token):
    """→ (user_id, scopes) pre platný neodvolaný token, inak None. Aktualizuje last_used (commit)."""
    token = (token or "").strip()
    if not token.startswith(PREFIX) or len(token) < len(PREFIX) + 20:
        return None
    h = _hash(token)
    r = conn.execute("SELECT user_id, scopes, revoked FROM api_tokens WHERE token_hash=?", (h,)).fetchone()
    if not r or r["revoked"]:
        return None
    conn.execute("UPDATE api_tokens SET last_used=? WHERE token_hash=?", (_now(), h))
    conn.commit()
    try:
        scopes = norm_scopes(r["scopes"])
    except ValueError:
        scopes = ["read"]
    return int(r["user_id"]), scopes


def revoke(conn, user_id, token_hash):
    """Odvolá token usera (podľa plného hashu alebo prefixu ≥ 12 znakov). True = odvolaný teraz."""
    th = (token_hash or "").strip().lower()
    if len(th) < 12:
        return False
    cur = conn.execute("UPDATE api_tokens SET revoked=1 WHERE user_id=? AND revoked=0 AND token_hash LIKE ?",
                       (int(user_id), th + "%"))
    return cur.rowcount > 0


def list_for_user(conn, user_id, include_revoked=False):
    q = "SELECT token_hash, label, scopes, created_at, last_used, revoked FROM api_tokens WHERE user_id=?"
    if not include_revoked:
        q += " AND revoked=0"
    return [{"id": r["token_hash"][:12], "label": r["label"], "scopes": r["scopes"].split(","),
             "created_at": r["created_at"], "last_used": r["last_used"], "revoked": bool(r["revoked"])}
            for r in conn.execute(q + " ORDER BY created_at DESC", (int(user_id),))]


def has_scope(scopes, scope):
    return scope in (scopes or [])
