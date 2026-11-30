"""Portál – vstupná stránka s dlaždicami priamo v jadre (18. 11. 2026, example-org-AI-local/plans/plan-portal-a-moduly-projekty-dokumenty-v1-2026-11-18.md, krok 1).

Dlaždice prihláseného používateľa:
  1. časti jadra (pošta, úlohy, kalendár, prípady, nastavenia; Správy len s prideleným modulom msg; Centrála a Hardvér a systém len správcovi;
     dlaždica Hardvér a systém nesie aj pole "stav": {stav: ok|pozor|zle|neviem, text} z posledného skenu – src/modules/stroj_ukony.dlazdica),
  2. moduly s vlastnou položkou v menu (manifest v src/mods/, pole nav) – len pridelené a povolené (auth.has_module),
  3. vonkajšie aplikácie zo zoznamu inštalácie `portal.dlazdice` (config/local-defaults.json):
       {"nazov": "...", "ikona": "🧭", "popis": "...", "url": "https://…" | "/cesta"  ALEBO  "port": 3443, "cesta": "/", "modul": "kľúč"}
     `port` = tá istá adresa stroja na inom porte (obrazovka ju zloží z adresy, na ktorej je používateľ – funguje v sieti aj cez VPN);
     `modul` (nepovinné) = dlaždicu vidí len ten, kto má modul pridelený. Neplatná položka sa preskočí a vypíše do logu služby.
Žiadny ďalší program ani systémové nastavenie: stránka je súčasť aplikácie, funguje za jednou adresou.
Úvodná stránka po prihlásení (nastavenie `ui.uvod`, pre každého používateľa zvlášť): prázdne = Portál; inak pohľad, ktorý si používateľ
vybral na Portáli (hviezdička na dlaždici časti alebo modulu). Vonkajšia aplikácia sa ako úvodná stránka zvoliť nedá – beží na inej adrese
a cesta späť na Portál by nebola zaručená. Výber, ktorý používateľ už nemá pridelený, sa berie ako prázdny (Portál)."""
from src import mods
from src.store import db
from src.modules import audit, auth, spravca, stroj_ukony
from src.i18n import Tx, Tx_, Txi

JADRO = (   # (pohľad plnej verzie, ikona, názov, popis, kľúč modulu alebo None)
    ("triage", "📧", Tx_("Pošta"), Tx_("doručená pošta · triedenie · odpovede"), None),
    ("tasks", "✓", Tx_("Úlohy"), Tx_("úlohy z mailov aj vlastné"), None),
    ("calendar", "📅", Tx_("Kalendár"), Tx_("udalosti a termíny"), None),
    ("cases", "🗂️", Tx_("Prípady"), Tx_("sledované prípady a ich kontext"), None),
    ("messages", "💬", Tx_("Správy"), Tx_("chat, e-mail a Telegram v jednom vlákne"), "msg"),
    ("settings", "⚙️", Tx_("Nastavenia"), Tx_("účty, moduly, pravidlá"), None),
)
CENTRALA = {"typ": "pohlad", "id": "centrala", "ikona": "🛰", "nazov": Tx_("Centrála"), "popis": Tx_("stály asistent správcu – stav a zapnutie"), "m": "centrala"}   # 19. 11. 2026: len správca
STROJ = {"typ": "pohlad", "id": "stroj", "ikona": "🖥", "nazov": Tx_("Hardvér a systém"), "popis": Tx_("stav tohto počítača – disk, pamäť, služby, zálohy"), "m": "stroj"}   # 19. 11. 2026: len správca (ui/stroj.js, ui/m/m_stroj.js); bez manifestu modulu – nedá sa prideliť
UVOD_KEY = "ui.uvod"
MOBIL_MODULY = {"projekty": "projekty", "vysledky": "vysledky"}   # kľúč modulu → obrazovka mobilného zobrazenia (19. 11. 2026); moduly mimo zoznamu sa na úzkom displeji otvoria v plnej verzii
MOBIL = {"triage": "posta", "tasks": "ulohy", "calendar": "kalendar", "cases": "pripady", "messages": "spravy", "settings": "nastavenia"}   # pohľad plnej verzie → obrazovka mobilného zobrazenia (ostatné sa otvoria v plnej verzii)


