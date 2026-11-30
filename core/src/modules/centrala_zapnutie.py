"""Zapnutie centrály z obrazovky (19. 11. 2026, plán „centrála v produkte – krok 3“) – STAV pre Nastavenia › Centrála, len správca.

Tento modul len číta: existenciu a práva súborov, jeden údaj zo súborov nastavení (zapnutie doplnku, počet zákazov), zoznam skupín účtu,
`loginctl show-user`, `systemctl --user is-active` a okno tmux (centrala.okno()). Program claude sa NIKDY nespúšťa. Obsah súboru s kľúčom
robota ani súboru prihlásenia sa nečíta – len existencia, veľkosť a práva. Zo zoznamu prístupu doplnku idú von len počty
(centrala_parovanie.pristup), z inštrukcií centrály len názvy nevyplnených miest (centrala_instrukcie.nevyplnene).
Úkony (Pripraviť, Doplniť inštrukcie, doplnok, kľúč robota, Spárovať, Zapnúť, Vypnúť) sú v src/modules/centrala_zapnutie_ukony.py.
Zapnúť sa dá aj bez spárovania účtu Telegram: doplnok v režime párovania neznámemu pošle len kód a správu k centrále nepustí.

Balík zapnutia = priečinok so skriptmi zapni-centralu.sh, vypni-centralu.sh a start-controller.sh. Kde je: nastavenie inštalácie
`centrala.setup_dir`; prázdne = odvodí sa `<priečinok jadra>/../install/controller-setup`.
Režimy (pole `rezim`):
  mimo_balika   centrála je podľa nastavenia zapnutá, ale súbor služby balíka neexistuje → len veta o stave, žiadne úkony
  balik_chyba   balík v inštalácii nie je alebo k nej nepatrí → len veta, žiadne úkony
  balik         šesť riadkov so stavom + úkony
"""
import getpass
import grp
import json
import os
import re
import shutil
import stat as _stat
import subprocess

from src.store import db
from src.modules import ai_motor, ai_motor_platba, ai_motor_stav, centrala, centrala_instalacia, centrala_instrukcie, centrala_parovanie
from src.i18n import Tx, Tx_, s_kodom

JEDNOTKA = "benben-office-controller.service"        # HARDCODED: názov user služby centrály – musí sa zhodovať s balíkom zapnutia
DOPLNOK = centrala_parovanie.DOPLNOK                 # označenie úradného doplnku Telegram – zhodné s balíkom zapnutia
SKUPINY_SPRAVCOV = ("sudo", "wheel", "admin")        # HARDCODED: skupiny, ktorých člen má na bežných systémoch správcovské práva
SKRIPTY = ("zapni-centralu.sh", "vypni-centralu.sh", "start-controller.sh")
SUBOR_KLUCA, SUBOR_PRIHLASENIA, SUBOR_ODOSIELATELOV = ".env", ".credentials.json", "access.json"   # HARDCODED: názvy súborov programu Claude a doplnku
NAZOV_OKNA = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")   # ten istý tvar, aký kontroluje balík zapnutia
LIMIT_S = 5                                          # HARDCODED: časový limit čítacích príkazov (sekundy)
MIMO, CHYBA, BALIK = "mimo_balika", "balik_chyba", "balik"
BEZ_BALIKA = Tx_("balík zapnutia nie je v tejto inštalácii")     # túto príčinu rozlišuje zhrnutie karty (centrala_zhrnutie) – porovnáva s Tx(BEZ_BALIKA)


def _cfg(kluc):
    return str(db.APP_DEFAULTS.get(kluc) or "").strip()


def _jadro():
    return db.BASE_DIR


def _domov():
    return os.path.expanduser("~")


MIESTA_PROGRAMOV = (".bun/bin", ".local/bin")       # HARDCODED: priečinky v domovskom priečinku, kde hľadá programy aj balík (start-controller.sh)


