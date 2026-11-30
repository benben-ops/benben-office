"""Zapnutie centrály z obrazovky (19. 11. 2026) – ÚKONY: Pripraviť, Doplniť inštrukcie, inštalácia doplnku Telegram, uloženie kľúča robota,
Spárovať, Prijímať len povolených, Zapnúť, Vypnúť. Stav je v centrala_zapnutie.py.

Volá sa len pre správcu z prihlásenej session (src/api/routes_centrala.py; cesta /api/centrala nie je dostupná prístupovým kľúčom rozhrania).
Úkony sú dostupné len v režime „balik“ (balík zapnutia patrí k tejto inštalácii); v režimoch „mimo_balika“ a „balik_chyba“ sa odmietnu
a nič sa nespustí. Skripty balíka sa spúšťajú zoznamom argumentov (bez shellu), s časovým limitom; na obrazovku ide skrátený výstup.
Služba program claude sama nespúšťa; jediný úkon, pri ktorom ho spustí skript balíka, je inštalácia doplnku Telegram (príkaz na
inštaláciu doplnku, nie relácia) – ponúka sa len pri vypnutej centrále. Tri údaje do inštrukcií centrály idú skriptu v premenných
prostredia po kontrole (centrala_instrukcie.over). Spárovanie účtu Telegram robí centrala_parovanie – kód sa nikam nezapisuje. Kľúč robota: zapíše sa do súboru doplnku (priečinok 700, súbor 600, jediný riadok), nikdy sa nevracia
v odpovedi, nezapisuje sa do záznamov ani do textu chyby.
Po zapnutí a vypnutí sa nastavenie inštalácie načíta do bežiacej služby (db.APP_DEFAULTS) – jadro sa nereštartuje.
"""
import json
import os
import re
import subprocess
import threading

from src.store import db
from src.modules import ai_motor, ai_motor_platba, centrala, centrala_instalacia, centrala_instrukcie as ins, centrala_parovanie, centrala_zapnutie as cz
from src import i18n
from src.i18n import Tx

LIMIT = {"priprav": 60, "nastav": 30, "zapni": 240, "vypni": 90, "doplnok": 330}   # HARDCODED: časové limity skriptov balíka v sekundách (štart centrály čaká na sieť, doplnok sa sťahuje)
VYSTUP_MAX = 2000                                                   # HARDCODED: koľko znakov z konca výstupu skriptu ide na obrazovku
TVAR_KLUCA = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{20,80}$")         # tvar kľúča robota Telegram: číslice, dvojbodka, znaky
RIADOK_KLUCA = "TELEGRAM_BOT_TOKEN="                                # HARDCODED: názov premennej, ktorú číta doplnok Telegram
NACITAT = ("centrala.tmux_session", "centrala.permissions_file", "centrala.docs_dir")   # kľúče, ktoré balík zapisuje do nastavení inštalácie
UKONY = ("priprav", "dopln_instrukcie", "nainstaluj_doplnok", "uloz_kluc_robota", "sparuj", "len_povolenych", "zapni", "vypni", "prihlas_start", "prihlas_kod", "prihlas_zrus")
_zamok = threading.Lock()


def _odmietni(text, http=409):
    return {"ok": False, "http": http, "error": text}


def _skript(c, meno, *args, limit, env=None):
    """Skript balíka bez shellu → (kód, skrátený výstup). Priečinok inštalácie dostane výslovne, aby nezapisoval inam.
    OFFICE_LANG = jazyk obrazovky: výstup skriptu ide na obrazovku (angličtina krok 8); šablónu inštrukcií skript vyberá podľa jazyka inštalácie."""
    bash = cz._prog("bash")
    if not bash:
        return 1, Tx("program bash na tomto počítači nie je")
    try:
        r = subprocess.run([bash, os.path.join(c["setup"], meno), *args], capture_output=True, text=True, timeout=limit, stdin=subprocess.DEVNULL,
                           cwd=c["koren"], env=dict(os.environ, OFFICE_ROOT=c["koren"], OFFICE_LANG=i18n.jazyk(), **(env or {})))
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()[-VYSTUP_MAX:]
    except subprocess.TimeoutExpired:
        return 1, Tx("skript neskončil do %d sekúnd – stav skontroluj tlačidlom Obnoviť") % limit
    except OSError as e:
        return 1, Tx("skript sa nepodarilo spustiť: ") + type(e).__name__


