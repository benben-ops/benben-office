"""Modul Projekty (19. 11. 2026, plán „modul Projekty v jadre“ v1, kroky 1 a 2): aké projekty inštalácia má, v akom sú stave
a či beží centrála. Tento súbor len ČÍTA; zápisy do vlastnej evidencie robí projekty_zapis.py (len správca).

Zoznam má dva zdroje, na obrazovke sú vedľa seba:
  1. REGISTER ZO SÚBORU (len na čítanie, ak je jeho cesta v nastaveniach inštalácie – `projekty.register` v config/local-defaults.json;
     nie databáza – cesta sa nedá zmeniť akciou služby). Cesta je absolútna, alebo relatívna k priečinku nad inštaláciou.
     Tvar súboru: {"projekty": [ {...}, ... ]} alebo priamo zoznam; z každej položky sa do výstupu berie LEN
         slug → kľúč · nazov → názov · popis → popis jednou vetou · typ → stav · ucel → účel · rutiny[].nazov, rutiny[].cas → rutiny
     Všetky ostatné polia (cesty, kontakty, zákazy, rozpočty …) sa do výstupu nedostanú – modul môže vidieť aj iný používateľ než
     správca. Neznáme polia sa ignorujú, položka bez platného kľúča sa preskočí a spočíta; nečitateľný súbor alebo zlý tvar = veta
     pre obrazovku, nikdy výnimka. Do súboru sa nikdy nezapisuje.
     SÚBOR POPISOV (voliteľný, len na čítanie; `projekty.popisy` v tom istom súbore nastavení, cesta rovnako ako pri registri):
     {"<kľúč projektu>": "popis jednou vetou"}. Platí pre projekty z registra (kľúč sa porovnáva presne) a má prednosť pred poľom
     `popis` v registri. Cudzí text sa tu nekontroluje odmietnutím, ale upraví: riadiace znaky preč, jeden riadok, najviac
     MAX_POPIS znakov (dlhší sa oreže so znakom „…“). Chýbajúci súbor alebo zlý tvar = veta pre správcu, zoznam funguje ďalej.
  2. VLASTNÁ EVIDENCIA (krok 2) – tabuľka `projekty` v databáze jadra, zakladá ju modul sám (`ensure`, len pridáva: tabuľku, ak
     chýba, a chýbajúce stĺpce; opakované volanie nič nemení). Nič sa z nej nemaže – projekt sa dá len presunúť do archívu.

Stavy (spoločné pre oba zdroje): aktivny · udrziavany · rutinovy · novy · archiv; iná hodnota = `ine`.
Stav centrály: modul nič nezisťuje sám – skladá vetu z hotových funkcií karty Centrála (centrala_instalacia.ma, centrala.okno,
centrala_zapnutie.stav, centrala_zhrnutie.zhrnutie) a berie z nej len stavovú časť. Podrobnosti ostávajú na karte Centrála.
Odkaz na podrobný panel: nastavenie inštalácie `projekty.panel` – adresa (text) alebo {"url": …} alebo {"port": …, "cesta": …}
(rovnaký tvar ako dlaždica Portálu); prázdne alebo neplatné = odkaz sa neukáže.

  prehlad(conn, uid, stav="")          zoznam z oboch zdrojov + počty podľa stavu + stav zdrojov + veta o centrále + odkaz na panel
  detail(conn, uid, kluc, zdroj="")    jeden projekt | None (zdroj: register | vlastny | prázdne = prvý nájdený, register má prednosť)
"""
import json
import os
import re
import time
import unicodedata

from src.store import db
from src.modules import centrala, centrala_instalacia, centrala_zapnutie, centrala_zhrnutie
from src.i18n import Tx, Tx_

REGISTER_KEY = "projekty.register"
POPISY_KEY = "projekty.popisy"
PANEL_KEY = "projekty.panel"
STAVY = (("aktivny", Tx_("aktívny"), Tx_("Aktívne")), ("udrziavany", Tx_("udržiavaný"), Tx_("Udržiavané")), ("rutinovy", Tx_("rutinový"), Tx_("Rutinové")),
         ("novy", Tx_("nový"), Tx_("Nové")), ("archiv", Tx_("archív"), Tx_("Archív")))      # (kľúč, názov pri projekte, názov filtra)
