#!/usr/bin/env bash
# sys01-system.sh - steps C3, C6 and C11 of INSTALL.md: the ONLY script of the installation that needs the rights of the
# system administrator. A person reads it and runs it; the installer (Claude Code) runs it only WITHOUT --apply.
# Usage: install/sys01-system.sh [--apply] [--linger] [--programs] [--web] [--firewall] [--no-dns-check] [--account NAME] [--answers FILE]
#   Without --apply (the default) it is a CHECK: it changes nothing, needs no special rights and prints what is in place,
#   what is missing and the exact commands the run with --apply would execute.
#   With --apply it must run as root (sudo bash install/sys01-system.sh --apply) and executes exactly those commands.
#   Steps - no step named = every step that applies; each can be named alone; a second run changes nothing:
#     --linger    the services of the account start after a restart of the machine without a sign-in (loginctl enable-linger)
#     --programs  the missing ones of tmux, unzip, git (the controller and the update need them), from the packages of the system
#     --web       public access only: the web server Caddy in front of the service; it obtains and renews the certificate itself
#     --firewall  public access only: when the firewall ufw is on, ports 80 and 443 are allowed; no other rule is touched,
#                 a firewall is never turned on and the port of the service stays reachable from this machine only
#   --account NAME   the account the office runs under (default: the owner of the installation folder)
#   --no-dns-check   only when the public name reaches this machine through an address it does not carry itself (router)
#   The answers come from install/answers.json (step C2): access, public_host, port. Nothing is asked twice and nothing is
#   invented: a missing or wrong answer = one sentence and exit code 2.
#   Web server: /etc/caddy/Caddyfile is written only when it is missing, is the untouched file of the package, or was written
#   by this script - always after a backup. A file that already does the same work is kept. Any other content belongs to
#   someone else: the script stops before it changes anything.
#   The public name must point to this machine in DNS first - Caddy cannot obtain the certificate otherwise. The script
#   cannot write the DNS record; it only checks it.
# Exit code: 0 in place (check) or applied · 3 check: --apply has something to do · 1 stopped, reason printed · 2 answers or usage.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; R="$(cd "$HERE/.." && pwd)"; ANSWERS="$HERE/answers.json"
APPLY=0; DNS=1; ACCOUNT=""; STEPS=""; ARGS=""; TODO=0; BLOCK=0; APT_DONE=0
CADDYFILE=/etc/caddy/Caddyfile   # HARDCODED: the file the Caddy package of the system reads
MARK="# BenBen Office - written by install/sys01-system.sh, which rewrites this file. Delete this line to make the file yours."
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=1; shift ;;
    --linger|--programs|--web|--firewall) STEPS="$STEPS ${1#--}"; ARGS="$ARGS $1"; shift ;;
    --no-dns-check) DNS=0; ARGS="$ARGS $1"; shift ;;
    --account|--answers) [ $# -ge 2 ] || { echo "$1 needs a value"; exit 2; }
      [ "$1" = --account ] && ACCOUNT="$2" || ANSWERS="$2"; ARGS="$ARGS $1 $2"; shift 2 ;;
    *) echo "unknown option: $1"; exit 2 ;;
  esac
done
# only for the tests of the check mode: another place of the Caddy file; a run with --apply always uses the real one
[ "$APPLY" -eq 0 ] && CADDYFILE="${OFFICE_SYS01_CADDYFILE:-$CADDYFILE}"
if [ "$APPLY" -eq 1 ] && [ "$(id -u)" -ne 0 ]; then
  echo "--apply needs the rights of the system administrator; nothing changed. Read this script, then run:"
  echo "  sudo bash $HERE/sys01-system.sh --apply$ARGS"; exit 2
