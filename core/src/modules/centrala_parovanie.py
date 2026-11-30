"""Zapnutie centrály – doplnok Telegram a spárovanie účtu správcu z obrazovky (19. 11. 2026). Len správca; volá centrala_zapnutie(_ukony).

Čo sa tu číta a zapisuje (podľa zdroja doplnku Telegram 0.0.7, súbor server.ts, a jeho skillu „access“):
  zoznam prístupu   <priečinok doplnku>/access.json = {dmPolicy: pairing | allowlist | disabled, allowFrom: [odosielateľ…], groups: {},
                    pending: {<6 znakov 0–9a–f>: {senderId, chatId, createdAt, expiresAt (ms), replies}}}; chýbajúci súbor = režim
                    párovania bez povolených. Doplnok ho číta pri KAŽDEJ prijatej správe a sám doň zapisuje čakajúce kódy.
  režim párovania   neznámemu odosielateľovi robot pošle len kód; jeho správa sa k centrále NEDOSTANE (server.ts: gate → „pair“).
  spárovanie        to isté, čo robí skill doplnku: odosielateľ z čakajúceho kódu do allowFrom, kód preč, dmPolicy = allowlist
                    a súbor approved/<odosielateľ> s číslom rozhovoru (doplnok po ňom pošle potvrdenie a súbor zmaže).
Navonok idú len počty a stavy – čísla odosielateľov ani kódy sa nevracajú, nezapisujú do záznamov ani do textu chyby.
Zápis: dočasný súbor s právami 600 + premenovanie; po zápise sa súbor prečíta znova (doplnok mohol medzitým zapísať svoj stav) a zápis
sa raz zopakuje. Program doplnku ani program Claude sa tu nespúšťa.
"""
import json
import os
import re
import time
from src.i18n import Tx

DOPLNOK = "telegram@claude-plugins-official"         # HARDCODED: označenie úradného doplnku Telegram – zhodné s balíkom zapnutia
TVAR_KODU = re.compile(r"^[0-9a-f]{6}$")             # tvar párovacieho kódu doplnku
TVAR_ODOSIELATELA = re.compile(r"^-?\d{1,20}$")      # číslo účtu Telegram; ide do názvu súboru, preto sa kontroluje
ZOZNAM, PAROVANIE = "allowlist", "pairing"           # HARDCODED: hodnoty dmPolicy doplnku
OVERENIE_S = 0.4                                     # HARDCODED: o koľko sekúnd sa zápis overí opätovným čítaním


def zapnuty(cesta):
    """Zapnutie doplnku v súbore nastavení programu Claude: True | False | None (číta sa len tento jeden údaj)."""
    try:
        with open(cesta, encoding="utf-8") as f:
            v = ((json.load(f) or {}).get("enabledPlugins") or {}).get(DOPLNOK)
    except (OSError, ValueError, AttributeError):
        return None
    return v if isinstance(v, bool) else None


def nainstalovany(claude_dir):
    """Je doplnok nainštalovaný v tomto účte? Zoznam nainštalovaných doplnkov programu Claude, inak priečinok s jeho súbormi."""
    meno, trh = DOPLNOK.split("@")
    try:
        with open(os.path.join(claude_dir, "plugins", "installed_plugins.json"), encoding="utf-8") as f:
            if ((json.load(f) or {}).get("plugins") or {}).get(DOPLNOK):
                return True
    except (OSError, ValueError, AttributeError):
        pass
    try:
        return bool(os.listdir(os.path.join(claude_dir, "plugins", "cache", trh, meno)))
    except OSError:
        return False


def doplnok(c):
    d = {"nainstalovany": nainstalovany(c["claude_dir"]), "projekt": zapnuty(c["povolenia"]), "ucet": zapnuty(c["ucet_nastavenia"])}
    d["pripraveny"] = bool(d["nainstalovany"] and d["projekt"] is True and d["ucet"] is not True)
    return d


def _citaj(cesta):
    """→ (obsah, "ok") | ({}, "nema") | (None, "chyba")."""
    try:
        with open(cesta, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}, "nema"
    except (OSError, ValueError):
        return None, "chyba"
    if not isinstance(d, dict) or not isinstance(d.get("allowFrom", []), list) or not isinstance(d.get("pending", {}), dict):
        return None, "chyba"
    return d, "ok"


