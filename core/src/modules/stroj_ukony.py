"""Hardvér a systém – doplnkové riadky, zoznam „Čo treba spraviť“, zmeny na stroji a stav na dlaždici Portálu
(19. 11. 2026, kroky 7 a 8 plánu v2). Len štandardná knižnica, bez databázy; volá ho src/modules/stroj_stav.py a src/modules/portal.py.

Modul NIČ nespúšťa a na počítači nič nemení: príkazy sú len text, ktorý si správca skopíruje a spustí sám.
  teplota, beh_a_cas, restart, aktualizacie, prihlasenie   riadky vyhodnotenia (volá stroj_stav.vyhodnot)
  dopln(riadky, sken)      k riadkom programov a verzie produktu pridá miesto pre „novšiu verziu“ a príkaz na overenie / aktualizáciu
  ukony(riadky, sken)      zoznam „Čo treba spraviť“ z červených a oranžových riadkov: úkon, veta prečo, príkaz (kde existuje), poznámka
  prenes(sken, stary, t)   odkedy čakajú bezpečnostné aktualizácie a reštart (prenáša sa z predošlého skenu)
  zmeny(priecinok)         posledné zmeny profilu stroja čitateľne („Python: 3.12.3 → 3.12.5“)
  dlazdica(local, teraz)   stav pre dlaždicu Portálu z posledného skenu – nič nespúšťa, nikdy nevyhodí výnimku

Staršie skeny (bez nových údajov) sa čítajú ďalej: riadok, ku ktorému sken údaj nemá, sa jednoducho neukáže."""
import datetime
import json
import os
import shlex
import time

from src import i18n
from src.modules import stroj_jazyk, stroj_sken, stroj_sken_dopln
from src.i18n import Tx, Txn, Tx_

BEH_DNI_POZOR = 60        # HARDCODED (plán v2, časť D): toľko dní bez reštartu pri čakajúcom reštarte = oranžová
KONTROLA_DNI = 7          # HARDCODED (plán v2, časť B2): systém si aktualizácie nezisťoval dlhšie = oranžová
ZMENY_OBRAZOVKA = 10      # HARDCODED (plán v2, časť B4): posledných zmien profilu na obrazovke
POLOZIEK_ZMENY = 12       # HARDCODED: najviac položiek jednej zmeny na obrazovke
SUBOR_MAX = 2 * 1024 * 1024   # HARDCODED: väčší súbor posledného skenu dlaždica Portálu nečíta
NEOVERUJE = Tx_("Novšia verzia sa zatiaľ neoveruje – over si ju sám príkazom nižšie.")
SO_SYSTEMOM = Tx_("Novšia verzia prichádza s aktualizáciou systému – samostatne sa neoveruje.")
PRIKAZ_SYSTEM, PRIKAZ_RESTART = "sudo apt update && sudo apt upgrade", "sudo reboot"
CENTRALA_POZOR = (Tx_("Pozor: na tomto počítači je nastavená centrála. Kým beží, príkaz nespúšťaj – druhý spustený program Claude by ju odpojil. "
                  "Postup: najprv centrálu vypni, potom spusti príkaz, potom centrálu znova zapni."))
CENTRALA_MOZNO = Tx_("Ak na tomto počítači beží centrála, najprv ju vypni, potom spusti príkaz a centrálu znova zapni – druhý spustený program Claude by ju odpojil.")
AKO_MOTOR = (Tx_("Dátum si služba zapíše sama, keď správca otvorí Nastavenia › AI motor (správa motora z obrazovky musí byť zapnutá) v čase, keď centrála nebeží. "
             "Pri bežiacej centrále sa program Claude nespúšťa a súbory prihlásenia sa nečítajú."))
AKO_CENTRALA = (Tx_("Dátum sa bez čítania tajného súboru zistiť nedá. Zapíš ho raz ručne do súboru nastavení inštalácie config/local-defaults.json – kľúč "
                "\"%s\" v tvare RRRR-MM-DD; platí od najbližšieho skenu a modul ho potom stráži.") % stroj_sken_dopln.KLUC_CENTRALA)