fi
row() { printf '%-34s %s\n' "$1" "$2"; }
has() { case " $STEPS " in *" $1 "*) return 0 ;; esac; return 1; }
run() {   # the only place a command is executed: check = printed; apply = printed and executed, a failure stops the script
  [ "${NOCOUNT:-0}" = 1 ] || TODO=1
  if [ "$APPLY" -eq 0 ]; then echo "    would run: $*"; return 0; fi
  echo "    running: $*"
  "$@" || { echo "FAILED (exit code $?): $* - stopped. What ran above stays; remove the cause and run the script again."; exit 1; }
}
block() {   # something the script must not solve by itself: apply stops at once, check goes on and ends with exit code 1
  echo "    STOP: $1"
  [ "$APPLY" -eq 1 ] && { echo "Stopped. Remove the cause and run the script again."; exit 1; }
  BLOCK=1
}
packages() {   # packages <name...> - the packages of the system (apt); the list of packages is refreshed once per run
  command -v apt-get >/dev/null 2>&1 || { block "the package tool apt-get is not on this machine - add by hand: $*"; return 0; }
  [ "$APT_DONE" -eq 1 ] || { run apt-get update; APT_DONE=1; }
  run env DEBIAN_FRONTEND=noninteractive apt-get install -y "$@"
}

# 1) the account and the answers - nothing is invented
[ -n "$ACCOUNT" ] || ACCOUNT="$(stat -c '%U' "$R" 2>/dev/null || true)"
{ [ -n "$ACCOUNT" ] && [ "$ACCOUNT" != UNKNOWN ] && id -u "$ACCOUNT" >/dev/null 2>&1; } \
  || { echo "the account of the office could not be determined (owner of $R: '${ACCOUNT:-unknown}') - name it with --account NAME; nothing changed"; exit 2; }
[ "$(id -u "$ACCOUNT")" -ne 0 ] || { echo "the office must not run under root (owner of $R) - name its account with --account NAME; nothing changed"; exit 2; }
[ -f "$ANSWERS" ] || { echo "$ANSWERS is missing - the questionnaire (step C2 of INSTALL.md) was not recorded; nothing changed"; exit 2; }
PARSED="$(python3 -I - "$ANSWERS" "$R/core/config/settings.json" <<'PY_EOF'
import json, re, sys
HOST = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")   # the same shape 25-settings.sh accepts
def stop(text):
    sys.exit(text + " - correct install/answers.json and run this script again; nothing changed")
try:
    a = json.load(open(sys.argv[1], encoding="utf-8"))
except (OSError, ValueError) as e:
    stop("cannot read the answers (%s)" % e)
if not isinstance(a, dict):
    stop("the answers must be one JSON object")
acc = " ".join(str(a.get("access") or "").split()).lower()
if "network" in acc or acc == "lan":
    stop("access: the local network is planned and not supported by this version (expected: local or public)")
if "public" not in acc and ("local" in acc or "this machine" in acc):
    print("local - -"); sys.exit(0)
if "public" not in acc:
    stop("access: " + ("not answered" if not acc else "answer %r not understood (expected: local or public)" % (a.get("access"),)))
host = a.get("public_host")
host = host.strip().lower() if isinstance(host, str) else ""
if not HOST.fullmatch(host):
    stop("access is public, but public_host %s a plain public name (example: office.example.com, without https:// and without a path)"
         % ("is not answered; it must be" if a.get("public_host") is None else "%r is not" % (a.get("public_host"),)))
port = a.get("port")
if port is None:
    stop("port: not answered (the web server must know the port of the service)")
if isinstance(port, bool) or not isinstance(port, int) or not 1024 < port < 65536:
    stop("port %r is not a whole number between 1025 and 65535" % (port,))
try:
    real = json.load(open(sys.argv[2], encoding="utf-8"))["server"]["port"]
except Exception:
    real = None   # the core is not installed yet, or its settings cannot be read by this account
if real is not None and real != port:
    stop("port: the answers say %s, but the service is set to %s (core/config/settings.json)" % (port, real))
print("public", host, port)
PY_EOF
)" || exit 2
read -r ACCESS HOST PORT <<EOF
$PARSED
EOF
if [ -z "$STEPS" ]; then
  STEPS="linger programs"; [ "$ACCESS" = public ] && STEPS="$STEPS web firewall"
