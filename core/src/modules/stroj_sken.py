"""Hardvér a systém – zber údajov o TOMTO počítači (19. 11. 2026, krok 1 plánu modulu „Hardvér a systém“).

Len štandardná knižnica, bez databázy a bez nastavení služby – beží aj pred inštaláciou jadra (scripts/stroj_sken.py).
Všetko sa zisťuje BEZ práv správcu systému. Čo sa zistiť nedá, má hodnotu None a dôvod v slovníku `nezistene`
(„skupina.údaj“ → veta); vyhodnotenie (src/modules/stroj_stav.py) z toho robí sivý stav „nedá sa zistiť“, nikdy „v poriadku“.

Bezpečnosť:
  - príkazy len z pevného zoznamu PRIKAZY, vždy ako zoznam parametrov bez shellu, limit LIMIT_PRIKAZ s na príkaz a LIMIT_SKEN s na celý sken,
    výstup orezaný; žiadny parameter nepochádza z požiadavky používateľa ani z databázy (názvy jednotiek z nastavení inštalácie
    prechádzajú kontrolou tvaru JEDNOTKA_RE),
  - program Claude sa NIKDY nespúšťa (ani na zistenie verzie) – zisťuje sa prítomnosť, cesta a verzia z cieľa odkazu
    (src/modules/stroj_sken_dopln.py; tam aj aktualizácie systému, čas a platnosť prihlásenia – krok 7 a 8 plánu v2),
  - žiadna sieť okrem skúšky vlastného portu služby na tomto počítači; sieťové disky sa nemerajú („sieťový disk – nesleduje sa“),
  - nečíta sa obsah súborov používateľa, zoznam procesov, adresy kariet ani nič tajné.

Testy podávajú náhradný koreň súborového systému (`koren`), náhradný spúšťač príkazov a náhradné funkcie disku / hľadania programov /
spojenia – skutočný stroj sa v testoch nečíta."""
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import time

from src.modules import stroj_sken_dopln as dopln
from src.modules import stroj_certifikat, stroj_miesto, stroj_zaloha
from src.i18n import Tx_

SCHEMA = 1
LIMIT_PRIKAZ = 5        # HARDCODED (plán, časť I): sekúnd na jeden príkaz
LIMIT_SKEN = 30         # HARDCODED: sekúnd na celý sken
LIMIT_PRIECINOK = 5     # HARDCODED: sekúnd na zmeranie veľkosti jedného priečinka
VYSTUP_MAX = 4000       # HARDCODED: znakov výstupu príkazu
PRIKAZY = ("systemctl", "loginctl", "systemd-detect-virt", "timedatectl", "git", "tmux", "unzip", "bun")   # pevný zoznam; program Claude v ňom nie je
VERZIA_PARAM = {"git": ["--version"], "tmux": ["-V"], "unzip": ["-v"], "bun": ["--version"], "systemctl": ["--version"]}
PROGRAMY = ("git", "tmux", "unzip", "bun")
SIETOVE_FS = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "sshfs", "fuse.sshfs", "9p", "ceph", "glusterfs", "fuse.glusterfs", "davfs", "fuse.davfs2", "ncpfs", "afs", "lustre", "fuse.rclone"}
KONTAJNERY = {"docker", "podman", "lxc", "lxc-libvirt", "systemd-nspawn", "openvz", "container-other", "rkt", "proot", "pouch"}
JEDNOTKA_RE = re.compile(r"^[A-Za-z0-9@_.:-]{1,120}\.(service|timer)$")
UCET_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
DISK_RE = re.compile(r"^(sd[a-z]+|nvme\d+n\d+|vd[a-z]+|xvd[a-z]+|hd[a-z]+|mmcblk\d+)$")
TYP_SKRINE = {**{k: Tx_("stolný počítač") for k in (3, 4, 5, 6, 7, 13, 15, 16, 35)}, **{k: "notebook" for k in (8, 9, 10, 14, 31, 32)},
              **{k: "server" for k in (17, 23, 28, 29)}, 30: "tablet"}
BEZ_PRAV = [Tx_("zdravie diskov (SMART)"), Tx_("sériové čísla a osadenie pamäte"), Tx_("stav brány firewall"),
            Tx_("zlyhané služby celého systému v plnom rozsahu"), Tx_("čakajúce aktualizácie systému v tejto chvíli (známy je len stav k poslednej kontrole, ktorú si systém urobil sám)")]