def pristup(cesta):
    """Stav zoznamu prístupu bez čísel a kódov → {stav: ok | nema | chyba, politika, povoleni, cakaju}."""
    d, st = _citaj(cesta)
    if st != "ok":
        return {"stav": st, "politika": PAROVANIE if st == "nema" else "", "povoleni": 0, "cakaju": 0}
    teraz = time.time() * 1000
    cakaju = [p for p in (d.get("pending") or {}).values() if isinstance(p, dict) and isinstance(p.get("expiresAt"), (int, float)) and p["expiresAt"] >= teraz]
    return {"stav": "ok", "politika": str(d.get("dmPolicy") or PAROVANIE), "povoleni": len(d.get("allowFrom") or []), "cakaju": len(cakaju)}


def riadok(dp, pr, program=True):
    """Riadok „Doplnok Telegram a spárovanie“ → (splnené, text). program = je na počítači program Claude (bez neho tlačidlo doplnku nie je dostupné)."""
    zle = ([] if dp["nainstalovany"] else [Tx("doplnok nie je nainštalovaný – tlačidlo „Nainštalovať doplnok Telegram“ nižšie") if program else
                                           Tx("doplnok nie je nainštalovaný – inštaluje sa tlačidlom „Nainštalovať doplnok Telegram“, keď je na počítači program Claude")]) \
        + ([] if dp["projekt"] is True else [Tx("doplnok nie je zapnutý v projekte centrály (zapne ho tlačidlo Pripraviť)")]) \
        + ([Tx("doplnok je zapnutý aj na úrovni účtu – tam ho vypni")] if dp["ucet"] is True else []) \
        + ([Tx("zoznam povolených odosielateľov sa nedá prečítať")] if pr["stav"] == "chyba" else
           [] if pr["povoleni"] else [Tx("tvoj účet Telegram ešte nie je spárovaný – spáruješ ho kódom nižšie, keď centrála beží")])
    return not zle, Tx("doplnok je nainštalovaný, zapnutý len v projekte centrály a účet Telegram je spárovaný") if not zle else "; ".join(zle)


def poistka(pr, s_ukonom):
    """Poistka „doplnok prijíma len povolených odosielateľov“ – pravdivo podľa obsahu zoznamu prístupu."""
    if pr["stav"] == "chyba":
        stav, text = "pozor", Tx("zoznam povolených odosielateľov sa nedá prečítať")
    elif not pr["povoleni"]:
        stav, text = "pozor", Tx("zatiaľ nie je povolený žiadny odosielateľ – robot neznámemu pošle len párovací kód, jeho správy sa k centrále nedostanú")
    elif pr["politika"] == ZOZNAM:
        stav, text = "ok", Tx("robot prijíma správy len od povolených odosielateľov (počet: %d); ostatným neodpovedá") % pr["povoleni"]
    elif pr["politika"] == "disabled":
        stav, text = "pozor", Tx("príjem správ robota je vypnutý – centrála správy z Telegramu nedostáva")
    else:
        stav, text = "pozor", Tx("povolený odosielateľ je zapísaný (počet: %d), ale robot ešte posiela párovací kód aj neznámym; ich správy sa k centrále nedostanú") \
            % pr["povoleni"] + (Tx(" – stlač „Prijímať len povolených“") if s_ukonom else "")
    return {"id": "odosielatelia", "nazov": Tx("Doplnok Telegram prijíma len povolených odosielateľov"), "stav": stav, "text": text}


def _zapis(c, d):
    os.makedirs(c["tg"], mode=0o700, exist_ok=True)
    docasny = c["odosielatelia"] + ".karta.tmp"      # iný názov, než používa doplnok (access.json.tmp)
    if os.path.lexists(docasny):
        os.remove(docasny)
    with os.fdopen(os.open(docasny, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False, indent=2) + "\n")      # rovnaký tvar, aký zapisuje doplnok
    os.replace(docasny, c["odosielatelia"])


