"""Modul MCP (26. 11. 2026, krok 1 – skúška): ktoré MCP pripojenia inštalácia má a či ich centrála naozaj má k dispozícii.
Len ČÍTA, len pre správcu. Dva zdroje, oba súbory mimo databázy (cesty v nastaveniach inštalácie config/local-defaults.json,
absolútne alebo relatívne k priečinku nad inštaláciou – rovnako ako register projektov):
  1. REGISTER (`mcp.register`) – {"pripojenia": [{nazov, ucel, druh, pouziva, stav, poznamka}]}; bez kľúčov a hesiel.
     druh: program | adresa | doplnok | konektor · stav: aktivne | planovane | vyradene. Iné polia sa do výstupu nedostanú.
  2. POHĽAD CENTRÁLY (`mcp.stav`) – {"cas": ISO, "pripojene": [{nazov, nastrojov}]}; zapisuje ho centrála po štarte relácie.
Krok 2 (26. 11. 2026, schválené správcom – možnosť A) pridáva tri kontroly; každá len číta:
  3. NASTAVENIE CLAUDE (`mcp.nastavenie_claude`, celá cesta k súboru) – služba z neho berie LEN názvy pripojení a ich druh
     (program / adresa); príkazy, argumenty, premenné, hlavičky ani adresy sa nečítajú do výstupu ani do logu.
  4. BEŽIACE PROGRAMY – potomkovia procesov `claude` na tomto počítači; register určí hľadaný text poľom `proces`.
     Do výstupu ide len áno / nie, nikdy príkazový riadok.
  5. VZDIALENÁ ADRESA – pole registra `adresa` (http/https); skúša sa, či server odpovedá (akákoľvek odpoveď = odpovedá),
     výsledok sa pamätá ADRESA_PAMAT_S sekúnd.
Modul nič nespúšťa a nikam nezapisuje. Nečitateľný súbor alebo zlý tvar = veta pre obrazovku, nikdy výnimka.

  prehlad(conn, uid) → {ok, polozky, pocty, zdroje, upozornenia}
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime

from src.store import db
from src.i18n import Tx, Tx_

REGISTER_KEY, STAV_KEY, NASTAVENIE_KEY = "mcp.register", "mcp.stav", "mcp.nastavenie_claude"
MAX_SUBOR = 1024 * 1024
MAX_NASTAVENIE = 40 * 1024 * 1024     # súbor nastavenia Claude býva veľký (história projektov)
ADRESA_RE = re.compile(r"https?://[A-Za-z0-9.-]{1,200}(:\d{1,5})?(/[A-Za-z0-9._~/-]{0,200})?")
ADRESA_LIMIT_S, ADRESA_PAMAT_S = 3, 300
_adresy = {}                          # adresa → (čas skúšky, odpovedá)
MAX_POLOZIEK = 200
STARY_POHLAD_H = 26          # pohľad centrály starší než toľko hodín = upozornenie
NAZOV_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._-]{0,79}")
DRUHY = {"program": Tx_("program na tomto počítači"), "adresa": Tx_("vzdialená adresa"), "doplnok": Tx_("doplnok Claude"),
         "konektor": Tx_("konektor účtu Claude")}
DRUH_NEZNAMY = Tx_("druh neuvedený")
STAVY = {"pripojene": (Tx_("pripojené"), "ok"), "nepripojene": (Tx_("nepripojené"), "pozor"), "planovane": (Tx_("plánované"), "neviem"),
         "vyradene": (Tx_("vyradené"), "neviem"), "mimo_registra": (Tx_("pripojené, nie je v registri"), "pozor"),
         "nezapisane": (Tx_("v registri, v nastavení Claude chýba"), "pozor"),
         "len_zapisane": (Tx_("zapísané v nastavení Claude, nie je v registri"), "pozor"),
         "nezname": (Tx_("stav neznámy"), "neviem")}
LEN_SPRAVCA = Tx_("Prehľad MCP pripojení je len pre správcu.")


def _spravca(conn, uid):
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid or 0),)).fetchone()
    return bool(r) and r[0] == "admin"


def _cesta(kluc):
    raw = db.LOCAL_DEFAULTS.get(kluc)
    raw = raw.strip() if isinstance(raw, str) else ""
    return os.path.join(os.path.dirname(db.BASE_DIR), raw) if raw else ""


def _text(v, n):
    if not isinstance(v, str):
        return ""
    t = " ".join("".join(ch for ch in v if ch.isprintable() or ch == " ").split())
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def _citaj(kluc, max_bajtov=MAX_SUBOR):
    """→ (údaje | None, čas zmeny súboru | 0, veta pre správcu)."""
    cesta = _cesta(kluc)
    if not cesta:
        return None, 0, Tx("súbor nie je pripojený (nastavenie inštalácie {kluc})", kluc=kluc)
    try:
        if os.path.getsize(cesta) > max_bajtov:
            return None, 0, Tx("súbor {cesta} je príliš veľký", cesta=cesta)
        with open(cesta, encoding="utf-8") as f:
            return json.load(f), os.path.getmtime(cesta), ""
    except FileNotFoundError:
        return None, 0, Tx("súbor {cesta} neexistuje", cesta=cesta)
    except (OSError, ValueError):
        return None, 0, Tx("súbor {cesta} sa nedá prečítať", cesta=cesta)


def _kedy(ts):
    t = time.localtime(ts)
    return f"{t.tm_mday}. {t.tm_mon}. {t.tm_year} {t.tm_hour:02d}:{t.tm_min:02d}"


def _register(data):
    zoznam = data.get("pripojenia") if isinstance(data, dict) else data
    out = []
    for p in (zoznam if isinstance(zoznam, list) else [])[:MAX_POLOZIEK]:
        if not isinstance(p, dict) or not isinstance(p.get("nazov"), str) or not NAZOV_RE.fullmatch(p["nazov"]):
            continue
        druh = p.get("druh") if p.get("druh") in DRUHY else ""
        stav = p.get("stav") if p.get("stav") in ("aktivne", "planovane", "vyradene") else "aktivne"
        proces = p.get("proces") if isinstance(p.get("proces"), str) and 2 < len(p["proces"]) <= 80 else ""
        adresa = p.get("adresa") if isinstance(p.get("adresa"), str) and ADRESA_RE.fullmatch(p["adresa"]) else ""
        out.append({"nazov": p["nazov"], "ucel": _text(p.get("ucel"), 300), "druh": druh, "pouziva": _text(p.get("pouziva"), 200),
                    "poznamka": _text(p.get("poznamka"), 300), "zapis": stav, "proces": proces, "adresa": adresa})
    return out


def _pohlad(data):
    """→ ({názov: počet nástrojov | None}, čas zápisu ako sekundy | 0)."""
    if not isinstance(data, dict):
        return {}, 0
    von = {}
    for p in (data.get("pripojene") if isinstance(data.get("pripojene"), list) else [])[:MAX_POLOZIEK]:
        if isinstance(p, dict) and isinstance(p.get("nazov"), str) and NAZOV_RE.fullmatch(p["nazov"]):
            n = p.get("nastrojov")
            von[p["nazov"]] = n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n < 10000 else None
    try:
        cas = datetime.fromisoformat(str(data.get("cas"))).timestamp()
    except ValueError:
        cas = 0
    return von, cas


def _zapisane(data):
    """Nastavenie Claude → {názov: druh}. Berie LEN kľúče `mcpServers` (spoločné aj pri projektoch) a z hodnoty len to,
    či ide o program alebo adresu. Nič iné sa z hodnoty nečíta."""
    von = {}

    def pridaj(servery):
        for nazov, v in (servery.items() if isinstance(servery, dict) else ()):
            if isinstance(nazov, str) and NAZOV_RE.fullmatch(nazov) and len(von) < MAX_POLOZIEK:
                je_adresa = isinstance(v, dict) and (v.get("type") in ("http", "sse") or "url" in v)
                von.setdefault(nazov, "adresa" if je_adresa else "program")

    if isinstance(data, dict):
        pridaj(data.get("mcpServers"))
        for pr in (data.get("projects").values() if isinstance(data.get("projects"), dict) else ()):
            if isinstance(pr, dict):
                pridaj(pr.get("mcpServers"))
    return von


def _procesy():
    """Príkazové riadky potomkov procesov `claude` (len na porovnanie s poľom `proces`; do výstupu nejdú). None = nedá sa zistiť."""
    try:
        procesy = {}
        for meno in os.listdir("/proc"):
            if not meno.isdigit():
                continue
            try:
                with open(f"/proc/{meno}/stat", encoding="utf-8", errors="replace") as f:
                    st = f.read()
                with open(f"/proc/{meno}/cmdline", "rb") as f:
                    cmd = f.read(4096).decode("utf-8", "replace").replace("\0", " ").strip()
            except OSError:
                continue
            comm = st[st.index("(") + 1:st.rindex(")")]
            procesy[int(meno)] = (comm, int(st[st.rindex(")") + 2:].split()[1]), cmd)
    except (OSError, ValueError):
        return None
    pod = {p for p, (comm, _, cmd) in procesy.items() if comm == "claude" or os.path.basename(cmd.split(" ")[0]) == "claude"}
    von, hladina = [], set(pod)
    for _ in range(4):                 # potomkovia do hĺbky 4 (program býva spustený cez npx, uv, sh)
        hladina = {p for p, (_, rodic, _) in procesy.items() if rodic in hladina and p not in pod}
        if not hladina:
            break
        pod |= hladina
        von += [procesy[p][2] for p in hladina]
    return von


def _adresa_odpoveda(adresa):
    """Server na adrese odpovedá (akákoľvek odpoveď HTTP, aj odmietnutie bez prihlásenia) → True; inak False."""
    teraz = time.time()
    stare = _adresy.get(adresa)
    if stare and teraz - stare[0] < ADRESA_PAMAT_S:
        return stare[1]
    try:
        with urllib.request.urlopen(urllib.request.Request(adresa, method="GET", headers={"Accept": "*/*"}), timeout=ADRESA_LIMIT_S):
            ok = True
    except urllib.error.HTTPError:
        ok = True
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        ok = False
    _adresy[adresa] = (teraz, ok)
    return ok


def _kontroly(p, zapisane, procesy):
    """Doplnkové kontroly jednej položky registra → [{nazov, ok}] (len tie, ktoré sa dali vykonať)."""
    von = []
    if zapisane is not None and p.get("druh") in ("program", "adresa", ""):
        von.append({"nazov": Tx("v nastavení Claude"), "ok": p["nazov"] in zapisane})
    if p.get("proces") and procesy is not None:
        von.append({"nazov": Tx("program beží"), "ok": any(p["proces"] in c for c in procesy)})
    if p.get("adresa"):
        von.append({"nazov": Tx("adresa odpovedá"), "ok": _adresa_odpoveda(p["adresa"])})
    return von


def _polozka(p, stav, nastrojov=None, kontroly=()):
    nazov, ton = STAVY[stav]
    return {"kontroly": list(kontroly),"nazov": p["nazov"], "ucel": p.get("ucel", ""), "druh": p.get("druh", ""),
            "druh_nazov": Tx(DRUHY[p["druh"]]) if p.get("druh") in DRUHY else Tx(DRUH_NEZNAMY), "pouziva": p.get("pouziva", ""),
            "poznamka": p.get("poznamka", ""), "stav": stav, "stav_nazov": Tx(nazov), "ton": ton, "nastrojov": nastrojov}


def prehlad(conn, uid):
    if not _spravca(conn, uid):
        return {"ok": False, "error": Tx(LEN_SPRAVCA)}
    reg_data, _, reg_veta = _citaj(REGISTER_KEY)
    st_data, _, st_veta = _citaj(STAV_KEY)
    nast_data, _, nast_veta = _citaj(NASTAVENIE_KEY, MAX_NASTAVENIE)
    zapisane = _zapisane(nast_data) if nast_data is not None else None
    procesy = _procesy()
    register = _register(reg_data) if reg_data is not None else []
    pripojene, cas = _pohlad(st_data) if st_data is not None else ({}, 0)
    ma_pohlad = st_data is not None and cas > 0
    polozky, v_registri = [], set()
    for p in register:
        v_registri.add(p["nazov"])
        if p["nazov"] in pripojene:
            stav = "pripojene"
        elif p["zapis"] in ("planovane", "vyradene"):
            stav = p["zapis"]
        elif zapisane is not None and p["druh"] in ("program", "adresa") and p["nazov"] not in zapisane:
            stav = "nezapisane"
        else:
            stav = "nepripojene" if ma_pohlad else "nezname"
        polozky.append(_polozka(p, stav, pripojene.get(p["nazov"]), _kontroly(p, zapisane, procesy)))
    for nazov in sorted(pripojene):
        if nazov not in v_registri:
            polozky.append(_polozka({"nazov": nazov}, "mimo_registra", pripojene[nazov]))
    for nazov in sorted(zapisane or ()):
        if nazov not in v_registri and nazov not in pripojene:
            polozky.append(_polozka({"nazov": nazov, "druh": zapisane[nazov]}, "len_zapisane"))
    pocty = {}
    for p in polozky:
        pocty[p["stav"]] = pocty.get(p["stav"], 0) + 1
    upozornenia = []
    if reg_veta:
        upozornenia.append(Tx("Register pripojení: {veta}.", veta=reg_veta))
    if st_veta:
        upozornenia.append(Tx("Pohľad centrály: {veta}.", veta=st_veta))
    elif not ma_pohlad:
        upozornenia.append(Tx("Pohľad centrály nemá platný čas zápisu – stav pripojení sa nedá určiť."))
    elif time.time() - cas > STARY_POHLAD_H * 3600:
        upozornenia.append(Tx("Pohľad centrály je starší než deň ({kedy}) – stav nemusí platiť.", kedy=_kedy(cas)))
    if nast_veta and _cesta(NASTAVENIE_KEY):
        upozornenia.append(Tx("Nastavenie Claude: {veta}.", veta=nast_veta))
    zdroje = {"nastavenie": Tx("Nastavenie Claude: zapísaných {n} (čítajú sa len názvy).", n=len(zapisane)) if zapisane is not None else "",
              "programy": Tx("Bežiace programy pod Claude: {n}.", n=len(procesy)) if procesy is not None else "",
              "register": Tx("Register: {n} pripojení.", n=len(register)) if reg_data is not None else "",
              "pohlad": Tx("Pohľad centrály z {kedy}: pripojených {n}.", kedy=_kedy(cas), n=len(pripojene)) if ma_pohlad else ""}
    return {"ok": True, "polozky": polozky, "pocty": pocty, "zdroje": zdroje, "upozornenia": upozornenia,
            "poradie": [{"kluc": k, "nazov": Tx(v[0]), "pocet": pocty.get(k, 0)} for k, v in STAVY.items() if pocty.get(k)]}