def _kratko(text, n=70):
    """Popis na dlaždicu: prvá veta alebo najviac n znakov (popisy modulov v manifestoch sú dlhšie)."""
    t = str(text or "").split(". ")[0].split(":")[0].strip() if len(text) > n else str(text or "").strip()
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def _vonkajsie(conn, uid):
    out = []
    for i, d in enumerate(db.LOCAL_DEFAULTS.get("portal.dlazdice") or []):
        if not isinstance(d, dict) or not str(d.get("nazov") or "").strip():
            print(f"⚠️ portal.dlazdice[{i}]: chýba názov – preskočené")
            continue
        modul = str(d.get("modul") or "").strip()
        if modul and not auth.has_module(conn, uid, modul):
            continue
        t = {"typ": "odkaz", "ikona": str(d.get("ikona") or "🧩"), "nazov": str(d["nazov"]).strip(), "popis": str(d.get("popis") or "")}
        if modul:
            t["modul"] = modul   # 20. 11. 2026: obrazovka modulu vie ponúknuť odkaz na svoju vonkajšiu aplikáciu (tlačidlo v Ekonomike)
        url = str(d.get("url") or "").strip()
        if url:
            if not (url.startswith("https://") or url.startswith("http://") or (url.startswith("/") and not url.startswith("//"))):
                print(f"⚠️ portal.dlazdice[{i}]: adresa musí začínať https://, http:// alebo / – preskočené")
                continue
            t["url"] = url
        else:
            try:
                port = int(d.get("port"))
            except (TypeError, ValueError):
                port = 0
            cesta = str(d.get("cesta") or "/")
            if not (0 < port < 65536) or not cesta.startswith("/") or cesta.startswith("//"):
                print(f"⚠️ portal.dlazdice[{i}]: chýba adresa (url) alebo platný port a cesta – preskočené")
                continue
            t["port"], t["cesta"] = port, cesta
        out.append(t)
    return out


def _spravca(conn, uid):
    r = conn.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()
    return bool(r) and r[0] == "admin"


def dlazdice(conn, uid):
    out = [{"typ": "pohlad", "id": v, "ikona": ic, "nazov": Tx(n), "popis": Tx(p), **({"m": MOBIL[v]} if v in MOBIL else {})}
           for v, ic, n, p, modul in JADRO if not modul or auth.has_module(conn, uid, modul)]
    nastavenia = out.pop()   # Nastavenia ostávajú posledné z častí jadra (za modulmi)
    for key, man in mods.all_manifests().items():
        nav = man.get("nav")
        if nav and auth.has_module(conn, uid, key):
            out.append({"typ": "pohlad", "id": "mod:" + key, "ikona": nav.get("ic") or "🧩", "nazov": Tx(nav.get("label") or man.get("name") or key),   # názvy a popisy z manifestov: v manifeste slovenský text (kľúč), preklad až tu pri výstupe
                        "popis": _kratko(Tx(man.get("description") or "")), **({"m": MOBIL_MODULY[key]} if key in MOBIL_MODULY else {})})
    if _spravca(conn, uid):
        out.append(dict(STROJ, nazov=Tx(STROJ["nazov"]), popis=Tx(STROJ["popis"]), stav=stroj_ukony.dlazdica(db.LOCAL_DEFAULTS)))   # Hardvér a systém (src/api/routes_stroj.py) + stav z POSLEDNÉHO skenu: nič sa nespúšťa, chyba čítania = sivá
        out.append(dict(CENTRALA, nazov=Tx(CENTRALA["nazov"]), popis=Tx(CENTRALA["popis"])))   # karta Centrála má vlastnú dlaždicu (ui/centrala_pohlad.js, na úzkom displeji ui/m/m_centrala.js)
    out.append(nastavenia)
    return out + _vonkajsie(conn, uid)


def prehlad(conn, uid):
    d = dlazdice(conn, uid)
    uvod = (db.get_setting(conn, UVOD_KEY, uid) or "").strip()
    if uvod not in [t["id"] for t in d if t["typ"] == "pohlad"]:
        uvod = ""
    return {"ok": True, "nazov": spravca.NAZOV, "uvod": uvod, "dlazdice": d}


def nastav_uvod(conn, uid, pohlad, actor="ui"):
    """Úvodná stránka používateľa: id dlaždice typu pohľad, ktorú má pridelenú; prázdne = Portál. → nový prehľad | ValueError."""
    pohlad = str(pohlad or "").strip()
    if pohlad and pohlad not in [t["id"] for t in dlazdice(conn, uid) if t["typ"] == "pohlad"]:
        raise ValueError(Tx("úvodnou stránkou môže byť len časť alebo modul, ktorý máš na Portáli"))
    db.set_settings(conn, {UVOD_KEY: pohlad}, uid)
    audit.log(conn, uid, actor, "portal_uvod", pohlad or "portal", None, ok=True, detail=Txi("úvodná stránka po prihlásení"))
    return prehlad(conn, uid)