# 22. 11. 2026 (nález 6 čistej inštalácie 0.18.3): bun sa inštaluje do účtu, nie správcom systému – veta profilu aj poznámka úkonu
VETA_BUN = Tx_("Program bun nie je balík systému: inštaluje sa do domovského priečinka účtu inštalácie, bez práv správcu systému (návod INSTALL.md, krok C5).")
# 22. 11. 2026: v inštalácii produktu robí zmeny systému jediný skript pre správcu systému (návod INSTALL.md, krok C3) – úkony
# „zapni zotrvanie“ a „doinštaluj program“ vedú naň. Inštalácia mimo produktu skript nemá a necháva si priamy príkaz.
SKRIPT_SPRAVCU, ODPOVEDE_SPRAVCU = os.path.join("install", "sys01-system.sh"), os.path.join("install", "answers.json")   # HARDCODED: miesta v koreni produktu
KROK_ZOTRVANIE, KROK_PROGRAMY = "--linger", "--programs"   # HARDCODED: názvy krokov skriptu
PROGRAMY_SKRIPTU = ("git", "tmux", "unzip")                # HARDCODED: programy, ktoré krok --programs dopĺňa (to isté poradie pozná skript)
NAZVY = {"python3": "Python", "git": "git", "tmux": "tmux", "unzip": "unzip", "bun": "bun", "systemd": "systemd", "claude": "Claude"}
POLIA = {"system.jadro": Tx_("Jadro systému"), "system.distribucia": Tx_("Systém"), "system.verzia": Tx_("Verzia systému"), "system.id": Tx_("Druh systému"), "system.sluzby_uctu": Tx_("Služby účtu"),
         "system.zotrvanie": Tx_("Zotrvanie účtu po reštarte"), "hardver.pamat_kb": Tx_("Pamäť"), "hardver.swap_kb": Tx_("Odkladací priestor"), "hardver.pamat_limit_kb": Tx_("Limit pamäte kontajnera"),
         "hardver.procesor": Tx_("Procesor"), "hardver.jadra": Tx_("Počet jadier"), "hardver.jadra_dostupne": Tx_("Dostupné jadrá"), "hardver.architektura": Tx_("Architektúra"), "hardver.disky": Tx_("Disky"),
         "identita.nazov_stroja": Tx_("Názov počítača"), "identita.ucet": Tx_("Účet služby"), "identita.pasmo": Tx_("Časové pásmo"), "identita.vyrobca": Tx_("Výrobca"), "identita.model": "Model",
         "identita.typ": Tx_("Typ počítača"), "identita.prostredie": Tx_("Prostredie"), "verdikt": Tx_("Verdikt inštalácie"), "verdikt_veta": Tx_("Veta verdiktu"), "prisposobenia": Tx_("Prispôsobenia inštalácie")}


def _ss():
    from src.modules import stroj_stav   # až pri volaní – stroj_stav tento modul sám dováža
    return stroj_stav


def _prah(prahy, kluc):
    return (prahy or {}).get(kluc) or list(_ss().PRAHY[kluc][1])


def dni_slovo(n):
    n = abs(int(n))
    return Txn(n, "deň" if n == 1 else "dni" if 2 <= n <= 4 else "dní")


def datum(ts, s_casom=False):
    t = time.localtime(ts)
    den = "%d. %d. %d" % (t.tm_mday, t.tm_mon, t.tm_year) if i18n.jazyk() == i18n.ZDROJOVY else "%s %d" % (i18n.den(datetime.date(t.tm_year, t.tm_mon, t.tm_mday), ""), t.tm_year)
    return den + (" %02d:%02d" % (t.tm_hour, t.tm_min) if s_casom else "")


def dni_do(ts, teraz):
    """Počet kalendárnych dní od dnes do dňa `ts` (miestny čas); záporné = už prešlo."""
    a, b = time.localtime(ts), time.localtime(teraz)
    return (datetime.date(a.tm_year, a.tm_mon, a.tm_mday) - datetime.date(b.tm_year, b.tm_mon, b.tm_mday)).days


# ── riadky vyhodnotenia ───────────────────────────────────────────────────────
def teplota(h, prahy, r, neviem):
    if h.get("teplota_c") is None:
        return neviem(Tx_("Stroj"), Tx("Teplota"), "hardver.teplota_c")
    st = _ss().stupen(h["teplota_c"], _prah(prahy, "teplota_c"), ">=")
    r(Tx_("Stroj"), Tx("Teplota"), _ss()._c(h["teplota_c"]) + " °C", st,
      {"ok": Tx("Najvyššia teplota, ktorú počítač hlási, je v bežnom rozsahu."), "pozor": Tx("Počítač je horúci – skontroluj vetranie a chladenie."),
       "zle": Tx("Počítač sa prehrieva – hrozí samovoľné vypnutie; skontroluj chladenie hneď.")}[st])


