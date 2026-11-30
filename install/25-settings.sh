#!/usr/bin/env bash
# 25-settings.sh - step C6 of INSTALL.md, after 20-core.sh: write the answers of the questionnaire (install/answers.json,
# step C2) into the installation settings core/config/local-defaults.json. No root. Safe to run again.
# Usage: install/25-settings.sh [--answers FILE]
#   Only MISSING keys are written; a key that already exists is never changed (a different value is reported and kept).
#   The file is backed up first (local-defaults.json.bak-<time>, mode 600) and stays mode 600. When there is nothing to
#   add, nothing is written and no backup is made.
# Keys written (answer in answers.json -> key of the settings):
#   installation_name            -> instalacia.nazov        name of the installation in the texts of mails and notices
#   organisation                 -> org.name                name of the organisation in the tasks for the AI
#   access = "public" + public_host -> server.public_base   "https://<public_host>": base of the links (password link, notices)
#   access (local / public)      -> auth.allowed_origins    hosts a write request may come from
#   companies (list of names)    -> dokumenty.firmy         companies of the module Dokumenty (key -> name)
#   always                       -> ui.mobile_offer = "1"   offer of the mobile view on a narrow display
#   always                       -> ai.motor_ui = "1"       card Settings > AI engine can sign in, test and change the payment
#   language = "en"              -> ui.language = "en"      language of the installation (screens, notices, first filling)
#                                -> ai.jazyk_vystupov = "en" language in which the AI writes texts for people (only when ui.language
#                                   is missing or already en: an installation that keeps another language keeps the AI with it)
#   language = "sk" or missing   -> nothing written         Slovak is the default of the product (ui.language "sk", AI follows it)
#   The database is filled in when 20-core.sh creates it, in the language the settings say at that moment: an English
#   installation passes --language en to 20-core.sh (INSTALL.md C6); when this script is the first to write ui.language = en,
#   a line says that the first filling stayed Slovak (rows that exist are never translated afterwards).
# An answer that is missing in answers.json is NOT replaced by an invented value: the key is not written and a line says so.
# The file of the answers is narrowed to mode 600 when it is more open (it carries the name and the address of the administrator).
# Not run by update.sh: the two switches of an existing installation are the administrator's decision.
# The core reads the settings at start - restart it afterwards when it already runs.
set -eu
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"; CORE="$(cd "$HERE/../core" && pwd)"; ANSWERS="$HERE/answers.json"
while [ $# -gt 0 ]; do case "$1" in --answers) ANSWERS="$2"; shift 2 ;; *) echo "unknown option: $1"; exit 2 ;; esac; done
[ -f "$CORE/config/settings.json" ] || { echo "core/config/settings.json is missing - run 20-core.sh first"; exit 2; }
[ -f "$CORE/config/local-defaults.json" ] || { echo "core/config/local-defaults.json is missing - run 20-core.sh with --admin-name and --admin-email first"; exit 2; }
[ -f "$ANSWERS" ] || { echo "$ANSWERS is missing - the questionnaire (step C2 of INSTALL.md) was not recorded; nothing written"; exit 2; }
# the answers carry the name and the address of the administrator: the file belongs to this account only (INSTALL.md C2)
MODE="$(stat -c '%a' "$ANSWERS" 2>/dev/null || echo "")"
if [ -n "$MODE" ] && [ "$MODE" != 600 ] && [ "$MODE" != 400 ]; then
  if chmod 600 "$ANSWERS" 2>/dev/null; then echo "answers: mode of $(basename "$ANSWERS") narrowed from $MODE to 600 (readable by this account only)"
  else echo "ATTENTION: $(basename "$ANSWERS") has mode $MODE and could not be narrowed to 600 - do it by hand: chmod 600 $ANSWERS"; fi
fi
python3 - "$CORE/config/local-defaults.json" "$ANSWERS" <<'PY_EOF'
import json, os, re, shutil, sys, time, unicodedata
path, answers = sys.argv[1], sys.argv[2]
try:
    a = json.load(open(answers, encoding="utf-8"))
    d = json.load(open(path, encoding="utf-8"))
except ValueError as e:
    sys.exit("cannot read the answers or the settings (not valid JSON): %s - nothing written" % e)
if not isinstance(a, dict) or not isinstance(d, dict):
    sys.exit("the answers and the settings must be JSON objects - nothing written")
HOST = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")   # a public name: letters, digits, hyphens, at least one dot
KEY = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")                                            # the same shape the module Dokumenty accepts
want, notes = {}, []


def text(key):
    v = a.get(key)
    return " ".join(v.split()) if isinstance(v, str) else ""


def company_key(name, used):
    k = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    k = re.sub(r"[^a-z0-9]+", "-", k).strip("-")[:40].strip("-") or "company"
    base, n = k, 1
    while k in used:
        n += 1
        k = (base[:40 - len(str(n)) - 1] + "-" + str(n))
    return k


if text("installation_name"):
    want["instalacia.nazov"] = text("installation_name")
else:
    notes.append("installation_name: not answered - instalacia.nazov not written (the general name of the product applies)")
if text("organisation"):
    want["org.name"] = text("organisation")
else:
    notes.append("organisation: not answered - org.name not written")

acc = text("access").lower()
if "public" in acc:
    host = text("public_host").lower()
    if not HOST.fullmatch(host):
        sys.exit("access is public, but public_host %r is not a plain public name (example: office.example.com, without https:// "
                 "and without a path) - correct install/answers.json and run this script again; nothing written" % text("public_host"))
    want["server.public_base"] = "https://" + host
    want["auth.allowed_origins"] = host + ",127.0.0.1,localhost"
elif "network" in acc or acc == "lan":
    want["auth.allowed_origins"] = "127.0.0.1,localhost"
    notes.append("access: local network is planned, not supported by this version - written as for this machine only")
elif "local" in acc or "this machine" in acc:
    want["auth.allowed_origins"] = "127.0.0.1,localhost"
    notes.append("access: this machine only - server.public_base not written (the link for setting a password works only on this machine)")
else:
    notes.append("access: %s - server.public_base and auth.allowed_origins not written"
                 % ("not answered" if not acc else "answer %r not understood (expected: local or public)" % text("access")))

comp = a.get("companies")
if isinstance(comp, str):
    comp = [comp]
if isinstance(comp, list):
    firmy = {}
    for name in comp:
        name = " ".join(str(name).split())
        if name:
            firmy[company_key(name, firmy)] = name
    if firmy and all(KEY.fullmatch(k) for k in firmy):
        want["dokumenty.firmy"] = firmy
    else:
        notes.append("companies: the list is empty - dokumenty.firmy not written (the module Dokumenty says the companies are not set)")
else:
    notes.append("companies: not answered - dokumenty.firmy not written (the module Dokumenty says the companies are not set)")

lang = text("language").lower()
if lang in ("en", "english"):
    want["ui.language"] = "en"
    if str(d.get("ui.language") or "en").strip().lower() == "en":   # existujúci iný jazyk inštalácie ostáva – AI s ním
        want["ai.jazyk_vystupov"] = "en"
elif lang and lang not in ("sk", "slovak"):
    notes.append("language: answer %r not understood (expected sk or en) - ui.language not written (Slovak applies)" % text("language"))

want["ui.mobile_offer"] = "1"   # HARDCODED default of the product: offer of the mobile view on
want["ai.motor_ui"] = "1"       # HARDCODED default of the product: card Settings > AI engine active

new = [k for k in want if k not in d]
for k in want:
    if k in d and d[k] != want[k]:
        print("setting %s already exists with another value - kept as is" % k)
if "ui.language" in new:
    notes.append("ATTENTION: ui.language = en was not in the settings when 20-core.sh created the database - its first filling "
                 "(communication profiles, mail rules, the register of automations) stayed Slovak and is not translated afterwards; "
                 "on a new installation run 20-core.sh with --language en before the database is created (INSTALL.md C6)")
for n in notes:
    print(n)
if not new:
    print("Installation settings: nothing to add (%d of %d keys already present)" % (len(want), len(want)))
    sys.exit(0)
bak, n = path + ".bak-" + time.strftime("%Y%m%d-%H%M%S"), 1
while os.path.exists(bak):          # two runs within one second: an older backup is never overwritten
    n += 1
    bak = "%s.bak-%s-%d" % (path, time.strftime("%Y%m%d-%H%M%S"), n)
shutil.copy2(path, bak); os.chmod(bak, 0o600)
for k in new:
    d[k] = want[k]
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(d, f, ensure_ascii=False, indent=1)
os.chmod(tmp, 0o600); os.replace(tmp, path)
print("Installation settings: added " + ", ".join(new))
print("backup of the previous file: " + os.path.basename(bak))
print("restart the core to apply them (settings are read at start)")
PY_EOF