elif [ "$ACCESS" != public ] && { has web || has firewall; }; then
  echo "access is 'local' (this machine only) - the web server and the firewall are set up only for public access."
  echo "Change access and public_host in install/answers.json first (step C2 of INSTALL.md); nothing changed"; exit 2
fi
[ "$APPLY" -eq 1 ] && echo "MODE: apply - the commands below are executed" || echo "MODE: check - nothing is changed"
row "account of the office" "$ACCOUNT"
if [ "$ACCESS" = public ]; then row "access (from the answers)" "public name $HOST -> 127.0.0.1:$PORT"; else row "access (from the answers)" "this machine only - no web server, no certificate, no firewall rule"; fi

# 2) public access: what must hold BEFORE anything is changed
# admin off: Caddy otherwise listens on localhost:2019 without a sign-in and any local process could replace its whole
# configuration there. Without that interface a change is taken over only by a restart of Caddy (a reload needs it).
WANT="$(printf '%s\n{\n\tadmin off\n}\n%s {\n\treverse_proxy 127.0.0.1:%s\n}' "$MARK" "$HOST" "$PORT")"
caddy_file() {   # prints: absent · ours · ours-other · package · same-work · foreign · unreadable
  [ -e "$CADDYFILE" ] || { echo absent; return; }
  [ -r "$CADDYFILE" ] || { echo unreadable; return; }
  if grep -qxF "$MARK" "$CADDYFILE"; then [ "$(cat "$CADDYFILE")" = "$WANT" ] && echo ours || echo ours-other; return; fi
  local sum; sum="$(dpkg-query -W -f='${Conffiles}\n' caddy 2>/dev/null | awk -v f="$CADDYFILE" '$1 == f {print $2}')"
  [ -n "$sum" ] && [ "$sum" = "$(md5sum < "$CADDYFILE" | cut -d' ' -f1)" ] && { echo package; return; }
  if grep -Eq "^[[:space:]]*(https://)?${HOST//./\\.}(:443)?[[:space:]]*\{?[[:space:]]*$" "$CADDYFILE" \
    && grep -Eq "reverse_proxy[[:space:]]+(127\.0\.0\.1|localhost):$PORT([[:space:]]|$)" "$CADDYFILE"; then echo same-work; return; fi
  echo foreign
}
foreign() {
  block "$CADDYFILE has content that this script did not write ($1). It is not changed. Add these lines to it yourself, or move your content away and run the script again:"
  printf '%s\n' "$WANT" | sed -e 1d -e 's/^/        /'
  echo "        (the block with \"admin off\" belongs to the top of the file, as its global options; with it Caddy takes a change of the file over only after a restart, not after a reload)"
}
if has web; then
  MY="$(ip -o addr show scope global 2>/dev/null | awk '{sub(/\/.*/, "", $4); print $4}' | sort -u | tr '\n' ' ')"
  NAME="$(getent ahosts "$HOST" 2>/dev/null | awk '{print $1}' | sort -u | tr '\n' ' ')"
  MY="${MY% }"; NAME="${NAME% }"; HIT=0; for a in $NAME; do case " $MY " in *" $a "*) HIT=1 ;; esac; done
  if [ "$DNS" -eq 0 ]; then row "public name in DNS" "not checked (--no-dns-check); $HOST -> ${NAME:-no address}"
  elif [ "$HIT" -eq 1 ]; then row "public name in DNS" "$HOST points to this machine ($NAME)"
  elif [ -z "$NAME" ]; then
    row "public name in DNS" "$HOST HAS NO ADDRESS"
    block "at the provider of the domain add a record of type A: $HOST -> the public address of this machine (it carries: ${MY:-could not be determined}). Then run the script again."
  else
    row "public name in DNS" "$HOST POINTS ELSEWHERE ($NAME); this machine carries: ${MY:-could not be determined}"
    block "correct the record of type A of $HOST. If the name reaches this machine through an address the machine does not carry itself (router, address translation), run the script with --no-dns-check."
  fi
  if ! command -v ss >/dev/null 2>&1; then row "ports 80 and 443" "could not be determined (the program ss is missing)"
  elif systemctl is-active --quiet caddy 2>/dev/null; then row "ports 80 and 443" "held by Caddy, which runs"
  elif ss -ltnH 2>/dev/null | awk '{print $4}' | grep -Eq ':(80|443)$'; then
    row "ports 80 and 443" "IN USE by another program"
    block "another web server already listens on port 80 or 443 - Caddy could not start next to it. This script does not touch it; set the public name up in that web server (target 127.0.0.1:$PORT), or stop it first."
  else row "ports 80 and 443" "free"; fi
  case "$(caddy_file)" in foreign) foreign "another configuration" ;; unreadable) foreign "it cannot be read by this account" ;; esac
