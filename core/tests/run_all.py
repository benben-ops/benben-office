#!/usr/bin/env python3
"""Spustí unit testy (test_*.py) + live testy (live_*.py, len ak V6_LIVE=1) a zapíše sekciu
s dátumom do docs/TEST-RESULTS.md (docs/TESTING-PROTOCOL.md → „Spúšťanie").

  python3 tests/run_all.py [--label F0] [--no-report]
"""
import argparse
import io
import os
import sys
import time
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
TESTS_DIR = os.path.join(BASE_DIR, "tests")
REPORT = os.path.join(BASE_DIR, "docs", "TEST-RESULTS.md")


class _Collect(unittest.TextTestResult):
    """Zbiera výsledok per test: PASS / FAIL / ERROR / SKIP (+ dôvod)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.rows = []

    def _name(self, test):
        m = getattr(test, "_testMethodName", None)      # _ErrorHolder (setUpClass skip/chyba) meno nemá
        return f"{type(test).__name__}.{m}" if m else str(test)

    def addSuccess(self, test):
        super().addSuccess(test); self.rows.append((self._name(test), "PASS", ""))

    def addFailure(self, test, err):
        super().addFailure(test, err); self.rows.append((self._name(test), "FAIL", str(err[1])[:160]))

    def addError(self, test, err):
        super().addError(test, err); self.rows.append((self._name(test), "ERROR", f"{err[0].__name__}: {str(err[1])[:140]}"))

    def addSkip(self, test, reason):
        super().addSkip(test, reason); self.rows.append((self._name(test), "SKIP", str(reason)[:160]))


def run_pattern(pattern):
    suite = unittest.defaultTestLoader.discover(TESTS_DIR, pattern=pattern, top_level_dir=BASE_DIR)
    stream = io.StringIO()
    runner = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=_Collect)
    res = runner.run(suite)
    sys.stdout.write(stream.getvalue())
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="F0")
    ap.add_argument("--no-report", action="store_true")
    args = ap.parse_args()
    live = os.environ.get("V6_LIVE") == "1"

    rows = []
    unit = run_pattern("test_*.py")
    rows += [("unit",) + r for r in unit.rows]
    if live:
        lv = run_pattern("live_*.py")
        rows += [("live",) + r for r in lv.rows]
    counts = {k: sum(1 for r in rows if r[2] == k) for k in ("PASS", "FAIL", "ERROR", "SKIP")}
    print(f"\n== SÚHRN: {counts} (live={'áno' if live else 'nie'}) ==")

    if not args.no_report:
        stamp = time.strftime("%Y-%m-%d %H:%M")
        lines = [f"\n## {args.label} — {stamp} (tests/run_all.py, live={'áno' if live else 'nie'})\n",
                 f"Výsledok: PASS {counts['PASS']} · FAIL {counts['FAIL']} · ERROR {counts['ERROR']} · SKIP {counts['SKIP']}\n",
                 "| sada | test | výsledok | poznámka |", "|---|---|---|---|"]
        for kind, name, status, note in rows:
            lines.append(f"| {kind} | `{name}` | {status} | {note.replace('|', '/')} |")
        with open(REPORT, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"→ zapísané do {REPORT}")
    return 0 if counts["FAIL"] == 0 and counts["ERROR"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
