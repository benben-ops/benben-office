"""Autentifikácia — PBKDF2 heslá + DB-backed sessions. Žiadna externá závislosť (stdlib).

Model: prvá registrácia = admin (bootstrap). Po vytvorení admina môže ďalších
užívateľov pridať LEN admin. Sessions sú v DB (prežijú reštart služby).

KOMPATIBILITA (office-gateway/authgate.py a office-economy/app/ekoauth.py importujú
`src.modules.auth` a čítajú tabuľku `sessions` z tejto DB cez VLASTNÉ sqlite3 spojenie):
verejné API ostáva — SESSION_DAYS, hash_password, verify_password, create_session(conn, user_id[, days]),
get_session_user(conn, token) → {id,name,email,role}|None, delete_session(conn, token),
has_module(conn, user_id, key), has_admin, needs_bootstrap, register, login. Cookie sa volá `sid`.
V6 F5b: `sessions.last_seen` (nullable, add-only; NULL = použije sa created_at), idle timeout
(auth.idle_hours, default 24 h) a absolútny limit (auth.absolute_days, default 30 d) sú VO VNÚTRI
get_session_user — dostane ich aj authgate/ekonomika bez zmeny ich kódu. Kód nezávisí od row_factory.

ODTLAČKY RELÁCIÍ (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v2-2026-11-23.md, krok B): kľúč relácie sa v tabuľke `sessions`
drží ako odtlačok `s256:<SHA-256 kľúča>`; prehliadač má kľúč, v databáze nie je hodnota, ktorou sa dá prihlásiť.
  - Zapína nastavenie `auth.session_hash` = 1 (predvolene 0 = nové relácie sa ukladajú ako doteraz). Prepína LEN `scripts/relacie_odtlacky.py`
    (prevod existujúcich relácií a prepnutie v jednej transakcii – nikto sa nemusí znova prihlásiť).
  - Čítanie pozná OBE podoby vždy (najprv odtlačok, potom pôvodný riadok), preto sa kód dá nasadiť pred zapnutím. Hodnota so značkou `s256:`
    sa ako kľúč nikdy neprijme (inak by sa odtlačok z databázy dal použiť ako cookie).
  - PORADIE PRI NASADENÍ: procesy, ktoré tento modul importujú (brána authgate a dlaždice – zoznam v zázname
    sessions/2026-11-23-poistka-overeny-povod-aktera.md), treba po nasadení kódu REŠTARTOVAŤ a až potom zapnúť odtlačky. Proces so starým kódom
    v pamäti odtlačok nenájde a prihláseného by nepoznal.
"""
import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import datetime, timezone, timedelta

from src.store import db
from src.i18n import Tx

SESSION_DAYS = 30                 # absolútna dĺžka session (ekoauth číta ako zdieľanú konštantu)
IDLE_HOURS = 24                   # default idle timeout (settings auth.idle_hours má prednosť)
LAST_SEEN_MIN_INTERVAL_SEC = 300  # last_seen sa zapisuje max 1× za 5 min (šetrí zápisy do DB)
_PBKDF2_ITERS = 200_000


# ── Heslá ────────────────────────────────────────────────────────────────────
def hash_password(pw):
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", (pw or "").encode("utf-8"), salt, _PBKDF2_ITERS)
    return f"pbkdf2_sha256${_PBKDF2_ITERS}${salt.hex()}${dk.hex()}"


def verify_password(pw, stored):
    try:
        algo, iters, salt_hex, hash_hex = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", (pw or "").encode("utf-8"), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, AttributeError):
        return False


# ── Sessions — pomocné ───────────────────────────────────────────────────────
def _utcnow():
    return datetime.now(timezone.utc)


