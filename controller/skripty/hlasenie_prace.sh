#!/bin/bash
# hlasenie_prace.sh v2 — hlásenie „pracujem" na Telegram každé 3 minúty počas dlhej práce (pokyn správcu 18. 11. 2026, TG).
# v2 (19. 11. 2026): hlásenie musí byť PRAVDIVÉ. V noci 18./19. 11. agenti spadli a v1 ďalej 2 hodiny písala „pracujem",
#   lebo len opakovala text zo súboru. Teraz skript overuje, že sa v sledovaných priečinkoch naozaj niečo mení:
#   - ak sa STOJ_MIN minút nezmenil žiadny súbor, pošle JEDNO upozornenie „práca zrejme stojí" a skončí;
#   - hlásenie vždy uvádza, pred koľkými minútami bola posledná zmena súboru.
# Použitie:  bash hlasenie_prace.sh <súbor_so_stavom> <priečinok> [<priečinok> ...]
#   <súbor_so_stavom>  text fázy (centrála ho prepisuje); keď súbor zmizne, skript skončí (práca dokončená)
#   <priečinok>        kde pracujú agenti (projekt, scratchpad) – podľa zmien súborov sa pozná, že práca žije
# Najviac 40 hlásení (2 hodiny). Posiela cez tg_ask.py --no-open (nemení otvorenú otázku).
set -u
STAV="${1:?chýba súbor so stavom}"; shift
[ "$#" -ge 1 ] || { echo "chýba aspoň jeden sledovaný priečinok" >&2; exit 2; }
STOJ_MIN=9
TU="$(cd "$(dirname "$0")" && pwd)"
START=$(date +%s)
SPRAVA="$(dirname "$STAV")/.hlasenie_prace.sprava"

posli() { printf '%s' "$1" > "$SPRAVA"; python3 "$TU/tg_ask.py" "@$SPRAVA" --no-open >/dev/null 2>&1; }

for i in $(seq 1 40); do
  sleep 180
  [ -f "$STAV" ] || exit 0
  MIN=$(( ( $(date +%s) - START ) / 60 ))
  # najnovšia zmena súboru v sledovaných priečinkoch (bez .git, __pycache__ a tohto stavového súboru)
  POSL=$(find "$@" -type f -not -path '*/.git/*' -not -path '*/__pycache__/*' -not -name "$(basename "$STAV")" -not -name '.hlasenie_prace.sprava' \
           -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -1)
  if [ -z "$POSL" ]; then VEK=9999; MENO="(žiadny súbor)"; else
    VEK=$(( ( $(date +%s) - $(printf '%s' "$POSL" | cut -d' ' -f1 | cut -d. -f1) ) / 60 )); MENO=$(basename "$(printf '%s' "$POSL" | cut -d' ' -f2-)"); fi
  if [ "$VEK" -ge "$STOJ_MIN" ]; then
    posli "⚠️ Práca zrejme STOJÍ ($(date +%H:%M)): už $VEK minút sa nezmenil žiadny súbor. Posledný: $MENO. Hlásenia končím – centrála to musí preveriť. Úloha bola: $(cat "$STAV")"
    exit 3
  fi
  posli "⏳ Pracujem ($(date +%H:%M), ${MIN}. minúta): $(cat "$STAV")
posledná zmena súboru pred $VEK min: $MENO"
done
posli "⚠️ Hlásenia končia po 2 hodinách ($(date +%H:%M)) – práca stále nie je označená ako dokončená. Centrála to musí preveriť."
