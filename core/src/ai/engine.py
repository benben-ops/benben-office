"""AI engine — wrapper okolo programu Claude (`<cesta>/claude -p`, staršie inštalácie `npx @anthropic-ai/claude-code -p`).

V6 F5: prompt ide VÝHRADNE cez stdin (`claude -p` bez argumentu číta stdin) — nikdy do argv,
aby sa text e-mailov neobjavil v `/proc/<pid>/cmdline` / `ps`. Základný príkaz je
`settings.ai.engine` (bez predvolenej hodnoty: prázdny = chyba MotorNenastaveny; testy: `python3 tests/fake_engine_argv.py`).

Lokálne, zadarmo cez Max (auth ~/.claude.json). Anti-rekurzia:
  - žiadne MCP servery (--strict-mcp-config + prázdny config)
  - CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 (subprocess nenačíta projektové CLAUDE.md)
Žiadne Google. Spôsob platby (19. 11. 2026, src/modules/ai_motor_platba.py): predvolene prihlásenie účtom – premenná kľúča API sa
podprocesu výslovne NEodovzdá; v polohe „kľúč API“ dostane kľúč len tento podproces cez prostredie (nikdy cez argv). Nepoužiteľný
kľúč = chyba, žiadne tiché prepnutie na prihlásenie.

BEZPEČNOSŤ (secure-by-default — overené Test 1-4):
  claude-code -p v -p režime AUTO-spúšťa nástroje bez schválenia. E-maily a prílohy sú
  UNTRUSTED — prompt-injection by mohla cez Bash mazať/exfiltrovať. Preto:
  - text-only volania (triage/draft/event/briefing/prípad bez príloh) → ŽIADNE nástroje,
  - analýza príloh (allow_read=True) → LEN Read (vision/dokumenty), Bash/Write/Edit/Web zakázané.
  --disallowedTools je reálna hranica (tool sa odstráni zo session), nie spoliehanie na úsudok modelu.
  Vlna 2b (1. 12. 2026): ohrada bwrap pre každý nástroj na súbory (Read/Grep/Glob) a skrytý celý domov okrem toho, čo program
  potrebuje (_jail_prefix); kde program pozná `--tools`, dostane aj zoznam povolených nástrojov (_vie_tools).
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

from src.modules import ai_motor_platba, vysledky_ai
from src.i18n import Tx, Tx_

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EMPTY_MCP = os.path.join(BASE_DIR, "config", "empty-mcp.json")
SECRETS_DIR = os.path.join(BASE_DIR, "config", "secrets")
DATA_DIR = os.path.join(BASE_DIR, "data")

# Nástroje, ktoré sa NIKDY nemajú dať do dosahu untrusted obsahu.
_DENY_ALL = ["Bash", "Read", "Write", "Edit", "Glob", "Grep",
             "WebFetch", "WebSearch", "Task", "NotebookEdit", "TodoWrite"]
_DENY_EXCEPT_READ = [t for t in _DENY_ALL if t != "Read"]
# Nástroje, ktoré sa NIKDY nepovolia nad untrusted obsahom (e-mail), ani keď ich niekto pridá do `tools`.
_NEVER_UNTRUSTED = ["Bash", "Write", "Edit", "Task", "NotebookEdit", "TodoWrite"]

# bwrap (bubblewrap) — sandbox pre subprocess keď je povolený ktorýkoľvek nástroj na súbory (_SUBOROVE).
# DÔVOD: `cwd` nástroje NEjailuje — claude-code -p prečíta ľubovoľnú absolútnu cestu (overené).
# Untrusted e-mail + prompt-injection by cez Read/Grep exfiltroval config/secrets (App Passwords
# všetkých účtov) a data/emailtasks.db (pošta všetkých userov), ale aj kľúče SSH, kanál Telegram, pamäť
# a iné projekty v domove. Čo ohrada skryje a čo nechá: _jail_prefix.
_BWRAP = shutil.which("bwrap")
# Vlna 2b (1. 12. 2026, nález S2): nástroje na súbory – ohrada platí pre každý z nich, bez ohrady sa odoberú všetky.
_SUBOROVE = ("Read", "Grep", "Glob")
# HARDCODED (mená podľa programu Claude Code, nie podľa tohto stroja): čo z priečinka nastavení programu (~/.claude alebo
# CLAUDE_CONFIG_DIR) ostáva v ohrade viditeľné, lebo to program potrebuje na prihlásenie a beh. Všetko ostatné v ňom sa skryje
# (priečinky = prázdne a zapisovateľné ako po čerstvej inštalácii, súbory = prázdne). Ďalšie cesty: nastavenie ai.ohrada_ponechat.
_CLAUDE_SUBORY = (".credentials.json", ".claude.json", "settings.json", "settings.local.json",
                  "policy-limits.json", "policy-limits.json.signature.json", "policy-limits.json.stamp.json",
                  "remote-settings.json", "remote-settings.json.synced-at", ".last-cleanup", ".last-update-result.json")
_CLAUDE_PRIECINKY = ("hooks", "plugins")     # háky z nastavení účtu (chýbajúci skript háku by volanie zablokoval) a nainštalované doplnky
_CLAUDE_SKRY_V = (os.path.join("plugins", "data"),)   # HARDCODED: uložené údaje doplnkov
_DOMOV_SUBORY = (".claude.json",)            # HARDCODED: stav a prihlásenie programu priamo v domove

# 22. 11. 2026 (plán nastavení inštalátora, rozhodnutie 5): chýbajúci príkaz motora NEMÁ tichú náhradu. Predtým sa potichu skúsilo
# `npx --yes @anthropic-ai/claude-code -p`; na stroji bez npx to skončilo nezrozumiteľnou chybou. Teraz je to hneď jasná chyba.
BEZ_MOTORA = (Tx_("AI motor nie je nastavený – v config/settings.json chýba príkaz ai.engine "
              "(celá cesta k programu Claude a -p; inštalátor ho zapisuje sám, keď program na počítači nájde)"))


class MotorNenastaveny(FileNotFoundError):
    """Príkaz AI motora v nastaveniach chýba. Druh chyby ako pri chýbajúcom programe – miesta, ktoré už hovoria „AI motor nie je
    na tomto počítači nainštalovaný“, platia aj preň."""


def _engine_cmd(settings):
    """Rozloží settings.ai.engine (shlex) na základný argv. Prompt sa sem NIKDY nepridáva. `-p` BEZ promptu → claude číta prompt zo stdin.
    - prázdny alebo chýbajúci príkaz → MotorNenastaveny (žiadna tichá náhrada),
    - `npx` bez `--yes` → doplní `--yes` (správanie V5),
    - relatívne cesty existujúcich súborov (napr. tests/mock_engine.py) → absolútne voči BASE_DIR
      (cwd subprocessu môže byť adresár príloh),
    - prvý token = .py bez exec bitu → spustí sa cez aktuálny interpreter."""
    spec = str((settings.get("ai") or {}).get("engine") or "").strip()
    toks = shlex.split(spec) if spec else []
    if not toks or not toks[0]:
        raise MotorNenastaveny(Tx(BEZ_MOTORA))
    if toks[0] == "npx":
        if "--yes" not in toks:
            toks.insert(1, "--yes")
        return toks
    for i, t in enumerate(toks):
        if t.startswith("-") or os.path.isabs(t):
            continue
        cand = os.path.join(BASE_DIR, t)
        if os.path.isfile(cand):
            toks[i] = cand
    if toks[0].endswith(".py") and os.path.isfile(toks[0]) and not os.access(toks[0], os.X_OK):
        toks.insert(0, sys.executable)
    return toks


_VIE_TOOLS = {}   # (skutočná cesta programu, čas zmeny, veľkosť) → pozná prepínač --tools


def _vie_tools(toks):
    """Nález N8 (vlna 2b): pozná nainštalovaný program motora prepínač `--tools` (zoznam POVOLENÝCH vstavaných nástrojov)?
    Zisťuje sa čítaním súboru programu – hľadá sa text jeho vlastnej nápovede, program sa NEspúšťa. Výsledok sa pamätá, kým sa súbor
    nezmení. Neznámy tvar príkazu (npx, názov bez cesty, náhradný motor v testoch) = nepozná → prepínač sa nepridá."""
    try:
        cesta = os.path.realpath(toks[0])
        if not (os.path.isabs(toks[0]) and os.path.isfile(cesta)):
            return False
        st = os.stat(cesta)
        kluc = (cesta, st.st_mtime_ns, st.st_size)
        if kluc not in _VIE_TOOLS:
            hladane, najdene, zvysok = b"--tools <tools...>", False, b""   # HARDCODED: text nápovede programu Claude Code
            with open(cesta, "rb") as f:
                while not najdene:
                    kus = f.read(4 << 20)
                    if not kus:
                        break
                    najdene = hladane in zvysok + kus
                    zvysok = kus[-len(hladane):]
            _VIE_TOOLS.clear()
            _VIE_TOOLS[kluc] = najdene
        return _VIE_TOOLS[kluc]
    except OSError:
        return False


def _pod(cesta, koren):
    """cesta leží v strome koren (alebo je to on sám)."""
    return cesta == koren or cesta.startswith(koren.rstrip(os.sep) + os.sep)


def _prazdny():
    """Prázdny súbor, ktorým sa v ohrade prekrývajú skryté súbory (čítajú sa ako prázdne, zápis zlyhá). Vzniká pri prvej potrebe
    v data/; ak sa vytvoriť nedá, poslúži /dev/null (skrytý súbor sa potom nedá ani otvoriť)."""
    cesta = os.path.join(DATA_DIR, ".ohrada-prazdny")
    try:
        if not os.path.isfile(cesta) or os.path.getsize(cesta):
            os.makedirs(DATA_DIR, exist_ok=True)
            open(cesta, "wb").close()
        return cesta
    except OSError:
        return os.devnull


def _skry(args, cesta):
    """Jedna položka zmizne: priečinok = prázdny tmpfs (zapisovateľný, po skončení zahodený), súbor = prázdny len na čítanie.
    Odkazy a zvláštne súbory sa nechávajú – cez odkaz sa pripojiť nedá a jeho cieľ sa skrýva na vlastnom mieste."""
    if os.path.islink(cesta):
        return
    if os.path.isdir(cesta):
        args += ["--tmpfs", cesta]
    elif os.path.isfile(cesta):
        args += ["--ro-bind", _prazdny(), cesta]


def _skry_obsah(args, priecinok, nechaj=()):
    """Skryje všetko priamo v priečinku okrem mien z `nechaj`. Priečinok sám ostáva skutočný (dá sa v ňom zapisovať a premenovať)."""
    try:
        mena = sorted(os.listdir(priecinok))
    except OSError:
        return
    for m in mena:
        if m not in nechaj:
            _skry(args, os.path.join(priecinok, m))


def _skry_strom(args, koren, nechaj):
    """Skryje obsah `koren` okrem ciest z `nechaj`; do priečinkov, ktoré k nim vedú, zostúpi a skryje v nich to isté."""
    try:
        mena = sorted(os.listdir(koren))
    except OSError:
        return
    for m in mena:
        p = os.path.join(koren, m)
        if p in nechaj:
            continue
        if not os.path.islink(p) and os.path.isdir(p) and any(_pod(k, p) for k in nechaj):
            _skry_strom(args, p, nechaj)
        else:
            _skry(args, p)


def _jail_prefix(cwd, toks=(), settings=None):
    """bwrap wrapper (vlna 2b, 1. 12. 2026): pred AI podprocesom skry domov a projekt, vráť len to, čo motor potrebuje.
    Skryté: celý domovský priečinok (kľúče SSH, iné projekty, pamäť, nastavenia iných programov) okrem súboru stavu programu
    Claude a jeho priečinka nastavení; v priečinku nastavení všetko okrem _CLAUDE_SUBORY a _CLAUDE_PRIECINKY (teda aj kanál
    Telegram, prepisy rozhovorov, pamäť projektov, uložené údaje doplnkov); celý obsah projektu vrátane config/secrets a data/.
    Vrátené LEN NA ČÍTANIE: prázdne nastavenie MCP, pracovný priečinok príloh (cwd), program motora, cesty z nastavenia
    ai.ohrada_ponechat. Domov a priečinok nastavení ostávajú skutočné priečinky (program v nich prepisuje prihlásenie premenovaním
    súboru – cez pripojený súbor by to nešlo). Zvyšok FS (/usr, /etc, /tmp…) ostáva ako doteraz."""
    real = os.path.realpath
    domov, zaklad, pracovny = real(os.path.expanduser("~")), real(BASE_DIR), real(cwd)
    nast = real(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(domov, ".claude"))
    chranene = [domov, zaklad, nast, real(DATA_DIR), real(SECRETS_DIR)]

    def vratit(p):
        """Späť sa nikdy nevracia priečinok, v ktorom leží niečo chránené (vrátil by ho celý)."""
        return os.path.exists(p) and not any(_pod(ch, p) for ch in chranene)

    args = [_BWRAP, "--bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    if os.path.isdir(domov) and domov != os.sep:
        _skry_strom(args, domov, {zaklad, nast} | {os.path.join(domov, m) for m in _DOMOV_SUBORY})
    if os.path.isdir(nast):
        _skry_obsah(args, nast, _CLAUDE_SUBORY + _CLAUDE_PRIECINKY)
        for m in _CLAUDE_SKRY_V:
            _skry(args, os.path.join(nast, m))
    _skry_obsah(args, zaklad)
    for p in (SECRETS_DIR, DATA_DIR):               # ak ležia mimo projektu (iné rozloženie); v projekte ich už kryje riadok vyššie
        if os.path.isdir(p) and not _pod(real(p), zaklad):
            args += ["--tmpfs", p]

    spat = []                                        # cesty vrátené len na čítanie
    if os.path.isfile(EMPTY_MCP):
        spat.append(real(EMPTY_MCP))
    if pracovny != zaklad and vratit(pracovny):
        spat.append(pracovny)                        # adresár príloh bol zamaskovaný → vráť ho (RO)
    # program motora: súbor aj cieľ odkazu; ak je to bezpečné, celý ich priečinok (program vedľa seba máva knižnice)
    programy = [t for t in toks if os.path.isabs(t)]
    if toks and not os.path.isabs(toks[0]) and shutil.which(toks[0]):
        programy.append(shutil.which(toks[0]))
    uzol = shutil.which("node")                      # motor cez npx alebo skript pre node, keď je node nainštalovaný v domove
    if uzol and _pod(real(uzol), domov):
        spat.append(os.path.dirname(os.path.dirname(real(uzol))))
    for t in programy:
        for q in {t, real(t)}:
            if os.path.exists(q) and any(_pod(q, ch) for ch in chranene):
                spat.append(os.path.dirname(q) if vratit(os.path.dirname(q)) else q)
    for t in ((settings or {}).get("ai") or {}).get("ohrada_ponechat") or []:
        spat.append(real(os.path.expanduser(str(t))))
    for p in dict.fromkeys(spat):
        if vratit(p):
            args += ["--ro-bind", p, p]
    if toks and os.path.basename(toks[0]) == "npx":  # HARDCODED: vyrovnávacia pamäť npx – musí byť zapisovateľná
        npm = os.path.join(domov, ".npm")
        if os.path.isdir(npm):
            args += ["--bind", npm, npm]
    return args + ["--chdir", cwd]


def run_claude(prompt, settings, *, allow_read=False, read_dir=None, tools=None, model=None, ucel=None, user_id=None):
    """Jediné miesto volania AI motora. Výsledky krok 1 (19. 11. 2026): každé volanie zapíše po skončení jeden riadok počítadla
    (src/modules/vysledky_ai.py – čas, účel, model, trvanie, výsledok, vlastník, spôsob platby; NIKDY text dopytu ani odpovede).
    ucel: jedno slovo zo zoznamu vysledky_ai.UCELY (neznáme = „ine“); user_id: komu volanie patrí (None = podľa vysledky_ai.vlastnik,
    inak bez vlastníka). Zápis počítadla volanie nikdy nezhodí ani nezmení jeho výsledok. Ostatné parametre: _spusti."""
    try:
        m = model or settings["ai"]["model"]
    except Exception:   # noqa: BLE001 – chybné nastavenia ohlási až samotné spustenie nižšie
        m = model
    z = vysledky_ai.zaciatok(ucel, user_id, m, prompt)
    try:
        out = _spusti(prompt, settings, z, allow_read=allow_read, read_dir=read_dir, tools=tools, model=model)
    except BaseException as e:
        vysledky_ai.koniec(z, chyba=e)
        raise
    vysledky_ai.koniec(z, vystup=out)
    return out


def _spusti(prompt, settings, z, *, allow_read=False, read_dir=None, tools=None, model=None):
    """Spustí jeden one-shot claude-code -p; prompt ide cez stdin (F5). Vracia stdout (text). `z` = záznam počítadla (len čísla).
    allow_read=False (default) → 0 nástrojov. allow_read=True → LEN Read (pre analýzu príloh).
    tools: voliteľný zoznam povolených nástrojov (per-message chat). Vždy sa prefiltruje na
           platné názvy a NIKDY nepovolí _NEVER_UNTRUSTED (Bash/Write/Edit/...). Má prednosť pred allow_read.
    read_dir: ak je zadaný (a existuje) a Read je povolený, pracovný adresár sa nastaví naň
              (adresár príloh jedného e-mailu).
    model: voliteľný model len pre toto volanie (Komunikácia v2 krok 1, 16. 11. 2026 — model osoby pri automatickej odpovedi);
           None (default) = settings.ai.model ako doteraz.
    BEZPEČNOSŤ súborov: `cwd` sám nástroje NEjailuje (claude-code číta absolútne cesty). Preto keď je povolený
    ktorýkoľvek z Read/Grep/Glob, subprocess beží v bwrap jaile (viď _jail_prefix), ktorý skryje domov, secrets a DB.
    FAIL-CLOSED: ak bwrap na stroji chýba, Read, Grep ani Glob sa NEPOVOLIA (radšej bez funkcie než bez sandboxu)."""
    # ── rozhodni povolené nástroje ──
    if tools is not None:
        allowed = [t for t in tools if t in _DENY_ALL and t not in _NEVER_UNTRUSTED]
    elif allow_read:
        allowed = ["Read"]
    else:
        allowed = []
    v_ohrade = any(t in _SUBOROVE for t in allowed)
    if v_ohrade and not _BWRAP:
        allowed = [t for t in allowed if t not in _SUBOROVE]   # fail-closed: bez sandboxu žiadny nástroj na súbory
        v_ohrade = False
    disallowed = [t for t in _DENY_ALL if t not in allowed]
    z["nastroje"] = len(allowed)

    # F5: prompt NIE JE v argv (ide cez stdin nižšie) — argv ostáva bez obsahu e-mailov.
    toks = _engine_cmd(settings)
    cmd = toks + [
        "--model", model or settings["ai"]["model"],
        "--strict-mcp-config", "--mcp-config", EMPTY_MCP,
    ]
    # N8: zoznam POVOLENÝCH nástrojov (nový alebo premenovaný nástroj programu sa tak nedostane do volania sám), ak ho program pozná;
    # zoznam zakázaných nižšie ostáva ako druhá vrstva. Vypnutie bez zásahu do kódu: nastavenie ai.nastroje_zoznam = false.
    if settings["ai"].get("nastroje_zoznam", True) and _vie_tools(toks):
        cmd += ["--tools", ",".join(allowed)]
    if allowed:
        cmd += ["--allowedTools", " ".join(allowed)]
    cmd += ["--disallowedTools", " ".join(disallowed)]

    cwd = BASE_DIR
    if "Read" in allowed and read_dir and os.path.isdir(read_dir):
        cwd = os.path.realpath(read_dir)   # pracovný adresár = prílohy daného e-mailu

    if v_ohrade:
        cmd = _jail_prefix(cwd, toks, settings) + cmd   # sandbox: skry domov, secrets + DB pred untrusted obsahom

    z["druh"] = "platba"                          # počítadlo: chyba z nasledujúceho riadku = nepoužiteľný spôsob platby
    env, z["platba"], kluc = ai_motor_platba.prostredie()   # spôsob platby: kľúč API len v prostredí tohto podprocesu; nepoužiteľný → výnimka, motor sa nespustí
    z["druh"] = None
    env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] = "1"
    r = subprocess.run(
        cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
        timeout=settings["ai"]["timeout_sec"],
        cwd=cwd, env=env,
    )
    if r.returncode != 0:
        z["druh"] = "navratovy_kod"
        err = ai_motor_platba.skry((r.stderr or r.stdout or "").strip(), kluc)[:300]
        raise RuntimeError(Tx("claude-code zlyhal (rc={r.returncode}): {err}", err=err, **{"r.returncode": r.returncode}))
    return ai_motor_platba.skry((r.stdout or "").strip(), kluc)


def extract_json(text):
    """Vytiahne JSON (objekt/pole) z výstupu modelu — toleruje ```json fences a okolitý text."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t).strip()
    try:
        return json.loads(t)
    except Exception:
        pass
    # nájdi prvý array alebo objekt
    for opener, closer in (("[", "]"), ("{", "}")):
        i, j = t.find(opener), t.rfind(closer)
        if 0 <= i < j:
            try:
                return json.loads(t[i:j + 1])
            except Exception:
                continue
    raise ValueError(Tx("Nepodarilo sa naparsovať JSON z výstupu: {text[:200]}", **{"text[:200]": text[:200]}))
