#!/usr/bin/env bash
# sys01_plugin_inline_buttons.sh (30. 9. 2026) — úprava pluginu Telegram (Claude Code) pre inline tlačidlá odpovedí.
# Spúšťa správca (nie Claude). Čo robí: záloha server.ts → vloží handler pre callback data "ask:<text>" → overí build (bun).
# Po skripte: v Claude Code spustiť /mcp → reconnect telegram.
set -euo pipefail
P="$HOME/.claude/plugins/cache/claude-plugins-official/telegram/0.0.7/server.ts"
[ -f "$P" ] || { echo "server.ts nenájdený: $P"; exit 1; }
grep -q "ask:" "$P" && { echo "už upravené (obsahuje ask:)"; exit 0; }
cp "$P" "$P.bak-$(date +%Y%m%d-%H%M%S)-inline"
python3 - "$P" <<'PYEOF'
import sys
p = sys.argv[1]; s = open(p, encoding="utf-8").read()
old = "bot.on('callback_query:data', async ctx => {\n  const data = ctx.callbackQuery.data\n"
new = old + """  // 2026-09-30 (B. Šablón): inline odpovede na otázky Claude — data "ask:<text>" → text sa doručí ako správa usera
  // (rovnaký gate/allowFrom ako pri texte) a tlačidlá zo správy zmiznú (správa sa doplní o "✅ <odpoveď>").
  if (data.startsWith('ask:')) {
    const answer = data.slice(4)
    await ctx.answerCallbackQuery({ text: answer.slice(0, 60) }).catch(() => {})
    const orig = ctx.callbackQuery.message
    if (orig && 'text' in orig && typeof orig.text === 'string') {
      await ctx.editMessageText(`${orig.text}\\n\\n✅ ${answer}`, { reply_markup: { inline_keyboard: [] } }).catch(() => {})
    } else {
      await ctx.editMessageReplyMarkup({ reply_markup: { inline_keyboard: [] } }).catch(() => {})
    }
    await handleInbound(ctx, answer, undefined)
    return
  }
"""
assert old in s, "vzor callback handlera nenájdený – plugin má inú verziu"
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1)); print("server.ts upravený")
PYEOF
if command -v bun >/dev/null 2>&1; then (cd "$(dirname "$P")" && bun build server.ts --target=bun --outfile=/tmp/server_check.js >/dev/null && echo "bun build OK" && rm -f /tmp/server_check.js) || { echo "bun build ZLYHAL – obnov zálohu: cp $P.bak-*-inline $P"; exit 2; }; else echo "bun nie je v PATH – build neoverený (plugin ho skompiluje pri štarte)"; fi
echo "HOTOVO. Teraz v Claude Code: /mcp → telegram → reconnect. Potom test: skripty/tg_ask.py \"Test\" \"ok test\" --inline"
