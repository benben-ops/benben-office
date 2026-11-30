"""Posledný riadok logu rutiny → výsledok behu v registri Automatizácie v jazyku inštalácie (nález S4 čistej anglickej inštalácie 0.18.6).

Logy skriptov (`scripts/db_backup.py`, `scripts/mailbox_autoclean.py`) ostávajú slovenské: ich riadky číta a porovnáva aj miestna kontrola
záloh inštalácie (slová „hotovo“, „záloha=“, „ponechané=“). Prekladá sa preto až pri zápise výsledku do registra (adapter_logy, pravidlo (b)
i18n/README.md – uložený text v jazyku inštalácie). Známe vety programu sú v tabuľke VETY (každá hodnota = %s); iný riadok ostáva, ako je.

  vysledok(riadok)              riadok „RRRR-MM-DD HH:MM:SS,mmm ÚROVEŇ text“ alebo samotný text → ten istý riadok s textom v jazyku inštalácie
  vysledok_pre_citatela(riadok) uložený výsledok na obrazovku v jazyku prihláseného (nález R5 opakovanej skúšky 0.18.7): slovenská veta z VETY
                                a riadok súboru sken.log (sken stroja, analýza aktualizácií – kľúče „zdroj=… stav=…“) sa zložia vetou
                                čitateľa; slovenský čitateľ dostane uložené znenie bez zmeny, neznámy riadok ostáva
  nazov(key, ulozeny)           názov zabudovanej rutiny (záloha databázy, čistenie schránok, sken stroja) v jazyku prihláseného, keď je
                                uložený názov predvolený názov inštalátora v ktoromkoľvek jazyku alebo kľúč (nález R3); vlastný názov ostáva
"""
import re

from src.i18n import JAZYKY, Tx, Txi, Tx_, jazyk, jazyk_instalacie, v_jazyku, ZDROJOVY

VETY = (   # znenie riadkov logu zo skriptov (formát log.info/log.error), hodnoty ako %s
    Tx_("hotovo%s: záloha=%s, zmazané=%s, ponechané=%s, retencia=%s d"),
    Tx_("záloha OK %s → %s (%s B)"),
    Tx_("záloha ZLYHALA: %s"),
    Tx_("zmazané %s (vek %s d > %s d)"),
    Tx_("DRY-RUN zmazal by som %s (vek %s d > %s d)"),
    Tx_("%s: zmazané %s správ (%s MB) staršie ako %s → INBOX %s správ · záloha %s (%s)"),
    Tx_("[DRY-RUN] %s INBOX %s správ: kandidáti staršie ako %s: %s (%s MB) (%s)"),
    Tx_("žiadny účet s mailbox_maintenance.enabled=1%s"),
)
_HLAVA = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ [A-Z]+ )(.*)$", re.S)
_VZORY = [(re.compile("^" + "(.*?)".join(re.escape(k) for k in v.split("%s")) + "$", re.S), v) for v in VETY]

# Riadky súboru sken.log (src/modules/stroj_stav.uloz, stroj_aktualizacie.analyzuj) – kľúče a hodnoty sú technické a ostávajú v súbore;
# na obrazovke sa zložia vetou. HARDCODED: tvar riadku musí sedieť so zápisom v týchto dvoch súboroch.
SKEN = Tx_("%s sken stroja: spustil %s, stav %s, trvanie %s s, príkazov %s, nezistené údaje %s, profil %s, zmazané staré súbory %s")
ANALYZA = Tx_("%s analýza aktualizácií: verdikt %s, čaká balíkov %s, %s, trvanie %s s")
_SKEN_RE = re.compile(r"^(.+?) zdroj=(\S+) stav=(\S+) trvanie=(\S+?)s prikazov=(\S+) nezistene=(\d+) profil=(\S+) zmazane=(\d+)$")
_ANALYZA_RE = re.compile(r"^(.+?) analyza aktualizacii verdikt=(\S+) caka=(\d+) .*?ai=(ano|nie) trvanie=(\S+?)s$")
ZDROJ_SKENU = {"casovac": Tx_("denný časovač"), "tlacidlo": Tx_("tlačidlo na obrazovke"), "instalator": Tx_("inštalátor"),
               "hlasenia": Tx_("hlásenia modulov"), "aktualizacia": Tx_("aktualizácia inštalácie"), "rucne": Tx_("ručné spustenie skriptu")}