def beh_a_cas(s, r, neviem):
    if s.get("beh_s") is None:
        neviem(Tx_("Stroj"), Tx("Beží bez reštartu"), "system.beh_s")
    else:
        dlho = bool(s.get("restart_caka")) and s["beh_s"] > BEH_DNI_POZOR * 86400
        r(Tx_("Stroj"), Tx("Beží bez reštartu"), _ss().trvanie(s["beh_s"]), "pozor" if dlho else "info",
          Tx("Počítač beží viac než %d dní a po aktualizácii čaká na reštart – urob ho.") % BEH_DNI_POZOR if dlho else Tx("Čas od posledného zapnutia počítača."))
    if "cas_synchronizovany" not in s:      # starší sken tento údaj nemá
        return
    if s["cas_synchronizovany"] is None:
        neviem(Tx_("Stroj"), Tx("Správnosť času"), "system.cas_synchronizovany", Tx("synchronizácia času sa nedala zistiť"))
    elif s["cas_synchronizovany"]:
        r(Tx_("Stroj"), Tx("Správnosť času"), Tx("čas sa zosúlaďuje sám"), "ok", Tx("Počítač si čas pravidelne porovnáva s časovým serverom."))
    else:
        r(Tx_("Stroj"), Tx("Správnosť času"), Tx("čas sa nezosúlaďuje"), "pozor", Tx("Hodiny počítača sa môžu rozísť so skutočným časom – termíny, záznamy a prihlásenia potom nemusia sedieť."))


def _caka(od, teraz):
    dni = max(0.0, teraz - od) / 86400.0 if od else 0.0
    return dni, (Tx(" od %s (%s)") % (datum(od), Tx("dnes") if int(dni) == 0 else "%d %s" % (int(dni), dni_slovo(dni))) if od else "")


def restart(s, prahy, teraz, r, neviem):
    if s.get("restart_caka") is None:
        return neviem(Tx_("Stroj"), Tx("Reštart po aktualizácii"), "system.restart_caka")
    if not s["restart_caka"]:
        return r(Tx_("Stroj"), Tx("Reštart po aktualizácii"), Tx("nečaká sa"), "info", Tx("Žiadna aktualizácia nečaká na reštart počítača."))
    a = s.get("aktualizacie") or {}
    dni, od = _caka(a.get("restart_od_ts") or a.get("restart_ts"), teraz)
    prah = _prah(prahy, "restart_dni")
    st = _ss().stupen(dni, prah, ">=")
    if st == "ok":                          # vlastný prah nad nulou: čakajúci reštart aj tak nie je „v poriadku“
        st = "pozor"
    kvoli = (Tx(" Vyžiadali si ho: %s.") % ", ".join(a["restart_kvoli"][:5])) if a.get("restart_kvoli") else ""
    r(Tx_("Stroj"), Tx("Reštart po aktualizácii"), Tx("čaká sa") + od, st,
      (Tx("Reštart sa odkladá viac než %s dní – nainštalované opravy systému dovtedy neplatia.") % _ss()._c(prah[1], 0) if st == "zle"
       else Tx("Systém po aktualizácii čaká na reštart počítača – urob ho, keď sa to hodí.")) + kvoli)


def aktualizacie(s, prahy, teraz, r, neviem):
    a = s.get("aktualizacie")
    if not isinstance(a, dict):             # starší sken tento údaj nemá
        return
    S = Tx_("Aktualizácie systému")
    if a.get("cakaju") is None:
        neviem(S, Tx("Čakajúce aktualizácie"), "aktualizacie.cakaju", Tx("súbor systému s počtom čakajúcich aktualizácií chýba"))
    else:
        k_stavu = Tx(" (stav k %s)") % datum(a["stav_ts"], True) if a.get("stav_ts") else ""
        bezp = a.get("bezpecnostne") or 0
        if bezp:
            dni, _od = _caka(a.get("bezpecnostne_od_ts") or a.get("stav_ts"), teraz)
            prah = _prah(prahy, "aktualizacie_dni")
            st = _ss().stupen(dni, prah, ">=")
            st = "pozor" if st == "ok" else st
            r(S, Tx("Čakajúce aktualizácie"), Tx("čaká %d, z toho bezpečnostných %d%s") % (a["cakaju"], bezp, k_stavu), st,
              Tx("Bezpečnostné opravy čakajú viac než %s dní – systém je zbytočne zraniteľný.") % _ss()._c(prah[1], 0) if st == "zle"
              else Tx("Čakajú bezpečnostné opravy systému – nainštaluje ich správca systému jedným príkazom."))
        elif a["cakaju"]:
            r(S, Tx("Čakajúce aktualizácie"), Tx("čaká %d, žiadna bezpečnostná%s") % (a["cakaju"], k_stavu), "ok", Tx("Čakajú len bežné aktualizácie – nainštaluj ich, keď sa to hodí."))
        else:
            r(S, Tx("Čakajúce aktualizácie"), Tx("žiadne") + k_stavu, "ok", Tx("Podľa poslednej kontroly systému nečaká žiadna aktualizácia."))
    if a.get("kontrola_ts") is None:
        neviem(S, Tx("Posledná kontrola aktualizácií"), "aktualizacie.kontrola", Tx("systém čas poslednej kontroly nevedie"))
    else:
        vek = max(0, teraz - a["kontrola_ts"])
        stara = vek > KONTROLA_DNI * 86400
        r(S, Tx("Posledná kontrola aktualizácií"), _ss().pred(vek), "pozor" if stara else "ok",
          Tx("Systém si aktualizácie dlho nezisťoval – počet čakajúcich vyššie už nemusí platiť.") if stara else Tx("Systém si nové aktualizácie zisťuje sám; počet vyššie platí k tejto kontrole."))
    if a.get("automaticke") is None:
        neviem(S, Tx("Samočinné bezpečnostné aktualizácie"), "aktualizacie.automaticke", Tx("nastavenie v systéme nie je"))
    else:
        r(S, Tx("Samočinné bezpečnostné aktualizácie"), Tx("zapnuté") if a["automaticke"] else Tx("vypnuté"), "info",
          Tx("Bezpečnostné opravy si systém inštaluje sám, zvyčajne do dňa.") if a["automaticke"] else Tx("Bezpečnostné opravy si systém sám neinštaluje – treba ich inštalovať ručne."))


