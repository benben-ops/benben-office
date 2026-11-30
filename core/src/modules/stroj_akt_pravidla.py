"""Hardvér a systém – analýza čakajúcich aktualizácií systému: čítanie výstupov správcu balíkov a PEVNÉ PRAVIDLÁ triedenia a verdiktu
(20. 11. 2026). Čisté funkcie – nič nespúšťajú, nič nečítajú z disku, nič nezapisujú. Volá ich src/modules/stroj_aktualizacie.py.

Vstup sú dva texty v anglickom znení (príkazy bežia s LC_ALL=C):
  zoznam   = výstup „apt list --upgradable“ (čo čaká a na akú verziu, z ktorého zdroja)
  nasucho  = výstup „apt-get -s --with-new-pkgs upgrade“ (beh nasucho: čo by sa nainštalovalo, odstránilo, zadržalo) | None, keď nebežal

Verdikt určujú VŽDY tieto pravidlá (AI motor píše len zhrnutie a verdikt nemení), v tomto poradí:
  1. nič nečaká                                               → „nic“       Nič netreba
  2. niečo by sa odstránilo alebo zadržalo, alebo beh nasucho
     nebežal a inak by vyšlo „bezpečné“ (nedá sa to potvrdiť)   → „pozor“     Pozor, najprv si prečítaj
  3. aktualizuje sa jadro systému alebo základná knižnica     → „restart“   Naplánuj si reštart
  4. inak                                                     → „bezpecne“  Bezpečné spustiť kedykoľvek
Skupiny: bezpečnostné opravy · jadro a základné knižnice (reštart počítača) · programy, na ktorých kancelária stojí · odstránené
a zadržané · ostatné. Bezpečnostná oprava je zároveň aj v skupine podľa toho, čoho sa týka (počty skupín sa preto môžu prekrývať)."""
import fnmatch
import re

from src.modules import stroj_jazyk, stroj_ukony
from src.i18n import Tx, Txn, Tx_

# HARDCODED – balíky, po ktorých aktualizácii treba REŠTART POČÍTAČA. Prečo: jadro sa zavádza len pri štarte počítača (nové jadro
# beží až po reštarte), mikrokód a firmvér sa nahrávajú pri štarte a základnú knižnicu jazyka C používa každý bežiaci program
# (staré programy bežia na starej knižnici, kým sa nespustia znova). Hlavičky jadra reštart samy nepýtajú, ale prichádzajú s jadrom.
RESTART = ("linux-image*", "linux-modules*", "linux-headers*", "linux-generic*", "linux-virtual*", "linux-signed*", "linux-firmware",
           "intel-microcode", "amd64-microcode", "libc6", "libc-bin")
