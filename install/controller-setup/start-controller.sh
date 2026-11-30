#!/usr/bin/env bash
# start-controller.sh – spustí centrálu: reláciu tmux s programom Claude Code v pracovnom priečinku centrály a s kanálom Telegram.
# Volá ho user služba systemd (benben-office-controller.service); dá sa spustiť aj ručne. Bez správcovských práv.
# Použitie:  start-controller.sh            spustí reláciu (ak už beží, nič nerobí)
#            start-controller.sh --check    len skontroluje predpoklady a vypíše ich; nič nespúšťa, program claude nevolá
#            start-controller.sh --stop     ukončí reláciu centrály (volá ho služba pri zastavení)
# Odkiaľ berie hodnoty (nič nie je zapísané napevno okrem označených predvolených hodnôt nižšie):
#   priečinok inštalácie   premenná OFFICE_ROOT, inak sa hľadá nahor od umiestnenia tohto skriptu (priečinok s core/src a controller/skripty)
#   názov relácie tmux     core/config/local-defaults.json → kľúč „centrala.tmux_session“ (to isté nastavenie číta služba)
#   voliteľné              controller/config/centrala.json → kľúče „claude_bin“, „kanal“, „model“, „start_prompt“
# Kľúč robota skript nikdy nevypisuje; kontroluje len, že súbor existuje, má práva 600 a obsahuje riadok s kľúčom.
set -u
export PATH="$HOME/.bun/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"

# --- predvolené hodnoty zapísané napevno (HARDCODED – zmena cez controller/config/centrala.json) ---
KANAL_PREDVOLENY="plugin:telegram@claude-plugins-official"   # označenie úradného doplnku Telegram pre Claude Code
PROMPT_PREDVOLENY="Štart centrály. Postupuj podľa CLAUDE.md, časť „Po štarte“."   # prvý pokyn novej relácii (nahrádza hook pri štarte)
SIET_CIEL="api.anthropic.com"   # meno, ktorého preklad znamená, že sieť po štarte stroja už funguje
SIET_POKUSY=60                  # 60 × 5 s = najviac 5 minút čakania na sieť
LOG_RIADKOV=500                 # log štartu: ostáva posledných 500 riadkov
PROMPT_PREDVOLENY_EN="Controller start. Follow CLAUDE.md, part “After start”."   # to isté pre anglické inštrukcie (CLAUDE.md.en.sablona)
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

REZIM="start"
case "${1:-}" in --check) REZIM="check" ;; --stop) REZIM="stop" ;; "") ;; *) echo "$(t "neznáma voľba: $1 (povolené: --check, --stop)" "unknown option: $1 (allowed: --check, --stop)")"; exit 2 ;; esac

SKRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
najdi_koren() {
  local d
  if [ -n "${OFFICE_ROOT:-}" ]; then printf '%s\n' "$OFFICE_ROOT"; return 0; fi
  d="$SKRIPT_DIR"
  while [ "$d" != "/" ]; do
    if [ -d "$d/core/src" ] && [ -d "$d/controller/skripty" ]; then printf '%s\n' "$d"; return 0; fi
    d="$(dirname "$d")"
  done
  return 1
}
KOREN="$(najdi_koren)" || { echo "$(t "CHYBA: priečinok inštalácie sa nenašiel (nad $SKRIPT_DIR nie je priečinok s core/src a controller/skripty). Nastav premennú OFFICE_ROOT." "ERROR: the installation folder was not found (there is no folder with core/src and controller/skripty above $SKRIPT_DIR). Set the variable OFFICE_ROOT.")"; exit 2; }
CTRL="$KOREN/controller"; JADRO_CFG="$KOREN/core/config/local-defaults.json"; CTRL_CFG="$CTRL/config/centrala.json"
LOG="$CTRL/logs/autostart.log"; STAV="$CTRL/logs/controller.session"
case "${OFFICE_LANG:-}" in sk|en) ;; *) JAZYK="$(jazyk_instalacie "$JADRO_CFG")" ;; esac
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
TG_DIR="${TELEGRAM_STATE_DIR:-$CLAUDE_DIR/channels/telegram}"; TG_KLUC="$TG_DIR/.env"