def nacitaj_nastavenie(c):
    """Nastavenie centrály zo súboru inštalácie do bežiacej služby (bez reštartu jadra) → {ok, zmenene: [kľúče]} | {ok: False, error}.
    Prenášajú sa len kľúče, ktoré zapisuje balík; chýbajúci kľúč = prázdna hodnota (ako pri štarte služby)."""
    try:
        with open(c["nastavenia"], encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            raise ValueError
    except FileNotFoundError:
        d = {}
    except (OSError, ValueError) as e:
        return {"ok": False, "error": Tx("nastavenie inštalácie sa nedá prečítať: ") + type(e).__name__}
    zmenene = []
    for k in NACITAT:
        v = d.get(k, "")
        if not isinstance(v, str):
            continue
        if db.APP_DEFAULTS.get(k) != v:
            zmenene.append(k)
        db.APP_DEFAULTS[k] = v
        db.LOCAL_DEFAULTS[k] = v
    return {"ok": True, "zmenene": zmenene}


def _vysledok(ok, vystup, nac, **dalsie):
    if not nac.get("ok"):
        ok, vystup = False, (vystup + "\n" if vystup else "") + nac["error"] + Tx(" – služba pracuje s pôvodným nastavením, kým sa jadro nereštartuje")
    return dict({"ok": bool(ok), "vystup": vystup}, **dalsie)


def _doplnok(c):
    rc, out = _skript(c, "zapni-centralu.sh", "--nainstaluj-doplnok", limit=LIMIT["doplnok"])
    return rc, out, "" if rc == 0 else Tx("doplnok Telegram sa nepodarilo nainštalovať – pozri výstup a skús tlačidlo „Nainštalovať doplnok Telegram“")


def priprav(c, s, p):
    """Súbory centrály zo šablón, tri údaje do inštrukcií a (ak sa dá) hneď aj inštalácia doplnku Telegram."""
    if not s["ukony"]["priprav"]:
        return _odmietni(Tx("súbory centrály už existujú – nie je čo pripraviť"))
    env = None
    if not os.path.isfile(c["instrukcie"]) or ins.nevyplnene(c["instrukcie"]):
        env, zle = ins.over(p)
        if zle:
            return _odmietni(zle, 400)
    rc, out = _skript(c, "zapni-centralu.sh", "--priprav", limit=LIMIT["priprav"], env=env)
    audit, chyba = "kod=%d" % rc, ""
    if rc == 0 and env and ins.nevyplnene(c["instrukcie"]):      # inštrukcie už existovali s nevyplnenými miestami
        rc, o2 = _skript(c, "zapni-centralu.sh", "--dopln-instrukcie", limit=LIMIT["nastav"], env=env)
        out, audit = out + "\n" + o2, audit + " dopln=%d" % rc
    if rc == 0 and cz.stav()["ukony"].get("doplnok"):
        rc, o3, chyba = _doplnok(c)
        out, audit = out + "\n" + o3, audit + " doplnok=%d" % rc
    return {"ok": rc == 0, "vystup": out.strip()[-VYSTUP_MAX:], "error": chyba, "audit": audit}


def dopln_instrukcie(c, s, p):
    """Doplní len nevyplnené miesta v existujúcich inštrukciách centrály (skript spraví zálohu súboru); iný text nemení."""
    if not s["ukony"]["dopln_instrukcie"]:
        return _odmietni(Tx("v inštrukciách centrály nie je čo doplniť"))
    env, zle = ins.over(p)
    if zle:
        return _odmietni(zle, 400)
    rc, out = _skript(c, "zapni-centralu.sh", "--dopln-instrukcie", limit=LIMIT["nastav"], env=env)
    ostalo = ins.nevyplnene(c["instrukcie"])
    return {"ok": rc == 0 and not ostalo, "vystup": out, "error": "" if rc == 0 and not ostalo else Tx("inštrukcie sa nepodarilo doplniť – pozri výstup"),
            "audit": "kod=%d ostalo=%d" % (rc, len(ostalo))}


def nainstaluj_doplnok(c, s):
    if not s["ukony"]["doplnok"]:
        return _odmietni(s["ukony"].get("doplnok_dovod") or Tx("doplnok Telegram je už nainštalovaný"))
    rc, out, chyba = _doplnok(c)
    return {"ok": rc == 0, "vystup": out, "error": chyba, "audit": "kod=%d" % rc}


def uloz_kluc_robota(c, s, hodnota, nahradit=False):
    """Kľúč robota do súboru doplnku. Hodnota sa nikam inam nedostane – výsledok ani text chyby ju neobsahujú."""
    h = hodnota.strip() if isinstance(hodnota, str) else ""
    if not TVAR_KLUCA.match(h):
        return _odmietni(Tx("kľúč nemá tvar kľúča robota Telegram (číslice, dvojbodka, znaky) – skopíruj ho celý zo správy od @BotFather"), 400)
    if os.path.lexists(c["kluc"]) and nahradit is not True:
        return _odmietni(Tx("kľúč robota je už uložený – ak ho chceš nahradiť, zaškrtni „nahradiť uložený kľúč“"))
    if centrala_instalacia.ma() and centrala.okno().get("stav") != "nebezi":
        return _odmietni(Tx("centrála beží alebo sa to nedá zistiť – kľúč robota sa mení len pri vypnutej centrále"))
    docasny = c["kluc"] + ".novy"
    try:
        os.makedirs(c["tg"], mode=0o700, exist_ok=True)
        os.chmod(c["tg"], 0o700)
        if os.path.lexists(docasny):
            os.remove(docasny)
        with os.fdopen(os.open(docasny, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as f:
            f.write(RIADOK_KLUCA + h + "\n")
        os.chmod(docasny, 0o600)
        os.replace(docasny, c["kluc"])
    except OSError as e:
        try:
            os.remove(docasny)
        except OSError:
            pass
        return {"ok": False, "error": Tx("kľúč sa nepodarilo uložiť: ", _kontext="sluzba_centrala") + type(e).__name__, "audit": "chyba=" + type(e).__name__}
    return {"ok": True, "vystup": Tx("kľúč robota je uložený (práva 600); nikde sa nezobrazuje"), "audit": "nahradeny" if nahradit is True else "novy"}


def zapni(c, s, nazov):
    if not s["ukony"]["zapni"]:
        return _odmietni(s["ukony"]["zapni_dovod"] or Tx("centrála sa teraz nedá zapnúť"))
    nazov = str(nazov or "").strip() or s.get("okno") or ""
    if not cz.NAZOV_OKNA.match(nazov):
        return _odmietni(Tx("názov okna centrály má nepovolený tvar (písmená bez diakritiky, číslice, bodka, pomlčka, podčiarkovník; najviac 40 znakov)"), 400)
    rc, out = _skript(c, "zapni-centralu.sh", "--nastav-okno", nazov, limit=LIMIT["nastav"])
    nac = nacitaj_nastavenie(c)
    if rc != 0:
        return _vysledok(False, out, nac, error=Tx("zápis nastavenia zlyhal – centrála sa nezapla"), audit="okno=%s nastav=%d" % (nazov, rc))
    rc2, out2 = _skript(c, "zapni-centralu.sh", "--zapni-sluzbu", limit=LIMIT["zapni"])
    okno = centrala.okno()
    bezi = okno.get("stav") == "bezi"
    chyba = "" if rc2 == 0 and bezi else (Tx("služba centrály sa nezapla") if rc2 else Tx("služba centrály je zapnutá, ale okno centrály nebeží")) + \
        Tx(" – nastavenie „inštalácia centrálu má“ ostalo zapísané; oprav príčinu a skús znova, alebo centrálu vypni")
    return _vysledok(rc2 == 0 and bezi, (out + "\n" + out2).strip()[-VYSTUP_MAX:], nac, error=chyba,
                     audit="okno=%s nastav=%d sluzba=%d okno_stav=%s" % (nazov, rc, rc2, okno.get("stav")))


def vypni(c, s):
    if not s["ukony"]["vypni"]:
        return _odmietni(Tx("centrála je už vypnutá"))
    rc, out = _skript(c, "vypni-centralu.sh", "--ano", limit=LIMIT["vypni"])
    nac = nacitaj_nastavenie(c)
    ma = centrala_instalacia.ma()
    return _vysledok(rc == 0 and not ma, out, nac, error="" if rc == 0 and not ma else Tx("vypnutie sa nedokončilo – pozri výstup"), audit="kod=%d ma=%d" % (rc, ma))


def prihlas(ukon, s, kod=None):
    """Prihlásenie centrály z karty (to isté prihlásenie používa AI motor): celé ho robí src/modules/ai_motor.py (odkaz výrobcu → kód).
    Kód sa neukladá, nevracia a nezapisuje. Pri bežiacej centrále ai_motor odmietne kódom 409 a program claude sa nespustí."""
    if ukon == "prihlas_zrus":
        ai_motor.login_cancel()
        return {"ok": True, "vystup": Tx("prihlásenie zrušené")}
    if ukon == "prihlas_start":
        if not s["ukony"]["prihlas"]:
            return _odmietni(s["ukony"].get("prihlas_dovod") or Tx("centrála je už prihlásená"))
        r = ai_motor.login_start()
        return {"ok": bool(r.get("ok")), "http": int(r.get("http", 200)), "error": str(r.get("error") or ""),
                "vystup": Tx("otvor odkaz na prihlásenie, prihlás sa a vlož kód, ktorý stránka ukáže") if r.get("ok") else ""}
    r = ai_motor.login_code(kod)
    return {"ok": bool(r.get("ok")), "http": int(r.get("http", 200)), "error": str(r.get("error") or ""),
            "vystup": (Tx("prihlásené – centrála sa prihlasuje účtom; AI motor služby beží na kľúči API") if ai_motor_platba.na_kluci()
                       else Tx("prihlásené – to isté prihlásenie používa centrála aj AI motor")) if r.get("ok") else ""}


def vykonaj(ukon, payload=None):
    """Jeden úkon naraz → {ok, vystup?, error?, http?, audit?}. Oprávnenie (správca, session) overuje volajúci."""
    p = payload if isinstance(payload, dict) else {}
    if ukon not in UKONY:
        return _odmietni(Tx("neznámy úkon"), 400)
    if not _zamok.acquire(blocking=False):
        return _odmietni(Tx("práve prebieha iný úkon zapnutia centrály – počkaj, kým skončí"))
    try:
        s, c = cz.stav(), cz.cesty()
        if s["rezim"] != cz.BALIK:
            return _odmietni(s["veta"] + Tx(" – z tejto obrazovky sa centrála nezapína ani nevypína"))
        if ukon.startswith("prihlas_"):
            return prihlas(ukon, s, p.get("kod"))
        if ukon == "priprav":
            return priprav(c, s, p)
        if ukon == "dopln_instrukcie":
            return dopln_instrukcie(c, s, p)
        if ukon == "nainstaluj_doplnok":
            return nainstaluj_doplnok(c, s)
        if ukon == "sparuj":
            return centrala_parovanie.sparuj(c, p.get("kod")) if s["ukony"]["sparuj"] else _odmietni(Tx("účet Telegram je už spárovaný alebo sa zoznam prístupu nedá prečítať"))
        if ukon == "len_povolenych":
            return centrala_parovanie.len_povolenych(c) if s["ukony"]["len_povolenych"] else _odmietni(Tx("robot už prijíma len povolených odosielateľov alebo ešte nikto nie je spárovaný"))
        if ukon == "uloz_kluc_robota":
            return uloz_kluc_robota(c, s, p.get("hodnota"), p.get("nahradit"))
        if ukon == "zapni":
            return zapni(c, s, p.get("okno"))
        return vypni(c, s)
    finally:
        _zamok.release()