def _platnost(ts, teraz, prah):
    dni = dni_do(ts, teraz)
    st = _ss().stupen(dni, prah, "<=")
    if dni < 0:
        return st, Tx("vypršalo %s (pred %d %s)") % (datum(ts), -dni, Tx("dňom") if dni == -1 else Tx("dňami"))
    return st, Tx("platí do %s (%s)") % (datum(ts), Tx("dnes je posledný deň") if dni == 0 else Tx("ešte %d %s") % (dni, dni_slovo(dni)))


def prihlasenie(sken, prahy, teraz, r, neviem):
    p = sken.get("prihlasenie")
    if not isinstance(p, dict):             # starší sken tento údaj nemá
        return
    S, nez, prah = Tx_("Prihlásenie"), sken.get("nezistene") or {}, _prah(prahy, "prihlasenie_dni")
    vety = {"ok": Tx("Prihlásenie je platné."), "pozor": Tx("Prihlásenie čoskoro vyprší – obnov ho vopred, inak AI prestane odpovedať."),
            "zle": Tx("Prihlásenie vyprší do dňa alebo už vypršalo – AI prestane odpovedať, kým ho neobnovíš.")}
    for kluc, nazov, ako in (("motor", Tx("Prihlásenie AI motora"), AKO_MOTOR), ("centrala", Tx("Prihlásenie centrály"), AKO_CENTRALA)):
        x = p.get(kluc)
        if not isinstance(x, dict):         # inštalácia bez centrály riadok centrály nemá
            continue
        if x.get("plati_do_ts"):
            st, hodnota = _platnost(x["plati_do_ts"], teraz, prah)
            r(S, nazov, hodnota, st, vety[st] + (Tx(" Údaj zapísala služba %s.") % datum(x["zapisane_ts"]) if kluc == "motor" and x.get("zapisane_ts") else ""))
            continue
        if kluc == "motor" and x.get("prihlaseny") is False:
            dovod = Tx("pri poslednom čítaní stavu%s nebol AI motor prihlásený; čo platí teraz, sa pri bežiacej centrále nedá zistiť") % (" (%s)" % datum(x["zapisane_ts"]) if x.get("zapisane_ts") else "")
        elif kluc == "motor" and x.get("prihlaseny"):
            dovod = Tx("spôsob prihlásenia AI motora dátum konca platnosti neuvádza")
        else:
            dovod = stroj_jazyk.ulozeny(nez.get("prihlasenie." + kluc)) or Tx("dátum konca prihlásenia nie je známy")
        r(S, nazov, Tx("nedá sa zistiť"), "neviem", dovod[:1].upper() + dovod[1:] + ". " + stroj_jazyk.ulozeny(ako))


