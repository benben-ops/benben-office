#!/usr/bin/env python3
"""Mock AI engine pre testy (žiadny claude/npx proces). Deterministický výstup podľa promptu.

Použitie: settings.ai.engine = "tests/mock_engine.py" (F2) alebo priame volanie:
  echo '<prompt>' | python3 tests/mock_engine.py        # prompt zo stdin (F5 kontrakt)
  python3 tests/mock_engine.py -p '<prompt>'            # prompt v argv (V5 kontrakt)
Výstup:
  - triage prompt (položky s "ref": N)  → JSON pole, 1 objekt per ref (priority/kind/verdict/
    confidence + relevance per rola obchodnik/spravca_shopu/admin) — F2 T3.1
  - orchestrátor prompt (obsahuje "tool_calls") → {"reply","tool_calls":[],"done":true}
  - inak → {"has_event": false}
Počítadlo volaní: ak je nastavené env MOCK_ENGINE_COUNT_FILE, pri každom behu sa doň pripíše riadok
(T3.2: „engine nevolaný" = súbor prázdny/neexistuje).
"""
import json
import os
import re
import sys

ROLE_LEVELS = {"obchodnik": "act", "spravca_shopu": "info", "admin": "noise"}
FALLBACK_LEVELS = ("act", "info", "noise", "high", "crit")   # pre roly mimo ROLE_LEVELS (v poradí výskytu)


def roles_from_prompt(prompt):
    """Id rolí zo sekcie `## Roly` (riadky „- `id` — popis"). Prázdne → seed roly (V5 kontrakt bez sekcie)."""
    m = re.search(r"## Roly\n(.*?)(?:\n## |\Z)", prompt or "", re.S)
    ids = re.findall(r"^- `([a-z0-9_]+)`", m.group(1), re.M) if m else []
    return ids or list(ROLE_LEVELS)


def read_prompt(argv):
    if "-p" in argv:
        i = argv.index("-p")
        if i + 1 < len(argv):
            return argv[i + 1]
    if not sys.stdin.isatty():
        return sys.stdin.read()
    return ""


def respond(prompt):
    refs = sorted({int(x) for x in re.findall(r'"ref":\s*(\d+)', prompt or "")})
    if refs:
        roles = roles_from_prompt(prompt)
        rel = {}
        for i, role in enumerate(roles):
            rel[role] = {"level": ROLE_LEVELS.get(role, FALLBACK_LEVELS[i % len(FALLBACK_LEVELS)]), "reason": "mock"}
        return [{
            "ref": r, "priority": "info", "kind": "info",
            "verdict": f"mock verdikt #{r}", "confidence": 0.9,
            "analysis": f"mock analýza #{r}", "relevance": rel,
        } for r in refs]
    if "tool_calls" in (prompt or ""):
        return {"reply": "mock odpoveď", "tool_calls": [], "done": True}
    return {"has_event": False}


def main():
    cf = os.environ.get("MOCK_ENGINE_COUNT_FILE")
    if cf:
        with open(cf, "a", encoding="utf-8") as f:
            f.write("call\n")
    prompt = read_prompt(sys.argv[1:])
    print(json.dumps(respond(prompt), ensure_ascii=False))


if __name__ == "__main__":
    main()
