"""Výsledky, krok 1 (19. 11. 2026): počítadlo dopytov na AI motor – zápis jedného riadku za každé volanie src/ai/engine.run_claude.

Čo sa zapisuje (tabuľka ai_dopyty, src/store/db_schema_vysledky.py): čas, účel, model, trvanie, výsledok (ok / chyba / cas),
druh chyby bez textu, vlastník (user_id alebo prázdne), spôsob platby, počet povolených nástrojov, dĺžka dopytu a odpovede v znakoch.
Čo sa NIKDY nezapisuje: text dopytu, text odpovede, text chyby motora.

Pravidlá zápisu:
  - až PO skončení volania, vlastným spojením s krátkym časovým limitom, jedna krátka transakcia;
  - chyba zápisu volanie AI nezhodí ani nezmení jeho výsledok: zapíše sa jeden riadok do logu služby a riadok počká v pamäti
    na ďalšie volanie (najviac RAD_MAX riadkov; pri ukončení procesu sa skúsi zapísať ešte raz);
  - databáza, ktorá neexistuje, sa zápisom nezakladá.

Účel dopĺňa volajúci jedným slovom zo zoznamu UCELY; neznámy alebo chýbajúci účel = „ine“ (nie chyba).
Vlastníka dá volajúci parametrom user_id, alebo ho na čas volania nastaví `vlastnik(uid)` / `pre(uid, funkcia, …)` – pre miesta,
kde sa motor volá cez pomocnú funkciu, ktorá používateľa nepozná.

Čistenie (žiadne údaje bez čistenia): riadky staršie než dni() sa mažú pri štarte služby a raz za deň pri zápise.
Lehota je nastavenie inštalácie `vysledky.ai_dopyty_dni` (predvolene 400 dní, najmenej DNI_MIN).
"""
import atexit
import contextlib
import sqlite3
import subprocess
import threading
import time

from src.store import db

TABULKA = "ai_dopyty"
INE = "ine"
UCELY = (
    "triedenie",        # triedenie novej pošty (dávka mailov)
    "pripad",           # rozbor prípadu
    "navrh_odpovede",   # tlačidlo Pripraviť odpoveď
    "auto_odpoved",     # návrh automatickej odpovede osobe
    "preskumat",        # Preskúmať službou
    "rozhovor",         # okno AI asistenta
    "rozhovor_mail",    # rozhovor nad jedným mailom
    "hladanie",         # výber hľadaných výrazov pre rozhovor nad mailom
    "udalost",          # návrh udalosti do kalendára z mailu
    "prehlad",          # ranný prehľad schránky
    "prieskum",         # prieskum na internete na žiadosť osoby
    "recenzia",         # odpoveď na recenziu
    "ekonomika",        # modul Ekonomika (spracovanie podkladu, rozhovor)
    "skuska",           # skúška motora z nastavení
    "aktualizacie",     # Hardvér a systém: zhrnutie analýzy čakajúcich aktualizácií systému (len názvy a verzie balíkov)
    INE,
)
OK, CHYBA, CAS = "ok", "chyba", "cas"
DRUHY_CHYB = ("cas", "platba", "navratovy_kod", "spustenie", INE)

KEY_DNI = "vysledky.ai_dopyty_dni"   # nastavenie inštalácie: koľko dní sa riadky držia
DNI_PREDVOLENE = 400                 # HARDCODED: predvolená lehota (plán modulu Výsledky, časť B)
DNI_MIN = 30                         # HARDCODED: kratšia lehota sa neprijme (preklep v nastavení nesmie zmazať všetko)
ZAPIS_LIMIT_S = 0.2                  # HARDCODED: najdlhšie čakanie zápisu na zámok databázy; potom riadok čaká v pamäti
RAD_MAX = 500                        # HARDCODED: najviac riadkov čakajúcich v pamäti (staršie sa zahodia)
CISTENIE_KAZDYCH_S = 86400           # HARDCODED: čistenie pri zápise najviac raz za deň
LOG_KAZDYCH_S = 600                  # HARDCODED: tá istá chyba zápisu sa do logu vypíše najviac raz za 10 minút
MODEL_MAX = 80                       # HARDCODED: najdlhší uložený názov modelu

_POLIA = ("ts", "ucel", "model", "trvanie_ms", "vysledok", "chyba", "user_id", "platba", "nastroje", "vstup_zn", "vystup_zn")
_SQL = f"INSERT INTO {TABULKA}({', '.join(_POLIA)}) VALUES ({', '.join('?' * len(_POLIA))})"

_zamok = threading.Lock()
_rad = []            # riadky, ktoré sa nepodarilo zapísať
_cistene = 0.0       # kedy tento proces naposledy čistil (čas procesu)
_logovane = {}       # druh chyby zápisu → kedy naposledy vypísaný
_miestne = threading.local()


# ── vlastník volania ─────────────────────────────────────────────────────────
@contextlib.contextmanager
def vlastnik(user_id):
    """Na čas bloku nastaví vlastníka volaní AI v tomto vlákne (parameter user_id volania má prednosť)."""
    pred = getattr(_miestne, "uid", None)
    _miestne.uid = user_id
    try:
        yield
    finally:
        _miestne.uid = pred


def pre(user_id, funkcia, *a, **kw):
    """Zavolá funkciu s nastaveným vlastníkom volaní AI (jednoriadková náhrada bloku `with vlastnik(uid)`)."""
    with vlastnik(user_id):
        return funkcia(*a, **kw)


def _cele(x):
    try:
        return int(x) if x is not None and str(x).strip() != "" else None
    except (TypeError, ValueError):
        return None