log() {
  mkdir -p "$(dirname "$LOG")"
  echo "[$(date +%F' '%T)] $*" >> "$LOG"
  if [ "$(wc -l < "$LOG")" -gt "$LOG_RIADKOV" ]; then tail -n "$LOG_RIADKOV" "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; fi
}
# hodnota textového kľúča zo súboru JSON; chýbajúci súbor alebo kľúč = prázdny výstup (rozhodne volajúci)
cfg() {
  python3 - "$1" "$2" <<'PY' 2>/dev/null
import json, sys
try:
    v = json.load(open(sys.argv[1], encoding="utf-8")).get(sys.argv[2])
except (OSError, ValueError):
    v = None
print(v.strip() if isinstance(v, str) else "")
PY
}

chyby=0
zle()  { echo "$(t CHYBA ERROR): $*"; chyby=$((chyby + 1)); }
pozor() { echo "$(t POZOR WARNING): $*"; }
dobre() { [ "$REZIM" = "check" ] && echo "ok:    $*"; return 0; }

command -v python3 >/dev/null 2>&1 || { echo "$(t "CHYBA: chýba python3" "ERROR: python3 is missing")"; exit 2; }
RELACIA="$(cfg "$JADRO_CFG" "centrala.tmux_session")"

if [ "$REZIM" = "stop" ]; then
  # názov z času štartu má prednosť – nastavenie už mohlo byť vyprázdnené skriptom vypnutia
  [ -s "$STAV" ] && RELACIA="$(head -n 1 "$STAV")"
  if printf '%s' "$RELACIA" | grep -Eq '^[A-Za-z0-9_.-]{1,40}$' && tmux has-session -t "=$RELACIA" 2>/dev/null; then
    tmux kill-session -t "=$RELACIA"; log "zastavené: relácia $RELACIA"
  fi
  rm -f "$STAV"; exit 0
fi

# --- kontrola predpokladov ---
if [ -z "$RELACIA" ]; then
  zle "$(t "centrála nie je zapnutá: v $JADRO_CFG chýba alebo je prázdny kľúč „centrala.tmux_session“ (postup: zapni-centralu.sh)" "the Controller is not turned on: the key “centrala.tmux_session” is missing or empty in $JADRO_CFG (procedure: zapni-centralu.sh)")"
elif ! printf '%s' "$RELACIA" | grep -Eq '^[A-Za-z0-9_.-]{1,40}$'; then
  zle "$(t "názov relácie v „centrala.tmux_session“ má nepovolený tvar (dovolené: písmená bez diakritiky, číslice, bodka, pomlčka, podčiarkovník; najviac 40 znakov)" "the session name in “centrala.tmux_session” has a form that is not allowed (allowed: letters without diacritics, digits, dot, hyphen, underscore; at most 40 characters)")"; RELACIA=""
else dobre "$(t "názov relácie tmux: $RELACIA" "tmux session name: $RELACIA")"; fi

command -v tmux >/dev/null 2>&1 && dobre "$(t "tmux je nainštalovaný" "tmux is installed")" || zle "$(t "chýba program tmux (inštaluje správca systému)" "the program tmux is missing (the system administrator installs it)")"

CLAUDE_BIN="$(cfg "$CTRL_CFG" "claude_bin")"
[ -n "$CLAUDE_BIN" ] || CLAUDE_BIN="$(command -v claude 2>/dev/null || true)"
if [ -n "$CLAUDE_BIN" ] && [ -x "$CLAUDE_BIN" ]; then dobre "$(t "program claude: $CLAUDE_BIN" "the program claude: $CLAUDE_BIN")"
else zle "$(t "program claude sa nenašiel (hľadá sa: kľúč „claude_bin“ v $CTRL_CFG, potom PATH vrátane ~/.local/bin)" "the program claude was not found (looked for: the key “claude_bin” in $CTRL_CFG, then PATH including ~/.local/bin)")"; fi