def _parse_ts(value):
    """ISO reťazec → aware datetime (naivný = UTC). Nečitateľné → None."""
    try:
        d = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _setting(conn, key, default):
    """Hodnota nastavenia (globálne = user 1) s fallbackom na APP_DEFAULTS. Číta cez index, nie cez
    názov stĺpca — authgate/ekoauth posielajú vlastné spojenie (row_factory nie je zaručený)."""
    val = None
    try:
        r = conn.execute("SELECT value FROM settings WHERE user_id=1 AND key=?", (key,)).fetchone()
        val = r[0] if r else None
    except sqlite3.Error:
        val = None
    if val in (None, ""):
        val = db.APP_DEFAULTS.get(key, default)
    return val


def _num(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def session_limits(conn):
    """(idle_hours, absolute_days) zo settings auth.idle_hours / auth.absolute_days (default 24 h / 30 d)."""
    return (_num(_setting(conn, "auth.idle_hours", IDLE_HOURS), IDLE_HOURS),
            _num(_setting(conn, "auth.absolute_days", SESSION_DAYS), SESSION_DAYS))


def _has_last_seen(conn):
    try:
        return any(c[1] == "last_seen" for c in conn.execute("PRAGMA table_info(sessions)"))
    except sqlite3.Error:
        return False


# ── Odtlačky relácií (krok B, 23. 11. 2026) ──────────────────────────────────
ODTLACOK_ZNACKA = "s256:"            # podoba uloženej hodnoty; kľúč relácie (secrets.token_urlsafe) dvojbodku neobsahuje
ODTLACKY_KEY = "auth.session_hash"   # 1 = nové relácie sa ukladajú ako odtlačok (prepína scripts/relacie_odtlacky.py)


def odtlacok(token):
    """Kľúč relácie → hodnota uložená v tabuľke `sessions` (`s256:` + SHA-256 v šestnástkovom zápise)."""
    return ODTLACOK_ZNACKA + hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def odtlacky_zapnute(conn):
    return str(_setting(conn, ODTLACKY_KEY, "0")).strip() == "1"


def _ulozeny_kluc(conn, token):
    """Hodnota stĺpca `token` riadku, ktorý patrí kľúču z cookie, alebo None. Najprv odtlačok, potom riadok v pôvodnej podobe
    (relácia spred zapnutia odtlačkov). Hodnota so značkou odtlačku sa ako kľúč neprijme."""
    token = str(token or "")
    if not token or token.startswith(ODTLACOK_ZNACKA):
        return None
    for kluc in (odtlacok(token), token):
        if conn.execute("SELECT 1 FROM sessions WHERE token=?", (kluc,)).fetchone():
            return kluc
    return None


def preved_relacie(conn):
    """Jednorazový prevod: každý riadok `sessions` v pôvodnej podobe → odtlačok (čas vzniku, platnosť aj posledná aktivita ostávajú).
    Necommituje – volajúci rozhodne o transakcii. → počet prevedených riadkov."""
    n = 0
    for r in conn.execute("SELECT token FROM sessions").fetchall():
        t = r[0]
        if not t or str(t).startswith(ODTLACOK_ZNACKA):
            continue
        novy = odtlacok(t)
        if conn.execute("SELECT 1 FROM sessions WHERE token=?", (novy,)).fetchone():
            conn.execute("DELETE FROM sessions WHERE token=?", (t,))      # tá istá relácia už prevedená je
        else:
            conn.execute("UPDATE sessions SET token=? WHERE token=?", (novy, t))
        n += 1
    return n


def stav_odtlackov(conn):
    """{zapnute, odtlacky, povodne} – počty riadkov podľa podoby (pre scripts/relacie_odtlacky.py a testy)."""
    odt = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE token LIKE ?", (ODTLACOK_ZNACKA + "%",)).fetchone()[0])
    vsetky = int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
    return {"zapnute": odtlacky_zapnute(conn), "odtlacky": odt, "povodne": vsetky - odt}


def _zapis_prepinac(conn, hodnota):
    conn.execute("INSERT INTO settings(user_id, key, value, updated_at) VALUES (1, ?, ?, ?) "
                 "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at", (ODTLACKY_KEY, hodnota, db._now()))


def zapni_odtlacky(conn):
    """Prevod existujúcich relácií + zapnutie nastavenia v JEDNEJ transakcii (iný proces nikdy neuvidí polovičný stav). → počet prevedených."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        n = preved_relacie(conn)
        _zapis_prepinac(conn, "1")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return n


def vypni_odtlacky(conn):
    """Nové relácie sa znova ukladajú v pôvodnej podobe. Už prevedené relácie platia ďalej (odtlačok sa späť previesť nedá)."""
    _zapis_prepinac(conn, "0")
    conn.commit()


# ── Sessions — API (kompatibilné s authgate/ekoauth) ─────────────────────────
def create_session(conn, user_id, days=SESSION_DAYS):
    token = secrets.token_urlsafe(32)
    ulozit = odtlacok(token) if odtlacky_zapnute(conn) else token   # krok B: v databáze odtlačok, volajúci (cookie) dostane kľúč
    now = _utcnow()
    exp = now + timedelta(days=days)
    if _has_last_seen(conn):
        conn.execute("INSERT INTO sessions(token, user_id, created_at, expires_at, last_seen) VALUES (?,?,?,?,?)",
                     (ulozit, user_id, now.isoformat(), exp.isoformat(), now.isoformat()))
    else:   # staršia schéma bez stĺpca (pred init_db V6) — správanie ako v5
        conn.execute("INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                     (ulozit, user_id, now.isoformat(), exp.isoformat()))
    conn.commit()
    return token


def get_session_user(conn, token):
    """Vráti {id,name,email,role} pre platný token, inak None. Neplatnú session (expires_at,
    absolútny limit od created_at, idle limit od last_seen/created_at) zmaže. Aktualizuje last_seen
    max 1× za LAST_SEEN_MIN_INTERVAL_SEC (zápis je best-effort — RO spojenie nevadí)."""
    if not token:
        return None
    token = _ulozeny_kluc(conn, token)   # krok B (23. 11. 2026): ďalej sa pracuje s hodnotou uloženou v tabuľke (odtlačok alebo pôvodná podoba)
    if not token:
        return None
    if not token.startswith(ODTLACOK_ZNACKA) and odtlacky_zapnute(conn):   # relácia v pôvodnej podobe po zapnutí odtlačkov (zapísal ju proces
        try:                                                               # so starým kódom) → prevedie sa pri prvom použití
            novy = odtlacok(token)
            conn.execute("UPDATE sessions SET token=? WHERE token=?", (novy, token))
            conn.commit()
            token = novy
        except sqlite3.Error:
            pass   # spojenie len na čítanie / zámok — relácia platí ďalej v pôvodnej podobe
    has_seen = _has_last_seen(conn)
    seen_col = "s.last_seen" if has_seen else "NULL"
    r = conn.execute(
        f"""SELECT s.expires_at, s.created_at, {seen_col}, u.id, u.name, u.email, u.role
            FROM sessions s JOIN users u ON s.user_id = u.id WHERE s.token=?""", (token,)).fetchone()
    if not r:
        return None
    expires_at, created_at, last_seen, uid, name, email, role = r[0], r[1], r[2], r[3], r[4], r[5], r[6]
    now = _utcnow()
    exp = _parse_ts(expires_at)
    if exp is None:
        return None
    idle_h, abs_d = session_limits(conn)
    created = _parse_ts(created_at) or (exp - timedelta(days=SESSION_DAYS))
    seen = _parse_ts(last_seen) or created      # last_seen NULL (v5 riadok / staršia schéma) = created_at
    expired = (exp < now
               or created + timedelta(days=abs_d) < now          # absolútny limit
               or seen + timedelta(hours=idle_h) < now)           # idle limit
    if expired:
        conn.execute("DELETE FROM sessions WHERE token=?", (token,))
        conn.commit()
        return None
    if has_seen and (last_seen is None or (now - seen).total_seconds() >= LAST_SEEN_MIN_INTERVAL_SEC):
        try:
            conn.execute("UPDATE sessions SET last_seen=? WHERE token=?", (now.isoformat(), token))
            conn.commit()
        except sqlite3.Error:
            pass   # RO spojenie / zámok — platnosť session to neovplyvní
    return {"id": uid, "name": name, "email": email, "role": role or "user"}


def delete_session(conn, token):
    if token and not str(token).startswith(ODTLACOK_ZNACKA):   # krok B: hodnota z databázy nie je kľúč – nedá sa ňou prihlásiť ani odhlásiť
        conn.execute("DELETE FROM sessions WHERE token IN (?, ?)", (str(token), odtlacok(token)))
        conn.commit()


def purge_expired(conn):
    """Zmaže neplatné sessions (expires_at, absolútny limit, idle limit). Volané pri logine a zo
    scheduleru 1× denne. Vracia počet zmazaných. ISO časy v UTC sa porovnávajú ako reťazce."""
    idle_h, abs_d = session_limits(conn)
    now = _utcnow()
    now_s, abs_cut, idle_cut = (now.isoformat(), (now - timedelta(days=abs_d)).isoformat(),
                                (now - timedelta(hours=idle_h)).isoformat())
    seen_expr = "COALESCE(last_seen, created_at)" if _has_last_seen(conn) else "created_at"
    try:
        cur = conn.execute(
            f"""DELETE FROM sessions WHERE expires_at < ? OR created_at < ?
                OR {seen_expr} < ?""", (now_s, abs_cut, idle_cut))
        conn.commit()
        return cur.rowcount if cur.rowcount is not None else 0
    except sqlite3.Error:
        return 0


# ── Modulové práva ───────────────────────────────────────────────────────────
def has_module(conn, user_id, key):
    """True ak je modul povolený adminom (modules.enabled=1) A pridelený userovi
    (user_modules.granted=1). R1: admin NEMÁ automatický bypass — používanie cez grant.
    'core' je vstavaný (vždy zapnutý, dostupný všetkým)."""
    if key == "core":
        return True
    r = conn.execute(
        """SELECT 1 FROM modules m
           JOIN user_modules um ON um.module_key = m.key AND um.user_id = ?
           WHERE m.key = ? AND m.enabled = 1 AND um.granted = 1""",
        (user_id, key)).fetchone()
    return bool(r)


# ── Registrácia / login ──────────────────────────────────────────────────────
def has_admin(conn):
    return conn.execute(
        "SELECT COUNT(*) FROM users WHERE role='admin' AND pw_hash IS NOT NULL").fetchone()[0] > 0


def needs_bootstrap():
    """True ak ešte neexistuje žiadny admin (UI ukáže 'vytvor admin účet')."""
    conn = db.get_conn()
    try:
        return not has_admin(conn)
    finally:
        conn.close()


def register(name, email, password, by_admin_user_id=None):
    """Prvá registrácia (žiadny admin) = bootstrap admina. Inak vyžaduje admin volajúceho."""
    email = (email or "").strip().lower()
    if "@" not in email:
        return {"ok": False, "error": Tx("neplatný e-mail")}
    if not password or len(password) < 8:
        return {"ok": False, "error": Tx("heslo musí mať aspoň 8 znakov")}
    conn = db.get_conn()
    try:
        if has_admin(conn):
            actor = conn.execute("SELECT role FROM users WHERE id=?", (by_admin_user_id,)).fetchone() \
                if by_admin_user_id else None
            if not actor or actor["role"] != "admin":
                return {"ok": False, "error": Tx("ďalších užívateľov môže pridať len admin")}
            role = "user"
        else:
            role = "admin"  # bootstrap: prvý účet = admin
        existing = conn.execute("SELECT id, pw_hash FROM users WHERE email=?", (email,)).fetchone()
        ph = hash_password(password)
        if existing:
            if existing["pw_hash"]:
                return {"ok": False, "error": Tx("užívateľ s týmto e-mailom už existuje")}
            conn.execute("UPDATE users SET name=?, pw_hash=?, role=? WHERE id=?",
                         (name or email, ph, role, existing["id"]))
            uid = existing["id"]
        else:
            cur = conn.execute("INSERT INTO users(name, email, pw_hash, role, created_at) VALUES (?,?,?,?,?)",
                               (name or email, email, ph, role, db._now()))
            uid = cur.lastrowid
        conn.commit()
        return {"ok": True, "user_id": uid, "role": role, "email": email}
    finally:
        conn.close()


def login(email, password):
    email = (email or "").strip().lower()
    conn = db.get_conn()
    try:
        u = conn.execute("SELECT id, name, email, pw_hash, role FROM users WHERE email=?", (email,)).fetchone()
        if not u or not u["pw_hash"] or not verify_password(password, u["pw_hash"]):
            return {"ok": False, "error": Tx("nesprávny e-mail alebo heslo")}
        purge_expired(conn)          # V6 F5b: upratanie neplatných sessions pri každom úspešnom logine
        token = create_session(conn, u["id"])
        return {"ok": True, "token": token,
                "user": {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"] or "user"}}
    finally:
        conn.close()


# ── Pozvánka (28. 9. 2026): účet bez hesla + jednorazový odkaz, heslo si užívateľ vytvorí pri prvom prihlásení ──
INVITE_DAYS = 7

def create_invite(conn, name, email, by_admin_user_id, days=INVITE_DAYS):
    """Admin vytvorí užívateľa (role user, bez hesla) a jednorazový token (settings invite.token/invite.expires).
    Vracia {ok, user_id, email, token, expires}. Nezapisuje granty modulov (tie cez /api/admin/grants)."""
    email = (email or "").strip().lower()
    if "@" not in email:
        return {"ok": False, "error": Tx("neplatný e-mail")}
    actor = conn.execute("SELECT role FROM users WHERE id=?", (by_admin_user_id,)).fetchone() if by_admin_user_id else None
    if not actor or actor["role"] != "admin":
        return {"ok": False, "error": Tx("pozvánku môže vytvoriť len admin")}
    existing = conn.execute("SELECT id, pw_hash FROM users WHERE email=?", (email,)).fetchone()
    if existing and existing["pw_hash"]:
        return {"ok": False, "error": Tx("užívateľ s týmto e-mailom už má heslo")}
    if existing:
        uid = existing["id"]
        conn.execute("UPDATE users SET name=? WHERE id=?", (name or email, uid))
    else:
        uid = conn.execute("INSERT INTO users(name, email, pw_hash, role, created_at) VALUES (?,?,?,?,?)",
                           (name or email, email, "", "user", db._now())).lastrowid
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.set_settings(conn, {"invite.token": token, "invite.expires": expires}, uid)
    return {"ok": True, "user_id": uid, "email": email, "token": token, "expires": expires}


def invite_lookup(conn, token):
    """Platná pozvánka → {ok, user_id, email, name}; inak {ok: False, error}."""
    if not token or len(token) < 20:
        return {"ok": False, "error": Tx("neplatná pozvánka")}
    r = conn.execute("""SELECT s.user_id, u.email, u.name, u.pw_hash,
                               (SELECT value FROM settings e WHERE e.user_id=s.user_id AND e.key='invite.expires') AS expires
                        FROM settings s JOIN users u ON u.id=s.user_id
                        WHERE s.key='invite.token' AND s.value=?""", (token,)).fetchone()
    if not r or r["pw_hash"]:
        return {"ok": False, "error": Tx("pozvánka neexistuje alebo už bola použitá")}
    if not r["expires"] or r["expires"] < datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"):
        return {"ok": False, "error": Tx("platnosť pozvánky vypršala — požiadajte o novú")}
    return {"ok": True, "user_id": r["user_id"], "email": r["email"], "name": r["name"]}


def invite_set_password(conn, token, password):
    """Jednorazovo nastaví heslo z pozvánky, zruší token a vytvorí session. Vracia {ok, token(session), user}."""
    info = invite_lookup(conn, token)
    if not info.get("ok"):
        return info
    if not password or len(password) < 8:
        return {"ok": False, "error": Tx("heslo musí mať aspoň 8 znakov")}
    uid = info["user_id"]
    conn.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(password), uid))
    conn.execute("DELETE FROM settings WHERE user_id=? AND key IN ('invite.token','invite.expires')", (uid,))
    conn.commit()
    sess = create_session(conn, uid)
    u = conn.execute("SELECT id, name, email, role FROM users WHERE id=?", (uid,)).fetchone()
    return {"ok": True, "token": sess, "user": {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"]}}


# ── F10 „Zabudol som heslo" (6. 10. 2026, plans/plan-zabudnute-heslo-v1.md): jednorazový odkaz e-mailom, zrkadlo pozvánky ──
RESET_MINUTES = 60


def create_reset(conn, email, minutes=RESET_MINUTES):
    """Žiadosť o obnovu hesla. Ak účet s e-mailom existuje a má heslo → token (settings reset.token/reset.expires).
    Vracia {ok: True, sent: bool, token?, user_id?, email?, name?, expires?} — volajúci posiela mail LEN pri sent=True
    a navonok odpovedá vždy rovnako (neprezrádza existenciu účtu)."""
    email = (email or "").strip().lower()
    u = conn.execute("SELECT id, name, email, pw_hash FROM users WHERE email=?", (email,)).fetchone() if "@" in email else None
    if not u or not u["pw_hash"]:
        return {"ok": True, "sent": False}
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.set_settings(conn, {"reset.token": token, "reset.expires": expires}, u["id"])
    return {"ok": True, "sent": True, "token": token, "user_id": u["id"], "email": u["email"], "name": u["name"], "expires": expires}


def reset_lookup(conn, token):
    """Platný reset token → {ok, user_id, email, name}; inak {ok: False, error}."""
    if not token or len(token) < 20:
        return {"ok": False, "error": Tx("neplatný odkaz")}
    r = conn.execute("""SELECT s.user_id, u.email, u.name,
                               (SELECT value FROM settings e WHERE e.user_id=s.user_id AND e.key='reset.expires') AS expires
                        FROM settings s JOIN users u ON u.id=s.user_id
                        WHERE s.key='reset.token' AND s.value=?""", (token,)).fetchone()
    if not r:
        return {"ok": False, "error": Tx("odkaz neexistuje alebo už bol použitý")}
    if not r["expires"] or r["expires"] < datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"):
        return {"ok": False, "error": Tx("platnosť odkazu vypršala — požiadajte o nový")}
    return {"ok": True, "user_id": r["user_id"], "email": r["email"], "name": r["name"]}


def reset_set_password(conn, token, password):
    """Jednorazovo nastaví nové heslo z odkazu, zruší token, ZMAŽE všetky sessions usera (odhlási ostatné zariadenia)
    a vytvorí novú session. Vracia {ok, token(session), user}."""
    info = reset_lookup(conn, token)
    if not info.get("ok"):
        return info
    if not password or len(password) < 8:
        return {"ok": False, "error": Tx("heslo musí mať aspoň 8 znakov")}
    uid = info["user_id"]
    conn.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(password), uid))
    conn.execute("DELETE FROM settings WHERE user_id=? AND key IN ('reset.token','reset.expires')", (uid,))
    conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    conn.commit()
    sess = create_session(conn, uid)
    u = conn.execute("SELECT id, name, email, role FROM users WHERE id=?", (uid,)).fetchone()
    return {"ok": True, "token": sess, "user": {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"] or "user"}}
