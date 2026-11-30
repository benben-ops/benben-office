"""Jazyková vrstva služby (krok 0, 22. 11. 2026) – slovenský text v programe je kľúč, anglický slovník je v src/i18n/en/*.json.

Plán: example-org-AI-local/plans/plan-anglictina-jazykova-vrstva-v1 a v2 (+ doplnky R2a–R2c). Len štandardná knižnica.

    from src.i18n import Tx, Txn, Tx_, Txi
    Tx("neplatný e-mail")                       text v jazyku požiadavky; v slovenčine vráti vstup NEZMENENÝ
    Tx("Prípad {cid}: {n} správ", cid=c, n=5)   zástupné miesta {meno} (rovnaký zápis, aký drží register pri f-reťazci)
    Tx("Prihlásenie", _kontext="sluzba_x")      len pri texte, ktorý má v rôznych oblastiach registra rôzne anglické znenie
    Txn(n, "vec" if n == 1 else "veci")         tvar podľa počtu: slovenský tvar vyberá kód ako doteraz, anglický one / other slovník
    Txn(n, ("vec", "veci", "vecí"))             alebo tri tvary (1 / 2–4 / ostatné), prípadne dva (1 / ostatné)
    Tx_("Pošta")                                len označenie textu v konštante – nič neprekladá; preloží sa pri výstupe cez Tx(premenná)
    Tx_("odpoveď", _kontext="sluzba_posta")     označenie textu s rôznym znením v oblastiach; pri výstupe Tx(premenná, _kontext="sluzba_posta")
    Txi("úvodná stránka po prihlásení")         text v jazyku INŠTALÁCIE (audit a texty, ktoré sa ukladajú) – nie v jazyku požiadavky
    percent(85) · den(d, "%d.%m.")              formáty: „85 %“ / „85%“ · krátky dátum (slovensky daný formát, anglicky „6 Nov“)

Jazyk: požiadavka rozhrania si ho nastaví cez nastav_jazyk(z_poziadavky(...)) – poradie: cookie „lang“ zariadenia → jazyk účtu →
jazyk inštalácie (nastavenie ui.language) → sk. Mimo požiadavky (práca na pozadí, skripty, testy) platí jazyk inštalácie.
Chýbajúci preklad sa v inom jazyku než slovenčina ukáže ako [slovenský text] a raz sa zapíše do záznamu služby – nič sa nenahrádza potichu.
Značky uložené v dátach (doplnok R2b, časť 4) sa pri zápise neprekladajú: zapisuje sa slovenská konštanta bez Tx(); pri výpise Tx(značka),
v uloženom texte znacky(text, [značky]). Program značku v dátach hľadá vždy v slovenskom znení – staré aj nové dáta číta v oboch jazykoch.
Slovník sa z registra generuje (scripts/i18n_slovnik.py) a ručne sa neupravuje; zmenený súbor slovníka si služba načíta sama.
"""
import contextlib
import hashlib
import json
import os
import re
import threading
import time

ZDROJOVY = "sk"                               # jazyk textov v programe – nemá slovník
JAZYKY = ("sk", "en")
LOKALITA = {"sk": "sk-SK", "en": "en-GB"}     # formát dátumov a čísel na obrazovke
KLUC_NASTAVENIA = "ui.language"               # jazyk inštalácie (predvolené hodnoty programu / config/local-defaults.json) aj jazyk účtu
OBLAST_OBRAZOVKY = "ui_"                      # oblasti registra s týmto začiatkom patria obrazovke, ostatné službe

_DIR = os.path.dirname(os.path.abspath(__file__))
_ZASTUP = re.compile(r"\{([^{}]+)\}")
_stav = threading.local()
_zamok = threading.Lock()
_slovniky = {}                                # jazyk → {"overene", "podpis", "odtlacok", "oblasti", "sluzba"}
_ohlasene = set()