INE = ("ine", Tx_("iný"), Tx_("Iné"))
ARCHIV = "archiv"
VSETKY = "vsetky"
REGISTER, VLASTNY = "register", "vlastny"
KLUC_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
MAX_SUBOR = 5 * 1024 * 1024        # bajtov – väčší súbor sa nečíta (register má desiatky kB)
MAX_NAZOV, MAX_UCEL, MAX_RUTIN, MAX_RUTINA = 200, 2000, 50, 120
MAX_POPIS = 160                    # popis jednou vetou (zoznam ho ukazuje pod názvom)
SMEROVE = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))    # znaky meniace smer textu

BEZ_PROJEKTOV = Tx_("Projekty tu zatiaľ nie sú.")
BEZ_ZOZNAMU_VETA = Tx_("Pre správcu: hotový zoznam projektov zo súboru sa dá pripojiť v nastaveniach inštalácie "
                       "(config/local-defaults.json, kľúč {REGISTER_KEY}).")      # krok 4c: text so zástupným miestom, preklad pri použití
BEZ_ZOZNAMU_SPRAVCA = BEZ_ZOZNAMU_VETA.replace("{REGISTER_KEY}", REGISTER_KEY)       # slovenské znenie ako doteraz
BEZ_CENTRALY = Tx_("Táto inštalácia centrálu nemá.")
CENTRALA_NEZISTENA = Tx_("Stav centrály sa nepodarilo zistiť.")

TABULKA = "projekty"
STLPCE = (("nazov", "TEXT NOT NULL DEFAULT ''"), ("popis", "TEXT NOT NULL DEFAULT ''"), ("ucel", "TEXT NOT NULL DEFAULT ''"), ("stav", "TEXT NOT NULL DEFAULT 'novy'"),
          ("stav_pred", "TEXT NOT NULL DEFAULT ''"),          # stav pred presunom do archívu (kam sa projekt vráti pri obnove)
          ("schopnosti", "TEXT NOT NULL DEFAULT ''"),         # jedna schopnosť na riadok
          ("odkaz", "TEXT NOT NULL DEFAULT ''"), ("poznamka", "TEXT NOT NULL DEFAULT ''"),
          ("zalozil", "TEXT NOT NULL DEFAULT ''"), ("zalozene", "TEXT NOT NULL DEFAULT ''"),
          ("zmenil", "TEXT NOT NULL DEFAULT ''"), ("zmenene", "TEXT NOT NULL DEFAULT ''"))


def ensure(conn):
    """Vlastná evidencia: založí tabuľku, ak chýba, a doplní chýbajúce stĺpce. Len pridáva; existujúce riadky ani iné tabuľky
    nemení. Opakované volanie nič nerobí."""
    mam = {r[1] for r in conn.execute(f"PRAGMA table_info({TABULKA})")}
    if not mam:
        conn.execute(f"CREATE TABLE IF NOT EXISTS {TABULKA} (kluc TEXT PRIMARY KEY, " + ", ".join(f"{s} {t}" for s, t in STLPCE) + ")")
        return
    for stlpec, typ in STLPCE:
        if stlpec not in mam:
            conn.execute(f"ALTER TABLE {TABULKA} ADD COLUMN {stlpec} {typ}")


def _text(v, n):
    """Text na obrazovku: len reťazec alebo číslo, orezaný; iný typ = prázdne."""
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        return ""
    return str(v).strip()[:n]


def riadiaci(ch):
    """Znak, ktorý do textu projektu nepatrí (riadiaci, oddeľovač riadka, znak meniaci smer textu, osamotený náhradný znak).
    Spoločná kontrola pre formulár (projekty_zapis odmietne) aj pre cudzí súbor popisov (tu sa znak vynechá)."""
    return unicodedata.category(ch) in ("Cc", "Cs", "Co", "Zl", "Zp") or ord(ch) in SMEROVE