fi

# 3) lingering: the user services start after a restart of the machine without a sign-in
if has linger; then
  if loginctl show-user "$ACCOUNT" -p Linger 2>/dev/null | grep -q 'Linger=yes' || [ -e "/var/lib/systemd/linger/$ACCOUNT" ]; then
    row "start after machine restart" "lingering on for $ACCOUNT - nothing to do"
  else row "start after machine restart" "LINGERING OFF for $ACCOUNT"; run loginctl enable-linger "$ACCOUNT"; fi
fi

# 4) programs the controller and the update need
if has programs; then
  MISSING=""; for p in tmux unzip git; do command -v "$p" >/dev/null 2>&1 || MISSING="$MISSING $p"; done
  # $MISSING unquoted on purpose: one word per package
  if [ -z "$MISSING" ]; then row "programs tmux, unzip, git" "present - nothing to do"; else row "programs tmux, unzip, git" "MISSING:$MISSING"; packages $MISSING; fi
fi

# 5) web server Caddy with the certificate
write_caddy_file() {
  local bak="" n=1
  TODO=1
  [ "$APPLY" -eq 1 ] && echo "    writing $CADDYFILE:" || echo "    would write $CADDYFILE (an existing file is copied to Caddyfile.bak-<time> first):"
  printf '%s\n' "$WANT" | sed 's/^/        /'
  if [ "$APPLY" -eq 0 ]; then echo "    would run: caddy validate --config $CADDYFILE --adapter caddyfile"; return 0; fi
  mkdir -p "$(dirname "$CADDYFILE")" || exit 1
  if [ -e "$CADDYFILE" ]; then
    bak="$CADDYFILE.bak-$(date '+%Y%m%d-%H%M%S')"
    while [ -e "$bak" ]; do n=$((n + 1)); bak="$CADDYFILE.bak-$(date '+%Y%m%d-%H%M%S')-$n"; done   # an older backup is never overwritten
    cp -p "$CADDYFILE" "$bak" || { echo "FAILED: the backup $bak could not be written - nothing changed"; exit 1; }
    echo "    backup of the previous file: $bak"
  fi
  printf '%s\n' "$WANT" > "$CADDYFILE.tmp" && chmod 644 "$CADDYFILE.tmp" && mv "$CADDYFILE.tmp" "$CADDYFILE" \
    || { echo "FAILED: $CADDYFILE could not be written"; exit 1; }
  echo "    running: caddy validate --config $CADDYFILE --adapter caddyfile"
  if ! caddy validate --config "$CADDYFILE" --adapter caddyfile >/dev/null 2>&1; then
    if [ -n "$bak" ]; then cp -p "$bak" "$CADDYFILE"; else rm -f "$CADDYFILE"; fi
    echo "FAILED: Caddy does not accept the written file - the previous state was put back and the web server was not touched. Stopped."; exit 1
  fi
}
if has web; then
  FRESH=0; CHANGED=0
  if command -v caddy >/dev/null 2>&1; then row "web server Caddy" "installed"; else row "web server Caddy" "NOT INSTALLED"; packages caddy; FRESH=1; fi
  STATE="$(caddy_file)"
  # check, Caddy not installed yet: its package brings its own sample file, which the run with --apply then replaces
  [ "$APPLY" -eq 0 ] && [ "$FRESH" -eq 1 ] && [ "$STATE" = absent ] && STATE=package
  case "$STATE" in
    ours) row "Caddy file" "written by this script, up to date - nothing to do" ;;
    same-work) row "Caddy file" "not written by this script, but it already sends $HOST to 127.0.0.1:$PORT - kept as is" ;;
    foreign) [ "$APPLY" -eq 1 ] && foreign "another configuration" || row "Caddy file" "SOMEONE ELSE'S CONTENT - not changed (see STOP above)" ;;
    unreadable) [ "$APPLY" -eq 1 ] && foreign "it cannot be read" || row "Caddy file" "CANNOT BE READ - not changed (see STOP above)" ;;
    absent) row "Caddy file" "MISSING"; write_caddy_file; CHANGED=1 ;;
    package) row "Caddy file" "the sample file of the package - replaced after a backup"; write_caddy_file; CHANGED=1 ;;
    ours-other) row "Caddy file" "written by this script for another name or port, or by its older version - rewritten after a backup"; write_caddy_file; CHANGED=1 ;;
  esac
  if [ "$STATE" != foreign ] && [ "$STATE" != unreadable ]; then
    systemctl is-enabled --quiet caddy 2>/dev/null || run systemctl enable caddy
    if [ "$CHANGED" -eq 1 ] || ! systemctl is-active --quiet caddy 2>/dev/null; then run systemctl restart caddy
    else row "Caddy service" "enabled and running - nothing to do"; fi
  fi