def jazyk_instalacie():
    try:
        from src.store import db
        kod = (db.APP_DEFAULTS.get(KLUC_NASTAVENIA) or "").strip().lower()
    except Exception:                         # noqa: BLE001 – vrstva nesmie zhodiť nástroj, ktorý nemá nastavenia služby
        kod = ""
    return kod if kod in JAZYKY else ZDROJOVY


def nastav_jazyk(kod=None):
    """Jazyk pre toto vlákno: kód, funkcia bez argumentov (vyhodnotí sa až pri prvom preklade) alebo None = jazyk inštalácie."""
    _stav.jazyk = kod


def jazyk():
    kod = getattr(_stav, "jazyk", None)
    if callable(kod):
        try:
            kod = kod()
        except Exception:                     # noqa: BLE001 – chyba pri zisťovaní jazyka nesmie zhodiť požiadavku
            kod = None
        _stav.jazyk = kod = kod if kod in JAZYKY else jazyk_instalacie()
    return kod if kod in JAZYKY else jazyk_instalacie()


def z_poziadavky(cookie_lang, jazyk_uctu=None):
    """Funkcia pre nastav_jazyk: cookie „lang“ zariadenia → jazyk účtu (funkcia bez argumentov) → jazyk inštalácie → sk."""
    def zisti():
        if cookie_lang in JAZYKY:
            return cookie_lang
        kod = jazyk_uctu() if jazyk_uctu else None
        return kod if kod in JAZYKY else jazyk_instalacie()
    return zisti


@contextlib.contextmanager
def v_jazyku(kod):
    """Dočasne iný jazyk vlákna (testy, správa pre príjemcu s iným jazykom)."""
    povodny = getattr(_stav, "jazyk", None)
    _stav.jazyk = kod
    try:
        yield
    finally:
        _stav.jazyk = povodny


def _nacitaj(kod):
    """Slovník jazyka zo súborov src/i18n/<jazyk>/*.json; zmenu súborov zistí najviac raz za 5 sekúnd."""
    s, teraz = _slovniky.get(kod), time.time()
    if s and teraz - s["overene"] < 5:
        return s
    with _zamok:
        priecinok = os.path.join(_DIR, kod)
        subory = sorted(f for f in os.listdir(priecinok) if f.endswith(".json")) if os.path.isdir(priecinok) else []
        podpis = tuple((f, os.path.getmtime(os.path.join(priecinok, f)), os.path.getsize(os.path.join(priecinok, f))) for f in subory)
        if s and s["podpis"] == podpis:
            s["overene"] = teraz
            return s
        oblasti, odtlacok = {}, hashlib.sha1()
        sluzba = {"texty": {}, "kontext": {}, "pocet": {}}
        try:
            for f in subory:
                with open(os.path.join(priecinok, f), "rb") as h:
                    surove = h.read()
                odtlacok.update(surove)
                d = json.loads(surove.decode("utf-8"))
                obl = d.get("oblast") or f[:-5]
                oblasti[obl] = d
                if not obl.startswith(OBLAST_OBRAZOVKY):
                    sluzba["texty"].update(d.get("texty") or {})
                    sluzba["pocet"].update(d.get("pocet") or {})
                    if d.get("kontext"):
                        sluzba["kontext"][obl] = d["kontext"]
        except (OSError, ValueError) as e:      # poškodený súbor slovníka nesmie zhodiť požiadavku: platí naposledy načítaný slovník
            print("⚠️ i18n: slovník [%s] sa nedá načítať: %s: %s" % (kod, type(e).__name__, e), flush=True)
            if s:
                s["overene"] = teraz
                return s
        s = _slovniky[kod] = {"overene": teraz, "podpis": podpis, "odtlacok": odtlacok.hexdigest()[:10], "oblasti": oblasti, "sluzba": sluzba}
        return s


def odtlacok(kod):
    """Odtlačok verzie slovníka jazyka – súčasť adresy slovníka obrazovky (zmena slovníka = nová adresa)."""
    return _nacitaj(kod)["odtlacok"]


