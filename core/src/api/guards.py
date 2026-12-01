"""V6 F5b — strážcovia HTTP vrstvy (vyčlenené z app.py; app.py len volá).

- check_origin: Origin/Referer kontrola POST (spec §3/F5 bod 3, protokol T6.4). Povolené: host Origin/Referer
  ∈ {Host hlavička} ∪ auth.allowed_origins (CSV v settings/APP_DEFAULTS); bez Origin aj Referer len s
  `Authorization: Bearer` (CLI/MCP) alebo pre /api/auth/login. Inak 403 {ok:false,error:"origin"} + audit.
- login_allowed / login_failed / login_ok: okno 5 zlyhaní / 5 min per IP+e-mail (pôvodné z app.py) + lockout
  per účet (e-mail, bez ohľadu na existenciu — žiadna enumerácia): po 5 zlyhaniach 30 s, potom ×2, strop 15 min
  (auth.lockout_base_sec). Audit login_failed / login_locked. Hláška generická.
  A6 (1. 12. 2026): zámok účtu platí pre adresy klientov, ktoré na účte zlyhali. Adresa, ktorá na účte nezlyhala, smie počas zámku
  skúsiť prihlásenie raz, spolu najviac ZAMOK_CISTE_MAX takých adries na jeden zámok; jej neúspech zámok nepredlžuje (počíta sa do
  ďalšieho). Držiteľ účtu so správnym heslom sa tak z vlastnej adresy prihlási, hoci mu účet niekto zamyká; hádanie hesla striedaním
  adries je obmedzené tým istým stropom.
  Kľúče LEN_OKNO (`__reset__`, `__invite__` – obnova hesla a pozvánky, 30. 11. 2026): len okno podľa adresy klienta, bez zámku.
- filter_settings: globálne kľúče (auth.admin_keys — prefixy) smie zapísať len admin (spec F5 bod 2 rozšírenie).
- scope_user_id: admin → None (všetky účty), inak id volajúceho (run_fetch/run_sync filter).
"""
import json
import threading
import time
from urllib.parse import urlsplit

from src.store import db
from src.modules import audit
from src.i18n import Txi, Tx_

LOGIN_MAX = 5                 # zlyhaní v okne per IP+e-mail
LOGIN_WINDOW = 300            # okno (s)
LOCKOUT_THRESHOLD = 5         # zlyhaní per účet → lockout
LOCKOUT_CAP_SEC = 900         # strop lockoutu (15 min)
LOCKOUT_BASE_DEFAULT = 30
ZAMOK_CISTE_MAX = 3           # A6: počas jedného zámku účtu najviac toľko pokusov z adries, ktoré na účte dovtedy nezlyhali (jedna adresa = jeden pokus)
ZAMOK_ADRIES_MAX = 200        # A6: strop pamätaných zlyhaných adries na účet; pri plnom zozname zámok platí pre všetkých (ako pred zmenou)
ORIGIN_EXEMPT_PATHS = ("/api/auth/login",)   # jediný POST bez Origin/Referer aj bez Bearer
# O3 (30. 11. 2026): spoločné kľúče verejných ciest (obnova hesla, prijatie pozvánky) – len okno pokusov podľa adresy klienta.
# Zámok „účtu“ by tu bol jeden pre celý svet: päť požiadaviek od kohokoľvek by obnovu hesla a pozvánky vyplo všetkým.
LEN_OKNO = ("__reset__", "__invite__")
VNUTORNE_KLUCE = ("reset.", "invite.", "cal.ics_token")   # A7: kľúče nastavení, ktoré cez /api/settings nezapíše nikto
GENERIC_LOGIN_ERROR = Tx_("nesprávny e-mail alebo heslo")
THROTTLE_ERROR = Tx_("príliš veľa pokusov — skús o pár minút")

_clock = time.time            # testy môžu podstrčiť vlastné hodiny
_lock = threading.Lock()
_attempts = {}                # "ip:email" -> [ts zlyhaní v okne]
_lockouts = {}                # email -> {"fails": n, "until": ts, "ips": {adresy, ktoré na účte zlyhali}, "ciste": {adresy s povoleným pokusom počas tohto zámku}}