def _spustac(argv, limit):
    """Predvolený spúšťač: bez shellu, bez vstupu, s časovým limitom, v čistom prostredí. → (návratový kód, výstup)."""
    env = {"PATH": os.environ.get("PATH") or "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C", "LANG": "C"}
    for k in ("HOME", "USER", "LOGNAME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    if "XDG_RUNTIME_DIR" not in env and os.path.isdir("/run/user/%d" % os.getuid()):
        env["XDG_RUNTIME_DIR"] = "/run/user/%d" % os.getuid()
    p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace",
                       timeout=limit, env=env, shell=False, check=False)
    return p.returncode, p.stdout


def _disk(cesta):
    s = os.statvfs(cesta)
    return {"zariadenie": os.stat(cesta).st_dev, "velkost": s.f_frsize * s.f_blocks, "volne": s.f_frsize * s.f_bavail,
            "obsadene": s.f_frsize * (s.f_blocks - s.f_bfree), "inody": s.f_files, "inody_volne": s.f_favail}


def _spoj(port):
    """Skúška vlastného portu služby na tomto počítači. → True počúva | False nepočúva | None nedá sa zistiť."""
    try:
        socket.create_connection(("127.0.0.1", int(port)), timeout=2).close()
        return True
    except ConnectionRefusedError:
        return False
    except (OSError, ValueError):
        return None


def _ucet():
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except Exception:   # noqa: BLE001 – systém bez databázy účtov (napr. iný systém než Linux)
        return os.environ.get("USER") or None


class _Zber:
    def __init__(self, koren, spustac, hodiny):
        self.koren, self.spustac, self.hodiny = koren or "/", spustac or _spustac, hodiny or time.monotonic
        self.koniec = self.hodiny() + LIMIT_SKEN
        self.nez, self.prikazov = {}, 0

    def cesta(self, p):
        return os.path.join(self.koren, p.lstrip("/"))

    def citaj(self, p, n=65536):
        try:
            with open(self.cesta(p), encoding="utf-8", errors="replace") as f:
                return f.read(n)
        except (OSError, ValueError):
            return None

    def riadok(self, p):
        t = self.citaj(p, 400)
        return t.strip() if t is not None and t.strip() else None

    def je(self, p):
        return os.path.exists(self.cesta(p))

    def neviem(self, kluc, dovod):
        self.nez[kluc] = dovod
        return None

    def prikaz(self, argv, ok=(0,)):
        """Jeden príkaz z pevného zoznamu. → (výstup, None) | (None, dôvod)."""
        if os.path.basename(argv[0]) not in PRIKAZY:
            return None, Tx_("príkaz nie je v pevnom zozname skenu")
        if self.hodiny() >= self.koniec:
            return None, Tx_("vypršal časový limit celého skenu (%d s)") % LIMIT_SKEN
        self.prikazov += 1
        try:
            rc, out = self.spustac(list(argv), LIMIT_PRIKAZ)
        except subprocess.TimeoutExpired:
            return None, Tx_("príkaz %s neodpovedal do %d s") % (os.path.basename(argv[0]), LIMIT_PRIKAZ)
        except FileNotFoundError:
            return None, Tx_("program %s nie je nainštalovaný") % os.path.basename(argv[0])
        except OSError as e:
            return None, Tx_("príkaz %s sa nedal spustiť (%s)") % (os.path.basename(argv[0]), e.__class__.__name__)
        if rc not in ok:
            return None, Tx_("príkaz %s skončil chybou (kód %s)") % (os.path.basename(argv[0]), rc)
        return (out or "")[:VYSTUP_MAX], None


def _kv(text, sep="="):
    out = {}
    for r in (text or "").splitlines():
        k, s, v = r.partition(sep)
        if s:
            out[k.strip()] = v.strip()
    return out


def _cislo(v):
    try:
        return int(str(v).split()[0])
    except (ValueError, IndexError, TypeError):
        return None


