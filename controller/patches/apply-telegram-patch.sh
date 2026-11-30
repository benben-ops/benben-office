#!/usr/bin/env bash
# apply-telegram-patch.sh — v1.1 (2026-09-08) — centrala/patches
# ÚČEL: aplikovať telegram-0.0.7-permission-detail-v2.patch na cache pluginu telegram (výzva Allow/Deny v Telegrame zobrazí
#       názov nástroja + popis už v prvej správe; „See more" ostáva na plný JSON vstupu).
# v1.1: PATCH → -v2 (len popis, bez skráteného vstupu — voľba usera 8. 9. 13:36). v1 patch ostáva v adresári len ako história.
#       Prechod z v1 na v2: najprv obnoviť originál zo zálohy server.ts.bak-<ts> (md5 = ORIG_MD5), potom spustiť tento skript.
# ČÍTA: patch súbor, $PLUG/server.ts. ZAPISUJE: $PLUG/server.ts (záloha server.ts.bak-<ts> vedľa), apply.log v tomto adresári.
# NIKDY: nespúšťa bota ani claude, nemení settings.json/hooky. Reštart služby claude-telegram robí user (alebo Claude na pokyn) osobitne.
# Použitie: apply-telegram-patch.sh [--dry-run|--check]   (--check = len stav: original / applied / unknown)
# Po update pluginu (nová verzia v cache): upraviť VER + ORIG_MD5 (md5sum server.ts) a overiť, že hunk sedí (--dry-run).
set -uo pipefail
VER=0.0.7
ORIG_MD5=48d0dfb568a6108f188ff202dc228e6e          # md5 nepatchnutého server.ts (plugin 0.0.7, 2026-09-02)
HERE=$(cd "$(dirname "$0")" && pwd)
PLUG=${PLUG:-$HOME/.claude/plugins/cache/claude-plugins-official/telegram/$VER}
PATCH=$HERE/telegram-$VER-permission-detail-v2.patch
LOG=$HERE/apply.log; TS=$(date +%Y%m%d-%H%M%S)
say(){ echo "[$(date +%F' '%T)] $*" | tee -a "$LOG"; }
[ -f "$PLUG/server.ts" ] || { say "STOP: $PLUG/server.ts neexistuje (iná verzia pluginu? ls ~/.claude/plugins/cache/claude-plugins-official/telegram/)"; exit 1; }
[ -f "$PATCH" ] || { say "STOP: chýba $PATCH"; exit 1; }
CUR=$(md5sum "$PLUG/server.ts" | cut -c1-32)
if patch -p1 -d "$PLUG" -R --dry-run -s < "$PATCH" >/dev/null 2>&1; then STATE=applied
elif [ "$CUR" = "$ORIG_MD5" ]; then STATE=original
elif patch -p1 -d "$PLUG" --dry-run -s < "$PATCH" >/dev/null 2>&1; then STATE=original-other-md5
else STATE=unknown; fi
case "${1:-}" in
  --check) echo "stav: $STATE (md5 $CUR)"; exit 0;;
  --dry-run) say "DRY stav=$STATE md5=$CUR"; [ "$STATE" = applied ] && { say "DRY: už aplikované, nič by sa nemenilo"; exit 0; }; patch -p1 -d "$PLUG" --dry-run < "$PATCH"; exit $?;;
  "") ;;
  *) echo "použitie: $0 [--dry-run|--check]"; exit 2;;
esac
[ "$STATE" = applied ] && { say "už aplikované (md5 $CUR) — nič nemením"; exit 0; }
[ "$STATE" = unknown ] && { say "STOP: server.ts nezodpovedá originálu $VER ani patchu (md5 $CUR) — nová verzia pluginu? over hunk ručne"; exit 1; }
[ "$STATE" = original-other-md5 ] && say "WARN: md5 $CUR ≠ očakávaný originál $ORIG_MD5, ale hunk sedí — pokračujem"
BAK="$PLUG/server.ts.bak-$TS"; cp -a "$PLUG/server.ts" "$BAK" || { say "STOP: záloha zlyhala"; exit 1; }
if ! patch -p1 -d "$PLUG" < "$PATCH" >>"$LOG" 2>&1; then say "STOP: patch zlyhal — obnovujem zálohu"; cp -a "$BAK" "$PLUG/server.ts"; exit 1; fi
# syntax check bez spustenia bota: bun build len transpiluje (žiadny import runtime, žiadne sieťové volanie)
OUT=$(mktemp -d); if ! "$HOME/.bun/bin/bun" build "$PLUG/server.ts" --target=bun --outdir="$OUT" >>"$LOG" 2>&1; then say "STOP: bun build (syntax) zlyhal — obnovujem zálohu $BAK"; cp -a "$BAK" "$PLUG/server.ts"; rm -rf "$OUT"; exit 1; fi; rm -rf "$OUT"
say "OK: patch aplikovaný na $PLUG/server.ts (záloha $BAK, nový md5 $(md5sum "$PLUG/server.ts" | cut -c1-32)). Ďalej: systemctl --user restart claude-telegram"