def dopln(riadky, sken):
    """K riadkom programov a verzie produktu pridá „novsia“ (veta), „prikaz“ a „poznamka“ – miesto pre dostupnú novšiu verziu.
    Novšie verzie sa v tomto kroku neoverujú (overenie cez internet je samostatný krok plánu); riadok to povie pravdivo."""
    inst, g = sken.get("instalacia"), sken.get("programy") or {}
    for x in riadky:
        sk, n = stroj_jazyk.ident(x)["skupina"], stroj_jazyk.ident(x)["nazov"]   # identita riadku = slovenský názov
        if sk == "Programy" and (g.get(n.lower()) or g.get(n) or {}).get("pritomny"):
            if n == "Claude":
                x.update(novsia=Tx(NEOVERUJE), prikaz="claude update")
                if not isinstance(inst, dict):
                    x["poznamka"] = Tx(CENTRALA_MOZNO)
                elif inst.get("centrala"):
                    x["poznamka"] = Tx(CENTRALA_POZOR)
            elif n == "bun":
                x.update(novsia=Tx(NEOVERUJE), prikaz="bun upgrade")
            else:
                x["novsia"] = Tx(SO_SYSTEMOM)
        elif sk == "Verzia produktu" and n == "Verzia" and isinstance(inst, dict):
            if inst.get("koren_produktu"):
                x.update(novsia=Tx(NEOVERUJE), prikaz="cd %s && bash install/update.sh" % shlex.quote(inst["koren_produktu"]))
            else:
                x["novsia"] = (Tx("Priečinok inštalácie nie je kópia produktu s inštalátorom (o úroveň vyššie chýba install/update.sh) – "
                               "novšia verzia produktu sa tu neoveruje a príkaz na aktualizáciu produktu tu neplatí."))
    return riadky


# ── „Čo treba spraviť“ ────────────────────────────────────────────────────────
def _jednotka(nazov):
    return nazov if stroj_sken.JEDNOTKA_RE.match(str(nazov or "")) else None


def _stav_jednotky(nazov):
    return "systemctl --user status %s" % nazov if _jednotka(nazov) else None


def _skript_spravcu(sken, krok):
    """Inštalácia produktu so skriptom pre správcu systému → (príkaz ostrého behu, poznámka s príkazom kontroly); inak None.
    Znak produktu = koreň produktu zo skenu, v ktorom skript aj súbor odpovedí naozaj sú (bez odpovedí by skript odmietol bežať)."""
    inst = sken.get("instalacia")
    koren = inst.get("koren_produktu") if isinstance(inst, dict) else None
    if not koren or not isinstance(koren, str) or not all(os.path.isfile(os.path.join(koren, s)) for s in (SKRIPT_SPRAVCU, ODPOVEDE_SPRAVCU)):
        return None
    skript = shlex.quote(os.path.join(koren, SKRIPT_SPRAVCU))
    return ("sudo bash %s --apply %s" % (skript, krok),
            Tx("Spúšťa správca systému. Najprv kontrola – nič nemení a práva správcu nepotrebuje: bash %s %s") % (skript, krok))


