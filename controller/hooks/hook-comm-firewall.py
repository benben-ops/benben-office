#!/usr/bin/env python3
"""hook-comm-firewall.py v1.1 (19. 11. 2026; v1.0 11. 11. 2026) — Claude Code hook `PreToolUse`: komunikačný firewall, vrstva 2 (F2).
Plán: office-core/plans/plan-komunikacny-firewall-v1-2026-11-11.md. Rozhoduje ten istý modul ako služba v6
(`src/modules/comm_firewall.check`, stage="hook") nad živou DB v6 otvorenou LEN NA ČÍTANIE (sqlite `mode=ro`).
Nástroje: Gmail MCP send_message/reply/forward (adresáti to+cc+bcc, actor claude-mcp), Telegram plugin reply + tg_send
(adresát chat_id; admin chat podľa access.json allowFrom = vždy povolené bez výstupu), Bash LEN pre
`claude_case.py … act send_reply|forward|msg_send|tg_send <JSON>` (actor z `--actor <meno>` alebo env prefixu V6_ACTOR=, inak claude).
Výstup: adresát nepovolený alebo interná chyba (DB, import) → JSON permissionDecision "deny" (definitívne, aj nad allow pravidlami;
fail-closed). Povolené alebo nástroj mimo zoznamu → žiadny výstup (rozhodnú allow pravidlá / klasifikátor). Exit vždy 0.
Log: <projekt>/logs/comm-firewall-hook.jsonl (bez tiel správ, práva 600), rotácia na posledných MAX_LINES riadkov.
v1.2 (24. 11. 2026): dôvody zamietnutia z hooku v jazyku inštalácie – OFFICE_LANG → ui.language v <OFFICE_CORE_DIR>/config/
local-defaults.json → sk (dôvody z firewallu prekladá jadro); výzva na ticket bez mena osoby („po súhlase správcu“).
v1.3 (25. 11. 2026): bez OFFICE_CORE_DIR jazyk z inštalácie hooku (centrala.json v6_dir, potom core/ vedľa controller/);
rozhodnutie a fail-closed bez zmeny.
Použitie v settings: config/office-pc-settings-patch-v9.json (aplikuje user).
"""
import contextlib
import datetime
import io
import json
import os
import re
import shlex
import sqlite3
import sys

# 19. 11. 2026 (správca, TG): cesta k jadru z prostredia OFFICE_CORE_DIR (iné inštalácie); bez premennej platí pôvodná hodnota napevno (HARDCODED).
V6_DIR = (os.environ.get("OFFICE_CORE_DIR") or "").strip() or "/opt/office/office-core"
ACCESS_JSON = os.path.expanduser("~/.claude/channels/telegram/access.json")
LOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs", "comm-firewall-hook.jsonl")
MAX_LINES = 2000
USER_ID = 1
GMAIL = {"mcp__claude_ai_Gmail__send_message": "send_message", "mcp__claude_ai_Gmail__reply": "reply", "mcp__claude_ai_Gmail__forward": "forward"}
TELEGRAM = {"mcp__plugin_telegram_telegram__reply": "chat_id", "mcp__telegram__tg_send": "name"}
BASH_ACTIONS = ("send_reply", "forward", "msg_send", "tg_send")
SEPARATORS = ("&&", "||", ";", "|", "&")
CAT_RE = re.compile(r"^\$\(\s*cat\s+(/\S+?)\s*\)$")


def _jadra_pre_jazyk():
    """v1.3: kandidáti priečinka jadra LEN pre jazyk hlášok (rozhodnutie firewallu ďalej používa výhradne V6_DIR).
    Poradie: OFFICE_CORE_DIR → v6_dir z <centrála>/config/centrala.json (zapisuje install/10-controller.sh) →
    <inštalácia>/core vedľa hooku (<inštalácia>/controller/hooks/) → V6_DIR (pôvodná hodnota napevno). Nikdy nevyhodí výnimku."""
    out = []
    env = (os.environ.get("OFFICE_CORE_DIR") or "").strip()
    if env:
        out.append(env)
    try:
        ctrl = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            with open(os.path.join(ctrl, "config", "centrala.json"), encoding="utf-8") as f:
                v = str(json.load(f).get("v6_dir") or "").strip()
            if v:
                out.append(v)
        except Exception:  # noqa: BLE001 — jazyk nesmie zhodiť rozhodnutie
            pass
        out.append(os.path.join(os.path.dirname(ctrl), "core"))
    except Exception:  # noqa: BLE001
        pass
    out.append(V6_DIR)
    return out