def _prog(meno):
    """Program v PATH služby, inak na miestach, ktoré si do PATH pridáva balík zapnutia (služba ich v PATH mať nemusí)."""
    inde = os.pathsep.join([os.path.join(_domov(), d) for d in MIESTA_PROGRAMOV] + ["/usr/local/bin"])
    return shutil.which(meno) or shutil.which(meno, path=inde)


def _ucet():
    return getpass.getuser()


def subor_nastaveni():
    """Súbor nastavení inštalácie, ktorý služba číta pri štarte (rovnaké pravidlo ako db._local_defaults)."""
    c = os.environ.get("OFFICE_LOCAL_DEFAULTS")
    if not c:
        return os.path.join(_jadro(), "config", "local-defaults.json")
    return c if os.path.isabs(c) else os.path.join(_jadro(), c)


def cesty():
    jadro = _jadro()
    koren = os.path.dirname(jadro)
    claude_dir = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(_domov(), ".claude")
    tg = os.environ.get("TELEGRAM_STATE_DIR") or os.path.join(claude_dir, "channels", "telegram")
    ctrl = os.path.join(koren, "controller")
    return {"jadro": jadro, "koren": koren, "ctrl": ctrl, "claude_dir": claude_dir, "tg": tg,
            "setup": _cfg("centrala.setup_dir") or os.path.join(koren, "install", "controller-setup"),
            "kluc": os.path.join(tg, SUBOR_KLUCA), "odosielatelia": os.path.join(tg, SUBOR_ODOSIELATELOV),
            "prihlasenie": os.path.join(claude_dir, SUBOR_PRIHLASENIA), "ucet_nastavenia": os.path.join(claude_dir, "settings.json"),
            "instrukcie": os.path.join(ctrl, "CLAUDE.md"), "povolenia": os.path.join(ctrl, ".claude", "settings.local.json"),
            "jednotka": os.path.join(_domov(), ".config", "systemd", "user", JEDNOTKA), "nastavenia": os.path.join(jadro, "config", "local-defaults.json")}


def _neprazdny(cesta):
    try:
        return os.path.getsize(cesta) > 0
    except OSError:
        return False


def _prava(cesta):
    try:
        return _stat.S_IMODE(os.stat(cesta).st_mode)
    except OSError:
        return None


def _spusti(args):
    """Čítací príkaz bez shellu a s časovým limitom → (kód, výstup); nikdy výnimka."""
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=LIMIT_S, stdin=subprocess.DEVNULL)
        return r.returncode, (r.stdout or "").strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, type(e).__name__


def balik(c):
    """→ (je balík použiteľný?, dôvod). Balík musí patriť k tejto inštalácii – skripty zapisujú do `<koreň>/core/config`."""
    chyba = [s for s in SKRIPTY if not os.path.isfile(os.path.join(c["setup"], s))]
    if chyba:
        return False, s_kodom(Tx(BEZ_BALIKA), "bez_balika")   # krok 7: príčinu rozpoznáva centrala_zhrnutie podľa kódu, nie podľa znenia
    if not os.path.isdir(os.path.join(c["ctrl"], "skripty")) or os.path.realpath(os.path.join(c["koren"], "core")) != os.path.realpath(c["jadro"]):
        return False, Tx("balík zapnutia nepatrí k tejto inštalácii (priečinok inštalácie nemá časti „core“ a „controller“)")
    if os.path.realpath(subor_nastaveni()) != os.path.realpath(c["nastavenia"]):
        return False, Tx("služba číta nastavenia inštalácie z iného súboru, než do ktorého zapisuje balík zapnutia")
    return True, ""


def sluzba_aktivna():
    """Je user služba centrály aktívna? → True | False | None (nedá sa zistiť)."""
    p = _prog("systemctl")
    if not p:
        return None
    rc, out = _spusti([p, "--user", "is-active", JEDNOTKA])
    return True if out == "active" else False if out in ("inactive", "failed", "unknown", "activating", "deactivating") else None


def zotrvanie():
    p = _prog("loginctl")
    if not p:
        return None
    rc, out = _spusti([p, "show-user", _ucet(), "-p", "Linger"])
    return True if out == "Linger=yes" else False if out == "Linger=no" else None