def popis_zo_suboru(v):
    """Popis z cudzieho súboru (register, súbor popisov) → jeden riadok bez riadiacich znakov, najviac MAX_POPIS znakov; iný typ
    než text = prázdne."""
    if not isinstance(v, str):
        return ""
    t = "".join(ch for ch in " ".join(v.split()) if not riadiaci(ch)).strip()
    return t if len(t) <= MAX_POPIS else t[:MAX_POPIS - 1].rstrip() + "…"


def _spravca(conn, uid):
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid or 0),)).fetchone()
    return bool(r) and r[0] == "admin"


def _stav(kluc):
    return next((s for s in STAVY if s[0] == kluc), INE)


def _cesta(kluc):
    raw = db.LOCAL_DEFAULTS.get(kluc)
    raw = raw.strip() if isinstance(raw, str) else ""
    return os.path.join(os.path.dirname(db.BASE_DIR), raw) if raw else ""


def cesta_registra():
    """Cesta zo súboru nastavení inštalácie; prázdne = register nie je pripojený."""
    return _cesta(REGISTER_KEY)


def cesta_popisov():
    """Cesta súboru popisov zo súboru nastavení inštalácie; prázdne = súbor popisov nie je pripojený."""
    return _cesta(POPISY_KEY)


def _projekt(p):
    """Položka registra → len povolené polia, alebo None (bez platného kľúča)."""
    if not isinstance(p, dict):
        return None
    kluc = p.get("slug")
    if not isinstance(kluc, str) or not KLUC_RE.fullmatch(kluc):
        return None
    stav = _stav(p.get("typ") if isinstance(p.get("typ"), str) else "")
    rutiny = [{"nazov": _text(r.get("nazov"), MAX_RUTINA), "cas": _text(r.get("cas"), MAX_RUTINA)}
              for r in (p.get("rutiny") if isinstance(p.get("rutiny"), list) else [])[:MAX_RUTIN] if isinstance(r, dict)]
    return {"kluc": kluc, "nazov": _text(p.get("nazov"), MAX_NAZOV) or kluc, "popis": popis_zo_suboru(p.get("popis")), "stav": stav[0], "stav_nazov": Tx(stav[1]),
            "ucel": _text(p.get("ucel"), MAX_UCEL), "rutiny": [r for r in rutiny if r["nazov"]], "zdroj": REGISTER}


def _kedy(ts):
    t = time.localtime(ts)
    return f"{t.tm_mday}. {t.tm_mon}. {t.tm_year} {t.tm_hour:02d}:{t.tm_min:02d}"


def _kedy_text(s):
    """Čas z evidencie (RRRR-MM-DD HH:MM:SS) → 5. 3. 2026 14:07; iný tvar ostáva, ako je."""
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):\d\d", s or "")
    return f"{int(m[3])}. {int(m[2])}. {m[1]} {m[4]}:{m[5]}" if m else (s or "")