def pre_obrazovku(kod, vzory):
    """Slovník obrazovky pre vymenované oblasti (mená alebo začiatok s hviezdičkou, len oblasti obrazovky):
    {"t": {sk: en}, "k": {oblasť: {sk: en}}, "p": {slovenský tvar: [one, other]}}."""
    von = {"t": {}, "k": {}, "p": {}}
    for obl, d in sorted(_nacitaj(kod)["oblasti"].items()):
        if not obl.startswith(OBLAST_OBRAZOVKY) or not any(obl == v or (v.endswith("*") and obl.startswith(v[:-1])) for v in vzory):
            continue
        von["t"].update(d.get("texty") or {})
        von["p"].update(d.get("pocet") or {})
        if d.get("kontext"):
            von["k"][obl] = d["kontext"]
    return von


def _chyba(kod, text):
    if (kod, text) not in _ohlasene and len(_ohlasene) < 2000:
        _ohlasene.add((kod, text))
        print("⚠️ i18n: chýba preklad [%s]: %s" % (kod, text[:160].replace("\n", "\\n")), flush=True)
    return "[" + text + "]"


def _dosad(text, hodnoty):
    return _ZASTUP.sub(lambda m: str(hodnoty[m.group(1)]) if m.group(1) in hodnoty else m.group(0), text) if hodnoty else text


def _preloz(kod, text, kontext=None):
    """Preklad jedného textu; medzery na okrajoch ostávajú (register drží text bez nich, dopĺňa ich kód)."""
    if kod == ZDROJOVY or not isinstance(text, str):
        return text
    jadro = text.strip()
    if not jadro:
        return text
    s = _nacitaj(kod)["sluzba"]
    en = (s["kontext"].get(kontext) or {}).get(jadro) if kontext else None      # znenie oblasti; text bez rôznych znení je v spoločných
    en = s["texty"].get(jadro) if en is None else en
    if en is None:
        en = _chyba(kod, jadro)
    zac = len(text) - len(text.lstrip())
    return text[:zac] + en + text[zac + len(jadro):]


def Tx(text, /, _kontext=None, **hodnoty):
    """Text v jazyku požiadavky (mimo požiadavky v jazyku inštalácie). V slovenčine vráti vstup nezmenený."""
    return _dosad(_preloz(jazyk(), text, _kontext), hodnoty)


def Txi(text, /, _kontext=None, **hodnoty):
    """Text v jazyku inštalácie – pre audit a texty, ktoré sa ukladajú v okamihu úkonu (spätne sa neprekladajú)."""
    return _dosad(_preloz(jazyk_instalacie(), text, _kontext), hodnoty)


def Tx_(text, _kontext=None):
    """Len označenie textu na neskorší preklad (konštanta, tabuľka názvov): vráti vstup; prekladá sa pri výstupe cez Tx(premenná).
    _kontext = meno oblasti pri texte, ktorý má v oblastiach rôzne anglické znenie (len pre kontrolu prevodu; pri výstupe ho treba uviesť znova)."""
    return text


def znacky(text, zoznam):
    """Uložený text (telo správy, chyba doručenia) na výpis: slovenské značky zo zoznamu nahradí ich prekladom. Dáta sa nemenia."""
    kod = jazyk()
    if kod != ZDROJOVY and isinstance(text, str):
        for z in zoznam:
            if z and z in text:
                text = text.replace(z, _preloz(kod, z))
    return text


def tvar_sk(pocet, tvary):
    """Slovenský tvar podľa počtu: 1 → prvý, 2–4 → druhý, ostatné (aj 0) → tretí; pri dvoch tvaroch 1 → prvý, ostatné → druhý."""
    if pocet == 1:
        return tvary[0]
    return tvary[1] if (len(tvary) < 3 or 2 <= pocet <= 4) else tvary[2]


