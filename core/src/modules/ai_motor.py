"""AI motor (17. 11. 2026, pokyn Bohuslava TG) – stav, prihlásenie, skúška a odhlásenie programu Claude z obrazovky správcu.

Prečo: v čistej inštalácii (aj na serveri bez obrazovky) musí človek prihlásiť Claude svojím účtom; prihlasovací príkaz vypíše odkaz
a čaká na kód – správca to vie spraviť z Nastavení bez terminálu.
Zapnutie: nastavenie inštalácie `ai.motor_ui` = "1" (predvolene vypnuté). Vypnuté = žiadny príkaz `claude` sa nespustí – v inštalácii,
kde ten istý účet systému používa aj iný beh Claude, by spustenie alebo odhlásenie zasiahlo doň.
Bezpečnosť: volá sa len pre správcu (routes_ai_motor); kód z prihlásenia sa nikam neukladá ani nezapisuje do záznamov; rozrobené
prihlásenie samo skončí po LOGIN_TTL sekundách; do odpovede ide len odkaz na prihlasovaciu stránku výrobcu.
Centrála (18. 11. 2026): pred každým čítaním stavu aj pred každou akciou sa najprv zistí, či beží centrála (ai_motor_stav.rezim, bez spustenia
claude). Beží alebo sa to nedá zistiť → režim „len stav“: tento modul program claude nespustí (verzia z cieľa odkazu, účet sa nezisťuje),
prihlásenie a odhlásenie sa odmietnu kódom 409. Skúška ide v oboch režimoch len cez engine.run_claude (prázdna konfigurácia MCP, bez nástrojov).
Spôsob platby (19. 11. 2026, src/modules/ai_motor_platba.py): stav nesie pole `platba` (aj pri vypnutej obrazovke – vtedy len zobrazenie);
zmena spôsobu, uloženie a odstránenie kľúča API sú úkony tohto modulu a pri vypnutej obrazovke sa odmietnu kódom 409. Kľúč sa nikdy nevracia.
"""
import json
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import threading
import time

from src.store import db
from src.modules import ai_motor_platba, ai_motor_stav
from src.i18n import Tx, Tx_

LOGIN_TTL = 600
_URL = re.compile(r"https://[^\s\x07\x1b]+")
_ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]")
_lock = threading.Lock()
_login = {"pid": None, "fd": None, "ts": 0.0, "url": ""}


def enabled():
    return (db.APP_DEFAULTS.get("ai.motor_ui") or "") == "1"


def binary():
    """Cesta k programu claude: z nastavenia motora (ak je to priamo claude), inak z PATH, inak ~/.local/bin/claude."""
    try:
        first = (str((db.load_settings().get("ai") or {}).get("engine") or "").split() or [""])[0]
    except Exception:
        first = ""
    for c in (first if os.path.basename(first) == "claude" else "", shutil.which("claude") or "", os.path.expanduser("~/.local/bin/claude")):
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def _run(args, timeout=20):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, type(e).__name__


def _pending():
    return bool(_login["pid"]) and time.time() - _login["ts"] < LOGIN_TTL


def _zablokovane():
    """Pred akciou, ktorá by spustila program claude: režim „len stav“ → odmietnutie s kódom 409 (rozrobené prihlásenie sa ukončí); inak None."""
    r = ai_motor_stav.rezim()
    if r["rezim"] != ai_motor_stav.LEN_STAV:
        return None
    with _lock:
        _stop_login()
    return {"ok": False, "http": 409, "rezim": r["rezim"], "error": Tx(ai_motor_stav.ODMIETNUTE) + " (" + r["dovod"] + ")"}


def status():
    if not enabled():                               # len zobrazenie spôsobu platby – žiadny príkaz programu claude, nič sa nedá meniť
        return {"ok": True, "enabled": False, "platba": ai_motor_platba.stav(False)}
    r = ai_motor_stav.rezim()                       # najprv centrála – bez spustenia programu claude
    len_stav = r["rezim"] == ai_motor_stav.LEN_STAV
    if len_stav:
        with _lock:
            _stop_login()
    b, ai = binary(), (db.load_settings().get("ai") or {})
    out = {"ok": True, "enabled": True, "rezim": r["rezim"], "centrala": r["centrala"], "rezim_dovod": r["dovod"], "installed": bool(b), "version": "",
           "logged_in": None if len_stav else False, "method": "", "expires": None, "ucet": Tx(ai_motor_stav.UCET_CENTRALA) if len_stav else "",
           "engine": str(ai.get("engine") or ""), "model": str(ai.get("model") or ""), "posledny_beh": ai_motor_stav.posledny_beh(),
           "login_pending": _pending(), "login_url": _login["url"] if _pending() else "", "platba": ai_motor_platba.stav(True)}
    if not b:
        return out
    if len_stav:                                    # žiadny príkaz claude: verzia len z cieľa symbolického odkazu ("" = nezistená bez spustenia)
        out["version"] = ai_motor_stav.verzia_bez_spustenia(b)
        return out
    rc, txt = _run([b, "--version"], 15)
    out["version"] = txt.strip().splitlines()[0][:60] if rc == 0 and txt.strip() else ""
    rc, txt = _run([b, "auth", "status", "--json"], 20)
    try:
        st = json.loads(txt[txt.index("{"):txt.rindex("}") + 1])
        out.update(logged_in=bool(st.get("loggedIn")), method=str(st.get("authMethod") or ""), expires=st.get("loginExpiresAt"))
        ai_motor_stav.zapamataj_platnost(out["logged_in"], out["method"], out["expires"])   # pre sken stroja: dátum sa inak pri bežiacej centrále nedá zistiť
    except ValueError:
        out["method"] = Tx("neznámy stav")
    return out


