"""Centrála (18. 11. 2026, krok 1 plánu Centrala/docs/plan-implementacie-v1) – prehľad pre Nastavenia › Centrála, len správca.

Centrála = samostatný beh Claude Code mimo služby (okno tmux), ktorému služba necháva znamenia. Modul nič nemení a nič neposiela:
číta nastavenia a audit služby, súbor povolení projektu centrály, súbor zamietnutí Claude Code a zoznam dokumentov.
Krok 2: čakajúce znamenia, ich zrušenie a prah upozornenia `centrala.upozornit_min` sú v src/modules/centrala_znamenia.py.
Krok 3: sekcia „Automatické odpovede“ (nastavenie `auto.odosiela`, posledné odoslania služby) je v src/modules/auto_rezim.py.
Krok S1/S2: či inštalácia centrálu má a „kto robí čo“ je v src/modules/centrala_instalacia.py (pole `instalacia`); prepínač a posledné zápisy
služby (nastavenie `auto.zapis`) v src/modules/auto_zapis.py (pole `zapis`). Krok S3: prepínač a posledné výsledky tlačidla Preskúmať
(`auto.preskumat`, src/modules/preskumat_sluzba.py, pole `preskumat`). Krok S4: čakajúce znamenie Auto nesie pole `co` – akú prácu služba
odovzdala (src/modules/podklad_spravca.py; zhrnutie z návrhu AI, nikdy text správy). Inštalácia bez centrály: popis je iný a časti o okne, povoleniach
a dokumentácii centrály sa nečítajú (`nastavena: false`, `chyba_nastavenia` ostáva ako údaj, karta ho neukazuje ako chybu).
Nastavenia inštalácie (config/local-defaults.json → db.APP_DEFAULTS; prázdne = časť hlási „nenastavené“, žiadna náhradná hodnota):
  centrala.tmux_session, centrala.permissions_file, centrala.denied_log, centrala.docs_dir
Čítajú sa zámerne len z nastavení inštalácie (nie z databázy), aby sa cesty nedali zmeniť akciou služby.
Súkromie: do výstupu nejde adresa, text správy ani text príkazu – prípad len skrátene (case_auto.short), dôvody bez adries,
zo zamietnutého príkazu len názov akcie a aktér.
"""
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime

from src.store import db
from src.modules import auto_rezim, auto_zapis, case_auto, centrala_instalacia, centrala_znamenia, podklad_spravca, preskumat_sluzba
from src.modules.centrala_znamenia import cisty as _cisty, epoch as _epoch
from src.i18n import Tx, Tx_

KEYS = ("centrala.tmux_session", "centrala.permissions_file", "centrala.denied_log", "centrala.docs_dir")
N_ZAMIETNUTI = 10          # koľko posledných zamietnutí z každého zdroja
N_LOG = 50                 # najviac riadkov zlúčeného logu
TAIL_BYTES = 200_000       # zo súboru zamietnutí sa číta len koniec
SCRIPT = os.path.join(db.BASE_DIR, "scripts", "claude_case.py")
AKTERI = ("claude", "claude-auto", "")   # "" = príkaz bez --actor
AUDIT_PRIPAD = ("auto_draft", "auto_reply", "auto_fallback", "case_preskumat", "case_auto_on", "case_auto_off",
                centrala_znamenia.AUDIT_ZRUSENE, centrala_znamenia.AUDIT_UPOZORNENIE, centrala_znamenia.AUDIT_UVOLNENE,
                "auto_prevzate", *auto_rezim.AUDIT_SLUZBA,   # krok 3: odoslania, zamietnutia a chyby služby pri automatickej odpovedi
                *auto_zapis.AUDIT_ZAPIS,                     # krok S2: zápisy služby (úloha / udalosť / poznámka)
                *preskumat_sluzba.AUDIT_SLUZBA, podklad_spravca.AUDIT_UZAVRETE,   # kroky S3 a S4: Preskúmať službou, uzavretie odovzdanej práce
                "auto_zamietla_ochrana")   # 19. 11. 2026: ochranná kontrola zamietla centrále odoslanie osobe (src/modules/centrala_zamietnutia.py)
KANALY = ("email", "telegram", "chat", "tg")
_SESSION = re.compile(r"^[\w.-]{1,40}$")
_PRAVIDLO = re.compile(r"^Bash\(python3 -I (\S+) (?:--actor (\S+) )?(?:act (\w+)|(confirm)) \*\)$")
_PRIKAZ = re.compile(r"claude_case\.py(?:\s+--actor\s+([\w-]{1,30}))?\s+(?:act\s+(\w{1,40})|(confirm|read|context|actions)\b)")

