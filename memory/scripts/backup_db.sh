#!/usr/bin/env bash
# LIDA backup — pull, export snapshot, commit + push to git.
# Idempotent: if no snapshot change, no commit (avoids empty diffs).
set -euo pipefail

# v2 (26. 10. 2026): cron nemá SSH_AUTH_SOCK → git@github.com "Permission denied (publickey)" (log 22.–25. 10.).
# Ak chýba, použi socket kľúčenky prihláseného usera (rovnaký, aký majú systemd --user služby).
if [ -z "${SSH_AUTH_SOCK:-}" ] && [ -S "/run/user/$(id -u)/keyring/ssh" ]; then
  export SSH_AUTH_SOCK="/run/user/$(id -u)/keyring/ssh"
fi

# Find repo root from script location (cron-safe; doesn't depend on cwd)
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

LOG_FILE="${REPO_DIR}/logs/backup.log"
mkdir -p "${REPO_DIR}/logs"

log() { echo "[$(date -u '+%Y-%m-%dT%H:%M:%SZ')] $1" | tee -a "$LOG_FILE"; }

log "=== LIDA backup START ($(hostname)) ==="

# 1. Pull first (clean state pred export) — abort ak conflict
log "git pull --rebase origin main..."
git pull --rebase origin main 2>&1 | tee -a "$LOG_FILE" || {
  log "⚠️ pull failed — try git rebase --abort + skip this run"
  git rebase --abort 2>/dev/null || true
  exit 1
}

# 2. Export snapshot (CSV.gz, overwrites today's file if exists)
log "Exporting snapshot..."
python3 scripts/export_snapshot.py 2>&1 | tee -a "$LOG_FILE"

# 3. Stage snapshots/ — if nothing changed, skip commit
git add snapshots/
if git diff --cached --quiet; then
  log "No snapshot diff (today already exported with same content) — skip commit"
  exit 0
fi

# 4. Commit + push
DEVICE=$(python3 -c "import json; print(json.load(open('config/identity.json')).get('device_id','unknown'))" 2>/dev/null || echo unknown)
DATE=$(date -u '+%Y-%m-%d')
git commit -q -m "snapshot: ${DEVICE} ${DATE}"
log "git push origin main..."
git push origin main 2>&1 | tee -a "$LOG_FILE"

log "=== LIDA backup COMPLETE ==="