def nacitaj_popisy(kluce=()):
    """Súbor popisov → (popisy {kľúč: veta}, veta pre správcu). `kluce` = kľúče projektov registra (na spočítanie popisov, ktoré
    k žiadnemu nepatria). Nikdy výnimka; do súboru sa nezapisuje; pri akejkoľvek chybe sú popisy prázdne."""
    cesta = cesta_popisov()
    if not cesta:
        return {}, Tx("Pre správcu: krátke popisy projektov z registra sa dajú doplniť zo súboru popisov (nastavenie inštalácie {POPISY_KEY}).", POPISY_KEY=POPISY_KEY)
    zle = lambda co: ({}, Tx("Pre správcu: súbor popisov projektov {co} – projekty z registra sa ukazujú bez popisov z neho. Súbor {cesta} (nastavenie inštalácie {POPISY_KEY}).", co=co, cesta=cesta, POPISY_KEY=POPISY_KEY))
    try:
        if not os.path.isfile(cesta):
            return zle(Tx("sa nenašiel"))
        if os.stat(cesta).st_size > MAX_SUBOR:
            return zle(Tx("je priveľký"))
        with open(cesta, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, UnicodeDecodeError):
        return zle(Tx("sa nedá prečítať"))
    except ValueError:
        return zle(Tx("je poškodený (nedá sa rozobrať)"))
    if not isinstance(d, dict):
        return zle(Tx("má neočakávaný tvar (má to byť zoznam dvojíc kľúč projektu – veta)"))
    von = {k: popis_zo_suboru(v) for k, v in d.items()}
    von = {k: v for k, v in von.items() if v}
    veta = Tx("Pre správcu: popisy projektov z registra sa čítajú zo súboru {cesta} (nastavenie inštalácie {POPISY_KEY}), len na čítanie; popisov: {len(von)}.", cesta=cesta, POPISY_KEY=POPISY_KEY, **{"len(von)": len(von)})
    if len(d) - len(von):
        veta += Tx(" Preskočené položky, ktoré nie sú text alebo sú prázdne: {len(d) - len(von)}.", **{"len(d) - len(von)": len(d) - len(von)})
    bez = sum(1 for k in von if k not in kluce)
    if bez:
        veta += Tx(" Popisy, ku ktorým v registri nie je projekt s tým istým kľúčom: {bez}.", bez=bez)
    return von, veta


def nacitaj():
    """Register zo súboru → (projekty, zdroj). zdroj = {stav: ok | nenastaveny | necitatelny | zly_tvar, veta, cesta, [zmenene, pocet,
    preskocene, popisy]}; popisy = veta pre správcu o súbore popisov (ten má prednosť pred poľom `popis` v registri). Nikdy výnimka;
    do súborov sa nezapisuje."""
    cesta = cesta_registra()
    if not cesta:
        return [], {"stav": "nenastaveny", "veta": "", "cesta": ""}
    zle = lambda stav, veta: ([], {"stav": stav, "veta": veta, "cesta": cesta})   # noqa: E731
    try:
        if not os.path.isfile(cesta):
            return zle("necitatelny", Tx("Súbor so zoznamom projektov sa nenašiel – projekty z neho sa nedajú zobraziť."))
        st = os.stat(cesta)
        if st.st_size > MAX_SUBOR:
            return zle("necitatelny", Tx("Súbor so zoznamom projektov je priveľký – projekty z neho sa nedajú zobraziť."))
        with open(cesta, encoding="utf-8") as f:
            reg = json.load(f)
    except (OSError, UnicodeDecodeError):
        return zle("necitatelny", Tx("Súbor so zoznamom projektov sa nedá prečítať – projekty z neho sa nedajú zobraziť."))
    except ValueError:
        return zle("zly_tvar", Tx("Súbor so zoznamom projektov je poškodený (nedá sa rozobrať) – projekty z neho sa nedajú zobraziť."))
    polozky = reg.get("projekty") if isinstance(reg, dict) else reg
    if not isinstance(polozky, list):
        return zle("zly_tvar", Tx("Súbor so zoznamom projektov má neočakávaný tvar – projekty z neho sa nedajú zobraziť."))
    von, videne = [], set()
    for p in polozky:
        x = _projekt(p)
        if x and x["kluc"] not in videne:
            videne.add(x["kluc"])
            von.append(x)
    preskocene = len(polozky) - len(von)
    popisy, popisy_veta = nacitaj_popisy(videne)
    for x in von:
        x["popis"] = popisy.get(x["kluc"]) or x["popis"]
    veta = Tx("Projekty z registra sa čítajú zo súboru, len na čítanie. Súbor naposledy zmenený {_kedy(st.st_mtime)}, projektov: {len(von)}.", **{"_kedy(st.st_mtime)": _kedy(st.st_mtime), "len(von)": len(von)})
    if preskocene:
        veta += Tx(" Preskočené položky bez platného kľúča alebo s opakovaným kľúčom: {preskocene}.", preskocene=preskocene)
    return von, {"stav": "ok", "veta": veta, "cesta": cesta, "zmenene": _kedy(st.st_mtime), "pocet": len(von), "preskocene": preskocene,
                 "popisy": popisy_veta}