# prihlásenie: zisťuje sa len prítomnosť súboru, program claude sa nespúšťa a súbor sa nečíta
if [ "${CONTROLLER_SKIP_LOGIN_CHECK:-0}" = "1" ]; then pozor "$(t "kontrola prihlásenia preskočená (CONTROLLER_SKIP_LOGIN_CHECK=1)" "the check of the sign-in skipped (CONTROLLER_SKIP_LOGIN_CHECK=1)")"
elif [ -s "$CLAUDE_DIR/.credentials.json" ]; then dobre "$(t "prihlásenie programu claude existuje (to isté používa AI motor služby)" "the sign-in of the program claude exists (the AI engine of the service uses the same one)")"
else zle "$(t "program claude nie je prihlásený (v $CLAUDE_DIR chýba súbor prihlásenia). Prihlás sa v aplikácii: Nastavenia › Centrála (to isté prihlásenie používa aj AI motor služby). Ak je prihlásenie uložené inde, nastav CONTROLLER_SKIP_LOGIN_CHECK=1." "the program claude is not signed in (the sign-in file is missing in $CLAUDE_DIR). Sign in in the application: Settings › Controller (the AI engine of the service uses the same sign-in). If the sign-in is stored elsewhere, set CONTROLLER_SKIP_LOGIN_CHECK=1.")"; fi

if [ ! -s "$TG_KLUC" ]; then zle "$(t "robot Telegram nie je nastavený: chýba súbor $TG_KLUC (postup: zapni-centralu.sh, krok 2)" "the Telegram bot is not configured: the file $TG_KLUC is missing (procedure: zapni-centralu.sh, step 2)")"
elif [ "$(stat -c '%a' "$TG_KLUC" 2>/dev/null)" != "600" ]; then zle "$(t "súbor s kľúčom robota má iné práva než 600: oprav príkazom  chmod 600 $TG_KLUC" "the file with the bot token has a mode other than 600: correct it with  chmod 600 $TG_KLUC")"
elif ! grep -q '^TELEGRAM_BOT_TOKEN=.' "$TG_KLUC"; then zle "$(t "v súbore $TG_KLUC chýba riadok TELEGRAM_BOT_TOKEN=…" "the line TELEGRAM_BOT_TOKEN=… is missing in the file $TG_KLUC")"
else dobre "$(t "kľúč robota Telegram je uložený (práva 600; obsah sa nevypisuje)" "the Telegram bot token is stored (mode 600; the content is not printed)")"; fi

command -v bun >/dev/null 2>&1 && dobre "$(t "bun je nainštalovaný (potrebuje ho doplnok Telegram)" "bun is installed (the Telegram plugin needs it)")" || zle "$(t "chýba program bun – doplnok Telegram bez neho nenabehne (hľadá sa v PATH vrátane ~/.bun/bin)" "the program bun is missing – the Telegram plugin does not start without it (looked for in PATH including ~/.bun/bin)")"
[ -d "$CLAUDE_DIR/plugins/cache/claude-plugins-official/telegram" ] && dobre "$(t "doplnok Telegram je nainštalovaný" "the Telegram plugin is installed")" \
  || pozor "$(t "doplnok Telegram sa na očakávanom mieste nenašiel ($CLAUDE_DIR/plugins/cache/…) – ak je nainštalovaný inde, je to v poriadku" "the Telegram plugin was not found in the expected place ($CLAUDE_DIR/plugins/cache/…) – if it is installed elsewhere, that is fine")"
[ -s "$CTRL/CLAUDE.md" ] && dobre "$(t "inštrukcie centrály: controller/CLAUDE.md" "Controller instructions: controller/CLAUDE.md")" || zle "$(t "chýbajú inštrukcie centrály $CTRL/CLAUDE.md (vytvor zo šablóny: zapni-centralu.sh --priprav)" "the Controller instructions $CTRL/CLAUDE.md are missing (create them from the template: zapni-centralu.sh --priprav)")"
[ -s "$CTRL/.claude/settings.local.json" ] && dobre "$(t "povolenia a zákazy centrály: controller/.claude/settings.local.json" "Controller permissions and prohibitions: controller/.claude/settings.local.json")" \
  || zle "$(t "chýbajú povolenia a zákazy centrály $CTRL/.claude/settings.local.json (vytvor zo šablóny: zapni-centralu.sh --priprav)" "the Controller permissions and prohibitions $CTRL/.claude/settings.local.json are missing (create them from the template: zapni-centralu.sh --priprav)")"
