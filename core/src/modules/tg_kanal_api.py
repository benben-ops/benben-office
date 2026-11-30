"""Komunikácia v2 – krok 7 (16. 11. 2026, plans/plan-komunikacia-v2-krok07-NAVRH-2026-11-16.md H1): Bot API osobného bota (Telegram Business).

JEDINÉ miesto, ktoré číta súbor tokenu osobného bota a volá api.telegram.org s týmto tokenom. Volajú ho len vlákna kanála
(src/modules/tg_kanal.py – príjem, src/modules/tg_kanal_von.py – odosielanie) a len vtedy, keď je kanál zapnutý (tg_kanal.enabled = 1).

BEZPEČNOSŤ: token sa NIKDY nevypisuje – do logu, auditu, odpovede API ani do textu výnimky (ani jeho časť). Každý text chyby prechádza
cez _maska(). Súbor tokenu: cesta z nastavenia tg_kanal.token_file; odmieta sa cesta pod ~/.claude/channels (bot iného systému) a súbor
zhodný s notify.telegram_token_file (bot centrály – druhý čitateľ by ho odpojil); vlastník = účet služby, práva bez prístupu skupiny
a ostatných. Chýbajúce nastavenie alebo súbor = KanalChyba s dôvodom (žiadna náhradná hodnota).

  nacitaj_token(conn)                                  → token | KanalChyba(dôvod bez tajomstva)
  call(token, method, params=None, timeout=…)          → pole `result` odpovede | Konflikt (409) | ApiChyba
  posli_subor(token, method, pole, cesta, params)      → `result`; súbor ide z disku po častiach (bez načítania do pamäte)
  stiahni(token, file_id, max_bytes)                   → (bajty, cesta súboru v Telegrame) | ApiChyba pri väčšom súbore
Bez vonkajších knižníc. Všetky HTTP volania idú cez _http() – testy ho nahrádzajú (skutočné Telegram API sa v testoch nevolá)."""
import json
import os
import re
import stat
import urllib.error
import urllib.parse
import urllib.request
import uuid

from src.store import db
from src.i18n import Tx

API = "https://api.telegram.org/bot{token}/{method}"
SUBOR = "https://api.telegram.org/file/bot{token}/{path}"
ZAKAZANY_PRIECINOK = os.path.expanduser("~/.claude/channels")
TOKEN_KEY = "tg_kanal.token_file"
TOKEN_TVAR = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{20,}$")
HTTP_TIMEOUT = 15
SUBOR_TIMEOUT = 300
KUS = 64 * 1024
_maskovane = set()      # tokeny, ktoré sa majú v textoch chýb nahradiť (plní nacitaj_token a každé volanie)


class KanalChyba(Exception):
    """Kanál sa nedá spustiť – dôvod pre stav kanála (bez tajomstva)."""


class ApiChyba(Exception):
    """Chyba volania Bot API (text je už maskovaný)."""

    def __init__(self, text, kod=None):
        super().__init__(text)
        self.kod = kod


class Konflikt(ApiChyba):
    """Telegram odpovedal 409 Conflict – správy toho istého bota číta iný klient."""


def _maska(text):
    """Text chyby bez tokenu: známe tokeny + všetko, čo má tvar tokenu bota."""
    s = str(text or "")
    for t in list(_maskovane):
        s = s.replace(t, "***")
    return re.sub(r"\d{5,}:[A-Za-z0-9_-]{20,}", "***", s)[:200]


def zakazana_cesta(conn, cesta):
    """→ dôvod (text), ak cesta k súboru tokenu nesmie byť použitá, inak None. Súbor sa neotvára."""
    real = os.path.realpath(os.path.expanduser(str(cesta or "")))
    zak = os.path.realpath(ZAKAZANY_PRIECINOK)
    if real == zak or real.startswith(zak + os.sep):
        return Tx("súbor tokenu je pod ~/.claude/channels (bot iného systému) – zakázané")
    centrala = (db.get_setting(conn, "notify.telegram_token_file", 1) or "").strip()
    if centrala and real == os.path.realpath(os.path.expanduser(centrala)):
        return Tx("súbor tokenu je zhodný so súborom bota centrály (notify.telegram_token_file) – zakázané")
    return None


def over_subor(conn, cesta):
    """Kontrola súboru tokenu BEZ otvorenia (len stat): → dôvod (text) alebo None."""
    cesta = str(cesta or "").strip()
    if not cesta:
        return Tx("nastavenie {TOKEN_KEY} je prázdne", TOKEN_KEY=TOKEN_KEY)
    if not os.path.isabs(os.path.expanduser(cesta)):
        return Tx("cesta k súboru tokenu musí byť úplná (od koreňa)")
    dovod = zakazana_cesta(conn, cesta)
    if dovod:
        return dovod
    try:
        st = os.stat(os.path.expanduser(cesta))
    except OSError:
        return Tx("súbor tokenu neexistuje alebo nie je dostupný: {cesta}", cesta=cesta)
    if not stat.S_ISREG(st.st_mode):
        return Tx("súbor tokenu nie je obyčajný súbor: {cesta}", cesta=cesta)
    if st.st_uid != os.getuid():
        return Tx("súbor tokenu nepatrí účtu služby")
    if st.st_mode & 0o077:
        return Tx("súbor tokenu je čitateľný pre skupinu alebo ostatných (očakávané práva 600)")
    return None