def _r(i, nazov, ok, text, kto):
    return {"id": i, "nazov": nazov, "splnene": bool(ok), "text": text, "kto": kto}


def riadky(c, okno, dp, pristup):
    """Šesť riadkov stavu: [{id, nazov, splnene, text (čo je alebo čo spraviť), kto}]. dp, pristup = stav doplnku a zoznamu prístupu."""
    kluc = ai_motor_platba.na_kluci()               # krok S5: AI motor na kľúči API → prihlásenie spoločné nie je (centrála vždy účtom)
    chyba = [n for n, ok in ((Tx("program Claude"), bool(ai_motor.binary())), (Tx("prihlásenie centrály") + ("" if kluc else Tx(" (používa ho aj AI motor služby)")), _neprazdny(c["prihlasenie"])),
                             (Tx("program tmux"), bool(_prog("tmux"))), (Tx("program bun"), bool(_prog("bun")))) if not ok]
    r1 = _r("program", Tx("Program Claude a prihlásenie centrály"), not chyba, (Tx("prihlásené – centrála sa prihlasuje účtom; AI motor služby beží na kľúči API") if kluc else Tx("prihlásené – to isté prihlásenie používa centrála aj AI motor")) if not chyba else
            Tx("chýba: ") + ", ".join(chyba) + Tx(" – prihlásenie spravíš tlačidlom nižšie; balíky systému pridá správca systému, programy Claude a bun "
                                                   "nainštaluje správca inštalácie do účtu služby podľa ich úradných návodov"), Tx("správca"))   # nález N4 (0.18.6): INSTALL.md C5
    pr = _prava(c["kluc"])
    kluc_ok = _neprazdny(c["kluc"]) and pr == 0o600
    r2 = _r("robot", Tx("Robot Telegram centrály"), kluc_ok, Tx("kľúč je uložený, práva 600 (obsah sa nezobrazuje)") if kluc_ok else
            Tx("súbor s kľúčom má nesprávne práva – ulož kľúč znova") if _neprazdny(c["kluc"]) else
            Tx("kľúč robota chýba – robota založ v Telegrame u @BotFather a kľúč vlož do poľa nižšie"), Tx("správca"))
    sub = [n for n, p in ((Tx("inštrukcie centrály"), c["instrukcie"]), (Tx("povolenia centrály"), c["povolenia"]), (Tx("súbor služby"), c["jednotka"])) if not os.path.isfile(p)]
    miesta = centrala_instrukcie.nevyplnene(c["instrukcie"])
    r3 = _r("subory", Tx("Súbory centrály"), not sub and not miesta, Tx("inštrukcie, povolenia a súbor služby existujú a inštrukcie sú vyplnené") if not sub and not miesta else
            Tx("chýba: ") + ", ".join(sub) + Tx(" – vyplň tri polia nižšie a stlač Pripraviť") if sub else
            Tx("v inštrukciách centrály ostali nevyplnené miesta (%d) – vyplň tri polia nižšie a stlač „Doplniť inštrukcie“") % len(miesta), Tx("obrazovka"))
    r4 = _r("doplnok", Tx("Doplnok Telegram a spárovanie"), *centrala_parovanie.riadok(dp, pristup, program=bool(ai_motor.binary())), Tx("obrazovka a správca"))
    z = zotrvanie()
    r5 = _r("zotrvanie", Tx("Zotrvanie účtu po reštarte servera"), z is True, Tx("zapnuté – centrála nabehne aj po reštarte servera") if z else
            (Tx("vypnuté") if z is False else Tx("nedá sa zistiť")) + Tx(" – zapína správca systému jedným príkazom (nižšie); bez neho centrála po reštarte servera nenabehne"), Tx("správca systému"))
    ma, akt, bezi = centrala_instalacia.ma(), sluzba_aktivna(), okno.get("stav") == "bezi"
    r6 = _r("centrala", Tx("Centrála"), ma and bezi,
            Tx("nastavenie: ") + (Tx("zapnutá") if ma else Tx("vypnutá")) + Tx(" · služba centrály: ") + (Tx("aktívna") if akt else Tx("neaktívna") if akt is False else Tx("nedá sa zistiť"))
            + Tx(" · okno: ") + (Tx("beží") if bezi else Tx("nebeží") if okno.get("stav") == "nebezi" or not ma else Tx("neznáme")), Tx("obrazovka"))
    return [r1, r2, r3, r4, r5, r6], akt, z