STAV_SKENU = {"ok": Tx_("v poriadku"), "pozor": Tx_("treba skontrolovať"), "zle": Tx_("treba zasiahnuť"), "neviem": Tx_("nedá sa zistiť"),
              "info": Tx_("na vedomie")}
PROFIL = {"vytvoreny": Tx_("vytvorený"), "zmeneny": Tx_("zmenený"), "bez-zmeny": Tx_("bez zmeny")}
AI = {"ano": Tx_("so zhrnutím AI"), "nie": Tx_("bez zhrnutia AI")}

# Zabudované rutiny, ktoré zakladá inštalátor (install/55-timers.sh, „automatizacia“ › „logy“: kľúč → [log, perióda, názov]).
# HARDCODED: kľúče z 55-timers.sh (zaloha-databazy, cistenie-schranok, sken-stroja); nález N1 opakovanej skúšky 0.18.11 (25. 11. 2026):
# starší kľúč zálohy `zaloha-db` (config/local-defaults.example.json, staršie inštalácie) platí ďalej ako druhé meno tej istej rutiny.
NAZVY_RUTIN = {"zaloha-databazy": Tx_("Záloha databázy"), "cistenie-schranok": Tx_("Čistenie schránok"), "sken-stroja": Tx_("Sken stroja")}
NAZVY_INSTALATORA = {"zaloha-databazy": ("Database backup",), "cistenie-schranok": ("Mailbox cleaning",), "sken-stroja": ("Machine scan",)}   # HARDCODED: anglické názvy z 55-timers.sh
STARSIE_KLUCE = {"zaloha-db": "zaloha-databazy"}   # starší kľúč → kľúč inštalátora
for _stary, _novy in STARSIE_KLUCE.items():
    NAZVY_RUTIN[_stary], NAZVY_INSTALATORA[_stary] = NAZVY_RUTIN[_novy], NAZVY_INSTALATORA[_novy]


def vysledok(riadok):
    if not isinstance(riadok, str) or jazyk_instalacie() == ZDROJOVY:
        return riadok
    m = _HLAVA.match(riadok)
    hlava, text = (m.group(1), m.group(2)) if m else ("", riadok)
    for vyraz, veta in _VZORY:
        z = vyraz.match(text)
        if z:
            return hlava + Txi(veta) % z.groups()
    return riadok


def _hodnota(tab, k):
    return Tx(tab[k]) if k in tab else k


def vysledok_pre_citatela(riadok):
    if not isinstance(riadok, str) or jazyk() == ZDROJOVY:
        return riadok
    try:
        m = _HLAVA.match(riadok)
        hlava, text = (m.group(1), m.group(2)) if m else ("", riadok)
        for vyraz, veta in _VZORY:
            z = vyraz.match(text)
            if z:
                return hlava + Tx(veta) % z.groups()
        z = _SKEN_RE.match(riadok)
        if z:
            cas, zdroj, stav, trvanie, prikazov, nezistene, profil, zmazane = z.groups()
            return Tx(SKEN) % (cas, _hodnota(ZDROJ_SKENU, zdroj), _hodnota(STAV_SKENU, stav), trvanie, prikazov, nezistene, _hodnota(PROFIL, profil), zmazane)
        z = _ANALYZA_RE.match(riadok)
        if z:
            from src.modules import stroj_akt_pravidla   # až pri volaní – modul Automatizácie nesmie pri načítaní ťahať moduly stroja
            cas, verdikt, caka, ai, trvanie = z.groups()
            return Tx(ANALYZA) % (cas, _hodnota(stroj_akt_pravidla.VERDIKTY, verdikt), caka, Tx(AI[ai]), trvanie)
    except Exception:   # noqa: BLE001 – výpis registra nesmie zlyhať pre jeden riadok; ostáva uložené znenie
        pass
    return riadok


def nazov(key, ulozeny):
    sk = NAZVY_RUTIN.get(key)
    if not sk:
        return ulozeny
    predvolene = {sk, key, *NAZVY_INSTALATORA.get(key, ())}
    for kod in JAZYKY:
        with v_jazyku(kod):
            predvolene.add(Tx(sk))
    return Tx(sk) if ulozeny in predvolene else ulozeny