def nacitaj_token(conn):
    """Token osobného bota zo súboru (jeden riadok s tokenom alebo tvar TELEGRAM_BOT_TOKEN=…). Volá sa LEN pri zapnutom kanáli."""
    cesta = (db.get_setting(conn, TOKEN_KEY, 1) or "").strip()
    dovod = over_subor(conn, cesta)
    if dovod:
        raise KanalChyba(dovod)
    try:
        with open(os.path.expanduser(cesta), encoding="utf-8") as f:
            riadky = [r.strip() for r in f.read(4096).splitlines() if r.strip()]
    except (OSError, UnicodeDecodeError) as e:
        raise KanalChyba(Tx("súbor tokenu sa nedá prečítať ({type(e).__name__})", **{"type(e).__name__": type(e).__name__})) from None
    token = ""
    for r in riadky:
        token = r.split("=", 1)[1].strip().strip('"').strip("'") if r.startswith("TELEGRAM_BOT_TOKEN=") else r
        break
    if not TOKEN_TVAR.match(token):
        raise KanalChyba(Tx("súbor tokenu nemá očakávaný tvar (jeden riadok s tokenom bota)"))
    _maskovane.add(token)
    return token


def _http(req, timeout):
    """Jediné sieťové volanie modulu → (stav, telo bajty). Testy túto funkciu nahrádzajú."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _vysledok(token, method, stav, telo):
    try:
        body = json.loads(telo.decode() or "{}")
    except (ValueError, UnicodeDecodeError):
        body = {}
    popis = _maska(body.get("description") or "")
    if stav == 409 or body.get("error_code") == 409:
        raise Konflikt(f"{method}: 409 Conflict – {popis or Tx('iný klient číta správy bota')}", 409)
    if stav != 200 or not body.get("ok"):
        raise ApiChyba(f"{method}: Telegram {stav} {popis}".strip(), stav)
    return body.get("result")


def _posli(token, method, req, timeout):
    _maskovane.add(token)
    try:
        stav, telo = _http(req, timeout)
    except Exception as e:   # sieť / čas – text môže obsahovať adresu s tokenom → maska
        raise ApiChyba(f"{method}: {type(e).__name__}: {_maska(e)}") from None
    return _vysledok(token, method, stav, telo)


def call(token, method, params=None, timeout=HTTP_TIMEOUT):
    data = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None}).encode()
    return _posli(token, method, urllib.request.Request(API.format(token=token, method=method), data=data), timeout)


def posli_subor(token, method, pole, cesta, params=None, nazov=None, timeout=SUBOR_TIMEOUT):
    """Odoslanie súboru z disku (multipart/form-data) po častiach KUS – veľký súbor sa nenačíta do pamäte."""
    hranica = "----officelocal" + uuid.uuid4().hex
    meno = re.sub(r'[\r\n"\\]', "_", nazov or os.path.basename(cesta))[:120]
    hlava = b""
    for k, v in (params or {}).items():
        if v is not None:
            hlava += f'--{hranica}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    hlava += (f'--{hranica}\r\nContent-Disposition: form-data; name="{pole}"; filename="{meno}"\r\n'
              "Content-Type: application/octet-stream\r\n\r\n").encode()
    pata = f"\r\n--{hranica}--\r\n".encode()
    velkost = os.path.getsize(cesta)

    def telo():
        yield hlava
        with open(cesta, "rb") as f:
            while True:
                kus = f.read(KUS)
                if not kus:
                    break
                yield kus
        yield pata

    req = urllib.request.Request(API.format(token=token, method=method), data=telo(), method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={hranica}",
                                          "Content-Length": str(len(hlava) + velkost + len(pata))})
    return _posli(token, method, req, timeout)


def stiahni(token, file_id, max_bytes):
    """Súbor prijatej správy → (bajty, cesta súboru v Telegrame). Väčší než max_bytes sa nesťahuje (ApiChyba)."""
    info = call(token, "getFile", {"file_id": file_id}) or {}
    if int(info.get("file_size") or 0) > max_bytes or not info.get("file_path"):
        raise ApiChyba(Tx("getFile: súbor je väčší než povolená veľkosť alebo nie je dostupný"))
    _maskovane.add(token)
    req = urllib.request.Request(SUBOR.format(token=token, path=urllib.parse.quote(str(info["file_path"]))))
    try:
        stav, telo = _http(req, SUBOR_TIMEOUT)
    except Exception as e:
        raise ApiChyba(Tx("stiahnutie: {type(e).__name__}: {_maska(e)}", **{"type(e).__name__": type(e).__name__, "_maska(e)": _maska(e)})) from None
    if stav != 200:
        raise ApiChyba(Tx("stiahnutie: Telegram {stav}", stav=stav), stav)
    if len(telo) > max_bytes:
        raise ApiChyba(Tx("stiahnutie: súbor je väčší než povolená veľkosť"))
    return telo, str(info["file_path"])