def _identita(z, cfg, virt):
    ucet = cfg.get("ucet") or _ucet()
    o = {"nazov_stroja": z.riadok("/proc/sys/kernel/hostname") or z.neviem("identita.nazov_stroja", Tx_("súbor s názvom počítača nie je dostupný")),
         "ucet": ucet or z.neviem("identita.ucet", Tx_("účet procesu sa nedal určiť"))}
    pasmo = z.riadok("/etc/timezone")
    if not pasmo:
        try:
            ciel = os.path.realpath(z.cesta("/etc/localtime"))
            pasmo = ciel.split("zoneinfo/", 1)[1] if "zoneinfo/" in ciel else None
        except OSError:
            pasmo = None
    o["pasmo"] = pasmo or time.strftime("%Z") or z.neviem("identita.pasmo", Tx_("časové pásmo sa nedalo určiť"))
    for kluc, subor in (("vyrobca", "sys_vendor"), ("model", "product_name")):
        o[kluc] = z.riadok("/sys/class/dmi/id/" + subor) or z.neviem("identita." + kluc, Tx_("počítač tento údaj neposkytuje (bežné vo virtuálnom stroji a v kontajneri)"))
    kod = _cislo(z.riadok("/sys/class/dmi/id/chassis_type"))
    o["typ"] = (TYP_SKRINE.get(kod) or Tx_("iný (kód %d)") % kod) if kod is not None else z.neviem("identita.typ", Tx_("počítač typ skrine neposkytuje"))
    verzia, cpu = (z.citaj("/proc/version") or "").lower(), z.citaj("/proc/cpuinfo") or ""
    if "microsoft" in verzia or virt == "wsl":
        o["prostredie"], o["prostredie_detail"] = "wsl", Tx_("Linux vo Windows (WSL)")
    elif z.je("/.dockerenv") or z.je("/run/.containerenv") or virt in KONTAJNERY:
        o["prostredie"], o["prostredie_detail"] = "kontajner", virt if virt in KONTAJNERY else Tx_("podľa značky kontajnera v súborovom systéme")
    elif virt and virt != "none":
        o["prostredie"], o["prostredie_detail"] = "virtualny", virt
    elif virt == "none":
        o["prostredie"], o["prostredie_detail"] = "fyzicky", ""
    elif re.search(r"^flags\s*:.*\bhypervisor\b", cpu, re.M):
        o["prostredie"], o["prostredie_detail"] = "virtualny", Tx_("podľa príznaku procesora")
    elif re.search(r"^flags\s*:", cpu, re.M):
        o["prostredie"], o["prostredie_detail"] = "fyzicky", Tx_("podľa príznakov procesora (program systemd-detect-virt neodpovedal)")
    else:
        o["prostredie"], o["prostredie_detail"] = z.neviem("identita.prostredie", Tx_("druh prostredia sa bez programu systemd-detect-virt nedá určiť")), ""
    return o


def _hardver(z, cfg):
    cpu = z.citaj("/proc/cpuinfo", 400000)
    o = {"architektura": cfg.get("architektura") or platform.machine() or z.neviem("hardver.architektura", Tx_("architektúra sa nedala určiť"))}
    if cpu is None:
        o["procesor"], o["jadra"] = z.neviem("hardver.procesor", Tx_("súbor /proc/cpuinfo nie je dostupný")), z.neviem("hardver.jadra", Tx_("súbor /proc/cpuinfo nie je dostupný"))
    else:
        m = re.search(r"^(?:model name|Model|Hardware|cpu model)\s*:\s*(.+)$", cpu, re.M)
        o["procesor"] = m.group(1).strip() if m else z.neviem("hardver.procesor", Tx_("súbor /proc/cpuinfo model procesora neuvádza"))
        n = len(re.findall(r"^processor\s*:", cpu, re.M))
        o["jadra"] = n or z.neviem("hardver.jadra", Tx_("súbor /proc/cpuinfo počet jadier neuvádza"))
    try:
        o["jadra_dostupne"] = int(cfg["jadra"]) if cfg.get("jadra") else len(os.sched_getaffinity(0))
    except (AttributeError, OSError, ValueError):
        o["jadra_dostupne"] = o["jadra"]
    mem = _kv(z.citaj("/proc/meminfo"), ":")
    o["pamat_kb"] = _cislo(mem.get("MemTotal")) if mem.get("MemTotal") else z.neviem("hardver.pamat_kb", Tx_("súbor /proc/meminfo nie je dostupný"))
    o["swap_kb"] = _cislo(mem.get("SwapTotal")) if mem.get("SwapTotal") else z.neviem("hardver.swap_kb", Tx_("súbor /proc/meminfo odkladací priestor neuvádza"))
    limit = z.riadok("/sys/fs/cgroup/memory.max")
    o["pamat_limit_kb"] = int(limit) // 1024 if limit and limit.isdigit() else None   # None = bez limitu (alebo mimo kontajnera) – nie je to „nezistené“
    disky = []
    try:
        mena = sorted(os.listdir(z.cesta("/sys/block")))
    except OSError:
        mena = None
    if mena is None:
        o["disky"] = z.neviem("hardver.disky", Tx_("priečinok /sys/block nie je dostupný (bežné v kontajneri)"))
    else:
        for m in mena:
            sektory = _cislo(z.riadok("/sys/block/%s/size" % m)) if DISK_RE.match(m) else None
            if sektory:
                rot = z.riadok("/sys/block/%s/queue/rotational" % m)
                disky.append({"nazov": m, "velkost": sektory * 512, "druh": {"0": "SSD", "1": Tx_("otočný")}.get(rot), "model": z.riadok("/sys/block/%s/device/model" % m)})
        o["disky"] = disky
    teploty = []
    try:
        zony = [m for m in os.listdir(z.cesta("/sys/class/thermal")) if m.startswith("thermal_zone")]
    except OSError:
        zony = []
    for m in zony:
        t = _cislo(z.riadok("/sys/class/thermal/%s/temp" % m))
        if t is not None and 0 < t < 200000:
            teploty.append(t / 1000.0)
    o["teplota_c"] = round(max(teploty), 1) if teploty else z.neviem("hardver.teplota_c", Tx_("počítač snímače teploty takto neposkytuje"))
    return o, mem