def _ukon(x, sken, mena=()):
    """Riadok vyhodnotenia → (úkon, príkaz | None, poznámka) | None, keď k riadku úkon nepatrí (alebo ho pokrýva iný riadok)."""
    i = stroj_jazyk.ident(x)                # porovnáva sa na slovenskej podobe riadku; texty úkonu sú v jazyku čitateľa
    sk, n, j = i["skupina"], i["nazov"], sken.get("jednotky") or {}
    sluzba = (j.get("sluzba") or {}).get("nazov")
    debian = ((sken.get("system") or {}).get("id") or "") in ("ubuntu", "debian")
    if sk == "Úložisko" and n.startswith(("Disk: ", "Zaplnenie disku: ")):     # zaplnený disk aj blížiace sa zaplnenie = ten istý úkon (raz)
        ucely = n.split(": ", 1)[1]
        b = next((b for b in (sken.get("ulozisko") or {}).get("body") or [] if ", ".join(b.get("ucely") or []) == ucely and b.get("cesta")), None)
        return (Tx("Uvoľni miesto na disku (%s)") % ", ".join(stroj_jazyk.zoznam(ucely.split(", "))), "du -xh --max-depth=1 %s 2>/dev/null | sort -h | tail -n 15" % shlex.quote(b["cesta"]) if b else None,
                Tx("Príkaz len ukáže, čo zaberá najviac miesta – nič nemaže.") if b else "")
    if sk == "Úložisko" and n.startswith("Miesta na súbory"):
        return Tx("Zmaž nepotrebné malé súbory – disku dochádzajú miesta na súbory"), None, ""
    if sk == "Pamäť a zaťaženie":
        return (Tx("Uvoľni pamäť – zatvor programy, ktoré netreba, alebo pridaj pamäť") if n.startswith("Dostupná") else Tx("Zisti, čo dlhodobo vyťažuje procesor")), None, ""
    if sk == "Programy":
        if n == "bun":   # nie je balík systému a návod produktu príkaz na jeho inštaláciu neuvádza → úkon bez príkazu, s odkazom na návod
            return Tx("Doinštaluj program bun"), None, Tx(VETA_BUN)
        balik = {"python3": "python3", "git": "git", "tmux": "tmux", "unzip": "unzip"}.get(n)
        cez_skript = _skript_spravcu(sken, KROK_PROGRAMY) if debian and n in PROGRAMY_SKRIPTU else None
        if cez_skript:
            return Tx("Doinštaluj program %s") % NAZVY.get(n, n), cez_skript[0], Tx("Skript doplní naraz všetky chýbajúce z programov %s. ") % ", ".join(PROGRAMY_SKRIPTU) + cez_skript[1]
        return Tx("Doinštaluj program %s") % NAZVY.get(n, n), ("sudo apt install %s" % balik if balik and debian else None), ""
    if sk == "Služby a časovače":
        if n.startswith("Služba jadra") or n.startswith("Port služby"):
            return Tx("Pozri, prečo služba jadra nebeží"), _stav_jednotky(sluzba), ""
        if n.startswith("Časovač "):
            meno = n.split(" ", 1)[1]
            zlyhal = "posledný beh zlyhal" in str(i.get("hodnota"))
            return (Tx("Pozri, prečo zlyhal posledný beh časovača %s") % meno if zlyhal else Tx("Pozri, prečo je časovač %s vypnutý") % meno,
                    _stav_jednotky(meno[:-len(".timer")] + ".service" if zlyhal and meno.endswith(".timer") else meno), "")
        if n.startswith("Certifikát webu"):   # krok 13 plánu v2: spôsob obnovy závisí od brány webu – príkaz sa preto neukazuje
            return (Tx("Obnov bezpečnostný certifikát webu"), None,
                    Tx("Certifikát obnovuje brána webu (program, ktorý web sprístupňuje cez https). Ak sa má obnovovať sám, pozri, prečo sa neobnovil."))
        if n.startswith("Ostatné zlyhané"):
            mena = [m for m in j.get("zlyhane") or [] if _jednotka(m)]
            return Tx("Pozri zlyhané služby účtu"), _stav_jednotky(mena[0]) if mena else None, (Tx("Rovnako pozri aj: %s.") % ", ".join(mena[1:6]) if len(mena) > 1 else "")
    if sk == "Zálohy":
        zaloha = j.get("zaloha") or ""
        if n.startswith("Posledná záloha"):
            return (Tx("Spusti zálohu databázy ručne a skontroluj časovač zálohy"),
                    "systemctl --user start %s" % (zaloha[:-len(".timer")] + ".service") if _jednotka(zaloha) and zaloha.endswith(".timer") else None, "")
        if n.startswith("Overenie zálohy"):    # krok 12 plánu v2: červená = záloha nie je celistvá, oranžová = overenie je staré
            inst = (sken.get("instalacia") or {}).get("priecinok") if isinstance(sken.get("instalacia"), dict) else None
            rucne = "cd %s && python3 scripts/zaloha_overenie.py" % shlex.quote(inst) if inst else None
            if x.get("stav") == "zle":
                return (Tx("Spusti novú zálohu databázy a over ju"), "systemctl --user start %s" % (zaloha[:-len(".timer")] + ".service") if _jednotka(zaloha) and zaloha.endswith(".timer") else None,
                        Tx("Po zálohe spusti overenie: %s") % rucne if rucne else "")
            return Tx("Pozri, prečo nebeží týždenné overenie zálohy, a spusti ho ručne"), rucne, Tx("Príkaz zálohu len prečíta a skontroluje – nič v nej nemení.")
        if n.startswith("Časovač zálohy"):     # ten istý časovač má zvyčajne vlastný riadok medzi službami – úkon stačí raz
            return None if "Časovač " + zaloha in mena else (Tx("Pozri časovač zálohy"), _stav_jednotky(zaloha), "")
    if sk == "Stroj":
        ucet = (sken.get("identita") or {}).get("ucet") or ""
        if n.startswith("Zotrvanie účtu"):
            cez_skript = _skript_spravcu(sken, KROK_ZOTRVANIE)
            if cez_skript:
                return Tx("Zapni zotrvanie účtu po reštarte"), cez_skript[0], cez_skript[1]
            return Tx("Zapni zotrvanie účtu po reštarte"), ("sudo loginctl enable-linger %s" % ucet if stroj_sken.UCET_RE.match(ucet) else None), ""
        if n.startswith("Služby účtu"):
            return Tx("Požiadaj správcu systému, aby účtu sprístupnil vlastné služby"), None, ""
        if n.startswith("Reštart po aktualizácii"):
            return Tx("Reštartuj počítač"), PRIKAZ_RESTART, Tx("Reštartuje sa celý počítač – všetky služby a programy sa na chvíľu zastavia. Urob to, keď to nikomu neprekáža.")
        if n.startswith("Správnosť času"):
            return Tx("Zapni samočinné zosúlaďovanie času"), "sudo timedatectl set-ntp true", ""
        if n.startswith("Teplota"):
            return Tx("Skontroluj chladenie a vetranie počítača"), None, ""
        return None                          # „Beží bez reštartu“ pokrýva úkon reštartu
    if sk == "Aktualizácie systému":
        if n.startswith("Čakajúce"):
            return Tx("Aktualizuj systém"), (PRIKAZ_SYSTEM if debian else None), Tx("Po aktualizácii si systém môže vyžiadať reštart počítača.")
        if n.startswith("Posledná kontrola"):
            return Tx("Zisti nové aktualizácie systému"), ("sudo apt update" if debian else None), ""
    if sk == "Prihlásenie":
        if n.endswith("AI motora"):
            return Tx("Obnov prihlásenie AI motora"), None, Tx("Nastavenia › AI motor › prihlásenie. Na počítači s bežiacou centrálou najprv centrálu vypni.")
        return Tx("Obnov prihlásenie centrály a zapíš nový dátum"), None, Tx("Nový dátum zapíš do nastavení inštalácie: kľúč \"%s\" (tvar RRRR-MM-DD).") % stroj_sken_dopln.KLUC_CENTRALA
    return Tx("Pozri: %s") % x["nazov"], None, ""