POPIS = [
    Tx_("Centrála je asistent Claude spustený na počítači tejto inštalácie, ktorému správca píše cez Telegram. Nie je súčasťou služby – beží "
    "ako samostatný program vo vlastnom okne a služba o ňom vie len to, čo ukazuje táto karta."),
    Tx_("Služba centrále necháva znamenia: „odpovedz tejto osobe“ (režim Auto), „preskúmaj tento prípad“ (tlačidlo Preskúmať) a „spusti rutinu“ "
    "(časovače a pravidlá pošty). Centrála si znamenie vyzdvihne a cez jeden vstupný skript urobí v službe len to, čo jej povolenia dovolia."),
    Tx_("Cesta automatickej odpovede: osoba → služba pripraví návrh → znamenie → centrála → služba odošle. Adresáta vždy posudzuje poistka "
    "komunikácie služby; zápisová akcia sa vykoná až po potvrdení jednorazovým kódom. Ak je v sekcii „Automatické odpovede“ nastavené, že "
    "odosiela služba, odpoveď odošle služba sama (s tou istou poistkou) a centrála dostane znamenie len pri podklade a zápise."),
    Tx_("Centrála a AI motor služby sú dve rôzne veci. Centrála má nástroje (príkazy, súbory, odosielanie) a rozpráva sa so správcom. AI motor "
    "služby nástroje nemá: triedi poštu, píše súhrny a texty návrhov a beží aj vtedy, keď centrála nebeží."),
    Tx_("Povolenia centrály nie sú v službe, ale v nastaveniach programu Claude Code. Centrála si ich sama nemení a nemení ich ani táto "
    "obrazovka – zmenu robí len správca skriptom, ktorý sám spustí. Z tejto obrazovky sa dá len zrušiť čakajúce znamenie a prepnúť, kto "
    "odosiela automatické odpovede a kto zapisuje úlohy, udalosti a poznámky na žiadosť osoby."),
]


def _cfg(key):
    return (db.APP_DEFAULTS.get(key) or "").strip()


