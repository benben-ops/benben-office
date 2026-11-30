#!/usr/bin/env bash
# zapni-centralu.sh – sprievodca zapnutím centrály pre správcu inštalácie. Bez správcovských práv; kľúč robota nečíta zo vstupu
# a nevypisuje. Program claude spúšťa jediná voľba --nainstaluj-doplnok (príkaz na inštaláciu doplnku, nie relácia), a len keď centrála nebeží.
# Použitie:
#   zapni-centralu.sh                     sprievodca: 6 krokov, pri každom kontrola stavu (len čítanie) a čo má správca spraviť
#   zapni-centralu.sh --bez-cakania       to isté bez zastavovania medzi krokmi (prehľad stavu)
#   zapni-centralu.sh --priprav           vytvorí zo šablón (existujúce NIKDY neprepíše): controller/CLAUDE.md,
#                                         controller/.claude/settings.local.json a ~/.config/systemd/user/benben-office-controller.service
#   zapni-centralu.sh --dopln-instrukcie  doplní v controller/CLAUDE.md miesta {{…}} (so zálohou súboru; iný text nemení). Hodnoty berie
#                                         z premenných CENTRALA_NAZOV, CENTRALA_OSLOVENIE, CENTRALA_JAZYK (jeden riadok: písmená, číslice,
#                                         medzera a znaky . , - ' & + / ( )); tie isté premenné použije aj --priprav pri novom súbore
#   zapni-centralu.sh --nainstaluj-doplnok  nainštaluje doplnok Telegram pre projekt centrály (bez otázok; len pri vypnutej centrále)
#   zapni-centralu.sh --nastav-okno NÁZOV zapíše do core/config/local-defaults.json, že inštalácia centrálu má (so zálohou súboru)
#   zapni-centralu.sh --zapni-sluzbu      skontroluje predpoklady a zapne user službu centrály (spustí ju teraz aj po štarte účtu)
# Zmeny robia len voľby --priprav, --dopln-instrukcie, --nainstaluj-doplnok, --nastav-okno a --zapni-sluzbu, a len v priečinku inštalácie,
# v ~/.config/systemd/user a (inštalácia doplnku) v priečinku nastavení programu Claude.
set -u
export PATH="$HOME/.bun/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
DOPLNOK="telegram@claude-plugins-official"          # HARDCODED: označenie úradného doplnku Telegram pre Claude Code
TRHOVISKO="anthropics/claude-plugins-official"      # HARDCODED: úradný zoznam doplnkov výrobcu (pridá sa, len ak ho program ešte nepozná)
LIMIT_DOPLNOK=100                                   # HARDCODED: najviac sekúnd na jeden príkaz inštalácie doplnku
JEDNOTKA="benben-office-controller.service"         # HARDCODED: názov user služby centrály
JADRO_SLUZBA="benben-office-core.service"           # HARDCODED: názov user služby jadra (vytvára install/50-service.sh)
# jazyk výpisov (angličtina krok 8, 24. 11. 2026): OFFICE_LANG (jazyk obrazovky, odovzdá ho služba) → ui.language inštalácie → sk
JAZYK="${OFFICE_LANG:-}"; case "$JAZYK" in sk|en) ;; *) JAZYK=sk ;; esac
t() { if [ "$JAZYK" = en ]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
jazyk_instalacie() {   # ui.language zo súboru nastavení inštalácie; čokoľvek iné (aj chýbajúci súbor) = sk
  python3 - "$1" <<'PY' 2>/dev/null || echo sk
import json, sys
try:
    v = str(json.load(open(sys.argv[1], encoding="utf-8")).get("ui.language") or "").strip().lower()
except (OSError, ValueError, AttributeError):
    v = ""
print(v if v in ("sk", "en") else "sk")
PY
}

TU="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
najdi_koren() {
  local d
  if [ -n "${OFFICE_ROOT:-}" ]; then printf '%s\n' "$OFFICE_ROOT"; return 0; fi
  d="$TU"
  while [ "$d" != "/" ]; do
    if [ -d "$d/core/src" ] && [ -d "$d/controller/skripty" ]; then printf '%s\n' "$d"; return 0; fi
    d="$(dirname "$d")"
  done
  return 1
}
KOREN="$(najdi_koren)" || { echo "$(t "CHYBA: priečinok inštalácie sa nenašiel (nad $TU nie je priečinok s core/src a controller/skripty). Nastav premennú OFFICE_ROOT." "ERROR: the installation folder was not found (there is no folder with core/src and controller/skripty above $TU). Set the variable OFFICE_ROOT.")"; exit 2; }
CTRL="$KOREN/controller"; JADRO_CFG="$KOREN/core/config/local-defaults.json"
JAZYK_INST="$(jazyk_instalacie "$JADRO_CFG")"   # jazyk inštalácie: podľa neho sa vyberá šablóna inštrukcií centrály
case "${OFFICE_LANG:-}" in sk|en) ;; *) JAZYK="$JAZYK_INST" ;; esac
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
TG_DIR="${TELEGRAM_STATE_DIR:-$CLAUDE_DIR/channels/telegram}"; TG_KLUC="$TG_DIR/.env"
UNIT_DIR="$HOME/.config/systemd/user"; UNIT="$UNIT_DIR/$JEDNOTKA"
command -v python3 >/dev/null 2>&1 || { echo "$(t "CHYBA: chýba python3" "ERROR: python3 is missing")"; exit 2; }