def ukony(riadky, sken):
    """Zoznam „Čo treba spraviť“: najprv červené, potom oranžové riadky. Každá položka {stav, ukon, veta, prikaz, poznamka}."""
    out, videne, mena = [], set(), {stroj_jazyk.ident(x).get("nazov") for x in riadky or []}
    for stav in ("zle", "pozor"):
        for x in riadky or []:
            if x.get("stav") != stav:
                continue
            u = _ukon(x, sken or {}, mena)
            if not u or (u[0], u[1]) in videne:
                continue
            videne.add((u[0], u[1]))
            out.append({"stav": stav, "ukon": u[0], "veta": "%s: %s. %s" % (x["nazov"], x["hodnota"], x.get("veta") or ""), "prikaz": u[1], "poznamka": u[2]})
    return out


def prenes(sken, stary, teraz):
    """Odkedy čakajú bezpečnostné aktualizácie a reštart: z predošlého skenu, kým čakanie trvá; inak od tohto skenu."""
    a = (sken.get("system") or {}).get("aktualizacie")
    if not isinstance(a, dict):
        return
    s = ((stary or {}).get("system") or {}) if isinstance(stary, dict) else {}
    p = s.get("aktualizacie") if isinstance(s.get("aktualizacie"), dict) else {}

    def od(caka, kluc, zaciatok):
        if not caka:
            return None
        v = p.get(kluc)
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= teraz else zaciatok
    a["bezpecnostne_od_ts"] = od(a.get("bezpecnostne"), "bezpecnostne_od_ts" if p.get("bezpecnostne") else "", int(teraz))
    a["restart_od_ts"] = od((sken.get("system") or {}).get("restart_caka"), "restart_od_ts" if s.get("restart_caka") else "", a.get("restart_ts") or int(teraz))


# ── zmeny na stroji ───────────────────────────────────────────────────────────
def _hodnota(kluc, v):
    if v is None or v == "":
        return Tx("nezistené")
    if isinstance(v, bool):
        return {"system.zotrvanie": (Tx("zapnuté"), Tx("vypnuté")), "system.sluzby_uctu": (Tx("dostupné"), Tx("nedostupné"))}.get(kluc, (Tx("áno"), Tx("nie")))[0 if v else 1]
    if kluc in ("hardver.pamat_kb", "hardver.swap_kb", "hardver.pamat_limit_kb") and isinstance(v, (int, float)):
        return _ss().velkost(v * 1024)
    if isinstance(v, (list, dict)):
        return Tx("iný zoznam")
    return stroj_jazyk.ulozeny(str(v)[:80])