def _json(h, obj, code):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)


def _setting(key):
    conn = db.get_conn()
    try:
        return db.get_setting(conn, key)
    finally:
        conn.close()


def _audit(action, target, detail, user_id=None):
    """Audit riadok bez kontextu usera (pred autentifikáciou). Nikdy nezhodí požiadavku."""
    try:
        conn = db.get_conn()
        try:
            audit.log(conn, user_id, "http", action, target, None, ok=False, detail=detail, commit=True)
        finally:
            conn.close()
    except Exception:
        pass


# ── Origin / Referer ─────────────────────────────────────────────────────────
def allowed_hosts():
    raw = _setting("auth.allowed_origins") or ""
    return {p.strip().lower() for p in raw.split(",") if p.strip()}


def _host_of(value):
    """Hostname (bez portu, lowercase) z Origin/Referer; 'null' alebo nečitateľné → None."""
    v = (value or "").strip()
    if not v or v.lower() == "null":
        return None
    try:
        return (urlsplit(v).hostname or "").lower() or None
    except ValueError:
        return None


def check_origin(h, path):
    """True = pokračuj; False = 403 {ok:false,error:'origin'} už odoslané (+ audit origin_rejected)."""
    origin, referer = h.headers.get("Origin"), h.headers.get("Referer")
    src = origin if origin else referer
    if src:
        host = _host_of(src)
        req_host = ((h.headers.get("Host") or "").split(":")[0] or "").strip().lower()
        if host and (host == req_host or host in allowed_hosts()):
            return True
        reason = f"origin={host or src[:80]}"
    else:
        authz = h.headers.get("Authorization", "") or ""
        if authz.startswith("Bearer ") or path in ORIGIN_EXEMPT_PATHS:
            return True
        reason = Txi("bez Origin/Referer a bez Bearer")
    _audit("origin_rejected", path, f"{reason} ip={h._client_ip()}")
    _json(h, {"ok": False, "error": "origin"}, 403)
    return False


# ── Login throttling + lockout ───────────────────────────────────────────────
def _key(ip, email):
    return f"{ip}:{(email or '').strip().lower()}"


def _lockout_base():
    try:
        return max(1, int(float(_setting("auth.lockout_base_sec") or LOCKOUT_BASE_DEFAULT)))
    except (TypeError, ValueError):
        return LOCKOUT_BASE_DEFAULT


def lockout_state(email):
    """(locked: bool, remaining_sec: int) pre účet (e-mail)."""
    now = _clock()
    with _lock:
        st = _lockouts.get((email or "").strip().lower())
        if not st or st["until"] <= now:
            return False, 0
        return True, int(st["until"] - now) + 1


def login_allowed(ip, email):
    """False = odmietni 429 (okno per IP+e-mail vyčerpané alebo účet v lockoute). Pokusy počas lockoutu
    sa nepočítajú ani neauditujú (žiadny spam auditu pri brute-force). Kľúče LEN_OKNO: len okno podľa adresy klienta."""
    now = _clock()
    if email not in LEN_OKNO:
        with _lock:
            st = _lockouts.get((email or "").strip().lower())
            if st and st["until"] > now:   # A6: zámok platí pre zlyhané adresy; čistá adresa smie skúsiť raz, kým je voľný počet zámku
                if (ip in st["ips"] or ip in st["ciste"] or len(st["ciste"]) >= ZAMOK_CISTE_MAX
                        or len(st["ips"]) >= ZAMOK_ADRIES_MAX):
                    return False
                st["ciste"].add(ip)
    with _lock:
        q = [t for t in _attempts.get(_key(ip, email), []) if now - t < LOGIN_WINDOW]
        _attempts[_key(ip, email)] = q
        return len(q) < LOGIN_MAX