kluc() {   # hodnota textového kľúča zo súboru JSON, inak prázdne
  python3 - "$1" "$2" <<'PY' 2>/dev/null
import json, sys
try:
    v = json.load(open(sys.argv[1], encoding="utf-8")).get(sys.argv[2])
except (OSError, ValueError):
    v = None
print(v.strip() if isinstance(v, str) else "")
PY
}
doplnok_stav() {   # zapnutie doplnku v súbore nastavení Claude Code: true | false | nenastavene (číta sa len tento jeden údaj)
  python3 - "$1" "$DOPLNOK" <<'PY' 2>/dev/null
import json, sys
try:
    v = (json.load(open(sys.argv[1], encoding="utf-8")).get("enabledPlugins") or {}).get(sys.argv[2])
except (OSError, ValueError):
    v = None
print("true" if v is True else "false" if v is False else "nenastavene")
PY
}

priprav() {
  mkdir -p "$CTRL/.claude" "$CTRL/logs" "$CTRL/handoffs" "$UNIT_DIR"
  chmod 700 "$CTRL/.claude" "$CTRL/handoffs"
  SABLONA="$TU/CLAUDE.md.sablona"
  [ "$JAZYK_INST" = en ] && [ -f "$TU/CLAUDE.md.en.sablona" ] && SABLONA="$TU/CLAUDE.md.en.sablona"   # anglická inštalácia: anglické inštrukcie
  if [ -e "$CTRL/CLAUDE.md" ]; then echo "$(t "controller/CLAUDE.md existuje – ponechané" "controller/CLAUDE.md exists – kept")"
  else
    python3 - "$SABLONA" "$CTRL/CLAUDE.md" "$KOREN" <<'PY'
import sys
t = open(sys.argv[1], encoding="utf-8").read().replace("{{INSTALL_DIR}}", sys.argv[3])
open(sys.argv[2], "w", encoding="utf-8").write(t)
PY
    echo "$(t "vytvorené: controller/CLAUDE.md" "created: controller/CLAUDE.md")"
    if [ -n "${CENTRALA_NAZOV:-}${CENTRALA_OSLOVENIE:-}${CENTRALA_JAZYK:-}" ]; then dopln_instrukcie || exit 1; fi
  fi
  if [ -e "$CTRL/.claude/settings.local.json" ]; then echo "$(t "controller/.claude/settings.local.json existuje – ponechané" "controller/.claude/settings.local.json exists – kept")"
  else
    python3 - "$TU/settings.sablona.json" "$CTRL/.claude/settings.local.json" "$KOREN" <<'PY' || { echo "$(t "CHYBA: šablóna nastavení sa nedá spracovať" "ERROR: the settings template cannot be processed")"; exit 1; }
import json, sys
d = json.loads(open(sys.argv[1], encoding="utf-8").read().replace("{{INSTALL_DIR}}", sys.argv[3]))
d = {k: v for k, v in d.items() if not k.startswith("_")}
json.dump(d, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
PY
    chmod 600 "$CTRL/.claude/settings.local.json"
    echo "$(t "vytvorené: controller/.claude/settings.local.json (práva 600)" "created: controller/.claude/settings.local.json (mode 600)")"
  fi
  if [ -e "$UNIT" ]; then echo "$(t "$UNIT existuje – ponechané" "$UNIT exists – kept")"
  else
    SABLONA_SL="$TU/controller.service.sablona"
    [ "$JAZYK_INST" = en ] && [ -f "$TU/controller.service.en.sablona" ] && SABLONA_SL="$TU/controller.service.en.sablona"   # krok 9: anglické komentáre, rovnaká služba
    python3 - "$SABLONA_SL" "$UNIT" "$TU" <<'PY'
import sys
t = open(sys.argv[1], encoding="utf-8").read().replace("{{SETUP_DIR}}", sys.argv[3])
open(sys.argv[2], "w", encoding="utf-8").write(t)
PY
    echo "$(t "vytvorené: $UNIT (služba ešte NIE JE zapnutá)" "created: $UNIT (the service is NOT turned on yet)")"
  fi
  chmod u+x "$TU/start-controller.sh" 2>/dev/null || true
  nevyplnene="$(grep -o '{{[^}]*}}' "$CTRL/CLAUDE.md" 2>/dev/null | sort -u | grep -v '^{{…}}$' || true)"
  if [ -n "$nevyplnene" ]; then
    echo "$(t "V controller/CLAUDE.md ostáva doplniť:" "Still to be filled in in controller/CLAUDE.md:")"; printf '%s\n' "$nevyplnene" | sed 's/^/   /'
    echo "$(t "Doplní to aplikácia (Centrála › Zapnutie centrály) alebo:  CENTRALA_NAZOV=… CENTRALA_OSLOVENIE=… CENTRALA_JAZYK=… $TU/zapni-centralu.sh --dopln-instrukcie" "The application fills it in (Controller › Turning on the Controller), or:  CENTRALA_NAZOV=… CENTRALA_OSLOVENIE=… CENTRALA_JAZYK=… $TU/zapni-centralu.sh --dopln-instrukcie")"
  fi
}

dopln_instrukcie() {   # miesta {{…}} v controller/CLAUDE.md; hodnoty z premenných prostredia; záloha súboru; iný text sa nemení
  [ -f "$CTRL/CLAUDE.md" ] || { echo "$(t "CHYBA: controller/CLAUDE.md neexistuje – najprv zapni-centralu.sh --priprav" "ERROR: controller/CLAUDE.md does not exist – first run zapni-centralu.sh --priprav")"; return 1; }
  python3 - "$CTRL/CLAUDE.md" "$KOREN" "$JAZYK" <<'PY'
import os, re, shutil, sys, time
cesta, koren = sys.argv[1:3]
EN = sys.argv[3:4] == ["en"]           # jazyk výpisu (krok 8); slovenské znenie sa nemení
t = lambda sk, en: en if EN else sk
POLIA = (("NAZOV_INSTALACIE", "CENTRALA_NAZOV", t("názov inštalácie", "installation name"), 80),
         ("OSLOVENIE_SPRAVCU", "CENTRALA_OSLOVENIE", t("oslovenie správcu", "how to address the administrator"), 60),
         ("JAZYK", "CENTRALA_JAZYK", t("jazyk", "language"), 40))
POVOLENE = " .,-–'&+/()"      # okrem písmen a číslic; súbor číta AI ako pokyny, preto len krátky jednoriadkový text
ZNACKA = re.compile(r"\{\{(NAZOV_INSTALACIE|OSLOVENIE_SPRAVCU|JAZYK|INSTALL_DIR|PAMAT)\b[^}\n]*\}\}")
text = open(cesta, encoding="utf-8").read()
hodnoty = {"INSTALL_DIR": koren}
for znacka, premenna, popis, najviac in POLIA:
    h = os.environ.get(premenna, "").strip(" ")
    if not h:
        if "{{" + znacka + "}}" in text:
            sys.exit(t("CHYBA: chýba %s (premenná %s)", "ERROR: %s is missing (variable %s)") % (popis, premenna))
        continue
    if len(h) > najviac or any(not (z.isalnum() or z in POVOLENE) for z in h):
        sys.exit(t("CHYBA: %s – najviac %d znakov, jeden riadok, len písmená, číslice, medzera a znaky . , - ' & + / ( )",
                   "ERROR: %s – at most %d characters, one line, only letters, digits, space and the characters . , - ' & + / ( )") % (popis, najviac))
    hodnoty[znacka] = h
r, out, i = text.split("\n"), [], 0
while i < len(r):                      # tabuľka „Miesta na doplnenie“ zo staršej šablóny: po doplnení už nie je výzvou → preč
    if re.match(r"^## (\d+\. )?Miesta na doplnenie", r[i]):
        i += 1
        while i < len(r) and (not r[i].strip() or r[i].lstrip().startswith("|")):
            i += 1
        while out and not out[-1].strip():
            out.pop()
        if i < len(r):
            out.append("")
        continue
    out.append(r[i]); i += 1
r, out = out, []
for j, l in enumerate(r):              # odsek pamäte: či je časť pamäte zaregistrovaná v programe Claude, sa odtiaľto spoľahlivo zistiť nedá → preč
    if "{{PAMAT" in l:
        if not l.lstrip().startswith("|"):
            k = len(out) - 1
            while k >= 0 and not out[k].strip():
                k -= 1
            dalsi = next((x for x in r[j + 1:] if x.strip()), "")
            if k >= 0 and out[k].startswith("## ") and (not dalsi or dalsi.startswith("## ")):
                del out[k:]            # nadpis odseku, v ktorom nič iné nie je
                while out and not out[-1].strip():
                    out.pop()
        continue
    out.append(l)
novy = "\n".join(out)
novy = re.sub(r"(?m)^> Šablóna z balíka `controller-setup`\..*\n> .*Tento súbor si centrála sama nemení – zmenu robí správca\.$",
              "> Vytvorené z balíka `controller-setup`. Tento súbor si centrála sama nemení – zmenu robí správca.", novy)
for znacka, h in hodnoty.items():
    novy = novy.replace("{{" + znacka + "}}", h)
novy = novy.rstrip("\n") + "\n"
if novy == text:
    print(t("controller/CLAUDE.md: nie je čo doplniť", "controller/CLAUDE.md: nothing to fill in"))
else:
    zaloha = cesta + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(cesta, zaloha); os.chmod(zaloha, 0o600)
    tmp = cesta + ".tmp"
    open(tmp, "w", encoding="utf-8").write(novy)
    shutil.copymode(cesta, tmp); os.replace(tmp, cesta)
    print(t("controller/CLAUDE.md: doplnené (záloha: %s)", "controller/CLAUDE.md: filled in (backup: %s)") % os.path.basename(zaloha))
ostalo = sorted({m.group(0) for m in ZNACKA.finditer(novy)})
if ostalo:
    sys.exit(t("CHYBA: v controller/CLAUDE.md ostalo nevyplnené: ", "ERROR: left unfilled in controller/CLAUDE.md: ") + ", ".join(ostalo))
PY
}

doplnok_je() {   # je doplnok nainštalovaný v tomto účte? (zoznam nainštalovaných doplnkov programu Claude, inak priečinok s jeho súbormi)
  python3 - "$CLAUDE_DIR" "$DOPLNOK" <<'PY' 2>/dev/null
import json, os, sys
d, doplnok = sys.argv[1:3]
meno, trh = doplnok.split("@")
try:
    if (json.load(open(os.path.join(d, "plugins", "installed_plugins.json"), encoding="utf-8")).get("plugins") or {}).get(doplnok):
        sys.exit(0)
except (OSError, ValueError, AttributeError):
    pass
try:
    sys.exit(0 if os.listdir(os.path.join(d, "plugins", "cache", trh, meno)) else 1)
except OSError:
    sys.exit(1)
PY
}

nainstaluj_doplnok() {
  local b s pov zaloha rc
  pov="$CTRL/.claude/settings.local.json"
  [ -f "$pov" ] || { echo "$(t "CHYBA: chýbajú povolenia centrály – najprv zapni-centralu.sh --priprav" "ERROR: the Controller permissions are missing – first run zapni-centralu.sh --priprav")"; exit 1; }
  if doplnok_je; then echo "$(t "doplnok Telegram je už nainštalovaný – nič nerobím" "the Telegram plugin is already installed – nothing to do")"; return 0; fi
  b="$(kluc "$CTRL/config/centrala.json" "claude_bin")"; [ -n "$b" ] || b="$(command -v claude 2>/dev/null || true)"
  [ -n "$b" ] && [ -x "$b" ] || { echo "$(t "CHYBA: program claude sa nenašiel" "ERROR: the program claude was not found")"; exit 1; }
  s="$(kluc "$JADRO_CFG" "centrala.tmux_session")"
  if [ -n "$s" ] && tmux has-session -t "=$s" 2>/dev/null; then echo "$(t "CHYBA: centrála beží – doplnok sa inštaluje len pri vypnutej centrále (druhý beh programu by ju odpojil od Telegramu)" "ERROR: the Controller is running – the plugin is installed only while the Controller is off (a second run of the program would disconnect it from Telegram)")"; exit 1; fi
  if systemctl --user is-active "$JEDNOTKA" >/dev/null 2>&1; then echo "$(t "CHYBA: služba centrály je aktívna – najprv ju vypni" "ERROR: the Controller service is active – turn it off first")"; exit 1; fi
  zaloha="$pov.bak-$(date +%Y%m%d-%H%M%S)"; cp -p "$pov" "$zaloha" && chmod 600 "$zaloha"
  instaluj() { ( cd "$CTRL" && timeout "$LIMIT_DOPLNOK" "$b" plugin install "$DOPLNOK" -s local </dev/null 2>&1 ); }
  instaluj; rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "$(t "prvý pokus zlyhal (kód $rc) – pridávam úradný zoznam doplnkov a skúšam znova" "the first attempt failed (code $rc) – adding the official plugin list and trying again")"
    ( cd "$CTRL" && timeout "$LIMIT_DOPLNOK" "$b" plugin marketplace add "$TRHOVISKO" </dev/null 2>&1 )
    instaluj; rc=$?
  fi
  # program smie do povolení centrály dopísať len zapnutie doplnku; ak by súbor poškodil alebo ubral zákazy, vráti sa záloha
  python3 - "$pov" "$zaloha" "$DOPLNOK" <<'PY' || { cp -p "$zaloha" "$pov"; chmod 600 "$pov"; echo "$(t "CHYBA: inštalácia zmenila povolenia centrály neočakávane – vrátená záloha" "ERROR: the installation changed the Controller permissions unexpectedly – the backup was restored")"; exit 1; }
import json, sys
novy, stary = (json.load(open(c, encoding="utf-8")) for c in sys.argv[1:3])
zakazy = lambda d: set((d.get("permissions") or {}).get("deny") or [])
if not zakazy(stary) <= zakazy(novy) or (novy.get("hooks") or {}) != (stary.get("hooks") or {}):
    sys.exit(1)
if (novy.get("enabledPlugins") or {}).get(sys.argv[3]) is not True:
    sys.exit(1)
PY
  chmod 600 "$pov"
  [ "$rc" -eq 0 ] || { echo "$(t "CHYBA: inštalácia doplnku zlyhala (kód $rc) – výstup programu je vyššie" "ERROR: the plugin installation failed (code $rc) – the output of the program is above")"; exit 1; }
  doplnok_je || { echo "$(t "CHYBA: program inštaláciu ohlásil, ale doplnok sa na očakávanom mieste nenašiel ($CLAUDE_DIR/plugins)" "ERROR: the program reported the installation, but the plugin was not found in the expected place ($CLAUDE_DIR/plugins)")"; exit 1; }
  echo "$(t "doplnok Telegram je nainštalovaný pre projekt centrály" "the Telegram plugin is installed for the Controller project")"
}

nastav_okno() {
  local nazov="$1"
  [ -n "$nazov" ] || { echo "$(t "CHYBA: chýba názov relácie. Použitie: zapni-centralu.sh --nastav-okno NÁZOV   (napr. centrala)" "ERROR: the session name is missing. Usage: zapni-centralu.sh --nastav-okno NAME   (e.g. centrala)")"; exit 2; }
  printf '%s' "$nazov" | grep -Eq '^[A-Za-z0-9_.-]{1,40}$' || { echo "$(t "CHYBA: nepovolený tvar názvu (písmená bez diakritiky, číslice, . - _; najviac 40 znakov)" "ERROR: the name has a form that is not allowed (letters without diacritics, digits, . - _; at most 40 characters)")"; exit 2; }
  python3 - "$JADRO_CFG" "$nazov" "$CTRL/.claude/settings.local.json" "$CTRL/docs" "$JAZYK" <<'PY' || { echo "$(t "CHYBA: zápis nastavenia zlyhal – súbor sa nezmenil" "ERROR: writing the setting failed – the file was not changed")"; exit 1; }
import json, os, shutil, sys, time
cesta, nazov, povolenia, docs = sys.argv[1:5]
EN = sys.argv[5:6] == ["en"]           # jazyk výpisu (krok 8); slovenské znenie sa nemení
if os.path.exists(cesta):
    d = json.load(open(cesta, encoding="utf-8"))
    zaloha = cesta + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(cesta, zaloha); os.chmod(zaloha, 0o600)
    print("backup:" if EN else "záloha:", zaloha)
else:
    d = {"_popis": "Installation-specific defaults (private). See local-defaults.example.json for all keys."}
stare = d.get("centrala.tmux_session") or ""
d["centrala.tmux_session"] = nazov
for k, v in (("centrala.permissions_file", povolenia), ("centrala.docs_dir", docs)):
    if not d.get(k):
        d[k] = v            # len ak je prázdne – hodnotu, ktorú nastavil správca, neprepisujeme
tmp = cesta + ".tmp"
json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
os.chmod(tmp, 0o600); os.replace(tmp, cesta)
print(("centrala.tmux_session: “%s” → “%s”" if EN else "centrala.tmux_session: „%s“ → „%s“") % (stare, nazov))
PY
  echo "$(t "Zapnutie z aplikácie (Nastavenia › Centrála) načíta toto nastavenie samo. Ak si príkaz spustil v termináli, reštartuj jadro:  systemctl --user restart $JADRO_SLUZBA" "Turning on from the application (Settings › Controller) loads this setting by itself. If you ran the command in the terminal, restart the core:  systemctl --user restart $JADRO_SLUZBA")"
  echo "$(t "POZOR: od reštartu jadra služba ráta s centrálou. Prepínače „kto odosiela automatické odpovede“ a „kto zapisuje“ majú potom" "WARNING: from the restart of the core the service counts on the Controller. The switches “who sends automatic replies” and “who writes” then have")"
  echo "$(t "       predvolenú hodnotu „centrála“ – ak centrála nebeží, znamenia čakajú. Skontroluj ich v aplikácii: Nastavenia › Centrála." "         the default value “Controller” – if the Controller is not running, signals wait. Check them in the application: Settings › Controller.")"
}

zapni_sluzbu() {
  [ -f "$UNIT" ] || { echo "$(t "CHYBA: chýba $UNIT – najprv zapni-centralu.sh --priprav" "ERROR: $UNIT is missing – first run zapni-centralu.sh --priprav")"; exit 1; }
  bash "$TU/start-controller.sh" --check || { echo "$(t "Služba sa nezapla: najprv odstráň chyby vyššie." "The service was not turned on: first remove the errors above.")"; exit 1; }
  systemctl --user daemon-reload && systemctl --user enable --now "$JEDNOTKA" || { echo "$(t "CHYBA: systemctl --user zlyhal (pozri: journalctl --user -u $JEDNOTKA -n 30)" "ERROR: systemctl --user failed (see: journalctl --user -u $JEDNOTKA -n 30)")"; exit 1; }
  systemctl --user is-active "$JEDNOTKA"
  bash "$TU/start-controller.sh" --check | grep -E '^(stav|status):' || true
  loginctl show-user "$(id -un)" -p Linger 2>/dev/null | grep -q 'Linger=yes' \
    || echo "$(t "POZOR: účet nemá zapnuté „zotrvanie“ (linger) – po reštarte servera centrála nenabehne sama. Zapína správca systému: sudo loginctl enable-linger $(id -un)" "WARNING: the account does not have lingering turned on – after a restart of the server the Controller does not start by itself. The system administrator turns it on: sudo loginctl enable-linger $(id -un)")"
}

pomoc_en() {   # anglické znenie pomoci (slovenská pomoc = hlavička tohto súboru)
  cat <<'EOF'
zapni-centralu.sh – guide for turning on the Controller, for the administrator of the installation. No system administrator (root) rights; it never reads
the bot token from input and never prints it. The program claude is run only by the option --nainstaluj-doplnok (the command that installs
the plugin, not a session), and only while the Controller is not running.
Usage:
  zapni-centralu.sh                     guide: 6 steps, each with a check of the state (read-only) and what the administrator has to do
  zapni-centralu.sh --bez-cakania       the same without stopping between the steps (overview of the state)
  zapni-centralu.sh --priprav           creates from the templates (existing files are NEVER overwritten): controller/CLAUDE.md,
                                        controller/.claude/settings.local.json and ~/.config/systemd/user/benben-office-controller.service
  zapni-centralu.sh --dopln-instrukcie  fills in the places {{…}} in controller/CLAUDE.md (with a backup of the file; no other text is changed).
                                        Values come from the variables CENTRALA_NAZOV, CENTRALA_OSLOVENIE, CENTRALA_JAZYK (one line: letters,
                                        digits, space and the characters . , - ' & + / ( )); --priprav uses the same variables for a new file
  zapni-centralu.sh --nainstaluj-doplnok  installs the Telegram plugin for the Controller project (no questions; only while the Controller is off)
  zapni-centralu.sh --nastav-okno NAME  writes into core/config/local-defaults.json that the installation has a Controller (with a backup)
  zapni-centralu.sh --zapni-sluzbu      checks the prerequisites and turns on the user service of the Controller (starts it now and whenever the user account starts)
Only --priprav, --dopln-instrukcie, --nainstaluj-doplnok, --nastav-okno and --zapni-sluzbu change anything, and only in the installation
folder, in ~/.config/systemd/user and (plugin installation) in the settings folder of the program Claude.
The Controller instructions are created in the language of the installation (ui.language: CLAUDE.md.sablona or CLAUDE.md.en.sablona);
messages follow OFFICE_LANG, otherwise the language of the installation.
EOF
}

CAKAT=1
pauza() { if [ "$CAKAT" -eq 1 ] && [ -t 0 ]; then printf '%s' "$(t '   … Enter = ďalší krok ' '   … Enter = next step ')"; read -r _; fi; echo; }
riadok() { printf '   [%s] %s\n' "$1" "$2"; }

sprievodca() {
  echo "$(t "Zapnutie centrály – inštalácia: $KOREN" "Turning on the Controller – installation: $KOREN")"
  echo "$(t "Sprievodca nič nemení. Úkony označené SPRÁVCA robíš ty; ostatné spravia voľby tohto skriptu." "The guide changes nothing. Steps marked ADMINISTRATOR are yours; the options of this script do the rest.")"
  echo
  echo "$(t "KROK 1/6 – program Claude a prihlásenie" "STEP 1/6 – the program Claude and the sign-in")"
  echo "$(t "   Centrála aj AI motor služby používajú TO ISTÉ prihlásenie tohto účtu (tvoje predplatné alebo prístup)." "   The Controller and the AI engine of the service use THE SAME sign-in of this account (your subscription or access).")"
  b="$(command -v claude 2>/dev/null || true)"
  [ -n "$b" ] && riadok "ok" "$(t "program claude: $b" "the program claude: $b")" || riadok "$(t CHÝBA MISSING)" "$(t "program claude – SPRÁVCA: nainštaluj podľa úradného návodu výrobcu" "the program claude – ADMINISTRATOR: install it following the official instructions of the maker")"
  [ -s "$CLAUDE_DIR/.credentials.json" ] && riadok "ok" "$(t "prihlásenie existuje" "the sign-in exists")" \
    || riadok "$(t CHÝBA MISSING)" "$(t "prihlásenie – SPRÁVCA: v aplikácii otvor Nastavenia › Centrála a prihlás sa (dôvod: prihlásenie k tvojmu účtu nevie spraviť nikto za teba)" "the sign-in – ADMINISTRATOR: in the application open Settings › Controller and sign in (reason: nobody can sign in to your account for you)")"
  command -v tmux >/dev/null 2>&1 && riadok "ok" "tmux" || riadok "$(t CHÝBA MISSING)" "$(t "tmux – balík systému, doplní ho správca systému (install/sys01-system.sh --programs)" "tmux – a system package, the system administrator adds it (install/sys01-system.sh --programs)")"
  command -v bun >/dev/null 2>&1 && riadok "ok" "bun" || riadok "$(t CHÝBA MISSING)" "$(t "bun – nie je balík systému: SPRÁVCA ho nainštaluje do domovského priečinka tohto účtu podľa úradného návodu programu, bez práv správcu systému (INSTALL.md, C5)" "bun – not a system package: the ADMINISTRATOR installs it into the home folder of this account following the official instructions of the program, without the rights of the system administrator (INSTALL.md, C5)")"
  pauza
  echo "$(t "KROK 2/6 – kľúč robota Telegram (SPRÁVCA; dôvod: tajomstvo smie vidieť len jeho majiteľ)" "STEP 2/6 – the Telegram bot token (ADMINISTRATOR; reason: only its owner may see a secret)")"
  echo "$(t "   Robota zakladáš v Telegrame u @BotFather. Kľúč vlož do súboru – nie do rozhovoru s centrálou a nie do príkazového riadka:" "   You create the bot in Telegram with @BotFather. Put the token into a file – not into the conversation with the Controller and not on the command line:")"
  echo "       mkdir -p \"$TG_DIR\" && chmod 700 \"$TG_DIR\""
  echo "$(t "       ( umask 077; \${EDITOR:-nano} \"$TG_KLUC\" )      # jediný riadok:  TELEGRAM_BOT_TOKEN=<kľúč>" "       ( umask 077; \${EDITOR:-nano} \"$TG_KLUC\" )      # a single line:  TELEGRAM_BOT_TOKEN=<token>")"
  echo "       chmod 600 \"$TG_KLUC\""
  if [ ! -s "$TG_KLUC" ]; then riadok "$(t CHÝBA MISSING)" "$(t "súbor s kľúčom" "the file with the token")"
  elif [ "$(stat -c '%a' "$TG_KLUC")" != "600" ]; then riadok "$(t ZLE WRONG)" "$(t "súbor existuje, ale nemá práva 600" "the file exists but does not have mode 600")"
  elif grep -q '^TELEGRAM_BOT_TOKEN=.' "$TG_KLUC"; then riadok "ok" "$(t "kľúč je uložený, práva 600 (obsah sa nevypisuje)" "the token is stored, mode 600 (the content is not printed)")"
  else riadok "$(t ZLE WRONG)" "$(t "v súbore chýba riadok TELEGRAM_BOT_TOKEN=…" "the line TELEGRAM_BOT_TOKEN=… is missing in the file")"; fi
  echo "$(t "   Jeden robot = jedna centrála. Robota, na ktorom už počúva iný program, sem nedávaj." "   One bot = one Controller. Do not put here a bot that another program already listens on.")"
  pauza
  echo "$(t "KROK 3/6 – súbory centrály a doplnok Telegram" "STEP 3/6 – the Controller files and the Telegram plugin")"
  echo "$(t "   Najjednoduchšie v aplikácii: Centrála › Zapnutie centrály › vyplň tri polia a stlač „Pripraviť súbory centrály“. To isté v termináli:" "   Easiest in the application: Controller › Turning on the Controller › fill in the three fields and press “Prepare Controller files”. The same in the terminal:")"
  echo "   a) CENTRALA_NAZOV=… CENTRALA_OSLOVENIE=… CENTRALA_JAZYK=… $TU/zapni-centralu.sh --priprav"
  echo "$(t "   b) $TU/zapni-centralu.sh --nainstaluj-doplnok      (kým centrála NEBEŽÍ; doplnok sa nainštaluje len pre projekt centrály)" "   b) $TU/zapni-centralu.sh --nainstaluj-doplnok      (while the Controller is NOT RUNNING; the plugin is installed for the Controller project only)")"
  echo "$(t "   Doplnok má byť zapnutý LEN v projekte centrály (inak ho spustí každý beh programu claude vrátane AI motora a centrálu odpojí)." "   The plugin must be enabled ONLY in the Controller project (otherwise every run of the program claude, including the AI engine, starts it and disconnects the Controller).")"
  nev="$(grep -o '{{[^}]*}}' "$CTRL/CLAUDE.md" 2>/dev/null | sort -u | grep -v '^{{…}}$' | tr '\n' ' ' || true)"
  if [ ! -f "$CTRL/CLAUDE.md" ]; then riadok "$(t CHÝBA MISSING)" "$(t "inštrukcie centrály (vytvorí --priprav)" "the Controller instructions (created by --priprav)")"
  elif [ -n "$nev" ]; then riadok "$(t CHÝBA MISSING)" "$(t "v inštrukciách centrály ostali nevyplnené miesta: $nev(doplní --dopln-instrukcie)" "unfilled places are left in the Controller instructions: $nev(filled in by --dopln-instrukcie)")"
  else riadok "ok" "$(t "inštrukcie centrály sú vyplnené" "the Controller instructions are filled in")"; fi
  doplnok_je && riadok "ok" "$(t "doplnok je nainštalovaný" "the plugin is installed")" || riadok "$(t CHÝBA MISSING)" "$(t "doplnok nie je nainštalovaný (--nainstaluj-doplnok)" "the plugin is not installed (--nainstaluj-doplnok)")"
  u="$(doplnok_stav "$CLAUDE_DIR/settings.json")"; pr="$(doplnok_stav "$CTRL/.claude/settings.local.json")"
  [ "$pr" = "true" ] && riadok "ok" "$(t "v projekte centrály zapnutý" "enabled in the Controller project")" || riadok "$(t CHÝBA MISSING)" "$(t "v projekte centrály nie je zapnutý (vytvorí --priprav)" "not enabled in the Controller project (created by --priprav)")"
  [ "$u" = "true" ] && riadok "$(t ZLE WRONG)" "$(t "na úrovni účtu je zapnutý – SPRÁVCA: v $CLAUDE_DIR/settings.json nastav \"enabledPlugins\": {\"$DOPLNOK\": false}" "enabled at the level of the account – ADMINISTRATOR: in $CLAUDE_DIR/settings.json set \"enabledPlugins\": {\"$DOPLNOK\": false}")" \
    || riadok "ok" "$(t "na úrovni účtu nie je zapnutý ($u)" "not enabled at the level of the account ($( [ "$u" = nenastavene ] && echo "not set" || echo "$u"))")"
  pauza
  echo "$(t "KROK 4/6 – povedať službe, že inštalácia centrálu má" "STEP 4/6 – telling the service that the installation has a Controller")"
  echo "$(t "   Služba to zisťuje z jediného nastavenia „centrala.tmux_session“ v core/config/local-defaults.json (číta ho pri štarte)." "   The service learns it from the single setting “centrala.tmux_session” in core/config/local-defaults.json (read at start).")"
  s="$(kluc "$JADRO_CFG" "centrala.tmux_session")"
  [ -n "$s" ] && riadok "ok" "centrala.tmux_session = $s" || riadok "$(t CHÝBA MISSING)" "$(t "spusti:  $TU/zapni-centralu.sh --nastav-okno centrala   a potom reštartuj jadro:  systemctl --user restart $JADRO_SLUZBA" "run:  $TU/zapni-centralu.sh --nastav-okno centrala   and then restart the core:  systemctl --user restart $JADRO_SLUZBA")"
  pauza
  echo "$(t "KROK 5/6 – zapnutie služby centrály" "STEP 5/6 – turning on the Controller service")"
  if systemctl --user is-active "$JEDNOTKA" >/dev/null 2>&1; then riadok "ok" "$(t "služba $JEDNOTKA je aktívna" "the service $JEDNOTKA is active")"
  else riadok "$(t CHÝBA MISSING)" "$(t "spusti:  $TU/zapni-centralu.sh --zapni-sluzbu" "run:  $TU/zapni-centralu.sh --zapni-sluzbu")"; fi
  loginctl show-user "$(id -un)" -p Linger 2>/dev/null | grep -q 'Linger=yes' && riadok "ok" "$(t "zotrvanie účtu (linger) je zapnuté – centrála nabehne aj po reštarte servera" "account lingering is on – the Controller starts even after a restart of the server")" \
    || riadok "$(t CHÝBA MISSING)" "$(t "zotrvanie účtu (linger) – SPRÁVCA SYSTÉMU:  sudo loginctl enable-linger $(id -un)   (dôvod: vyžaduje správcovské práva)" "account lingering – SYSTEM ADMINISTRATOR:  sudo loginctl enable-linger $(id -un)   (reason: it needs system administrator rights)")"
  echo "$(t "   Prvé spustenie si pozri v okne:  tmux attach -t <názov relácie>   (program sa môže raz opýtať na dôveru priečinku a na kanál; odpojenie: Ctrl+b, d)" "   Watch the first start in the window:  tmux attach -t <session name>   (the program may ask once about trusting the folder and about the channel; detach: Ctrl+b, d)")"
  pauza
  echo "$(t "KROK 6/6 – spárovanie účtu Telegram a skúšobná správa (SPRÁVCA; dôvod: kód príde len na tvoj Telegram)" "STEP 6/6 – pairing of the Telegram account and a test message (ADMINISTRATOR; reason: the code comes only to your Telegram)")"
  echo "$(t "   Zo svojho účtu Telegram napíš robotovi. Kým nie si spárovaný, robot pošle len párovací kód (po anglicky) a správu k centrále nepustí." "   Write to the bot from your own Telegram account. Until you are paired, the bot only sends a pairing code (in English) and passes no message to the Controller.")"
  echo "$(t "   Kód vlož v aplikácii: Centrála › Zapnutie centrály › „Spárovanie účtu Telegram“. Robot potom prijíma len povolených odosielateľov." "   Put the code into the application: Controller › Turning on the Controller › “Telegram account pairing”. The bot then accepts only allowed senders.")"
  echo "$(t "   Ak robot do minúty neodpovie, okno centrály zrejme čaká na jednorazové potvrdenie pri prvom spustení – pozri ho (tmux attach, vyššie)." "   If the bot does not answer within a minute, the Controller window probably waits for a one-off confirmation at the first start – look at it (tmux attach, above).")"
  echo "$(t "   Po spárovaní napíš robotovi „ahoj“. Centrála má odpovedať do pol minúty. Potom over:" "   After pairing write “hello” to the bot. The Controller should answer within half a minute. Then check:")"
  echo "$(t "   - v aplikácii Nastavenia › Centrála: okno centrály „beží“;" "   - in the application Settings › Controller: the Controller window is “running”;")"
  n="$(pgrep -u "$(id -u)" -fc 'server\.ts' 2>/dev/null || true)"
  echo "$(t "   - proces doplnku beží práve raz (teraz: ${n:-0});" "   - the plugin process runs exactly once (now: ${n:-0});")"
  echo "$(t "   - úplná kontrola predpokladov:  $TU/start-controller.sh --check" "   - the full check of the prerequisites:  $TU/start-controller.sh --check")"
  echo "$(t "Vypnutie:  $TU/vypni-centralu.sh" "Turning off:  $TU/vypni-centralu.sh")"
}

case "${1:-}" in
  "") sprievodca ;;
  --bez-cakania) CAKAT=0; sprievodca ;;
  --priprav) priprav ;;
  --dopln-instrukcie) dopln_instrukcie || exit 1 ;;
  --nainstaluj-doplnok) nainstaluj_doplnok ;;
  --nastav-okno) nastav_okno "${2:-}" ;;
  --zapni-sluzbu) zapni_sluzbu ;;
  -h|--help) if [ "$JAZYK" = en ]; then pomoc_en; else sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; fi ;;
  *) echo "$(t "neznáma voľba: $1 (pozri --help)" "unknown option: $1 (see --help)")"; exit 2 ;;
esac