def _skupiny():
    ucet = _ucet()
    mena = {g.gr_name for g in grp.getgrall() if ucet in g.gr_mem}
    for gid in os.getgroups():
        try:
            mena.add(grp.getgrgid(gid).gr_name)
        except KeyError:
            pass
    return mena


def poistky(c, rezim):
    """Poistky pre kartu: [{id, nazov, stav: ok | pozor, text}]. Nič sa nespúšťa; zo súboru povolení sa číta len počet zákazov."""
    spr = sorted(_skupiny() & set(SKUPINY_SPRAVCOV))
    out = [{"id": "ucet", "nazov": Tx("Účet služby bez správcovských práv"), "stav": "pozor" if spr else "ok",
            "text": Tx("účet služby je v skupine správcov (") + ", ".join(spr) + Tx(") – centrála by mohla dostať správcovské práva; použi bežný účet") if spr
            else Tx("účet služby nie je v skupine správcov")}]
    cesta = _cfg("centrala.permissions_file") or (c["povolenia"] if rezim == BALIK else "")
    try:
        with open(cesta, encoding="utf-8") as f:
            n = len(((json.load(f) or {}).get("permissions") or {}).get("deny") or [])
        p = ("ok", Tx("súbor povolení centrály má %d zákazov") % n) if n else ("pozor", Tx("v súbore povolení centrály nie je žiadny zákaz (zákazy v nastaveniach účtu sa tu nečítajú)"))
    except (OSError, ValueError, AttributeError):
        p = ("pozor", Tx("súbor povolení centrály chýba alebo sa nedá prečítať – centrála by bežala bez zákazov"))
    out.append({"id": "povolenia", "nazov": Tx("Povolenia a zákazy centrály"), "stav": p[0], "text": p[1]})
    out.append(centrala_parovanie.poistka(centrala_parovanie.pristup(c["odosielatelia"]), rezim == BALIK))
    return out


def prihlasenie(c, okno):
    """Dá sa centrála prihlásiť z karty? → (áno/nie, dôvod, rozrobené prihlásenie {caka, url}). Rozhoduje pravidlo AI motora o bežiacej
    centrále (ai_motor_stav.rezim) – tu sa nemení; program claude sa pri zisťovaní nespúšťa."""
    caka = ai_motor._pending()
    rozrobene = {"caka": caka, "url": ai_motor._login["url"] if caka else ""}
    if _neprazdny(c["prihlasenie"]):
        return False, "", rozrobene
    if not ai_motor.enabled():
        return False, Tx("prihlásenie z obrazovky je v tejto inštalácii vypnuté (nastavenie ai.motor_ui)"), rozrobene
    if not ai_motor.binary():
        return False, Tx("program Claude nie je nainštalovaný"), rozrobene
    r = ai_motor_stav.rezim()
    if r["rezim"] != ai_motor_stav.PLNY:
        return False, Tx("centrála beží alebo sa to nedá zistiť – prihlásenie je dostupné, keď centrála nebeží"), rozrobene
    return True, "", rozrobene


