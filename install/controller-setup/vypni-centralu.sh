#!/usr/bin/env bash
# vypni-centralu.sh – vypne centrálu; inštalácia sa vráti k stavu „úlohy kancelárie robí služba“. Bez správcovských práv.
# Použitie: vypni-centralu.sh [--ano] [--restart-jadra]
#   1. zastaví a vypne user službu centrály (relácia tmux sa ukončí),
#   2. vyprázdni nastavenie „centrala.tmux_session“ v core/config/local-defaults.json (so zálohou súboru),
#   3. s voľbou --restart-jadra reštartuje službu jadra, aby zmenu načítala; bez nej príkaz len vypíše.
#   --ano = bez otázky na potvrdenie.
# Čo NEROBÍ: nemaže kľúč robota, doplnok Telegram, párovanie, controller/CLAUDE.md, povolenia ani súbor služby –
# opätovné zapnutie je potom len „zapni-centralu.sh --nastav-okno NÁZOV“ a „--zapni-sluzbu“.
set -u
JEDNOTKA="benben-office-controller.service"   # HARDCODED: názov user služby centrály
JADRO_SLUZBA="benben-office-core.service"     # HARDCODED: názov user služby jadra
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

ANO=0; RESTART=0
for a in "$@"; do case "$a" in --ano) ANO=1 ;; --restart-jadra) RESTART=1 ;; *) echo "$(t "neznáma voľba: $a (povolené: --ano, --restart-jadra)" "unknown option: $a (allowed: --ano, --restart-jadra)")"; exit 2 ;; esac; done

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
KOREN="$(najdi_koren)" || { echo "$(t "CHYBA: priečinok inštalácie sa nenašiel. Nastav premennú OFFICE_ROOT." "ERROR: the installation folder was not found. Set the variable OFFICE_ROOT.")"; exit 2; }
JADRO_CFG="$KOREN/core/config/local-defaults.json"
case "${OFFICE_LANG:-}" in sk|en) ;; *) JAZYK="$(jazyk_instalacie "$JADRO_CFG")" ;; esac
command -v python3 >/dev/null 2>&1 || { echo "$(t "CHYBA: chýba python3" "ERROR: python3 is missing")"; exit 2; }

if [ "$ANO" -ne 1 ]; then
  echo "$(t "Vypne sa centrála inštalácie $KOREN. Automatické odpovede a zápisy potom robí služba; preskúmanie prípadu, podklady a rutiny čakajú na správcu." "The Controller of the installation $KOREN will be turned off. Automatic replies and writes are then done by the service; case reviews, materials and routines wait for the administrator.")"
  printf '%s' "$(t 'Napíš ANO a potvrď: ' 'Type YES and confirm: ')"
  read -r odpoved
  [ "$JAZYK" = en ] && [ "$odpoved" = "YES" ] && odpoved="ANO"   # anglické potvrdenie; slovenské ANO platí v oboch jazykoch
  [ "$odpoved" = "ANO" ] || { echo "$(t "nepotvrdené – nič sa nezmenilo" "not confirmed – nothing was changed")"; exit 0; }
fi

# 1) služba centrály (ExecStop ukončí reláciu tmux; názov relácie berie zo záznamu štartu, preto ide PRED krokom 2)
if systemctl --user cat "$JEDNOTKA" >/dev/null 2>&1; then
  systemctl --user disable --now "$JEDNOTKA" >/dev/null 2>&1 && echo "$(t "služba $JEDNOTKA zastavená a vypnutá" "the service $JEDNOTKA stopped and turned off")" || echo "$(t "POZOR: službu $JEDNOTKA sa nepodarilo zastaviť (pozri: systemctl --user status $JEDNOTKA)" "WARNING: the service $JEDNOTKA could not be stopped (see: systemctl --user status $JEDNOTKA)")"
else
  echo "$(t "služba $JEDNOTKA nie je nainštalovaná – preskočené" "the service $JEDNOTKA is not installed – skipped")"
fi
bash "$TU/start-controller.sh" --stop 2>/dev/null || true   # poistka: relácia spustená ručne mimo služby

# 2) nastavenie inštalácie
if [ -f "$JADRO_CFG" ]; then
  python3 - "$JADRO_CFG" "$JAZYK" <<'PY' || { echo "$(t "CHYBA: zápis nastavenia zlyhal – súbor sa nezmenil" "ERROR: writing the setting failed – the file was not changed")"; exit 1; }
import json, os, shutil, sys, time
cesta = sys.argv[1]
EN = sys.argv[2:3] == ["en"]           # jazyk výpisu (krok 8); slovenské znenie sa nemení
d = json.load(open(cesta, encoding="utf-8"))
stare = d.get("centrala.tmux_session") or ""
if not stare:
    print("centrala.tmux_session is already empty – the file was not changed" if EN else "centrala.tmux_session je už prázdne – súbor sa nemenil")
    raise SystemExit(0)
zaloha = cesta + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
shutil.copy2(cesta, zaloha); os.chmod(zaloha, 0o600)
d["centrala.tmux_session"] = ""
tmp = cesta + ".tmp"
json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
os.chmod(tmp, 0o600); os.replace(tmp, cesta)
print(("centrala.tmux_session: “%s” → empty (backup: %s)" if EN else "centrala.tmux_session: „%s“ → prázdne (záloha: %s)") % (stare, zaloha))
PY
else
  echo "$(t "$JADRO_CFG neexistuje – inštalácia centrálu nemala nastavenú" "$JADRO_CFG does not exist – the installation had no Controller set")"
fi

# 3) jadro musí nastavenie načítať znova
if [ "$RESTART" -eq 1 ]; then
  systemctl --user restart "$JADRO_SLUZBA" && sleep 2 && systemctl --user is-active "$JADRO_SLUZBA" || { echo "$(t "CHYBA: reštart jadra zlyhal (pozri: systemctl --user status $JADRO_SLUZBA)" "ERROR: the restart of the core failed (see: systemctl --user status $JADRO_SLUZBA)")"; exit 1; }
  echo "$(t "jadro reštartované – služba teraz pracuje bez centrály" "core restarted – the service now works without the Controller")"
else
  echo "$(t "Vypnutie z aplikácie (Nastavenia › Centrála) načíta zmenu samo. Ak si príkaz spustil v termináli, reštartuj jadro:  systemctl --user restart $JADRO_SLUZBA" "Turning off from the application (Settings › Controller) loads the change by itself. If you ran the command in the terminal, restart the core:  systemctl --user restart $JADRO_SLUZBA")"
fi
echo "$(t "Over v aplikácii: Nastavenia › Centrála má ukazovať „táto inštalácia centrálu nemá“ a pri úlohách „služba“ alebo „čaká na správcu“." "Check in the application: Settings › Controller should show “this installation has no Controller” and “service” or “waiting for the administrator” for the tasks.")"
echo "$(t "Prepínač uložený na hodnote „centrála“ sa bez centrály správa ako „služba“ a karta to oznámi." "A switch saved with the value “Controller” behaves as “service” without the Controller, and the card says so.")"