def _polozka(z):
    kluc, a, b = str(z.get("co") or ""), z.get("z"), z.get("na")
    cast = kluc.split(".")
    if cast[0] == "programy" and len(cast) == 3:
        meno = NAZVY.get(cast[1], cast[1])
        if cast[2] == "pritomny":
            return "Program %s: %s" % (meno, Tx("pribudol") if b else Tx("už nie je nainštalovaný"))
        if cast[2] == "cesta":
            return Tx("Program %s – umiestnenie: %s → %s") % (meno, _hodnota(kluc, a), _hodnota(kluc, b))
        return "%s%s: %s → %s" % (meno, Tx(" – knižnica sqlite") if cast[2] == "sqlite" else "", _hodnota(kluc, a), _hodnota(kluc, b))
    if kluc in ("hardver.disky", "prisposobenia"):
        return Tx("%s: zoznam sa zmenil") % stroj_jazyk.ulozeny(POLIA[kluc])
    return "%s: %s → %s" % (stroj_jazyk.ulozeny(POLIA[kluc]) if kluc in POLIA else kluc, _hodnota(kluc, a), _hodnota(kluc, b))


def zmeny(priecinok, n=ZMENY_OBRAZOVKA):
    """Posledných n zmien profilu stroja, najnovšia prvá: [{cas, udalost, polozky: [veta, …]}]. Nečitateľný riadok sa preskočí."""
    try:
        with open(os.path.join(priecinok, "profil-zmeny.jsonl"), encoding="utf-8") as f:
            riadky = [x for x in f.read().splitlines() if x.strip()]
    except OSError:
        return []
    out = []
    for text in reversed(riadky[-n:]):
        try:
            z = json.loads(text)
        except ValueError:
            continue
        if not isinstance(z, dict):
            continue
        zm = [x for x in z.get("zmeny") or [] if isinstance(x, dict)]
        polozky = [_polozka(x) for x in zm[:POLOZIEK_ZMENY]] + ([Tx("… a ďalších zmien: %d") % (len(zm) - POLOZIEK_ZMENY)] if len(zm) > POLOZIEK_ZMENY else [])
        out.append({"cas": str(z.get("cas") or "")[:19], "udalost": stroj_jazyk.ulozeny(str(z.get("udalost") or "zmena")[:60]), "polozky": polozky or [Tx("Prvý záznam profilu stroja.")]})
    return out


# ── dlaždica Portálu ──────────────────────────────────────────────────────────
def _veci(n):
    return "%d %s" % (n, Txn(n, "vec" if n == 1 else "veci" if 2 <= n <= 4 else "vecí"))


def dlazdica(local, teraz=None):
    """Stav pre dlaždicu Portálu z POSLEDNÉHO skenu (sken sa nespúšťa). → {stav: ok|pozor|zle|neviem, text}. Nikdy nevyhodí výnimku;
    chýbajúci, nečitateľný alebo starý sken = sivá s pravdivým textom."""
    try:
        ss = _ss()
        nast, teraz = ss.nastavenia(local), time.time() if teraz is None else teraz
        if not nast["priecinok"]:
            return {"stav": "neviem", "text": Tx("sken nie je nastavený")}
        cesta = os.path.join(nast["priecinok"], "posledny.json")
        if not os.path.exists(cesta):
            return {"stav": "neviem", "text": Tx("sken ešte neprebehol")}
        sken = ss._json(cesta) if os.path.getsize(cesta) <= SUBOR_MAX else None
        vyh = sken.get("vyhodnotenie") if isinstance(sken, dict) else None
        if not isinstance(vyh, dict) or not isinstance(sken.get("cas_ts"), (int, float)) or isinstance(sken.get("cas_ts"), bool):
            return {"stav": "neviem", "text": Tx("posledný sken sa nedá prečítať")}
        vek = max(0, teraz - sken["cas_ts"])
        if ss.stupen(vek / 3600.0, nast["prahy"]["sken_h"], ">") != "ok":
            return {"stav": "neviem", "text": Tx("sken je starý (%s) – stav nie je známy") % ss.pred(vek)}
        stav = vyh.get("stav") if vyh.get("stav") in ("ok", "pozor", "zle") else "neviem"
        riadky = [x for x in vyh.get("riadky") or [] if isinstance(x, dict)]
        zle, pozor = sum(1 for x in riadky if x.get("stav") == "zle"), sum(1 for x in riadky if x.get("stav") == "pozor")
        if nast["chyby"] and stav != "zle":  # tak ako obrazovka: chyba nastavenia nie je zelená
            return {"stav": "pozor", "text": Tx("pozor – chyba v nastavení modulu")}
        if stav == "zle":
            return {"stav": "zle", "text": Tx("treba zasiahnuť – ") + _veci(zle)}
        if stav == "pozor":
            return {"stav": "pozor", "text": Tx("pozor – ") + _veci(pozor)}
        return {"stav": stav, "text": Tx(ss.STAV_TEXT[stav])}
    except Exception:   # noqa: BLE001 – Portál nesmie spadnúť ani spomaliť kvôli čítaniu skenu
        return {"stav": "neviem", "text": Tx("stav sa nedá prečítať")}