def stav(okno=None):
    """Časť „Zapnutie centrály“ pre kartu. `okno` = výsledok centrala.okno(), ak ho volajúci už má."""
    okno = okno if isinstance(okno, dict) else centrala.okno()
    c, ma = cesty(), centrala_instalacia.ma()
    ziadne = {"priprav": False, "kluc": False, "zapni": False, "vypni": False, "prihlas": False, "zapni_dovod": ""}
    if ma and not os.path.isfile(c["jednotka"]):
        beh = {"bezi": Tx("centrála beží"), "nebezi": Tx("centrála nebeží")}.get(okno.get("stav"), Tx("stav centrály sa nedá zistiť"))
        return {"rezim": MIMO, "veta": beh + Tx(" – spustená mimo balíka"), "dovod": Tx("centrálu tejto inštalácie spúšťa vlastná služba mimo balíka zapnutia, "
                "preto sa odtiaľto nezapína ani nevypína"), "riadky": [], "ukony": ziadne, "poistky": poistky(c, MIMO), "okno": _cfg(centrala_instalacia.KEY)}
    ok, dovod = balik(c)
    if not ok:
        return {"rezim": CHYBA, "veta": dovod, "dovod": Tx("centrála sa z tejto obrazovky nedá zapnúť"), "riadky": [], "ukony": ziadne, "poistky": [], "okno": ""}
    dp, pr = centrala_parovanie.doplnok(c), centrala_parovanie.pristup(c["odosielatelia"])
    rd, akt, zotrva = riadky(c, okno, dp, pr)
    chyba = [r["nazov"] for r in rd[:3] if not r["splnene"]] + ([] if dp["pripraveny"] else [Tx("Doplnok Telegram (nainštalovaný a zapnutý len v projekte centrály)")])
    bezi, sparovane, stoji = ma and okno.get("stav") == "bezi", pr["povoleni"] > 0, not akt and (not ma or okno.get("stav") == "nebezi")
    da_sa = not dp["nainstalovany"] and os.path.isfile(c["povolenia"]) and bool(ai_motor.binary()) and stoji
    ukony = {"priprav": any(not os.path.isfile(c[k]) for k in ("instrukcie", "povolenia", "jednotka")), "kluc": True, "kluc_existuje": os.path.lexists(c["kluc"]),
             "dopln_instrukcie": bool(centrala_instrukcie.nevyplnene(c["instrukcie"])), "polia_instrukcii": not rd[2]["splnene"] and
             (not os.path.isfile(c["instrukcie"]) or bool(centrala_instrukcie.nevyplnene(c["instrukcie"]))),
             "doplnok": da_sa, "doplnok_dovod": "" if da_sa or dp["nainstalovany"] else Tx("najprv stlač Pripraviť") if not os.path.isfile(c["povolenia"]) else
             Tx("chýba program Claude") if not ai_motor.binary() else Tx("doplnok sa inštaluje len pri vypnutej centrále"),
             "sparuj": not sparovane and pr["stav"] != "chyba", "len_povolenych": sparovane and pr["politika"] == centrala_parovanie.PAROVANIE,
             "zapni": not chyba and not bezi, "vypni": bool(ma or akt),
             "zapni_dovod": Tx("centrála už beží") if bezi else Tx("najprv treba splniť: ") + ", ".join(chyba) if chyba else ""}
    ukony["prihlas"], ukony["prihlas_dovod"], rozrobene = prihlasenie(c, okno)
    return {"rezim": BALIK, "prihlasenie": rozrobene, "veta": (Tx("centrála beží") if sparovane else Tx("centrála beží – čaká na spárovanie účtu Telegram")) if bezi else
            Tx("centrála je zapnutá, ale okno nebeží") if ma else Tx("centrála je vypnutá – úlohy kancelárie robí služba"),
            "dovod": "", "riadky": rd, "ukony": ukony, "poistky": poistky(c, BALIK), "okno": _cfg(centrala_instalacia.KEY),
            "motor_na_kluci": ai_motor_platba.na_kluci(), "doplnok_pripraveny": dp["pripraveny"], "sparovanie": {"hotove": sparovane, "cakaju": pr["cakaju"], "bezi": bezi},
            "prikaz_okno": "tmux attach -t " + _cfg(centrala_instalacia.KEY) if bezi and not sparovane else "",
            "prikaz_zotrvanie": "" if zotrva is True else "sudo loginctl enable-linger " + _ucet()}