def _system(z, ucet):
    osr = {k: v.strip('"') for k, v in _kv(z.citaj("/etc/os-release")).items()}
    o = {"distribucia": osr.get("PRETTY_NAME") or osr.get("NAME") or z.neviem("system.distribucia", Tx_("súbor /etc/os-release nie je dostupný")),
         "id": osr.get("ID") or None, "verzia": osr.get("VERSION_ID") or None}
    jadro = z.riadok("/proc/sys/kernel/osrelease")
    if not jadro:
        m = re.match(r"Linux version (\S+)", z.citaj("/proc/version") or "")
        jadro = m.group(1) if m else None
    o["jadro"] = jadro or z.neviem("system.jadro", Tx_("verzia jadra sa nedala prečítať"))
    try:
        o["beh_s"] = int(float((z.citaj("/proc/uptime") or "").split()[0]))
    except (ValueError, IndexError):
        o["beh_s"] = z.neviem("system.beh_s", Tx_("súbor /proc/uptime nie je dostupný"))
    out, dovod = z.prikaz(["systemctl", "--user", "show-environment"])
    if out is not None:
        o["sluzby_uctu"] = True
    elif "neodpovedal" in dovod or "limit" in dovod or "pevnom" in dovod:
        o["sluzby_uctu"] = z.neviem("system.sluzby_uctu", dovod)
    else:
        o["sluzby_uctu"], o["sluzby_uctu_dovod"] = False, dovod
    o["zotrvanie"] = None
    if ucet and UCET_RE.match(ucet):
        out, dovod = z.prikaz(["loginctl", "show-user", ucet, "-p", "Linger", "--value"])
        if out is not None and out.strip() in ("yes", "no"):
            o["zotrvanie"] = out.strip() == "yes"
        elif os.path.isdir(z.cesta("/var/lib/systemd/linger")):
            o["zotrvanie"] = z.je("/var/lib/systemd/linger/" + ucet)
        else:
            z.neviem("system.zotrvanie", dovod or Tx_("program loginctl vrátil nečakanú odpoveď"))
    else:
        z.neviem("system.zotrvanie", Tx_("účet procesu sa nedal určiť"))
    debian = any(x in (osr.get("ID", "") + " " + osr.get("ID_LIKE", "")).split() for x in ("debian", "ubuntu"))
    o["restart_caka"] = z.je("/var/run/reboot-required") if debian else z.neviem("system.restart_caka", Tx_("táto distribúcia značku čakajúceho reštartu nepoužíva"))
    o["aktualizacie"] = dopln.aktualizacie(z, debian)   # krok 7 plánu v2: stav k poslednej kontrole systému, bez práv správcu systému
    return o