# HARDCODED – programy, na ktorých kancelária stojí: (vzory názvov, čo to je, čo sa pri aktualizácii reštartuje). Prečo práve tieto:
# služba kancelárie je program v jazyku Python nad databázou SQLite (len štandardná knižnica, preto nie balíky python3-<modul>),
# web ide cez bránu nginx so šifrovaním z knižnice OpenSSL, službu a časovače spúšťa systemd, produkt sa aktualizuje cez git
# a centrála beží v programe tmux.
KANCELARIA = (
    (("python3", "python3-minimal", "python3.[0-9]*", "libpython3*"), Tx_("Python – jazyk, v ktorom beží služba kancelárie"),
     Tx_("služba kancelárie beží ďalej na starej verzii; po aktualizácii ju reštartuj")),
    (("sqlite3", "libsqlite3-*"), Tx_("SQLite – databáza kancelárie"), Tx_("služba kancelárie beží ďalej na starej verzii; po aktualizácii ju reštartuj")),
    (("nginx", "nginx-*", "libnginx-*"), Tx_("nginx – brána webu kancelárie"), Tx_("brána webu sa reštartuje sama, web je pár sekúnd nedostupný")),
    (("openssl", "libssl[0-9]*"), Tx_("OpenSSL – šifrovanie spojení"), Tx_("bránu webu a službu kancelárie po aktualizácii reštartuj, aby šifrovali novou verziou")),
    (("systemd", "systemd-*", "libsystemd*", "libpam-systemd", "udev", "libudev1"), Tx_("systemd – spúšťa službu a časovače kancelárie"),
     Tx_("obnoví sa sám, služby zvyčajne bežia ďalej bez výpadku")),
    (("git", "git-man"), Tx_("git – aktualizácia produktu"), Tx_("nič sa nereštartuje")),
    (("tmux",), Tx_("tmux – v ňom beží centrála"), Tx_("bežiaca centrála ostáva na starej verzii; nová platí po jej ďalšom spustení")),
)
SKUPINY = (   # kľúč, názov, veta o dopade – v tomto poradí ich ukazuje obrazovka
    ("bezpecnostne", Tx_("Bezpečnostné opravy"), Tx_("Opravujú známe bezpečnostné chyby – neodkladaj ich.")),
    ("restart", Tx_("Jadro systému a základné knižnice"), Tx_("Po ich aktualizácii treba reštart počítača – dovtedy beží staré jadro a staré knižnice.")),
    ("kancelaria", Tx_("Programy, na ktorých kancelária stojí"), Tx_("Pri každom balíku je napísané, čo sa reštartuje.")),
    ("pozor", Tx_("Odstránené a zadržané balíky"), Tx_("Pozor – najprv si prečítaj, čo by sa odstránilo a čo systém zadržal.")),
    ("ostatne", Tx_("Ostatné"), Tx_("Bez dopadu na kanceláriu.")),
)
VERDIKTY = {"nic": Tx_("Nič netreba"), "bezpecne": Tx_("Bezpečné spustiť kedykoľvek"), "restart": Tx_("Naplánuj si reštart"), "pozor": Tx_("Pozor, najprv si prečítaj")}
PRIKAZ_AKTUALIZUJ, PRIKAZ_RESTART, PRIKAZ_OBNOV = stroj_ukony.PRIKAZ_SYSTEM, stroj_ukony.PRIKAZ_RESTART, "sudo apt update"   # len sa ukážu, nič sa nespúšťa
# HARDCODED odhady výpadku (ODHAD, nie meranie): reštart počítača s kanceláriou trvá rádovo minúty, reštart brány webu sekundy.
VYPADOK = {"nic": Tx_("žiadny"),
           "restart": Tx_("počas inštalácie žiadny alebo krátky; potom reštart počítača – kancelária je nedostupná približne 2 až 5 minút (odhad, závisí od počítača)"),
           "kancelaria": Tx_("krátky, do 1 minúty (odhad): %s"),
           "bezpecne": Tx_("žiadny – tieto balíky kancelária pri behu nepoužíva"),
           "pozor": Tx_("nedá sa odhadnúť, kým nie je jasné, čo sa stane so zadržanými a odstraňovanými balíkmi"),
           "bez_nasucha": Tx_("nedá sa odhadnúť – beh nasucho sa nedal spustiť")}
PRIKAZ_NASUCHO = "apt-get -s --with-new-pkgs upgrade"   # ten istý beh nasucho, ručne (prepínač -s = simulácia, nič nemení, bez práv správcu)
MENO_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{0,99}$")        # názov balíka podľa pravidiel distribúcie; iné riadky sa zahodia
VERZIA_RE = re.compile(r"^[A-Za-z0-9.+:~\-]{1,80}$")
ZOZNAM_RE = re.compile(r"^(\S+?)/(\S+)\s+(\S+)\s+\S+\s+\[upgradable from:\s+(\S+)\]\s*$")
INST_RE = re.compile(r"^Inst (\S+) (?:\[(\S+)\] )?\((\S+) ([^)]*)\)")
REMV_RE = re.compile(r"^Remv (\S+)")
SUHRN_RE = re.compile(r"^(\d+) upgraded, (\d+) newly installed, (\d+) to remove and (\d+) not upgraded\.", re.M)
ZADRZANE = "The following packages have been kept back:"
ODLOZENE = "The following upgrades have been deferred due to phasing:"


def _meno(text):
    m = str(text or "").split(":")[0]            # „balík:architektúra“ → balík
    return m if MENO_RE.match(m) else None


def _verzia(text):
    return text if VERZIA_RE.match(str(text or "")) else ""


def citaj_zoznam(text):
    """Výstup zoznamu čakajúcich balíkov → {meno: {z, na, bezp}}. Riadok v inom tvare sa preskočí (nikdy sa neháda)."""
    out = {}
    for r in (text or "").splitlines():
        m = ZOZNAM_RE.match(r.strip())
        meno = _meno(m.group(1)) if m else None
        if meno:
            out[meno] = {"z": _verzia(m.group(4)), "na": _verzia(m.group(3)), "bezp": "security" in m.group(2).lower()}
    return out


def _oddiel(riadky, nadpis):
    """Mená z oddielu výstupu: riadok s nadpisom a pod ním odsadené riadky s názvami balíkov."""
    out, v = [], False
    for r in riadky:
        if r.strip() == nadpis:
            v = True
        elif v and r.startswith(" "):
            out += [x for x in (_meno(y) for y in r.split()) if x]
        elif v:
            break
    return out