def _vlastny(r):
    """Riadok vlastnej evidencie → projekt pre výstup (mená tých, čo zapisovali, ostávajú – odstráni ich `detail` nesprávcovi)."""
    stav = _stav(r["stav"])
    return {"kluc": r["kluc"], "nazov": r["nazov"] or r["kluc"], "popis": r["popis"], "stav": stav[0], "stav_nazov": Tx(stav[1]), "ucel": r["ucel"], "rutiny": [],
            "zdroj": VLASTNY, "schopnosti": [s for s in (r["schopnosti"] or "").split("\n") if s], "odkaz": r["odkaz"], "poznamka": r["poznamka"],
            "zalozil": r["zalozil"], "zalozene": _kedy_text(r["zalozene"]), "zmenil": r["zmenil"], "zmenene": _kedy_text(r["zmenene"])}


def vlastne(conn):
    """Všetky projekty vlastnej evidencie (aj archivované)."""
    ensure(conn)
    return [_vlastny(r) for r in conn.execute(f"SELECT * FROM {TABULKA}")]


def spolu(conn):
    """Oba zdroje v jednom zozname, zoradené podľa stavu a názvu → (projekty, zdroj registra, počet vlastných)."""
    reg, zdroj = nacitaj()
    vl = vlastne(conn)
    poradie = {s[0]: i for i, s in enumerate(STAVY + (INE,))}
    return sorted(reg + vl, key=lambda x: (poradie[x["stav"]], x["nazov"].lower(), x["zdroj"])), zdroj, len(vl)


def centrala_veta():
    """Jedna veta o centrále z hotových funkcií karty Centrála – len stav (dodatok karty o tom, odkiaľ sa centrála zapína, sem
    nepatrí). → {ma: True | False | None, ton, stit, veta}; nikdy výnimka."""
    try:
        if not centrala_instalacia.ma():
            return {"ma": False, "ton": "neviem", "stit": Tx("nemá"), "veta": Tx(BEZ_CENTRALY)}
        okno = centrala.okno()
        z = centrala_zhrnutie.zhrnutie({"ma": True}, centrala_zapnutie.stav(okno), okno)
        veta, dodatok = z["veta"], centrala_zhrnutie.MIMO_VETA
        if dodatok and veta.endswith(dodatok):
            veta = veta[:-len(dodatok)] + "."
        return {"ma": True, "ton": z["ton"], "stit": z["stit"], "veta": veta}
    except Exception:   # noqa: BLE001 – veta o centrále je doplnok; jej chyba nesmie zhodiť zoznam projektov
        return {"ma": None, "ton": "neviem", "stit": Tx("neznáme"), "veta": Tx(CENTRALA_NEZISTENA)}


def panel():
    """Odkaz na podrobný panel z nastavení inštalácie → {"url"} | {"port", "cesta"} | None (prázdne alebo neplatné)."""
    d = db.LOCAL_DEFAULTS.get(PANEL_KEY)
    if isinstance(d, str):
        d = {"url": d}
    if not isinstance(d, dict):
        return None
    url = str(d.get("url") or "").strip()
    if url:
        ok = url.startswith("https://") or url.startswith("http://") or (url.startswith("/") and not url.startswith("//"))
        return {"url": url} if ok else None
    try:
        port = int(d.get("port"))
    except (TypeError, ValueError):
        return None
    cesta = str(d.get("cesta") or "/")
    if not (0 < port < 65536) or not cesta.startswith("/") or cesta.startswith("//"):
        return None
    return {"port": port, "cesta": cesta}


