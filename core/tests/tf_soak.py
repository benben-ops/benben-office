#!/usr/bin/env python3
"""TF.2/TF.3 — paralelný beh V6 servera na 8772 nad KÓPIOU produkčnej DB.
Reálny IMAP fetch (read-only + flag resync), AI vypnuté (triage.cap_per_run=0), notify vypnuté.
Použitie: python3 tests/tf_soak.py [--minutes 5]
"""
import argparse, json, os, sqlite3, subprocess, sys, time, urllib.request, http.cookiejar
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); os.chdir(BASE); sys.path.insert(0, BASE)
TMP = os.path.join(BASE, "tests", "_tmp"); os.makedirs(TMP, exist_ok=True)
SOAK_DB = os.path.join(TMP, "soak.db"); LOG = os.path.join(TMP, "soak.log")
PORT = json.load(open("config/settings.json"))["server"]["port"]; URL = f"http://127.0.0.1:{PORT}"

def q1(conn, s, p=()): return conn.execute(s, p).fetchone()[0]

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--minutes", type=float, default=5); a = ap.parse_args()
    for f in (SOAK_DB, SOAK_DB + "-wal", SOAK_DB + "-shm"):
        if os.path.exists(f): os.remove(f)
    src = sqlite3.connect("data/emailtasks.db"); dst = sqlite3.connect(SOAK_DB); src.backup(dst); src.close(); dst.close()
    os.environ["V6_DB_PATH"] = SOAK_DB
    from src.store import db; from src.modules import auth
    conn = db.get_conn()
    db.set_settings(conn, {"triage.cap_per_run": "0", "notify.enabled": "0", "notify.poll_enabled": "0",
                           "auto.fetch_interval_min": "2", "auto.sync_interval_min": "3"}, 1)
    before = {"emails": q1(conn, "SELECT COUNT(*) FROM emails"), "pending": q1(conn, "SELECT COUNT(*) FROM pending_writes"),
              "audit": q1(conn, "SELECT COUNT(*) FROM audit_log"), "policies": q1(conn, "SELECT COUNT(*) FROM sender_policy"),
              "roles": q1(conn, "SELECT COUNT(*) FROM mail_roles"), "cases": q1(conn, "SELECT COUNT(*) FROM cases")}
    sid = auth.create_session(conn, 1); conn.commit(); conn.close()
    print("pred:", before)
    env = dict(os.environ, V6_DB_PATH=SOAK_DB, PYTHONUNBUFFERED="1")
    logf = open(LOG, "w"); srv = subprocess.Popen([sys.executable, "-m", "src.api.app"], env=env, stdout=logf, stderr=subprocess.STDOUT)
    try:
        time.sleep(2)
        cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        H = {"Cookie": f"sid={sid}", "Origin": URL, "Content-Type": "application/json"}
        def call(path, body=None):
            req = urllib.request.Request(URL + path, data=(json.dumps(body).encode() if body is not None else None), headers=H, method="POST" if body is not None else "GET")
            try:
                with op.open(req, timeout=120) as r: return r.status, r.read()[:300]
            except urllib.error.HTTPError as e: return e.code, e.read()[:300]
        checks = {}
        for p in ["/api/health", "/api/auth/me", "/api/mails?limit=3", "/api/roles", "/api/policy", "/api/policy/metrics",
                  "/api/notify_rules", "/api/pending_writes", "/api/audit", "/api/tokens", "/api/chat/actions", "/", "/policy.js", "/roles.js", "/cases.js", "/tokens.js"]:
            checks[p] = call(p)[0]
        checks["POST /api/policy/simulate"] = call("/api/policy/simulate", {"limit": 20})[0]
        checks["POST /api/action bez Origin"] = urllib.request.urlopen  # placeholder
        req = urllib.request.Request(URL + "/api/action", data=b"{}", headers={"Cookie": f"sid={sid}", "Content-Type": "application/json"}, method="POST")
        try: urllib.request.urlopen(req, timeout=10); checks["POST /api/action bez Origin"] = 200
        except urllib.error.HTTPError as e: checks["POST /api/action bez Origin"] = e.code
        st, body = call("/api/fetch", {}); checks["POST /api/fetch"] = st; print("fetch start:", st, body[:120])
        t0 = time.time(); last = None
        while time.time() - t0 < a.minutes * 60:
            time.sleep(10); st, body = call("/api/run_status"); last = body
            try:
                j = json.loads(body)
                if not j.get("running"): break
            except Exception: pass
        print("run_status:", last[:200] if last else None)
        # ostaň bežať do konca okna (scheduler auto-fetch každé 2 min)
        while time.time() - t0 < a.minutes * 60: time.sleep(10)
        print("checks:", json.dumps(checks, ensure_ascii=False))
    finally:
        srv.terminate(); srv.wait(timeout=15); logf.close()
    conn = sqlite3.connect(SOAK_DB)
    after = {k: q1(conn, s) for k, s in {"emails": "SELECT COUNT(*) FROM emails", "pending": "SELECT COUNT(*) FROM pending_writes",
             "audit": "SELECT COUNT(*) FROM audit_log", "policies": "SELECT COUNT(*) FROM sender_policy", "roles": "SELECT COUNT(*) FROM mail_roles",
             "cases": "SELECT COUNT(*) FROM cases", "nezhody": "SELECT COUNT(*) FROM emails WHERE unread=0 AND flags NOT LIKE '%Seen%'",
             "ai_calls_audit": "SELECT COUNT(*) FROM audit_log WHERE action LIKE '%triage%'"}.items()}
    print("po:", after)
    log = open(LOG, errors="replace").read()
    tb = log.count("Traceback"); print("tracebacks v logu:", tb, "| riadkov:", log.count("\n"))
    if tb: print(log[log.find("Traceback"):][:1500])
    print("claude/npx procesy spustené serverom (grep v logu):", log.count("claude-code"), log.count("npx"))
    ok = tb == 0 and after["pending"] == 0 and all(v in (200, 403) for v in checks.values() if isinstance(v, int))
    print("TF soak:", "PASS" if ok else "FAIL")
    return 0 if ok else 1

if __name__ == "__main__": sys.exit(main())