def citaj_nasucho(text):
    """Výstup behu nasucho → {inst: {meno: {z, na, bezp}}, odstranene, zadrzane, odlozene} | None, keď výstup nemá známe znenie
    (chýba súhrnný riadok) – vtedy sa z neho nič neodvodzuje."""
    if not SUHRN_RE.search(text or ""):
        return None
    riadky, inst, odstranene = text.splitlines(), {}, []
    for r in riadky:
        m = INST_RE.match(r)
        if m and _meno(m.group(1)):
            inst[_meno(m.group(1))] = {"z": _verzia(m.group(2)), "na": _verzia(m.group(3)), "bezp": "security" in m.group(4).lower()}
            continue
        m = REMV_RE.match(r)
        if m and _meno(m.group(1)):
            odstranene.append(_meno(m.group(1)))
    return {"inst": inst, "odstranene": odstranene, "zadrzane": _oddiel(riadky, ZADRZANE), "odlozene": _oddiel(riadky, ODLOZENE)}


def _zhoda(meno, vzory):
    return any(fnmatch.fnmatchcase(meno, v) for v in vzory)


def kancelaria(meno):
    """→ (čo to je, čo sa reštartuje) | None."""
    for vzory, co, restart in KANCELARIA:
        if _zhoda(meno, vzory):
            return co, restart
    return None


def _tvar(n, jeden, dva, vela):
    return "%d %s" % (n, jeden if n == 1 else dva if 2 <= n <= 4 else vela)


def _balikov(n):
    return "%d %s" % (n, Txn(n, ("balík", "balíky", "balíkov")))


def roztried(zoznam, nasucho):
    with stroj_jazyk.instalacne():          # výsledok sa ukladá do súboru analýzy – texty v jazyku inštalácie
        return _roztried(zoznam, nasucho)


def vety(zoznam, nasucho):
    """To isté triedenie s vetami v jazyku bloku (jazyk čitateľa) – výpis uloženej analýzy z jej údajov (stroj_aktualizacie.pre_citatela)."""
    return _roztried(zoznam, nasucho)


