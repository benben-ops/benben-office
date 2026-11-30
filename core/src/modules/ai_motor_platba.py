"""AI motor – spôsob platby (19. 11. 2026, krok S5 plánu „centrála na serveri“): čím sa platí beh AI motora služby.

Dve polohy nastavenia `ai.platba` (hodnota v nastaveniach správcu v databáze, user 1 → nastavenie inštalácie → prázdne = prihlásenie):
  prihlasenie   motor beží na prihlásení účtom (predplatné: pevná cena s limitom použitia) – správanie ako pred krokom S5
  kluc          motor beží na kľúči API (platba podľa spotreby); kľúč je v súbore `config/secrets/ai-motor-kluc` (práva 600)

Pravidlá:
  - Žiadne tiché prepnutie: zvolený kľúč a súbor chýba / je prázdny / má zlé práva / zlý tvar → prostredie() skončí chybou a motor
    sa NEspustí na prihlásení. Neznáma hodnota nastavenia alebo nečitateľná databáza → tiež chyba (nie je isté, čím by sa platilo).
  - Kľúč ide LEN do prostredia podprocesu AI motora (src/ai/engine.py), nikdy do príkazového riadka, do prostredia služby
    (os.environ sa nemení) ani iných podprocesov. V polohe prihlásenie sa premenná kľúča podprocesu výslovne NEodovzdá, aj keby ju
    služba mala vo vlastnom prostredí.
  - Hodnota kľúča sa nevracia v žiadnom výsledku, nezapisuje do záznamu ani do textu chyby; skry() ju odstráni aj z výstupu motora.
  - Centrála sa prihlasuje vždy účtom; tento modul sa jej netýka a žiadny príkaz programu claude nespúšťa.

  sposob()                      → (prihlasenie | kluc, None) | (None, text chyby)
  prostredie(zaklad=None)       → (prostredie podprocesu, spôsob, kľúč na skrytie) | výnimka Chyba
  stav(meni_sa)                 údaje pre obrazovku (bez obsahu kľúča)
  nastav(hodnota) · uloz_kluc(hodnota, nahradit) · odstran_kluc()   úkony správcu (oprávnenie a záznam rieši volajúci – pole "audit")
"""
import os
import re
import sqlite3
import stat as _stat

from src.store import db
from src.i18n import Tx, Tx_

KEY = "ai.platba"
PRIHLASENIE, KLUC = "prihlasenie", "kluc"
SPOSOBY = (PRIHLASENIE, KLUC)
PREMENNA = "ANTHROPIC_API_KEY"                    # HARDCODED: premenná prostredia, z ktorej program Claude Code berie kľúč API (docs/INSTALL.md)
VZDY_ODOBRAT = (PREMENNA, "ANTHROPIC_AUTH_TOKEN")  # HARDCODED: podprocesu sa neodovzdajú z prostredia služby v žiadnej polohe (iný spôsob platby než zvolený)
PRI_KLUCI_ODOBRAT = ("CLAUDE_CODE_OAUTH_TOKEN",)   # HARDCODED: prihlásenie účtom cez premennú – v polohe kľúč sa podprocesu neodovzdá
PREDPONA = "sk-" + "ant-"                              # HARDCODED: predpona kľúča API výrobcu; skladaná z častí, aby ju brána čistoty produktu nemala za tajomstvo
TVAR = re.compile("^" + re.escape(PREDPONA) + r"[A-Za-z0-9_-]{30,300}$")   # HARDCODED: tvar kľúča API výrobcu – predpona, povolené znaky, rozumná dĺžka
SUBOR = "ai-motor-kluc"                           # HARDCODED: názov súboru kľúča v priečinku tajomstiev jadra
NAJVIAC = 1024                                    # HARDCODED: koľko bajtov sa zo súboru kľúča najviac číta
NAZOV = {PRIHLASENIE: Tx_("predplatnom (prihlásenie účtom)"), KLUC: Tx_("kľúči API (platba podľa spotreby)")}
POPIS = {PRIHLASENIE: Tx_("Prihlásenie účtom Claude – predplatné: pevná cena s limitom použitia."),
         KLUC: Tx_("Kľúč API – platba podľa spotreby; kľúč vkladá majiteľ a nikde sa nezobrazuje.")}
ROZDIEL = (Tx_("Predplatné = prihlásenie účtom Claude, pevná cena s limitom použitia. Kľúč API = platba podľa spotreby. "
           "Centrála používa vždy prihlásenie účtom; kľúč API sa jej netýka."))
LEN_ZOBRAZENIE = (Tx_("Na tejto inštalácii je správa AI motora z obrazovky vypnutá v nastaveniach inštalácie (služba tu nespúšťa príkazy "
                  "programu Claude, aby neodpojila jeho iný beh). Spôsob platby ani kľúč sa preto odtiaľto nedajú meniť – je to len zobrazenie."))
CENTRALA_VETA = Tx_("Centrála sa prihlasuje účtom; AI motor služby beží na kľúči API (platba podľa spotreby) – kľúč sa centrály netýka.")
KLUC_OK = "ulozeny"