def _jazyk():
    """v1.2/v1.3: jazyk dôvodov zamietnutia: OFFICE_LANG → ui.language prvého nájdeného jadra (_jadra_pre_jazyk) → sk.
    v1.3 (25. 11. 2026, nález R2): bez OFFICE_CORE_DIR sa jazyk zistí z inštalácie, do ktorej hook patrí. Nikdy nevyhodí výnimku."""
    kod = (os.environ.get("OFFICE_LANG") or "").strip().lower()
    if kod in ("sk", "en"):
        return kod
    for jadro in _jadra_pre_jazyk():
        try:
            with open(os.path.join(jadro, "config", "local-defaults.json"), encoding="utf-8") as f:
                kod = str(json.load(f).get("ui.language") or "").strip().lower()
        except Exception:  # noqa: BLE001 — jazyk nesmie zhodiť rozhodnutie
            continue
        if kod in ("sk", "en"):
            return kod
    return "sk"


EN = _jazyk() == "en"


def _t(sk, en):
    return en if EN else sk


class HookError(Exception):
    """Dôvod zamietnutia, ktorý vznikol v hooku (nie vo firewalle)."""


def _lst(v):
    if v is None:
        return []
    return [str(x).strip() for x in (v if isinstance(v, (list, tuple)) else str(v).split(",")) if str(x).strip()]


def _admin_chats():
    try:
        with open(ACCESS_JSON, encoding="utf-8") as f:
            return {str(x) for x in (json.load(f).get("allowFrom") or [])}
    except (OSError, ValueError):
        return set()


# ── požiadavky z tool_input ──────────────────────────────────────────────────
def requests_for(tool, ti):
    """→ zoznam {channel, actor, action, to, cc, case_id?, rowid?, thread_id?} alebo None (nástroj mimo firewallu)."""
    if tool in GMAIL:
        to, cc = _lst(ti.get("to")), _lst(ti.get("cc")) + _lst(ti.get("bcc"))
        if not to:
            raise HookError(_t("adresát neznámy (Gmail %s bez poľa to%s) – zopakuj volanie s poľom to",
                              "recipient unknown (Gmail %s without the field to%s) – repeat the call with the field to") % (GMAIL[tool], ", draftId" if ti.get("draftId") else ""))
        if ti.get("replyAll"):
            raise HookError(_t("replyAll – adresáti neznámi; uveď to/cc výslovne", "replyAll – recipients unknown; give to/cc explicitly"))
        return [{"channel": "email", "actor": "claude-mcp", "action": GMAIL[tool], "to": to, "cc": cc}]
    if tool in TELEGRAM:
        rcpt = str(ti.get(TELEGRAM[tool]) or "").strip()
        if rcpt and rcpt in _admin_chats():
            return []   # admin chat = vždy povolené, bez výstupu a bez logu
        if not rcpt.lstrip("-").isdigit():
            raise HookError(_t(f"adresát {rcpt or '-'} nie je chat_id – firewall pozná len číselné chat_id (Telegram)",
                              f"recipient {rcpt or '-'} is not a chat_id – the firewall knows only numeric chat_id (Telegram)"))
        return [{"channel": "tg", "actor": "claude-mcp", "action": tool.rsplit("__", 1)[-1], "to": [rcpt], "cc": []}]
    if tool == "Bash":
        return parse_bash(str(ti.get("command") or ""))
    return None


def parse_bash(cmd):
    if "claude_case.py" not in cmd:
        return None
    try:
        toks = shlex.split(cmd)
    except ValueError as e:
        raise HookError(_t(f"príkaz s claude_case.py sa nedá rozobrať ({e})", f"the command with claude_case.py cannot be parsed ({e})"))
    segs, cur = [], []
    for t in toks:   # zložený príkaz (&&, ;, |) → každá časť samostatne
        if t in SEPARATORS:
            segs.append(cur)
            cur = []
        else:
            cur.append(t)
    segs.append(cur)
    out = []
    for seg in segs:
        idx = next((i for i, t in enumerate(seg) if t.endswith("claude_case.py")), None)
        if idx is None:
            continue
        actor = next((t.split("=", 1)[1] for t in seg[:idx] if t.startswith("V6_ACTOR=")), "claude")
        rest = seg[idx + 1:]
        if "--actor" in rest:
            i = rest.index("--actor")
            if i + 1 >= len(rest):
                raise HookError(_t("--actor bez mena", "--actor without a name"))
            actor = rest[i + 1]
            del rest[i:i + 2]
        if len(rest) < 2 or rest[0] != "act" or rest[1] not in BASH_ACTIONS:
            continue
        action, arg = rest[1], " ".join(rest[2:]) or "{}"
        m = CAT_RE.match(arg)
        if m:
            try:
                with open(m.group(1), encoding="utf-8") as f:
                    arg = f.read()
            except OSError as e:
                raise HookError(_t(f"argument akcie {action}: súbor sa nedá prečítať ({e})", f"argument of the action {action}: the file cannot be read ({e})"))
        try:
            args = json.loads(arg)
        except ValueError:
            raise HookError(_t(f"argument akcie {action} nie je doslovný JSON (premenné shellu hook nevidí; použi JSON alebo \"$(cat /abs/subor.json)\")",
                              f"argument of the action {action} is not literal JSON (the hook does not see shell variables; use JSON or \"$(cat /abs/file.json)\")"))
        out.append({"channel": {"send_reply": "email", "forward": "email", "msg_send": "chat", "tg_send": "tg"}[action], "actor": actor,
                    "action": action, "to": _lst(args.get("to_addr")), "cc": _lst(args.get("cc")), "args": args})
    return out