def login_failed(ip, email, user_id=None):
    """Zaznamená zlyhanie: okno per IP+e-mail + počítadlo per účet. Po LOCKOUT_THRESHOLD zlyhaniach
    lockout base·2^(n-threshold) s, strop LOCKOUT_CAP_SEC. Audit login_failed (+ login_locked)."""
    now = _clock()
    em = (email or "").strip().lower()
    if em in LEN_OKNO:   # O3: obnova hesla / pozvánka – pokus sa počíta len do okna tejto adresy klienta, zámok pre všetkých nevzniká
        with _lock:
            _attempts.setdefault(_key(ip, em), []).append(now)
            fails = len(_attempts[_key(ip, em)])
        _audit("login_failed", em, f"ip={ip} fails={fails}", user_id)
        return 0
    with _lock:
        _attempts.setdefault(_key(ip, em), []).append(now)
        st = _lockouts.setdefault(em, {"fails": 0, "until": 0, "ips": set(), "ciste": set()})
        st["fails"] += 1
        fails = st["fails"]
        cisty = st["until"] > now and ip in st["ciste"]   # A6: povolený pokus z čistej adresy počas zámku – zámok nepredlžuje
        if len(st["ips"]) < ZAMOK_ADRIES_MAX:
            st["ips"].add(ip)
        lock_sec = 0
        if fails >= LOCKOUT_THRESHOLD and not cisty:
            lock_sec = min(LOCKOUT_CAP_SEC, _lockout_base() * (2 ** (fails - LOCKOUT_THRESHOLD)))
            st["until"] = now + lock_sec
            st["ciste"] = set()   # nový zámok = nový počet pokusov z čistých adries
    _audit("login_failed", em, f"ip={ip} fails={fails}", user_id)
    if lock_sec:
        _audit("login_locked", em, f"ip={ip} fails={fails} lock_sec={lock_sec}", user_id)
    return lock_sec


def login_ok(ip, email):
    with _lock:
        _attempts.pop(_key(ip, email), None)
        _lockouts.pop((email or "").strip().lower(), None)


def reset_login_state():
    """Pre testy: vymaže in-memory okno aj lockouty."""
    with _lock:
        _attempts.clear()
        _lockouts.clear()


# ── Admin gating ─────────────────────────────────────────────────────────────
def is_admin(user):
    return bool(user) and user.get("role") == "admin"


def scope_user_id(user):
    """None = beh nad všetkými účtami (admin / scheduler), inak len účty volajúceho."""
    return None if is_admin(user) else (user or {}).get("id")


def admin_key_prefixes():
    raw = _setting("auth.admin_keys") or ""
    return [p.strip() for p in raw.split(",") if p.strip()]


def filter_settings(user, updates):
    """(povolené updates, preskočené kľúče). Ne-admin nesmie zapísať globálne kľúče (auth.admin_keys prefixy);
    UI posiela všetky polia naraz, preto sa globálne LEN vynechajú (odpoveď ich vráti v `skipped`)."""
    updates = dict(updates or {})
    # A7 (1. 12. 2026): vnútorné kľúče (token obnovy hesla a pozvánky s platnosťou, token kalendára) si cez nastavenia nezapíše nikto, ani
    # správca – zapisujú ich len vlastné cesty služby (auth.py, /api/ics_token). Inak by sa z dočasnej relácie dal vyrobiť trvalý prístup.
    skipped = [k for k in updates if str(k).startswith(VNUTORNE_KLUCE)]
    for k in skipped:
        updates.pop(k, None)
    if not is_admin(user):
        prefixes = admin_key_prefixes()
        globalne = [k for k in updates if any(k == p or k.startswith(p) for p in prefixes)]
        for k in globalne:
            updates.pop(k, None)
        skipped += globalne
    # Komunikácia v2 krok 3 (16. 11. 2026): strop nástrojov AI chatu — kľúče stropu sa tadiaľto nezapisujú (nikomu), nástroj nad strop ostane vypnutý
    if any(k.startswith("mailchat.") for k in updates):
        from src.modules import komunikacia
        conn = db.get_conn()
        try:
            updates, nad = komunikacia.orez_nastavenia_nastrojov(conn, int(user["id"]), updates)
        finally:
            conn.close()
        skipped += nad
    return updates, skipped