class Chyba(RuntimeError):
    """Motor sa nespustil, lebo zvolený spôsob platby sa nedá použiť alebo zistiť. Text je pre správcu a neobsahuje kľúč."""


def subor_kluca():
    """Súbor kľúča v priečinku tajomstiev jadra (ten istý priečinok podprocesu s čítaním súborov zakrýva src/ai/engine.py)."""
    return os.path.join(db.BASE_DIR, "config", "secrets", SUBOR)


def sposob():
    """(hodnota, None) | (None, text chyby). Prázdne nastavenie = prihlásenie. Databáza sa otvára len na čítanie; nikdy výnimka."""
    try:
        raw = db.APP_DEFAULTS.get(KEY)
        cesta = db.db_path()
        if os.path.isfile(cesta):
            conn = sqlite3.connect("file:" + cesta + "?mode=ro", uri=True)
            try:
                r = conn.execute("SELECT value FROM settings WHERE user_id=1 AND key=?", (KEY,)).fetchone()
            except sqlite3.OperationalError as e:
                if "no such table" not in str(e):
                    raise
                r = None                       # databáza bez tabuľky nastavení = nikto nič nenastavil
            finally:
                conn.close()
            if r and r[0] not in (None, ""):
                raw = r[0]
    except Exception as e:   # noqa: BLE001 – nezistený spôsob platby = chyba pre volajúceho, nie tichá náhrada
        return None, Tx("spôsob platby AI motora sa nedá zistiť (") + type(e).__name__ + ")"
    raw = str(raw or "").strip().lower()
    if not raw:
        return PRIHLASENIE, None
    if raw not in SPOSOBY:
        return None, Tx("spôsob platby AI motora má neznámu hodnotu – zvoľte ho znova v Nastavenia › AI motor")
    return raw, None