def _roztried(zoznam, nasucho):
    """Pevné pravidlá: čakajúce balíky → skupiny, verdikt, odhad výpadku, postup a príkazy. `nasucho` None = beh nasucho nebežal alebo
    má neznáme znenie; triedi sa potom len zoznam čakajúcich. → slovník bez času a bez zhrnutia AI. Vety sú v jazyku bloku (Tx):
    roztried() ich skladá v jazyku inštalácie (zápis), vety() v jazyku čitateľa (výpis)."""
    zoznam, n = dict(zoznam or {}), nasucho or {"inst": {}, "odstranene": [], "zadrzane": [], "odlozene": []}
    bokom = set(n["odstranene"]) | set(n["zadrzane"]) | set(n["odlozene"])
    teraz = dict(zoznam, **n["inst"])                             # čo by sa teraz inštalovalo: čakajúce + nové balíky, bez zadržaných a odložených
    sk = {k: [] for k, _n, _v in SKUPINY}

    def balik(meno, udaj, pozn):
        return {"meno": meno, "z": udaj.get("z") or "", "na": udaj.get("na") or "", "pozn": pozn}

    for meno in sorted(teraz):
        if meno in bokom:
            continue
        u = teraz[meno]
        u = dict(u, bezp=u.get("bezp") or (zoznam.get(meno) or {}).get("bezp", False))
        novy = "" if u.get("z") else Tx("nový balík, ktorý aktualizácia doinštaluje")
        if u["bezp"]:
            sk["bezpecnostne"].append(balik(meno, u, novy))
        k = kancelaria(meno)
        if _zhoda(meno, RESTART):
            sk["restart"].append(balik(meno, u, novy or Tx("treba reštart počítača")))
        elif k:
            sk["kancelaria"].append(balik(meno, u, "%s; %s" % (Tx(k[0]), Tx(k[1]))))
        else:
            sk["ostatne"].append(balik(meno, u, novy))
    for meno in sorted(set(n["odstranene"])):
        sk["pozor"].append(balik(meno, {}, Tx("aktualizácia by tento balík ODSTRÁNILA")))
    for meno in sorted(set(n["zadrzane"]) - set(n["odstranene"])):
        sk["pozor"].append(balik(meno, zoznam.get(meno) or {}, Tx("systém ho zadržal – nenainštaluje sa; dôvod systém neuvádza (zvyčajne nové závislosti alebo postupné zavádzanie)")))
    for meno in sorted(set(n["odlozene"]) - set(n["zadrzane"]) - set(n["odstranene"])):
        sk["ostatne"].append(balik(meno, zoznam.get(meno) or {}, Tx("odložený systémom (postupné zavádzanie) – teraz sa nenainštaluje, príde neskôr sám")))
    cakaju = len(set(zoznam) | set(teraz) | bokom)

    dovody = []
    if not cakaju:
        kluc = "nic"
        dovody.append(Tx("Podľa zoznamu balíkov systému nečaká žiadna aktualizácia."))
    elif sk["pozor"]:
        kluc = "pozor"
        odstr, zadr = len(set(n["odstranene"])), len(sk["pozor"]) - len(set(n["odstranene"]))
        if odstr:
            dovody.append(Tx("Aktualizácia by odstránila %s.") % _balikov(odstr))
        if zadr:
            dovody.append(Tx("Systém zadržal %s – nenainštalujú sa.") % _balikov(zadr))
    elif sk["restart"]:
        kluc = "restart"
    elif not nasucho:
        kluc = "pozor"
        dovody.append(Tx("Beh nasucho sa nedal spustiť – nedá sa potvrdiť, že sa nič neodstráni ani nezadrží."))
    else:
        kluc = "bezpecne"
    if sk["restart"]:
        dovody.append(Tx("Aktualizuje sa jadro systému alebo základná knižnica (%s) – treba reštart počítača.") % _balikov(len(sk["restart"])))
    if sk["bezpecnostne"]:
        nb = len(sk["bezpecnostne"])
        tvar = Txn(nb, "je 1 bezpečnostná oprava" if nb == 1 else "sú bezpečnostné opravy (%d)")
        dovody.append(Tx("Medzi čakajúcimi %s.") % (tvar % nb if "%d" in tvar else tvar))
    if sk["kancelaria"]:
        dovody.append(Tx("Aktualizujú sa programy, na ktorých kancelária stojí (%d).") % len(sk["kancelaria"]))
    if kluc == "bezpecne" and not sk["kancelaria"]:
        dovody.append(Tx("Nič sa neodstráni ani nezadrží a kancelária tieto balíky pri behu nepoužíva."))

    restarty = sorted({Tx(kancelaria(b["meno"])[1]) for b in sk["kancelaria"]})   # čo sa reštartuje – z tabuľky, nie rozborom poznámky (tá je v jazyku inštalácie)
    bez_nasucha = kluc == "pozor" and not sk["pozor"]
    if bez_nasucha:
        vypadok = Tx(VYPADOK["bez_nasucha"])
    elif kluc in ("nic", "pozor", "restart"):
        vypadok = Tx(VYPADOK[kluc])
    else:
        vypadok = Tx(VYPADOK["kancelaria"]) % "; ".join(restarty) if restarty else Tx(VYPADOK["bezpecne"])
    postup, prikazy = [], []
    if bez_nasucha:
        postup.append(Tx("Najprv si beh nasucho pozri sám v príkazovom riadku tohto počítača – nič nemení a ukáže, či by sa niečo odstránilo alebo zadržalo."))
        prikazy.append({"popis": Tx("Beh nasucho (nič nemení)"), "prikaz": PRIKAZ_NASUCHO})
    elif kluc == "pozor":
        postup.append(Tx("Zatiaľ neaktualizuj. Prečítaj si skupinu „Odstránené a zadržané balíky“ – pri každom balíku je napísané, čo sa s ním stane."))
        postup.append(Tx("Zadržané balíky príkaz na aktualizáciu preskočí; ostatné by nainštaloval. Ak sa má niečo odstrániť, najprv zisti prečo."))
    if kluc != "nic":
        postup.append(Tx("Aktualizáciu spusti sám v príkazovom riadku tohto počítača%s.") % (Tx(", keď to nikomu neprekáža") if kluc == "restart" or restarty else ""))
        prikazy.append({"popis": Tx("Aktualizácia systému"), "prikaz": PRIKAZ_AKTUALIZUJ})
    if restarty and kluc != "restart":
        postup.append(Tx("Po aktualizácii: ") + "; ".join(restarty) + ".")
    if sk["restart"]:
        postup.append(Tx("Po aktualizácii reštartuj počítač – všetky služby a programy sa na chvíľu zastavia."))
        prikazy.append({"popis": Tx("Reštart počítača"), "prikaz": PRIKAZ_RESTART})
    if kluc == "nic":
        postup.append(Tx("Netreba nič. Pre čerstvý stav zoznamu balíkov spusti obnovenie zoznamov a analýzu zopakuj."))
        prikazy.append({"popis": Tx("Obnovenie zoznamov balíkov"), "prikaz": PRIKAZ_OBNOV})
    return {"cakaju": cakaju, "verdikt": {"kluc": kluc, "text": Tx(VERDIKTY[kluc]), "dovody": dovody}, "vypadok": vypadok, "postup": postup, "prikazy": prikazy,
            "skupiny": [{"kluc": k, "nazov": Tx(nazov), "veta": Tx(veta), "pocet": len(sk[k]), "baliky": sk[k]} for k, nazov, veta in SKUPINY]}