# ── záznam jedného volania ───────────────────────────────────────────────────
def zaciatok(ucel=None, user_id=None, model=None, vstup=None):
    """Otvorí záznam volania (nič nezapisuje). Nikdy nevyhodí výnimku."""
    try:
        u = str(ucel or "").strip().lower()
        uid = _cele(user_id)
        if uid is None:
            uid = _cele(getattr(_miestne, "uid", None))
        return {"ts": int(time.time()), "t0": time.monotonic(), "ucel": u if u in UCELY else INE, "user_id": uid,
                "model": (str(model)[:MODEL_MAX] if model else None), "platba": None, "nastroje": 0, "druh": None,
                "vstup_zn": len(vstup) if isinstance(vstup, str) else None}
    except Exception:   # noqa: BLE001 – počítadlo nesmie zhodiť volanie
        return {"ts": int(time.time()), "t0": time.monotonic(), "ucel": INE, "user_id": None, "model": None, "platba": None,
                "nastroje": 0, "druh": None, "vstup_zn": None}


def _druh_chyby(z, chyba):
    if isinstance(chyba, subprocess.TimeoutExpired):
        return "cas"
    if z.get("druh") in DRUHY_CHYB:
        return z["druh"]
    if isinstance(chyba, OSError):
        return "spustenie"
    return INE


def koniec(z, vystup=None, chyba=None):
    """Uzavrie záznam a zapíše ho. Z odpovede sa berie len dĺžka, z chyby len jej druh. Nikdy nevyhodí výnimku."""
    try:
        druh = _druh_chyby(z, chyba) if chyba is not None else None
        riadok = (z["ts"], z["ucel"], z.get("model"), max(0, int((time.monotonic() - z["t0"]) * 1000)),
                  OK if chyba is None else (CAS if druh == "cas" else CHYBA), druh, z.get("user_id"), z.get("platba"),
                  int(z.get("nastroje") or 0), z.get("vstup_zn"), len(vystup) if isinstance(vystup, str) and chyba is None else None)
        _uloz(riadok)
    except Exception as e:   # noqa: BLE001 – počítadlo nesmie zhodiť volanie
        _log("zaznam", e)


def _log(druh, e):
    """Jeden riadok do logu služby (bez obsahu volania); tá istá chyba najviac raz za LOG_KAZDYCH_S."""
    try:
        kluc, teraz = f"{druh}:{type(e).__name__}", time.monotonic()
        if teraz - _logovane.get(kluc, -LOG_KAZDYCH_S) < LOG_KAZDYCH_S:
            return
        _logovane[kluc] = teraz
        print(f"⚠️ výsledky: zápis dopytu AI zlyhal ({type(e).__name__}: {str(e)[:100]}) – volanie AI pokračuje, riadok čaká v pamäti", flush=True)
    except Exception:   # noqa: BLE001
        pass


def _spojenie():
    """Vlastné spojenie len na existujúcu databázu (zápis ju nezakladá), s krátkym limitom čakania na zámok.
    synchronous=NORMAL platí len pre toto spojenie: potvrdenie zápisu nečaká na disk (merané 14 ms → pod 1 ms); pri výpadku prúdu
    sa môže stratiť posledných pár riadkov počítadla, databáza sa tým nepoškodí (režim WAL)."""
    conn = sqlite3.connect("file:" + db.db_path() + "?mode=rw", uri=True, timeout=ZAPIS_LIMIT_S)
    try:
        conn.execute("PRAGMA synchronous=NORMAL")
    except Exception:   # noqa: BLE001 – bez nastavenia je zápis len pomalší
        pass
    return conn


def _uloz(riadok=None):
    """Zapíše čakajúce riadky + nový jednou krátkou transakciou. Neúspech → riadky ostanú v pamäti (najviac RAD_MAX)."""
    global _cistene
    with _zamok:
        riadky = _rad + ([riadok] if riadok is not None else [])
        if not riadky:
            return True
        conn = None
        try:
            conn = _spojenie()
            conn.executemany(_SQL, riadky)
            if time.monotonic() - _cistene >= CISTENIE_KAZDYCH_S or not _cistene:
                vycisti(conn)
                _cistene = time.monotonic()
            conn.commit()
            _rad.clear()
            return True
        except Exception as e:   # noqa: BLE001 – zamknutá databáza, chýbajúca tabuľka (služba ešte nebola reštartovaná), plný disk
            _rad[:] = riadky[-RAD_MAX:]
            _log("zapis", e)
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:   # noqa: BLE001
                    pass


def dopis():
    """Skúsi zapísať riadky čakajúce v pamäti (koniec procesu, testy). → True, ak nič nečaká."""
    try:
        return _uloz()
    except Exception:   # noqa: BLE001
        return False


def caka():
    """Počet riadkov čakajúcich v pamäti."""
    with _zamok:
        return len(_rad)


atexit.register(dopis)


# ── čistenie ─────────────────────────────────────────────────────────────────
def dni():
    """Lehota uchovania v dňoch z nastavenia inštalácie; chýbajúca alebo nezmyselná hodnota = predvolená, najmenej DNI_MIN."""
    n = _cele(db.APP_DEFAULTS.get(KEY_DNI))
    if n is None or n <= 0:
        return DNI_PREDVOLENE
    return max(DNI_MIN, n)


def vycisti(conn, lehota_dni=None, teraz=None):
    """Zmaže riadky staršie než lehota. Commit robí volajúci. → počet zmazaných."""
    d = dni() if lehota_dni is None else max(DNI_MIN, int(lehota_dni))
    hranica = int(teraz if teraz is not None else time.time()) - d * 86400
    return conn.execute(f"DELETE FROM {TABULKA} WHERE ts < ?", (hranica,)).rowcount
