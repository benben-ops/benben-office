#!/usr/bin/env python3
"""T6.1 fake engine (docs/TESTING-PROTOCOL.md): vypíše JSON {"argv": sys.argv, "stdin_len": N}.
Použitie v teste: settings.ai.engine = "python3 tests/fake_engine_argv.py" → run_claude musí poslať
prompt na stdin (stdin_len == len(prompt)) a NIKDY do argv. Žiadny claude/npx proces."""
import json
import sys


def main():
    data = "" if sys.stdin.isatty() else sys.stdin.buffer.read().decode("utf-8")
    print(json.dumps({"argv": sys.argv, "stdin_len": len(data)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