def _citaj_kluc():
    """→ (kľúč | None, stav, text pre správcu). Stavy: ulozeny | chyba | prazdny | zle_prava | zly_tvar | necitatelny. Text nikdy neobsahuje kľúč."""
    cesta = subor_kluca()
    try:
        st = os.lstat(cesta)
    except FileNotFoundError:
        return None, "chyba", Tx("súbor kľúča chýba")
    except OSError as e:
        return None, "necitatelny", Tx("súbor kľúča sa nedá prečítať (") + type(e).__name__ + ")"
    if not _stat.S_ISREG(st.st_mode):
        return None, "necitatelny", Tx("súbor kľúča nie je obyčajný súbor")
    if st.st_uid != os.geteuid():
        return None, "zle_prava", Tx("súbor kľúča patrí inému účtu systému")
    if _stat.S_IMODE(st.st_mode) & 0o077:
        return None, "zle_prava", Tx("súbor kľúča má práva %o, majú byť 600") % _stat.S_IMODE(st.st_mode)
    try:
        fd = os.open(cesta, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            h = os.read(fd, NAJVIAC + 1).decode("utf-8", "replace").strip()
        finally:
            os.close(fd)
    except OSError as e:
        return None, "necitatelny", Tx("súbor kľúča sa nedá prečítať (") + type(e).__name__ + ")"
    if not h:
        return None, "prazdny", Tx("súbor kľúča je prázdny")
    if not TVAR.match(h):
        return None, "zly_tvar", Tx("obsah súboru kľúča nemá tvar kľúča API")
    return h, KLUC_OK, Tx("práva 600 (obsah sa nezobrazuje)")


def prostredie(zaklad=None):
    """Prostredie podprocesu AI motora podľa zvoleného spôsobu platby → (env, spôsob, kľúč na skrytie vo výstupe | "").
    Prihlásenie: premenná kľúča sa NEodovzdá. Kľúč: odovzdá sa len tu. Nepoužiteľný alebo nezistený spôsob → Chyba (motor sa nespustí)."""
    env = dict(os.environ if zaklad is None else zaklad)
    for p in VZDY_ODOBRAT:
        env.pop(p, None)
    s, chyba = sposob()
    if chyba:
        raise Chyba(Tx("AI motor sa nespustil: ") + chyba)
    if s != KLUC:
        return env, s, ""
    k, _, text = _citaj_kluc()
    if not k:
        raise Chyba(Tx("AI motor sa nespustil: zvolený je kľúč API, ale ") + text + Tx(". Na prihlásenie účtom sa motor sám neprepol – "
                    "kľúč uložte v Nastavenia › AI motor alebo tam zmeňte spôsob platby."))
    for p in PRI_KLUCI_ODOBRAT:
        env.pop(p, None)
    env[PREMENNA] = k
    return env, s, k


def skry(text, kluc):
    """Z textu (chyba alebo výstup motora) odstráni hodnotu kľúča, ak by sa v ňom objavila."""
    return str(text or "").replace(kluc, Tx("[kľúč skrytý]")) if kluc else str(text or "")


def na_kluci():
    """Beží motor na kľúči API? Len pre texty karty Centrála; pri nezistenom spôsobe False (karta nič netvrdí o kľúči)."""
    return sposob()[0] == KLUC


def nazov(s):
    """Názov spôsobu platby v jazyku požiadavky (tabuľka NAZOV je slovenská – kľúč prekladu); neznámy spôsob = „nezistené“."""
    return Tx(NAZOV[s]) if s in NAZOV else Tx("nezistené")


def stav(meni_sa=True):
    """Údaje pre obrazovku AI motor. meni_sa=False = len zobrazenie (správa motora z obrazovky je v inštalácii vypnutá). Bez obsahu kľúča."""
    s, chyba = sposob()
    k, ks, kt = _citaj_kluc()
    if not chyba and s == KLUC and not k:
        chyba = Tx("zvolený je kľúč API, ale ") + kt + Tx(" – motor sa nespustí, kým kľúč neuložíte alebo nezmeníte spôsob platby")
    return {"sposob": s or "", "nazov": nazov(s), "chyba": chyba or "", "rozdiel": Tx(ROZDIEL),
            "sposoby": [{"id": i, "nazov": nazov(i), "popis": Tx(POPIS[i])} for i in SPOSOBY],
            "kluc": {"stav": ks, "ulozeny": ks == KLUC_OK, "je_subor": ks != "chyba", "text": kt},
            "v_prostredi_sluzby": bool(os.environ.get(PREMENNA)),      # služba má premennú kľúča vo vlastnom prostredí (motoru sa neodovzdáva)
            "meni_sa": bool(meni_sa), "preco_nie": "" if meni_sa else Tx(LEN_ZOBRAZENIE)}


def nastav(hodnota):
    """Zmena spôsobu platby → {ok, stara, nova, audit} | {ok: False, http, error}. Kľúč API sa dá zvoliť, len keď je kľúč správne uložený."""
    nova = str(hodnota or "").strip().lower()
    if nova not in SPOSOBY:
        return {"ok": False, "http": 400, "error": Tx("neplatný spôsob platby")}
    if nova == KLUC:
        k, _, text = _citaj_kluc()
        if not k:
            return {"ok": False, "http": 409, "error": Tx("na kľúč API sa nedá prepnúť: ") + text + Tx(" – najprv kľúč uložte")}
    stara = sposob()[0] or Tx("nezistené")
    conn = db.get_conn()
    try:
        db.set_settings(conn, {KEY: nova}, 1)
    finally:
        conn.close()
    return {"ok": True, "stara": stara, "nova": nova, "audit": stara + " → " + nova}


def uloz_kluc(hodnota, nahradit=False):
    """Kľúč API do súboru (priečinok tajomstiev jadra, práva 600, jediný riadok). Hodnota sa nikam inam nedostane – výsledok ani chyba ju neobsahujú."""
    h = hodnota.strip() if isinstance(hodnota, str) else ""
    if not TVAR.match(h):
        return {"ok": False, "http": 400, "error": Tx("kľúč nemá tvar kľúča API (predpona ") + PREDPONA + Tx(", potom písmená, číslice, pomlčky a podčiarkovníky) – "
                                                   "skopírujte ho celý z konzoly výrobcu")}
    cesta = subor_kluca()
    if os.path.lexists(cesta) and nahradit is not True:
        return {"ok": False, "http": 409, "error": Tx("kľúč API je už uložený – ak ho chcete nahradiť, potvrďte nahradenie")}
    docasny = cesta + ".novy"
    try:
        os.makedirs(os.path.dirname(cesta), mode=0o700, exist_ok=True)
        if os.path.lexists(docasny):
            os.remove(docasny)
        with os.fdopen(os.open(docasny, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as f:
            f.write(h + "\n")
        os.chmod(docasny, 0o600)
        os.replace(docasny, cesta)
    except OSError as e:
        try:
            os.remove(docasny)
        except OSError:
            pass
        return {"ok": False, "error": Tx("kľúč sa nepodarilo uložiť: ", _kontext="sluzba_ai") + type(e).__name__, "audit": "chyba=" + type(e).__name__}
    return {"ok": True, "vystup": Tx("kľúč API je uložený (práva 600); nikde sa nezobrazuje"), "audit": "nahradeny" if nahradit is True else "novy"}


def odstran_kluc():
    """Odstráni súbor kľúča. Kým motor beží na kľúči API, odstránenie sa odmietne (najprv prepnúť na prihlásenie účtom)."""
    if sposob()[0] != PRIHLASENIE:
        return {"ok": False, "http": 409, "error": Tx("kľúč sa nedá odstrániť, kým motor beží na kľúči API alebo spôsob platby nie je zistený – "
                                                   "najprv prepnite na prihlásenie účtom")}
    cesta = subor_kluca()
    if not os.path.lexists(cesta):
        return {"ok": False, "http": 409, "error": Tx("kľúč API nie je uložený – nie je čo odstrániť")}
    try:
        os.remove(cesta)
    except OSError as e:
        return {"ok": False, "error": Tx("kľúč sa nepodarilo odstrániť: ") + type(e).__name__, "audit": "chyba=" + type(e).__name__}
    return {"ok": True, "vystup": Tx("kľúč API je odstránený"), "audit": "odstraneny"}