def _stop_login():
    pid, fd = _login["pid"], _login["fd"]
    _login.update(pid=None, fd=None, ts=0.0, url="")
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        try:
            os.waitpid(pid, os.WNOHANG)
        except OSError:
            pass


def _read(fd, sec, until=None):
    buf, t0 = b"", time.time()
    while time.time() - t0 < sec:
        r, _, _ = select.select([fd], [], [], 0.4)
        if r:
            try:
                d = os.read(fd, 4096)
            except OSError:
                break
            if not d:
                break
            buf += d
            if until and until(buf):
                break
    return _ANSI.sub("", buf.decode("utf-8", "replace"))


def login_start():
    """Spustí prihlasovací príkaz a vráti odkaz na prihlasovaciu stránku. Proces čaká na kód (login_code)."""
    if not enabled():
        return {"ok": False, "error": Tx("vypnuté v nastaveniach inštalácie")}
    stop = _zablokovane()
    if stop:
        return stop
    b = binary()
    if not b:
        return {"ok": False, "error": Tx("program claude nie je nainštalovaný")}
    with _lock:
        _stop_login()
        pid, fd = pty.fork()
        if pid == 0:                                   # dieťa: len prihlasovací príkaz
            os.execv(b, [b, "auth", "login"])
        txt = _read(fd, 20, until=lambda x: b"https://" in x and (b"Paste" in x or b"\n" in x.split(b"https://", 1)[1]))
        m = _URL.search(txt)
        if not m:
            _login.update(pid=pid, fd=fd)
            _stop_login()
            return {"ok": False, "error": Tx("prihlasovací príkaz nevypísal odkaz")}
        _login.update(pid=pid, fd=fd, ts=time.time(), url=m.group(0))
        t = threading.Timer(LOGIN_TTL, _expire, args=(pid,)); t.daemon = True; t.start()   # daemon: čakajúci časovač nesmie držať proces služby ani testov
        return {"ok": True, "url": m.group(0), "ttl": LOGIN_TTL}


def _expire(pid):
    with _lock:
        if _login["pid"] == pid:
            _stop_login()


def login_code(code):
    """Odovzdá kód čakajúcemu prihlasovaciemu príkazu. Kód sa neukladá ani nezapisuje do záznamov."""
    stop = _zablokovane()
    if stop:
        return stop
    code = str(code or "").strip()
    if not code or len(code) > 600 or any(ch in code for ch in "\r\n\x1b"):
        return {"ok": False, "error": Tx("neplatný kód")}
    with _lock:
        if not _pending():
            _stop_login()
            return {"ok": False, "error": Tx("prihlásenie už neprebieha – začni znova")}
        fd = _login["fd"]
        try:
            os.write(fd, code.encode("utf-8") + b"\r")
        except OSError:
            _stop_login()
            return {"ok": False, "error": Tx("prihlasovací príkaz skončil – začni znova")}
        _read(fd, 25, until=lambda x: False)            # počkať na dokončenie; výstup sa nevracia
        _stop_login()
    st = status()
    return {"ok": bool(st.get("logged_in")), "status": st, "error": "" if st.get("logged_in") else Tx("prihlásenie sa nepodarilo – skontroluj kód a skús znova")}


def login_cancel():
    with _lock:
        _stop_login()
    return {"ok": True}


def logout():
    if not enabled():
        return {"ok": False, "error": Tx("vypnuté v nastaveniach inštalácie")}
    stop = _zablokovane()
    if stop:
        return stop
    b = binary()
    if not b:
        return {"ok": False, "error": Tx("program claude nie je nainštalovaný")}
    rc, _ = _run([b, "auth", "logout"], 30)
    return {"ok": rc == 0, "status": status()}


def test():
    """Krátka otázka motoru cez ten istý vstup, akým ho volá aplikácia (src/ai/engine.py)."""
    if not enabled():
        return {"ok": False, "error": Tx("vypnuté v nastaveniach inštalácie")}
    from src.ai import engine
    t0 = time.time()
    s = ai_motor_platba.sposob()[0] or ""              # skúša sa práve zvolený spôsob platby; výsledok povie, ktorým bežala
    kde = {"sposob": s, "sposob_nazov": ai_motor_platba.nazov(s), "audit": "platba=" + (s or "nezistena")}
    try:
        ans = engine.run_claude("Odpovedz presne jedným slovom: OK", db.load_settings(), ucel="skuska")
    except Exception as e:
        return dict(kde, ok=False, error=(type(e).__name__ + ": " + str(e))[:400], ms=int((time.time() - t0) * 1000))
    return dict(kde, ok=bool(ans), answer=(ans or "")[:200], ms=int((time.time() - t0) * 1000))


VYPNUTE = Tx_("správa AI motora z obrazovky je v nastaveniach inštalácie vypnutá – spôsob platby ani kľúč sa odtiaľto nedajú meniť")


def _platba(fn, *args):
    """Úkon spôsobu platby (src/modules/ai_motor_platba.py) – len pri zapnutej obrazovke; program claude sa pri ňom nespúšťa."""
    if not enabled():
        return {"ok": False, "http": 409, "error": Tx(VYPNUTE)}
    with _lock:
        return fn(*args)


def platba_nastav(sposob):
    return _platba(ai_motor_platba.nastav, sposob)


def kluc_uloz(hodnota, nahradit=False):
    return _platba(ai_motor_platba.uloz_kluc, hodnota, nahradit)


def kluc_odstran():
    return _platba(ai_motor_platba.odstran_kluc)