def _suborovy_system(z, cesta):
    """Typ súborového systému, na ktorom leží cesta (podľa /proc/mounts – najdlhší zhodný bod pripojenia)."""
    naj, typ = "", None
    for r in (z.citaj("/proc/mounts", 400000) or "").splitlines():
        p = r.split()
        if len(p) >= 3:
            bod = p[1].replace("\\040", " ")
            if (cesta == bod or cesta.startswith(bod.rstrip("/") + "/")) and len(bod) >= len(naj):
                naj, typ = bod, p[2]
    return typ


def velkost_priecinka(cesta, limit=LIMIT_PRIECINOK, hodiny=time.monotonic):
    """Súčet veľkostí súborov v priečinku (odkazy sa nenasledujú). → bajty | None, keď sa to do limitu nestihlo alebo priečinok chýba."""
    if not cesta or not os.path.isdir(cesta):
        return None
    koniec, spolu = hodiny() + limit, 0
    for koren, _dirs, subory in os.walk(cesta, followlinks=False):
        for s in subory:
            try:
                spolu += os.lstat(os.path.join(koren, s)).st_size
            except OSError:
                pass
        if hodiny() >= koniec:
            return None
    return spolu


def _ulozisko(z, cfg, disk):
    body, podla_zar = [], {}
    for ucel, cesta in ((Tx_("koreň systému"), "/"), (Tx_("domovský priečinok"), cfg.get("domov")), (Tx_("priečinok inštalácie"), cfg.get("instalacia")),
                        (Tx_("dáta"), cfg.get("data")), (Tx_("zálohy"), cfg.get("zalohy"))):
        if not cesta:
            continue
        cesta = os.path.abspath(cesta)
        while not os.path.exists(cesta) and cesta != os.path.dirname(cesta):   # priečinok ešte nevznikol → meria sa disk, na ktorom vznikne
            cesta = os.path.dirname(cesta)
        if (_suborovy_system(z, os.path.realpath(cesta)) or "") in SIETOVE_FS:
            body.append({"ucely": [ucel], "cesta": cesta, "sietovy": True})
            continue
        try:
            d = disk(cesta)
        except OSError as e:
            z.neviem("ulozisko." + ucel, Tx_("miesto na disku sa nedalo prečítať (%s)") % e.__class__.__name__)
            body.append({"ucely": [ucel], "cesta": cesta, "chyba": True})
            continue
        if d["zariadenie"] in podla_zar:
            podla_zar[d["zariadenie"]]["ucely"].append(ucel)
            continue
        spolu = d["obsadene"] + d["volne"]
        b = {"ucely": [ucel], "cesta": cesta, "velkost": d["velkost"], "obsadene": d["obsadene"], "volne": d["volne"],
             "percent": round(100.0 * d["obsadene"] / spolu, 1) if spolu else None,
             "inody_volne_pct": round(100.0 * d["inody_volne"] / d["inody"], 1) if d.get("inody") else None}
        podla_zar[d["zariadenie"]] = b
        body.append(b)
    velkosti = {}
    db = cfg.get("databaza")
    if db and os.path.isfile(db):
        velkosti["databaza"] = sum(os.path.getsize(p) for p in (db, db + "-wal") if os.path.isfile(p))
    else:
        velkosti["databaza"] = z.neviem("ulozisko.velkost_databaza", Tx_("databáza ešte neexistuje") if db else Tx_("cesta k databáze nie je známa"))
    for kluc in ("prilohy", "zalohy", "logy"):
        p = cfg.get(kluc)
        if not p or not os.path.isdir(p):
            velkosti[kluc] = 0 if p else z.neviem("ulozisko.velkost_" + kluc, Tx_("cesta nie je známa"))
            continue
        v = velkost_priecinka(p, LIMIT_PRIECINOK, z.hodiny)
        velkosti[kluc] = v if v is not None else z.neviem("ulozisko.velkost_" + kluc, Tx_("nezmerané – priečinok sa nestihol prejsť do %d s") % LIMIT_PRIECINOK)
    return {"body": body, "velkosti": velkosti}


