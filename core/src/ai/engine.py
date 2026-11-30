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

# bwrap (bubblewrap) — sandbox pre subprocess keď je povolený Read.
# DÔVOD: `cwd` Read NEjailuje — claude-code -p prečíta ľubovoľnú absolútnu cestu (overené).
# Untrusted e-mail + prompt-injection by cez Read exfiltroval config/secrets (App Passwords
# všetkých účtov) a data/emailtasks.db (pošta všetkých userov). bwrap zamaskuje tie dva adresáre
# tmpfs-om pred subprocessom; adresár príloh (cwd) sa re-exposne read-only.
_BWRAP = shutil.which("bwrap")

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


def _jail_prefix(cwd):
    """bwrap wrapper: zamaskuj config/secrets a data/ (tmpfs) pred AI subprocessom, okrem cwd
    (adresár príloh) ktorý bol pod data/ → re-exposni read-only. Rovnaké namespace binduje
    zvyšok FS rw, aby npx/auth/hooks fungovali normálne."""
    args = [_BWRAP, "--bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", SECRETS_DIR, "--tmpfs", DATA_DIR, "--chdir", cwd]
    real_cwd = os.path.realpath(cwd)
    if real_cwd.startswith(os.path.realpath(DATA_DIR) + os.sep):
        args += ["--ro-bind", real_cwd, real_cwd]   # adresár príloh bol zamaskovaný tmpfs data/ → vráť ho (RO)
    return args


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
    BEZPEČNOSŤ Read: `cwd` sám Read NEjailuje (claude-code číta absolútne cesty). Preto keď je
    Read povolený, subprocess beží v bwrap jaile (viď _jail_prefix) ktorý skryje secrets a DB.
    FAIL-CLOSED: ak bwrap na stroji chýba, Read sa NEPOVOLÍ (radšej bez funkcie než bez sandboxu)."""
    # ── rozhodni povolené nástroje ──
    if tools is not None:
        allowed = [t for t in tools if t in _DENY_ALL and t not in _NEVER_UNTRUSTED]
    elif allow_read:
        allowed = ["Read"]
    else:
        allowed = []
    if "Read" in allowed and not _BWRAP:
        allowed = [t for t in allowed if t != "Read"]   # fail-closed: bez sandboxu žiadny Read
    disallowed = [t for t in _DENY_ALL if t not in allowed]
    z["nastroje"] = len(allowed)

    # F5: prompt NIE JE v argv (ide cez stdin nižšie) — argv ostáva bez obsahu e-mailov.
    cmd = _engine_cmd(settings) + [
        "--model", model or settings["ai"]["model"],
        "--strict-mcp-config", "--mcp-config", EMPTY_MCP,
    ]
    if allowed:
        cmd += ["--allowedTools", " ".join(allowed)]
    cmd += ["--disallowedTools", " ".join(disallowed)]

    cwd = BASE_DIR
    if "Read" in allowed and read_dir and os.path.isdir(read_dir):
        cwd = os.path.realpath(read_dir)   # pracovný adresár = prílohy daného e-mailu

    if "Read" in allowed:
        cmd = _jail_prefix(cwd) + cmd   # sandbox: skry secrets + DB pred untrusted obsahom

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