def _vek(ts, now):
    return None if ts is None else max(0, int((now - ts) // 60))


def _tmux():
    return shutil.which("tmux")


def okno():
    """Beží okno centrály? → {stav: bezi | nebezi | nezname, dovod}. Nikdy výnimka, príkaz bez shellu a s časovým limitom."""
    name = _cfg("centrala.tmux_session")
    if not name:
        return {"stav": "nezname", "dovod": Tx("nastavenie centrala.tmux_session je prázdne")}
    if not _SESSION.match(name):
        return {"stav": "nezname", "dovod": Tx("nastavenie centrala.tmux_session má nepovolený tvar")}
    prog = _tmux()
    if not prog:
        return {"stav": "nezname", "dovod": Tx("program tmux na tomto počítači nie je")}
    try:
        rc = subprocess.run([prog, "has-session", "-t", "=" + name], capture_output=True, timeout=5, stdin=subprocess.DEVNULL).returncode
    except (OSError, subprocess.SubprocessError) as e:
        return {"stav": "nezname", "dovod": Tx("kontrola okna zlyhala: ") + type(e).__name__}
    return {"stav": "bezi", "okno": name} if rc == 0 else {"stav": "nebezi", "okno": name, "dovod": Tx("okno s týmto názvom neexistuje")}


def _znamenia(conn, now):
    """Čakajúce znamenia pre obrazovku: bez kľúča nastavenia (obsahuje adresu) – len odtlačok `id`, ktorým sa znamenie dá zrušiť."""
    return [{"id": z["id"], "druh": z["druh"], "nazov": z["nazov"], "ts": z["ts"], "vek_min": _vek(z["ts"], now), "upozornene": z["upozornene"],
             "co": podklad_spravca.co_caka(conn, z)} for z in centrala_znamenia.cakajuce(conn)]


def _navrhy(conn, now):
    from src.modules import auto_odpoved
    rows = conn.execute("SELECT typ, kanal, vytvorene FROM auto_navrhy WHERE stav='novy' ORDER BY vytvorene DESC LIMIT 20").fetchall()
    zoz = [{"typ": _cisty(r["typ"], 20), "kanal": _cisty(r["kanal"], 20), "stav": "novy", "ts": _epoch(r["vytvorene"])} for r in rows]
    for z in zoz:
        z["vek_min"] = _vek(z["ts"], now)
        z["plati"] = z["ts"] is not None and now - z["ts"] <= auto_odpoved.TTL_SEC
    return {"pocet": conn.execute("SELECT COUNT(*) FROM auto_navrhy WHERE stav='novy'").fetchone()[0], "zoznam": zoz,
            "platnost_min": auto_odpoved.TTL_SEC // 60}


def _posledna_odpoved(conn, now):
    r = conn.execute("SELECT ts, target, detail FROM audit_log WHERE action='auto_reply' AND actor IN " + case_auto._IN_ACTORS + " ORDER BY id DESC LIMIT 1", case_auto.ACTORS).fetchone()
    if not r:
        return None
    kanal = (str(r["detail"] or "").split() or [""])[0]
    return {"ts": r["ts"], "vek_min": _vek(r["ts"], now), "kanal": kanal if kanal in KANALY else Tx("iný"), "pripad": case_auto.short(r["target"])}


def _pole(detail, kluc):
    m = re.search(r"(?:^| )" + kluc + r"=(\S+)", str(detail or ""))
    return _cisty(m.group(1), 40) if m else ""


def _zamietnutia_poistky(conn):
    rows = conn.execute("SELECT ts, actor, detail FROM audit_log WHERE action='comm_deny' ORDER BY id DESC LIMIT ?", (N_ZAMIETNUTI,)).fetchall()
    return [{"ts": r["ts"], "akter": _cisty(r["actor"], 30), "akcia": _pole(r["detail"], "akcia"), "kanal": _pole(r["detail"], "kanal"),
             "dovod": _cisty(str(r["detail"] or "").partition(" dovod=")[2])} for r in rows]


def _udalosti(conn):
    rows = conn.execute("SELECT ts, actor, action, target, ok FROM audit_log WHERE action IN (%s) OR actor IN ('claude','claude-auto','sluzba-auto') "
                        "ORDER BY id DESC LIMIT ?" % ",".join("?" * (len(AUDIT_PRIPAD) + 1)), (*AUDIT_PRIPAD, "comm_deny", N_LOG)).fetchall()
    return [{"ts": r["ts"], "zdroj": Tx("služba"), "druh": _cisty(r["action"], 40), "akter": _cisty(r["actor"], 30), "ok": bool(r["ok"]),
             "pripad": case_auto.short(r["target"]) if r["action"] in AUDIT_PRIPAD else ""} for r in rows]


def povolenia():
    """Prehľad súboru povolení projektu centrály: počty podľa nástroja + pokrytie zápisových akcií služby presnými pravidlami."""
    path = _cfg("centrala.permissions_file")
    if not path:
        return {"nastavene": False, "dovod": Tx("nastavenie centrala.permissions_file je prázdne")}
    try:
        with open(path, encoding="utf-8") as f:
            perm = (json.load(f) or {}).get("permissions") or {}
    except (OSError, ValueError) as e:
        return {"nastavene": False, "dovod": Tx("súbor povolení sa nedá prečítať: ") + type(e).__name__}
    from src.ai import orchestrator
    allow = [str(x) for x in (perm.get("allow") or [])]
    nastroje, presne, ina_cesta = {}, set(), 0
    for rule in allow:
        nastroj = _cisty(rule.split("(", 1)[0], 60)
        nastroje[nastroj] = nastroje.get(nastroj, 0) + 1
        m = _PRAVIDLO.match(rule)
        if m and m.group(1) == SCRIPT:
            presne.add((m.group(3) or m.group(4), m.group(2) or ""))
        elif m:
            ina_cesta += 1
    zapisove = sorted(k for k, v in orchestrator.ALLOWED_ACTIONS.items() if v.get("kind") == "write")
    def riadok(a):
        return {"akcia": a, "claude": (a, "claude") in presne, "claude_auto": (a, "claude-auto") in presne, "bez_aktera": (a, "") in presne}
    tab = [riadok(a) for a in zapisove + ["confirm"]]
    return {"nastavene": True, "pocty": {k: len(perm.get(k) or []) for k in ("allow", "deny", "ask")},
            "nastroje": sorted(nastroje.items(), key=lambda kv: -kv[1])[:12], "presne_pravidla": len(presne), "pravidla_inej_cesty": ina_cesta,
            "zapisovych_akcii": len(zapisove), "tabulka": tab,
            "bez_povolenia": [t["akcia"] for t in tab if not (t["claude"] or t["claude_auto"] or t["bez_aktera"])],
            "mimo_zapisovych": sorted({a for a, _ in presne} - set(zapisove) - {"confirm"})}


def zamietnutia_centraly(n=N_ZAMIETNUTI):
    """Posledné zamietnutia Claude Code (JSON riadky, číta sa len koniec súboru). Z príkazu len akcia a aktér – nikdy jeho text."""
    path = _cfg("centrala.denied_log")
    if not path:
        return {"nastavene": False, "dovod": Tx("nastavenie centrala.denied_log je prázdne")}
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()[(1 if size > TAIL_BYTES else 0):]
    except OSError as e:
        return {"nastavene": False, "dovod": Tx("súbor zamietnutí sa nedá prečítať: ") + type(e).__name__}
    out = []
    for line in reversed(lines):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        m = _PRIKAZ.search(str(d.get("tool_input") or ""))
        out.append({"ts": _epoch(d.get("ts")), "nastroj": _cisty(d.get("tool_name"), 60), "rezim": _cisty(d.get("permission_mode"), 20),
                    "dovod": _cisty(d.get("reason"), 120) or Tx("bez udania dôvodu"),
                    "akcia": (m.group(2) or m.group(3)) if m else "", "akter": (m.group(1) or Tx("bez aktéra")) if m else ""})
        if len(out) >= n:
            break
    return {"nastavene": True, "zoznam": out}


def dokumentacia():
    path = _cfg("centrala.docs_dir")
    if not path:
        return {"nastavene": False, "dovod": Tx("nastavenie centrala.docs_dir je prázdne")}
    try:
        subory = [(e.name, int(e.stat().st_mtime)) for e in os.scandir(path) if e.is_file() and not e.name.startswith(".")]
    except OSError as e:
        return {"nastavene": False, "dovod": Tx("priečinok dokumentácie sa nedá prečítať: ") + type(e).__name__}
    return {"nastavene": True, "zoznam": [{"nazov": _cisty(n, 120), "zmenene": t} for n, t in sorted(subory, key=lambda x: -x[1])[:100]]}


def _bezpecne(fn, *a):
    """Časť prehľadu nesmie zhodiť celú odpoveď – chyba sa vráti ako text (obrazovka ju ukáže), nie ako prázdna hodnota."""
    try:
        return fn(*a)
    except Exception as e:   # noqa: BLE001 – zámerne každá chyba čítania, dôvod ide na obrazovku
        return {"chyba": type(e).__name__}


def prehlad():
    now = int(time.time())
    lim, lim_dovod = centrala_znamenia.upozornit_min()
    conn = db.get_conn()
    try:
        stav = {"okno": okno(), "upozornit_min": lim, "upozornit_dovod": lim_dovod, "znamenia": _bezpecne(_znamenia, conn, now), "navrhy": _bezpecne(_navrhy, conn, now),
                "posledna_odpoved": _bezpecne(_posledna_odpoved, conn, now), "zamietnutia_poistky": _bezpecne(_zamietnutia_poistky, conn)}
        auto = _bezpecne(auto_rezim.prehlad, conn)   # krok 3: kto odosiela automatické odpovede + posledné odoslania služby
        zapis = _bezpecne(auto_zapis.prehlad, conn)  # krok S2: kto zapisuje na žiadosť osoby + posledné zápisy služby
        instalacia = _bezpecne(centrala_instalacia.prehlad, conn)   # krok S1: má inštalácia centrálu + kto robí čo
        preskumat = _bezpecne(preskumat_sluzba.prehlad, conn)       # krok S3: kto vybaví tlačidlo Preskúmať + posledné výsledky služby
        udalosti = _bezpecne(_udalosti, conn)
    finally:
        conn.close()
    ma = centrala_instalacia.ma()
    nema = {"nastavene": False, "dovod": centrala_instalacia.dovod()}
    zam = _bezpecne(zamietnutia_centraly, N_LOG) if ma else dict(nema)
    log = list(udalosti) if isinstance(udalosti, list) else []
    log += [{"ts": z["ts"], "zdroj": Tx("povolenia"), "druh": Tx("zamietnuté povolením"), "akter": z["akter"], "ok": False, "pripad": "",
             "akcia": z["akcia"] or z["nastroj"]} for z in zam.get("zoznam") or []]
    if isinstance(stav["znamenia"], list):
        log += [{"ts": z["ts"], "zdroj": Tx("služba"), "druh": Tx("znamenie čaká (") + z["druh"] + ")", "akter": "", "ok": True, "pripad": z["nazov"]} for z in stav["znamenia"]]
    log.sort(key=lambda r: r["ts"] or 0, reverse=True)
    if zam.get("zoznam"):
        zam = dict(zam, zoznam=zam["zoznam"][:N_ZAMIETNUTI])
    return {"ok": True, "cas": now, "nastavena": any(_cfg(k) for k in KEYS), "chyba_nastavenia": [k for k in KEYS if not _cfg(k)],
            "popis": [Tx(p) for p in (POPIS if ma else centrala_instalacia.POPIS_BEZ)], "instalacia": instalacia, "stav": stav, "auto": auto, "zapis": zapis, "preskumat": preskumat,
            "povolenia": _bezpecne(povolenia) if ma else dict(nema), "zamietnutia_centraly": zam, "log": log[:N_LOG],
            "dokumentacia": _bezpecne(dokumentacia) if ma else dict(nema)}