def Txn(pocet, tvar, /, **hodnoty):
    """Tvar podľa počtu. tvar = slovenský tvar, ktorý už vybral kód (vráti sa nezmenený), alebo zoznam slovenských tvarov.
    V inom jazyku rozhodne slovník: „one“ pre presne 1, „other“ pre všetko ostatné vrátane nuly."""
    text = tvar if isinstance(tvar, str) else tvar_sk(pocet, tvar)
    kod = jazyk()
    if kod != ZDROJOVY and isinstance(text, str) and text.strip():
        jadro = text.strip()
        en = _nacitaj(kod)["sluzba"]["pocet"].get(jadro)
        zac = len(text) - len(text.lstrip())
        text = text[:zac] + (en[0 if pocet == 1 else 1] if en else _chyba(kod, jadro)) + text[zac + len(jadro):]
    return _dosad(text, hodnoty)


_MESIACE = {"en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")}


def percent(cislo):
    """Percentá vo vete alebo v údaji: slovensky „85 %“, anglicky „85%“ (krok 4a; na obrazovke I18N.percent)."""
    return "%s %%" % cislo if jazyk() == ZDROJOVY else "%s%%" % cislo


def den(d, sk):
    """Krátky dátum bez roka: v slovenčine presne formát `sk` (strftime) ako pred prevodom, v inom jazyku „6 Nov“ (na obrazovke I18N.den)."""
    kod = jazyk()
    return d.strftime(sk) if kod == ZDROJOVY else "%d %s" % (d.day, _MESIACE[kod][d.month - 1])


def instalacne(fn):
    """Vyhodnotí fn() v jazyku inštalácie – tvar podľa počtu a formát (Txn, percent, den) vnútri textu, ktorý sa ukladá alebo odchádza
    (krok 4c; Txi tvar podľa počtu nemá): instalacne(lambda: Txn(n, "deň" if n == 1 else "dni"))."""
    with v_jazyku(jazyk_instalacie()):
        return fn()


def den_rok(d, sk):
    """Dátum s rokom v jazyku INŠTALÁCIE pre text, ktorý sa ukladá alebo odchádza (krok 4e): slovensky presne formát `sk` (strftime)
    ako pred prevodom, v inom jazyku „6 Nov 2026“."""
    kod = jazyk_instalacie()
    return d.strftime(sk) if kod == ZDROJOVY else "%d %s %d" % (d.day, _MESIACE[kod][d.month - 1], d.year)


class Text(str):
    """Text s údajom pre program navyše (krok 7, 23. 11. 2026). Navonok obyčajný text (JSON, databáza, porovnanie).
    `kod` = kód príčiny – program sa rozhoduje podľa neho, nie podľa znenia (s_kodom);
    `zdroj` = [slovenský text, hodnoty], z ktorého text v jazyku inštalácie vznikol – čitateľ s iným jazykom si ho preloží (pre_citatela)."""
    kod = None
    zdroj = None


def s_kodom(text, kod):
    """Text, ktorý nesie kód príčiny pre program: s_kodom(Tx("balík tu nie je"), "bez_balika") → getattr(text, "kod", None)."""
    t = Text(text)
    t.kod = kod
    return t


def so_zdrojom(text, sk, hodnoty=None):
    """Uložený text (jazyk inštalácie), ktorý si pamätá slovenský text a hodnoty, z ktorých vznikol; hodnoty sa držia ako text."""
    t = Text(text)
    t.zdroj = [sk, {k: str(v) for k, v in (hodnoty or {}).items()}]
    return t


def zdroj(text):
    """Zdroj textu zo so_zdrojom (na zápis vedľa textu) alebo None."""
    z = getattr(text, "zdroj", None)
    return z if isinstance(z, (list, tuple)) and len(z) == 2 and isinstance(z[0], str) else None


def pre_citatela(text):
    """Text uložený v jazyku inštalácie na výpis v jazyku požiadavky: so známym zdrojom, ktorý má preklad, sa preloží; inak ostáva, ako je.
    Pri zhodnom jazyku (slovenčina na slovenskej inštalácii) vráti vstup bez zmeny."""
    z, kod = zdroj(text), jazyk()
    if not z or kod == jazyk_instalacie():
        return text
    if kod != ZDROJOVY and z[0].strip() not in _nacitaj(kod)["sluzba"]["texty"]:
        return text
    return Tx(z[0], **(z[1] if isinstance(z[1], dict) else {}))