fi

# 6) firewall of this machine (ufw): only ports 80 and 443; a firewall is never turned on here
if has firewall; then
  allowed() { ufw status 2>/dev/null | grep -Eq "^$1(/tcp)?[[:space:]]+ALLOW"; }
  if ! command -v ufw >/dev/null 2>&1 && [ ! -x /usr/sbin/ufw ]; then row "firewall ufw" "not installed - nothing to do on this machine"
  elif ! grep -qs '^ENABLED=yes' /etc/ufw/ufw.conf; then row "firewall ufw" "installed, turned off - nothing changed"
  elif [ "$(id -u)" -ne 0 ]; then
    row "firewall ufw" "on; its rules can be read only by the system administrator - could not be determined"
    echo "    (allowing a port that is already allowed changes nothing; this alone does not make the check end with code 3)"
    NOCOUNT=1 run ufw allow 80/tcp; NOCOUNT=1 run ufw allow 443/tcp
  else
    for p in 80 443; do if allowed "$p"; then row "firewall ufw, port $p" "allowed - nothing to do"; else row "firewall ufw, port $p" "NOT ALLOWED"; run ufw allow "$p/tcp"; fi; done
  fi
  echo "    A firewall outside this machine (at the provider of the server, on a router) must allow ports 80 and 443 too - set it there."
fi

# 7) the result
echo
if [ "$APPLY" -eq 1 ]; then
  echo "APPLIED. Check the result without the rights of the administrator: bash $HERE/sys01-system.sh"
  has web && echo "Caddy obtains the certificate at its start (up to a minute): https://$HOST/api/health must then answer. If it does not: journalctl -u caddy"
  exit 0
fi
[ "$BLOCK" -eq 0 ] || { echo "CHECK: nothing was changed. The run with --apply would STOP for the reasons marked STOP above - remove them first."; exit 1; }
if [ "$TODO" -eq 1 ]; then
  printf '%s\n  %s\n' "CHECK: nothing was changed. The system administrator reads this script and then runs exactly this:" "sudo bash $HERE/sys01-system.sh --apply$ARGS"; exit 3
fi
if has web && python3 -I -c 'import sys, urllib.request; sys.exit(0 if urllib.request.urlopen("https://%s/api/health" % sys.argv[1], timeout=8).status == 200 else 1)' "$HOST" 2>/dev/null; then
  row "public address" "https://$HOST/api/health answers"
elif has web; then row "public address" "https://$HOST/api/health DOES NOT ANSWER from this machine (certificate not issued yet, or a firewall outside this machine)"; fi
echo "CHECK: everything this script sets up is in place - nothing to run."
exit 0