def _zdroj_pre(zdroj, spravca):
    """Cestu súboru a názov nastavenia vidí len správca – aj vetu o súbore popisov."""
    z = dict(zdroj)
    cesta, popisy = z.pop("cesta", ""), z.pop("popisy", "")
    if spravca and popisy:
        z["popisy"] = popisy
    if spravca:
        if z["stav"] == "nenastaveny":
            z["spravca"] = Tx(BEZ_ZOZNAMU_VETA, REGISTER_KEY=REGISTER_KEY)
        else:
            z["spravca"] = Tx("Pre správcu: súbor {cesta} (nastavenie inštalácie {REGISTER_KEY}).", cesta=cesta, REGISTER_KEY=REGISTER_KEY)
    return z


def prehlad(conn, uid, stav=""):
    """Zoznam projektov z oboch zdrojov (bez podrobností, s počtom rutín). stav = kľúč stavu | vsetky | prázdne (= všetky).
    Neznámy stav → ValueError."""
    stav = str(stav or "").strip() or VSETKY
    kluce = [s[0] for s in STAVY] + [INE[0]]
    if stav != VSETKY and stav not in kluce:
        raise ValueError(Tx("neznámy stav projektu"))
    projekty, zdroj, n_vlastnych = spolu(conn)
    spravca = _spravca(conn, uid)
    pocty = {k: sum(1 for p in projekty if p["stav"] == k) for k in kluce}
    filtre = [{"kluc": VSETKY, "nazov": Tx("Všetky"), "pocet": len(projekty)}] + \
             [{"kluc": k, "nazov": Tx(n), "pocet": pocty[k]} for k, _, n in STAVY + (INE,) if k != INE[0] or pocty[k]]
    zoznam = [{k: p[k] for k in ("kluc", "nazov", "popis", "stav", "stav_nazov", "ucel", "zdroj")} | {"n_rutin": len(p["rutiny"])}
              for p in projekty if stav == VSETKY or p["stav"] == stav]
    nazvy = [p["nazov"].strip().casefold() for p in zoznam]
    for p, n in zip(zoznam, nazvy):
        p["ukaz_kluc"] = nazvy.count(n) > 1       # rovnaký názov má v zobrazenom zozname viac projektov → rozlíši ich kľúč
    v_registri = {p["kluc"].lower() for p in projekty if p["zdroj"] == REGISTER}
    return {"ok": True, "stav": stav, "projekty": zoznam, "filtre": filtre, "zdroj": _zdroj_pre(zdroj, spravca),
            "evidencia": {"pocet": n_vlastnych, "veta": Tx("Vlastné projekty tejto inštalácie: {n_vlastnych}.", n_vlastnych=n_vlastnych) if n_vlastnych else ""},
            "oznacit_zdroj": zdroj["stav"] != "nenastaveny",      # pôvod projektu má zmysel ukazovať len tam, kde sú dva zdroje
            "rovnake_kluce": sorted(p["kluc"] for p in projekty if p["zdroj"] == VLASTNY and p["kluc"].lower() in v_registri),
            "prazdna_veta": Tx(BEZ_PROJEKTOV), "smie_zapisovat": spravca,
            "stavy": [{"kluc": k, "nazov": Tx(n)} for k, n, _ in STAVY if k != ARCHIV],      # stavy, ktoré sa dajú zvoliť pri zakladaní a úprave
            "centrala": centrala_veta(), "panel": panel()}


def detail(conn, uid, kluc, zdroj=""):
    """Jeden projekt, alebo None. Projekt z registra: názov, popis, stav, účel, rutiny. Vlastný: navyše schopnosti, odkaz, poznámka,
    kedy bol založený a zmenený; kto ho založil a zmenil, vidí len správca."""
    if not isinstance(kluc, str) or not KLUC_RE.fullmatch(kluc) or zdroj not in ("", REGISTER, VLASTNY):
        return None
    p = None
    if zdroj != VLASTNY:
        p = next((x for x in nacitaj()[0] if x["kluc"] == kluc), None)
    if p is None and zdroj != REGISTER:
        p = next((x for x in vlastne(conn) if x["kluc"] == kluc), None)
        if p and not _spravca(conn, uid):
            p = {k: v for k, v in p.items() if k not in ("zalozil", "zmenil")}
    return p
