"""Hardvér a systém – jazyk textov modulu (23. 11. 2026, angličtina krok 4b; cesta A doplnku R2a plánu jazykovej vrstvy).

Čo sa ZAPISUJE do súborov v priečinku skenov (sken, vyhodnotenie, výsledky overení, pamäť upozornení, zmeny profilu), je vždy
slovenské – slovenský text je tam identita, podľa ktorej program riadky vyberá a porovnáva, a súbory sa prepnutím jazyka nemenia.
Do jazyka čitateľa sa prekladá až pri výpise:

  ident(riadok)        slovenská podoba riadku vyhodnotenia (skupina, názov, hodnota…) – na NEJ sa porovnáva; v slovenčine riadok sám
  bez_identity(zoznam) riadky bez pomocného poľa „_sk“ (pred odoslaním na obrazovku)
  ulozeny(text)        slovenský text prečítaný zo súboru → text v jazyku čitateľa: presné znenie, alebo znenie so zástupnými miestami
                       %s / %d (dosadené hodnoty sa vyčítajú z textu; vnorený text sa preloží tiež). Čo slovník nepozná, ostáva
                       nezmenené – nikdy sa neukáže ako chýbajúci preklad. V slovenčine vráti vstup bez zmeny.
  zoznam(texty)        to isté pre zoznam (účely priečinkov, zoznam „bez práv“)
  desatinne(text)      číslo s desatinnou čiarkou → v inom jazyku s bodkou
  slovensky()          blok, v ktorom sa texty skladajú po slovensky (zápis do súboru)
  instalacne()         blok v jazyku inštalácie (text odchádza správcovi alebo sa píše do súboru pre človeka)

Len štandardná knižnica a jazyková vrstva – bez databázy (používa to aj sken spúšťaný pred inštaláciou jadra)."""
import re

from src import i18n

OBLASTI = ("sluzba_stroj_stav", "sluzba_stroj_ukony")   # oblasti slovníka, z ktorých sa berú znenia uložených textov
PISMEN_MIN = 6      # HARDCODED: znenie so zástupnými miestami musí mať aspoň toľko písmen mimo nich (inak by sedelo na čokoľvek)
HLBKA_MAX = 2       # HARDCODED: koľkokrát sa smie preložiť text vnorený v dosadenej hodnote
_MIESTO = re.compile(r"(%[sd])")
_vzory = {}         # (jazyk, odtlačok slovníka) → (presné znenia, [(regulárny výraz, znenie, miesta)])


def ident(riadok):
    """Slovenská podoba riadku vyhodnotenia – identita, na ktorej program porovnáva (v slovenčine riadok sám)."""
    return (riadok.get("_sk") or riadok) if isinstance(riadok, dict) else riadok


def bez_identity(riadky):
    return [{k: v for k, v in x.items() if k != "_sk"} if isinstance(x, dict) and "_sk" in x else x for x in riadky or []]


def slovensky():
    return i18n.v_jazyku(i18n.ZDROJOVY)


def instalacne():
    return i18n.v_jazyku(i18n.jazyk_instalacie())


def _nacitaj(kod):
    s = i18n._nacitaj(kod)
    kluc = (kod, s["odtlacok"])
    if kluc not in _vzory:
        texty, vzory = {}, []
        for o in OBLASTI:
            texty.update((s["oblasti"].get(o) or {}).get("texty") or {})
        for sk, en in texty.items():
            casti = _MIESTO.split(sk)
            pevne = "".join(casti[::2])
            if len(casti) < 3 or "%" in pevne.replace("%%", "") or sum(1 for z in pevne if z.isalpha()) < PISMEN_MIN:
                continue
            if _MIESTO.findall(en) != casti[1::2] or "%" in "".join(_MIESTO.split(en)[::2]).replace("%%", ""):
                continue                                # preklad musí niesť tie isté miesta v tom istom poradí
            vyraz = "".join(re.escape(c.replace("%%", "%")) if i % 2 == 0 else ("(.+?)" if c == "%s" else r"(-?\d+)") for i, c in enumerate(casti))
            vzory.append((len(pevne), re.compile(vyraz, re.S), en, casti[1::2]))
        vzory.sort(key=lambda v: -v[0])                 # najprv znenie s najdlhšou pevnou časťou
        _vzory.clear()
        _vzory[kluc] = (texty, vzory)
    return _vzory[kluc]


def ulozeny(text, _hlbka=0):
    """Slovenský text zo súboru skenu → jazyk čitateľa. Neznámy text ostáva nezmenený; v slovenčine sa vráti vstup."""
    kod = i18n.jazyk()
    if kod == i18n.ZDROJOVY or not isinstance(text, str) or not text.strip():
        return text
    try:
        texty, vzory = _nacitaj(kod)
        jadro = text.strip()
        zac = len(text) - len(text.lstrip())
        if jadro in texty:
            return text[:zac] + texty[jadro] + text[zac + len(jadro):]
        if _hlbka < HLBKA_MAX:
            for _dlzka, vyraz, en, miesta in vzory:
                m = vyraz.fullmatch(jadro)
                if m:
                    hodnoty = tuple(int(h) if d == "%d" else ulozeny(h, _hlbka + 1) for h, d in zip(m.groups(), miesta))
                    return text[:zac] + en % hodnoty + text[zac + len(jadro):]
    except Exception:   # noqa: BLE001 – výpis uloženého textu nesmie zhodiť obrazovku; ostáva slovenské znenie
        pass
    return text


def zoznam(texty):
    return [ulozeny(x) for x in texty or []]


def desatinne(text):
    """Číslo zapísané s desatinnou čiarkou (stroj_stav._c) → v inom jazyku s bodkou."""
    return text if i18n.jazyk() == i18n.ZDROJOVY else text.replace(",", ".")