def resolve_bash(conn, req):
    """Adresáti z DB (read-only) pre Bash požiadavky bez výslovného to_addr — rovnaké pravidlá ako orchestrátory v6."""
    a = req.get("args") or {}
    if req["action"] == "send_reply" and not req["to"]:
        r = conn.execute("SELECT from_addr FROM emails WHERE rowid=? AND user_id=?", (int(a.get("rowid") or 0), USER_ID)).fetchone()
        req["to"] = _lst(r["from_addr"] if r else None)
    elif req["action"] == "msg_send":
        t = conn.execute("SELECT case_id FROM msg_threads WHERE id=?", (int(a.get("thread_id") or 0),)).fetchone()
        cid = ((t["case_id"] if t else "") or "").strip().lower()
        req["case_id"] = cid or None
        req["to"] = [cid] if cid else [r["email"] for r in conn.execute(
            "SELECT u.email FROM msg_members m JOIN users u ON u.id=m.user_id WHERE m.thread_id=? AND m.user_id<>?", (int(a.get("thread_id") or 0), USER_ID))]
    elif req["action"] == "tg_send":
        cid = str(a.get("case_id") or "").strip().lower()
        req["case_id"] = cid or None
        for p in conn.execute("SELECT addresses FROM case_parties WHERE user_id=? AND case_id=?", (USER_ID, cid)):
            try:
                addrs = json.loads(p["addresses"] or "[]")
            except ValueError:
                addrs = []
            req["to"] = [x[3:] for x in addrs if str(x).startswith("tg:") and str(x)[3:].isdigit()][:1]
            if req["to"]:
                break


# ── rozhodnutie ──────────────────────────────────────────────────────────────
def decide(reqs):
    sys.path.insert(0, V6_DIR)
    from src.store import db                      # noqa: E402
    from src.modules import comm_firewall         # noqa: E402
    conn = sqlite3.connect(f"file:{db.db_path()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        results = []
        with contextlib.redirect_stdout(sys.stderr):   # stdout hooku patrí len JSON rozhodnutiu
            for r in reqs:
                if "args" in r:
                    resolve_bash(conn, r)
                res = comm_firewall.check(conn, r["actor"], r["channel"], r["to"], cc=r["cc"], case_id=r.get("case_id"),
                                          action=r["action"], user_id=USER_ID, stage="hook")
                results.append((r, res))
        return results
    finally:
        conn.close()


def log(rec):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a", encoding="utf-8") as f:   # nový súbor 600 (v1.2)
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if os.stat(LOG).st_mode & 0o077:
            os.chmod(LOG, 0o600)   # súbor zo staršej verzie (644)
        with open(LOG, "r", encoding="utf-8") as f:
            lines = f.readlines()
        if len(lines) > MAX_LINES:
            with open(LOG, "w", encoding="utf-8") as f:
                f.writelines(lines[-MAX_LINES:])
    except Exception:  # noqa: BLE001 — log nikdy nezhodí rozhodnutie
        pass


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": _t("komunikačný firewall: ", "communication firewall: ") + f"{reason}"}}, ensure_ascii=False))


def main():
    try:
        ev = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        ev = {}
    tool, ti = ev.get("tool_name") or "", ev.get("tool_input") or {}
    if not isinstance(ti, dict):
        ti = {}
    base = {"ts": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "tool": tool, "session": (ev.get("session_id") or "")[:8]}
    try:
        reqs = requests_for(tool, ti)
        if not reqs:
            return 0
        denied = []
        for r, res in decide(reqs):
            log({**base, "actor": r["actor"], "kanal": r["channel"], "akcia": r["action"], "to": r["to"], "cc": r["cc"],
                 "verdikt": "allow" if res["allowed"] else "deny", "skupina": res.get("group"), "dovod": res.get("reason"), "cc_add": res.get("cc_add") or []})
            if not res["allowed"]:
                denied.append(res.get("reason") or _t("zamietnuté", "denied"))
        if denied:
            deny("; ".join(denied) + _t(" – vyžiadaj ticket (Povoliť raz / akcia comm_ticket_set po súhlase správcu)",
                                       " – ask for a ticket (Allow once / action comm_ticket_set after the administrator’s consent)"))
    except HookError as e:
        log({**base, "verdikt": "deny", "dovod": str(e)})
        deny(str(e))
    except Exception as e:  # noqa: BLE001 — fail-closed
        log({**base, "verdikt": "error", "dovod": f"{type(e).__name__}: {e}"})
        deny(_t(f"firewall nedostupný ({type(e).__name__}: {e}) – odoslanie zamietnuté (default deny)",
               f"firewall unavailable ({type(e).__name__}: {e}) – sending denied (default deny)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