def _pamat(z, mem, hw):
    o = {}
    spolu, dost = hw.get("pamat_kb"), _cislo(mem.get("MemAvailable")) if mem.get("MemAvailable") else None
    limit = hw.get("pamat_limit_kb")
    if limit and spolu and limit < spolu:   # kontajner s limitom: platí limit, nie pamäť hostiteľa
        pouzite = z.riadok("/sys/fs/cgroup/memory.current")
        dost = max(0, limit - int(pouzite) // 1024) if pouzite and pouzite.isdigit() else None
        spolu, o["plati_limit"] = limit, True
    o["spolu_kb"] = spolu
    if spolu and dost is not None:
        o["dostupna_kb"], o["dostupna_pct"] = dost, round(100.0 * dost / spolu, 1)
    else:
        o["dostupna_kb"] = o["dostupna_pct"] = z.neviem("pamat.dostupna", Tx_("dostupná pamäť sa nedala prečítať"))
    st, sf = _cislo(mem.get("SwapTotal")) if mem.get("SwapTotal") else None, _cislo(mem.get("SwapFree")) if mem.get("SwapFree") else None
    o["swap_pouzite_pct"] = round(100.0 * (st - sf) / st, 1) if st and sf is not None else None   # None pri vypnutom odkladacom priestore nie je „nezistené“
    try:
        l1, l5, l15 = [float(x) for x in (z.citaj("/proc/loadavg") or "").split()[:3]]
        jadra = hw.get("jadra_dostupne") or hw.get("jadra") or 1
        o["zataz"], o["zataz15_na_jadro"] = [l1, l5, l15], round(l15 / jadra, 2)
    except (ValueError, TypeError):
        o["zataz"] = o["zataz15_na_jadro"] = z.neviem("pamat.zataz", Tx_("súbor /proc/loadavg nie je dostupný"))
    return o


def _siet(z, cfg, spoj):
    port, host = cfg.get("port"), str(cfg.get("host") or "")
    if not port:
        return {"port": z.neviem("siet.port", Tx_("služba ešte nemá nastavený port")), "pocuva": None, "rozsah": None}
    rozsah = Tx_("len tento počítač") if host in ("127.0.0.1", "localhost", "::1") else Tx_("všetky adresy") if host in ("0.0.0.0", "::", "") else Tx_("vybraná adresa")
    p = spoj(port)
    return {"port": int(port), "rozsah": rozsah, "pocuva": p if p is not None else z.neviem("siet.pocuva", Tx_("skúška spojenia na vlastný port sa nepodarila"))}


DOMACE_PRIECINKY = (".bun/bin", ".local/bin")   # HARDCODED: kam sa programy inštalujú do účtu (bun, Claude); služba a časovač ich v PATH nemajú


def najdi_program(nazov, which=None, domov=None):
    """Cesta k programu: najprv PATH, potom priečinky účtu (DOMACE_PRIECINKY). Služba a časovač bežia s krátkym PATH,
    takže program nainštalovaný do účtu (bun) by inak sken hlásil ako chýbajúci (nález 21. 11. 2026)."""
    cesta = (which or shutil.which)(nazov)
    if cesta:
        return cesta
    for d in DOMACE_PRIECINKY:
        c = os.path.join(domov or os.path.expanduser("~"), d, nazov)
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def _programy(z, ktory):
    o = {"python3": {"pritomny": True, "cesta": ktory("python3"), "verzia": platform.python_version(), "sqlite": sqlite3.sqlite_version}}
    for n in PROGRAMY + ("systemctl",):
        kluc = "systemd" if n == "systemctl" else n
        cesta = ktory(n)
        if not cesta:
            o[kluc] = {"pritomny": False}
            continue
        out, dovod = z.prikaz([cesta] + VERZIA_PARAM[n])
        riadky = [r.strip() for r in (out or "").splitlines() if r.strip()]
        o[kluc] = {"pritomny": True, "cesta": cesta, "verzia": riadky[0][:80] if riadky else z.neviem("programy.%s.verzia" % kluc, dovod or Tx_("program verziu nevypísal"))}
    cesta = ktory("claude")   # prítomnosť, cesta a verzia z cieľa odkazu – program sa nespúšťa (druhý proces by odpojil centrálu)
    o["claude"] = {"pritomny": bool(cesta), **({"cesta": cesta} if cesta else {}), "verzia": dopln.verzia_z_odkazu(cesta) if cesta else None}
    return o


def _jednotka(z, nazov, kluc):
    if not JEDNOTKA_RE.match(str(nazov or "")):
        z.neviem(kluc, Tx_("názov jednotky v nastavení nemá platný tvar"))
        return {"nazov": str(nazov or "")[:120], "platny": False}
    out, dovod = z.prikaz(["systemctl", "--user", "show", nazov, "-p", "LoadState,ActiveState,UnitFileState,Result,NextElapseUSecRealtime,LastTriggerUSec"])
    if out is None:
        z.neviem(kluc, dovod)
        return {"nazov": nazov, "platny": True, "zistene": False}
    v = _kv(out)
    o = {"nazov": nazov, "platny": True, "zistene": True, "existuje": v.get("LoadState") == "loaded", "aktivna": v.get("ActiveState"),
         "zapnuta": v.get("UnitFileState"), "vysledok": v.get("Result"), "dalsi_beh": v.get("NextElapseUSecRealtime") or None,
         "posledny_beh": v.get("LastTriggerUSec") or None}
    if nazov.endswith(".timer") and o["existuje"]:   # výsledok posledného behu nesie služba s rovnakým názvom
        out, _ = z.prikaz(["systemctl", "--user", "show", nazov[:-len(".timer")] + ".service", "-p", "LoadState,Result"])
        s = _kv(out)
        o["posledny_vysledok"] = s.get("Result") if s.get("LoadState") == "loaded" else None
    return o


def _jednotky(z, cfg):
    j = cfg.get("jednotky") or {}
    o = {"sluzba": _jednotka(z, j["sluzba"], "jednotky.sluzba") if j.get("sluzba") else None,
         "casovace": [_jednotka(z, n, "jednotky." + str(n)[:80]) for n in (j.get("casovace") or [])], "zaloha": j.get("zaloha") or None}
    sledovane = {x["nazov"] for x in [o["sluzba"]] + o["casovace"] if x}
    sledovane |= {n[:-len(".timer")] + ".service" for n in sledovane if n.endswith(".timer")}
    out, dovod = z.prikaz(["systemctl", "--user", "--failed", "--no-legend", "--plain"])
    if out is None:
        o["zlyhane"] = z.neviem("jednotky.zlyhane", dovod)
    else:
        mena = [r.split()[0] for r in out.splitlines() if r.split()]
        o["zlyhane"] = [n[:120] for n in mena if "." in n and n not in sledovane][:50]   # sledované jednotky produktu majú vlastné riadky
    return o


def _zalohy(z, cfg):
    p = cfg.get("zalohy")
    if not p:
        return {"posledna_ts": z.neviem("zalohy.posledna", Tx_("priečinok záloh nie je známy")), "pocet": None}
    subory = []
    try:
        for m in os.listdir(p):
            if m.endswith(".db"):
                st = os.stat(os.path.join(p, m))
                subory.append((st.st_mtime, st.st_size))
    except FileNotFoundError:
        return {"posledna_ts": None, "posledna_velkost": None, "pocet": 0}   # priečinok ešte nevznikol = záloha ešte nikdy nebežala (známy stav)
    except OSError as e:
        return {"posledna_ts": z.neviem("zalohy.posledna", Tx_("priečinok záloh sa nedá čítať (%s)") % e.__class__.__name__), "pocet": None}
    subory.sort()
    return {"posledna_ts": int(subory[-1][0]) if subory else None, "posledna_velkost": subory[-1][1] if subory else None, "pocet": len(subory)}


def _koren_produktu(inst):
    """Priečinok o úroveň vyššie nad jadrom – LEN keď nesie znaky koreňa produktu (INSTALL.md a install/update.sh). Inak None:
    nad priečinkom inštalácie, ktorá nie je vnútri produktu, sa nehľadá nič (mohol by to byť cudzí priečinok)."""
    if not inst:
        return None
    vyssie = os.path.dirname(os.path.abspath(inst))
    if vyssie != os.path.abspath(inst) and os.path.isfile(os.path.join(vyssie, "INSTALL.md")) and os.path.isfile(os.path.join(vyssie, "install", "update.sh")):
        return vyssie
    return None


def _verzia(z, cfg, ktory):
    """Verzia produktu: súbor VERSION v priečinku jadra, inak v koreni produktu o úroveň vyššie (len s jeho znakmi). To isté pre správu verzií."""
    inst, o = cfg.get("instalacia"), {}
    miesta = [p for p in (inst, _koren_produktu(inst)) if p]
    subor = next((os.path.join(p, "VERSION") for p in miesta if os.path.isfile(os.path.join(p, "VERSION"))), None)
    try:
        if subor is None:
            raise OSError(Tx_("chýba"))
        with open(subor, encoding="utf-8") as f:
            o["produkt"] = f.readline().strip()[:40] or z.neviem("verzia.produkt", Tx_("súbor VERSION je prázdny"))
    except OSError:
        o["produkt"] = z.neviem("verzia.produkt", Tx_("súbor VERSION v priečinku inštalácie nie je"))
    git = ktory("git")
    repo = next((p for p in miesta if os.path.exists(os.path.join(p, ".git"))), None)
    if not git or not repo:
        o["zmena"] = z.neviem("verzia.zmena", Tx_("priečinok inštalácie nie je pod správou verzií") if git else Tx_("program git nie je nainštalovaný"))
    else:
        out, dovod = z.prikaz([git, "-C", repo, "rev-parse", "--short", "HEAD"])
        o["zmena"] = out.strip()[:20] if out and out.strip() else z.neviem("verzia.zmena", dovod or Tx_("git nevrátil skratku zmeny"))
    return o


def zber(cfg=None, koren="/", spustac=None, disk=None, ktory=None, spoj=None, hodiny=None, teraz=None):
    """Úplný sken tohto počítača. cfg: {instalacia, data, databaza, prilohy, zalohy, logy, domov, port, host, jednotky, [ucet, jadra, architektura,
    centrala: {ma, plati_do}, prihlasenie_motor_subor, priecinok (priečinok skenov), certifikat (vlastná adresa s https)]}
    – cesty a názvy pripraví volajúci (src/modules/stroj_stav.sken_cfg). Vráti slovník skenu; nikdy nevyhodí výnimku kvôli chýbajúcemu údaju."""
    cfg = dict(cfg or {})
    z = _Zber(koren, spustac, hodiny)
    start, teraz = z.hodiny(), time.time() if teraz is None else teraz
    virt_out, _ = z.prikaz(["systemd-detect-virt"], ok=(0, 1))
    virt = (virt_out or "").strip().splitlines()[0].strip() if (virt_out or "").strip() else None
    ident = _identita(z, cfg, virt)
    hw, mem = _hardver(z, cfg)
    sken = {"schema": SCHEMA, "cas_ts": int(teraz), "cas": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(teraz)),
            "identita": ident, "hardver": hw, "system": _system(z, ident.get("ucet")),
            "ulozisko": _ulozisko(z, cfg, disk or _disk), "pamat": _pamat(z, mem, hw), "siet": _siet(z, cfg, spoj or _spoj),
            "programy": _programy(z, ktory or najdi_program), "jednotky": _jednotky(z, cfg), "zalohy": _zalohy(z, cfg),
            "verzia": _verzia(z, cfg, ktory or najdi_program), "bez_prav": list(BEZ_PRAV)}
    sken["system"]["cas_synchronizovany"] = dopln.cas_synchronizovany(z)   # až na konci: pri vyčerpanom limite skenu majú prednosť služby a zálohy
    sken["prihlasenie"] = dopln.prihlasenie(z, cfg)
    stroj_miesto.zber(z, cfg, sken["ulozisko"], teraz)                  # krok 12 plánu v2: trend voľného miesta a najväčšie priečinky inštalácie
    sken["zalohy"]["overenie"] = stroj_zaloha.citaj(cfg.get("priecinok"))   # posledný výsledok týždenného overenia zálohy (súbor v priečinku skenov)
    sken["certifikat"] = stroj_certifikat.citaj(cfg.get("certifikat"), cfg.get("priecinok"))   # krok 13 plánu v2: None = bez verejnej adresy s https
    sken["instalacia"] = {"priecinok": cfg.get("instalacia") or None, "koren_produktu": _koren_produktu(cfg.get("instalacia")), "centrala": bool((cfg.get("centrala") or {}).get("ma"))}
    sken["nezistene"], sken["prikazov"], sken["trvanie_s"] = z.nez, z.prikazov, round(z.hodiny() - start, 2)
    return sken


def iny_system():
    """Iný systém než Linux (Windows, macOS): krátky pravdivý profil bez skenu – inštalácia je dnes len pre Linux so systemd."""
    return {"schema": SCHEMA, "cas_ts": int(time.time()), "cas": time.strftime("%Y-%m-%d %H:%M:%S"), "iny_system": True,
            "system": {"distribucia": (platform.system() + " " + platform.release()).strip(), "id": platform.system().lower()},
            "hardver": {"architektura": platform.machine(), "jadra": os.cpu_count(), "procesor": platform.processor() or None}}