[ -s "$CTRL_CFG" ] && dobre "$(t "nastavenia skriptov centrály: controller/config/centrala.json" "settings of the Controller scripts: controller/config/centrala.json")" || zle "$(t "chýba $CTRL_CFG (vytvára install/10-controller.sh)" "$CTRL_CFG is missing (created by install/10-controller.sh)")"

if [ "$REZIM" = "check" ]; then
  [ -n "$RELACIA" ] && tmux has-session -t "=$RELACIA" 2>/dev/null && echo "$(t "stav:  relácia $RELACIA práve beží" "status: the session $RELACIA is running")" || echo "$(t "stav:  relácia centrály nebeží" "status: the Controller session is not running")"
  [ "$chyby" -eq 0 ] && { echo "$(t "predpoklady splnené" "prerequisites met")"; exit 0; }
  echo "$(t "nesplnených predpokladov: $chyby" "prerequisites not met: $chyby")"; exit 1
fi
if [ "$chyby" -ne 0 ]; then log "štart zrušený: nesplnených predpokladov $chyby (podrobnosti: start-controller.sh --check)"; exit 1; fi

# --- štart ---
if tmux has-session -t "=$RELACIA" 2>/dev/null; then log "relácia $RELACIA už beží – nič nerobím"; echo "$(t "relácia $RELACIA už beží" "the session $RELACIA is already running")"; exit 0; fi
i=0
while [ "$i" -lt "$SIET_POKUSY" ]; do getent hosts "$SIET_CIEL" >/dev/null 2>&1 && break; i=$((i + 1)); sleep 5; done
[ "$i" -lt "$SIET_POKUSY" ] || log "sieť sa do 5 minút neozvala – skúšam spustiť aj tak"

KANAL="$(cfg "$CTRL_CFG" "kanal")"; [ -n "$KANAL" ] || KANAL="$KANAL_PREDVOLENY"
MODEL="$(cfg "$CTRL_CFG" "model")"
PROMPT="$(cfg "$CTRL_CFG" "start_prompt")"
if [ -z "$PROMPT" ]; then   # prvý pokyn v jazyku inštrukcií centrály (anglické inštrukcie majú časť „After start“)
  if head -n 1 "$CTRL/CLAUDE.md" 2>/dev/null | grep -q '^# CLAUDE.md – Controller'; then PROMPT="$PROMPT_PREDVOLENY_EN"; else PROMPT="$PROMPT_PREDVOLENY"; fi
fi
PRIKAZ="$(printf '%q --channels %q' "$CLAUDE_BIN" "$KANAL")"
[ -n "$MODEL" ] && PRIKAZ="$PRIKAZ $(printf -- '--model %q' "$MODEL")"
PRIKAZ="$PRIKAZ $(printf '%q' "$PROMPT")"

tmux new-session -d -s "$RELACIA" -n claude -c "$CTRL" "$PRIKAZ"
rc=$?
sleep 5
if [ "$rc" -eq 0 ] && tmux has-session -t "=$RELACIA" 2>/dev/null; then
  printf '%s\n' "$RELACIA" > "$STAV"
  log "spustené: relácia $RELACIA, kanál $KANAL${MODEL:+, model $MODEL}"
  echo "$(t "centrála beží v relácii tmux „$RELACIA“ (pripojenie: tmux attach -t $RELACIA; odpojenie bez ukončenia: Ctrl+b, potom d)" "the Controller runs in the tmux session “$RELACIA” (attach: tmux attach -t $RELACIA; detach without ending it: Ctrl+b, then d)")"
  exit 0
fi
log "ŠTART ZLYHAL: relácia $RELACIA po 5 s neexistuje (rc=$rc) – program claude skončil hneď po spustení"
echo "$(t "CHYBA: centrála sa nespustila – program claude skončil hneď po štarte. Spusti ho raz ručne v priečinku $CTRL a pozri, čo vypíše." "ERROR: the Controller did not start – the program claude ended right after the start. Run it once by hand in the folder $CTRL and look at what it prints.")"
exit 1