def _uprav(c, zmena, plati):
    """Prečítaj → zmeň → zapíš → over. Doplnok zapisuje ten istý súbor; ak zápis prepísal, raz sa zopakuje. → "ok" | "nema" | "chyba" | "prepisane"."""
    for _ in range(2):
        d, st = _citaj(c["odosielatelia"])
        if st != "ok":
            return st
        zmena(d)
        try:
            _zapis(c, d)
        except OSError:
            return "chyba"
        time.sleep(OVERENIE_S)
        d2, st2 = _citaj(c["odosielatelia"])
        if st2 == "ok" and plati(d2):
            return "ok"
    return "prepisane"


def _zlyhanie(st):
    text = {"nema": Tx("zoznam prístupu doplnku neexistuje"), "chyba": Tx("zoznam prístupu doplnku sa nedá prečítať alebo zapísať"),
            "prepisane": Tx("zápis prepísal doplnok – skús to znova")}[st]
    return {"ok": False, "http": 409, "error": text, "audit": st}


def sparuj(c, kod):
    """Kód z poľa na karte → povolený odosielateľ. Kód ani číslo odosielateľa sa nevracajú a nezapisujú do záznamov."""
    k = kod.strip().lower() if isinstance(kod, str) else ""
    if not TVAR_KODU.match(k):
        return {"ok": False, "http": 400, "error": Tx("párovací kód má 6 znakov (číslice a písmená a–f) – opíš ho zo správy robota"), "audit": "tvar"}
    d, st = _citaj(c["odosielatelia"])
    if st == "chyba":
        return _zlyhanie(st)
    p = (d.get("pending") or {}).get(k)
    if not isinstance(p, dict) or not isinstance(p.get("expiresAt"), (int, float)) or p["expiresAt"] < time.time() * 1000:
        return {"ok": False, "http": 409, "audit": "nesedi", "error": Tx("kód nesedí alebo už neplatí (platí hodinu) – centrála musí bežať; napíš robotovi "
                "v Telegrame znova a vlož kód, ktorý pošle")}
    kto, rozhovor = str(p.get("senderId") or ""), str(p.get("chatId") or "")
    if not TVAR_ODOSIELATELA.match(kto) or not TVAR_ODOSIELATELA.match(rozhovor):
        return {"ok": False, "http": 409, "error": Tx("čakajúce párovanie má neočakávaný tvar – spárovanie sa nevykonalo"), "audit": "tvar_zaznamu"}

    def zmena(x):
        x["allowFrom"] = [str(i) for i in (x.get("allowFrom") or []) if str(i) != kto] + [kto]
        (x.get("pending") or {}).pop(k, None)
        x["dmPolicy"] = ZOZNAM
    st = _uprav(c, zmena, lambda x: kto in [str(i) for i in (x.get("allowFrom") or [])] and x.get("dmPolicy") == ZOZNAM)
    if st != "ok":
        return _zlyhanie(st)
    try:                                              # potvrdenie pre doplnok; jeho chyba spárovanie neruší
        schvalene = os.path.join(c["tg"], "approved")
        os.makedirs(schvalene, mode=0o700, exist_ok=True)
        with os.fdopen(os.open(os.path.join(schvalene, kto), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as f:
            f.write(rozhovor)
    except OSError:
        pass
    return {"ok": True, "audit": "sparovane", "vystup": Tx("účet Telegram je spárovaný a robot odteraz prijíma správy len od povolených odosielateľov; "
            "keď centrála beží, robot ti do pár sekúnd pošle potvrdenie (po anglicky)")}


def len_povolenych(c):
    """Prepne doplnok z režimu párovania na zoznam povolených – len keď už nejaký povolený odosielateľ je."""
    d, st = _citaj(c["odosielatelia"])
    if st != "ok" or not d.get("allowFrom"):
        return {"ok": False, "http": 409, "error": Tx("zatiaľ nie je povolený žiadny odosielateľ – najprv spáruj svoj účet Telegram"), "audit": "bez_povolenych"}
    st = _uprav(c, lambda x: x.__setitem__("dmPolicy", ZOZNAM), lambda x: x.get("dmPolicy") == ZOZNAM)
    if st != "ok":
        return _zlyhanie(st)
    return {"ok": True, "audit": "zoznam", "vystup": Tx("robot odteraz prijíma správy len od povolených odosielateľov")}
