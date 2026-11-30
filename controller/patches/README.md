# patches — lokálne úpravy pluginu telegram (claude-plugins-official)

| Súbor | Účel |
|---|---|
| `telegram-0.0.7-permission-detail-v2.patch` | **Aktuálny.** Výzva 🔐 Permission v Telegrame = 2 riadky (nástroj + popis); plný JSON vstupu až po „See more". |
| `telegram-0.0.7-permission-detail.patch` | v1 (história, 13:26): popis + vstup skrátený na 300 zn. — nahradený v2 na žiadosť usera (13:36). |
| `apply-telegram-patch.sh` | v1.1 — aplikuje v2; idempotentné (`--check`, `--dry-run`), záloha `server.ts.bak-<ts>`, syntax cez `bun build`, log `apply.log`. |

Cache pluginu (`~/.claude/plugins/cache/claude-plugins-official/telegram/<ver>/server.ts`) sa pri update pluginu prepíše →
po update: `apply-telegram-patch.sh --check`, upraviť `VER`/`ORIG_MD5`, `--dry-run`, aplikovať, `systemctl --user restart claude-telegram`.
Vznik: 2026-09-08 (handoff office-control 13:45, §3 fix A).
