"""T5 — F4 Jedna príkazová plocha (docs/TESTING-PROTOCOL.md T5.1–T5.4) + údržba schránky (unit nad FakeIMAP).

Žiadny claude/npx, žiadne reálne Telegram API (urllib.request.urlopen monkeypatch), tmp DB, FakeIMAP.
T5.1 orchestrátor: whitelist/schéma/ownership každej novej akcie, READ hneď, WRITE → návrh → confirm (actor v audite).
T5.2 Telegram: simulované updates (8 príkazov + ano/nie), cudzí chat_id → audit telegram_denied, confirm flow, offset, gating.
T5.3 MCP stdio subprocess proti serveru 8772 nad tmp kópiou prod DB (initialize/tools/list/tools/call, oba rámce).
T5.4 Bearer na HTTP API: read scope nemôže write; tokeny len cez session; revoke → 401.
Údržba: report (priečinky, MB, top odosielatelia), cleanup dry-run (pred = po), ostrý (mbox záloha, UNFLAGGED ostáva),
import V5 configu idempotentne, quota_warn udalosť, scripts/mailbox_autoclean.run().
"""
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from tests import helpers
from src.store import db
from src.ai import orchestrator as orch, orchestrator_v6 as v6
from src.modules import api_tokens, maintenance, notify, policy, roles, telegram_in

ACC, ACC2 = "acc-t5", "acc-t5-u2"
U1, U2 = 1, 2
NEW_ACTIONS = ("mailbox_report", "list_policies", "policy_simulate", "case_detail", "set_sender_policy", "watch_sender",
               "unwatch_sender", "case_done", "case_reject", "mute_event", "set_role", "flag_mail", "unflag_mail", "mailbox_cleanup")
OLD = datetime.now(timezone.utc) - timedelta(days=40)
NEW = datetime.now(timezone.utc) - timedelta(days=3)


def _fake_mailbox():
    """INBOX: 1,2 = starý šum (spam.test), 3 = starý šum s hviezdičkou, 4 = nový šum, 5 = starý od priateľa, 6 = blok doména."""
    return helpers.FakeIMAP(
        flags={1: [], 2: ["\\Seen"], 3: ["\\Flagged"], 4: [], 5: ["\\Seen"], 6: []},
        meta={1: {"size": 1000, "from": "news@spam.test", "date": OLD}, 2: {"size": 2000, "from": "promo@spam.test", "date": OLD},
              3: {"size": 500, "from": "vip@spam.test", "date": OLD}, 4: {"size": 700, "from": "news@spam.test", "date": NEW},
              5: {"size": 3000, "from": "friend@ok.test", "date": OLD}, 6: {"size": 400, "from": "x@blocked.test", "date": OLD}})


def _base(self, name):
    helpers.redirect_audit_log()
    helpers.tmp_db(name)
    self.conn = helpers.init_db_isolated()
    helpers.seed_account(self.conn, ACC, user_id=U1, email="ja@firma.test")
    self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhý', 'druhy@test.local', '', 'user')")
    self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
    helpers.seed_account(self.conn, ACC2, user_id=U2, email="druhy@test.local")
    self.conn.commit()
    self.r1 = helpers.seed_mail(self.conn, ACC, 1, U1, from_addr="news@spam.test", subject="Newsletter")
    self.r2 = helpers.seed_mail(self.conn, ACC2, 1, U2, from_addr="x@y.test", subject="Cudzí")
    policy.set_policy(self.conn, U1, "domain:spam.test", "noise", source="user")
    policy.set_policy(self.conn, U1, "domain:blocked.test", "block", source="user")
    self.conn.commit()
    self._send = notify.send_telegram
    self.tg = []
    notify.send_telegram = lambda text, user_id=1, conn=None, chat_id=None: (self.tg.append((user_id, chat_id, text)), True)[1]
    maintenance._orig_backup_dir = maintenance.BACKUP_DIR
    maintenance.BACKUP_DIR = os.path.join(helpers.TMP_DIR, f"mbox-{name}")
    import shutil
    shutil.rmtree(maintenance.BACKUP_DIR, ignore_errors=True)      # názov zálohy má minútovú granularitu → čistý štart


def _teardown(self):
    notify.send_telegram = self._send
    maintenance.BACKUP_DIR = maintenance._orig_backup_dir
    self.conn.close()


def _seed_case_action(conn, user_id, case_id, email_rowid):
    db.upsert_case(conn, case_id, {"watched": 1, "kind": "domain"}, user_id=user_id)
    eid = conn.execute("SELECT id FROM emails WHERE rowid=?", (email_rowid,)).fetchone()[0]
    db.add_case_action(conn, user_id, case_id, eid, "reply", note="test")
    conn.commit()
    return conn.execute("SELECT id FROM case_actions WHERE user_id=? AND case_id=?", (user_id, case_id)).fetchone()[0]


class T5Orch(unittest.TestCase):
    def setUp(self):
        _base(self, "t5-orch")

    def tearDown(self):
        _teardown(self)

    def test_t5_1_whitelist_schema(self):
        """T5.1a: každá nová akcia je vo whiteliste so schémou; typy/povinné/enum/neznáme argumenty sa odmietnu."""
        reg = {r["name"]: r for r in v6.registry()}
        for name in NEW_ACTIONS:
            spec = orch.ALLOWED_ACTIONS[name]
            self.assertIn(spec["kind"], ("read", "write"))
            self.assertIsNotNone(spec.get("schema"))
            self.assertEqual(reg[name]["inputSchema"]["type"], "object")
            if spec["kind"] == "write":
                self.assertTrue(spec.get("actor_arg") and callable(spec["exec"]) and spec.get("label"))
        self.assertTrue(orch.ALLOWED_ACTIONS["mailbox_cleanup"]["destructive"])
        self.assertIn("mailbox_cleanup", orch._TOOL_CATALOG)
        self.assertIn("mailbox_report", orch._TOOL_CATALOG)
        self.assertEqual(reg["mailbox_cleanup"]["inputSchema"]["required"], ["account_id"])
        self.assertIn("rowid", reg["mark_read"]["inputSchema"]["properties"])          # legacy schéma pre MCP
        c = self.conn
        self.assertFalse(v6.run_action(c, U1, "flag_mail", {}, "chat")["ok"])                 # chýba rowid
        self.assertIn("celé číslo", v6.run_action(c, U1, "flag_mail", {"rowid": "abc"}, "chat")["error"])
        self.assertIn("neznáme argumenty", v6.run_action(c, U1, "list_policies", {"x": 1}, "chat")["error"])
        self.assertIn("jedno z", v6.run_action(c, U1, "set_sender_policy", {"key": "a@b.test", "verdict": "zle"}, "chat")["error"])
        self.assertIn("≤", v6.run_action(c, U1, "policy_simulate", {"limit": 99999}, "chat")["error"])
        self.assertIn("neznámy nástroj", v6.run_action(c, U1, "rm_rf", {}, "chat")["error"])
        self.assertFalse(v6.run_action(c, U1, "set_sender_policy", "nie objekt", "chat")["ok"])
        self.assertIn("neplatný kľúč", v6.run_action(c, U1, "set_sender_policy", {"key": "zlý kľúč", "verdict": "noise"}, "chat")["error"])

    def test_t5_1b_ownership(self):
        """T5.1b: cudzí rowid/účet/akcia/prípad → odmietnuté; set_role len admin; mute len vlastná rola."""
        c = self.conn
        self.assertIn("cudzí rowid", v6.run_action(c, U2, "flag_mail", {"rowid": self.r1}, "chat")["error"])
        self.assertIn("cudzí rowid", v6.run_action(c, U1, "unflag_mail", {"rowid": self.r2}, "chat")["error"])
        self.assertIn("cudzí", v6.run_action(c, U2, "mailbox_report", {"account_id": ACC}, "chat")["error"])
        self.assertIn("cudzí", v6.run_action(c, U2, "mailbox_cleanup", {"account_id": ACC}, "chat")["error"])
        aid = _seed_case_action(c, U1, "spam.test", self.r1)
        self.assertIn("cudzia", v6.run_action(c, U2, "case_done", {"action_id": aid}, "chat")["error"])
        self.assertIn("cudzia", v6.run_action(c, U2, "case_reject", {"action_id": aid}, "chat")["error"])
        self.assertIn("nenájdený", v6.run_action(c, U2, "case_detail", {"case_id": "spam.test"}, "chat")["error"])
        self.assertIn("admin", v6.run_action(c, U2, "set_role", {"role_id": "admin", "on": True}, "chat")["error"])
        self.assertIn("nemáš rolu", v6.run_action(c, U2, "mute_event", {"role_id": "admin", "event": "quota_warn"}, "chat")["error"])
        self.assertIn("neznáma rola", v6.run_action(c, U1, "set_role", {"role_id": "neexistuje", "on": True}, "chat")["error"])
        self.assertIn("user neexistuje", v6.run_action(c, U1, "set_role", {"user_id": 99, "role_id": "admin", "on": True}, "chat")["error"])
        # vlastný rowid → návrh → confirm (FakeIMAP) → starred=1, audit actor=telegram
        res = v6.run_action(c, U1, "flag_mail", {"rowid": self.r1}, "telegram")
        self.assertTrue(res["ok"] and res["kind"] == "write" and res["proposal"]["token"])
        with helpers.patched_imap(helpers.FakeIMAP(flags={1: []})):
            out = orch.confirm_action(U1, res["proposal"]["token"], actor="telegram")
        self.assertTrue(out["ok"], out)
        self.assertEqual(helpers.mail_row(c, self.r1)["starred"], 1)
        self.assertEqual(helpers.audit_rows(c, action="flag")[-1]["actor"], "telegram")
        # návrh cudzieho usera sa nedá potvrdiť (a cudzí pokus token NESPÁLI); vlastný confirm OK; 2. použitie → vypršal
        res = v6.run_action(c, U1, "set_sender_policy", {"key": "a@b.test", "verdict": "watch"}, "chat")
        self.assertIn("inému", orch.confirm_action(U2, res["proposal"]["token"])["error"])
        self.assertTrue(orch.confirm_action(U1, res["proposal"]["token"])["ok"])
        self.assertIn("vypršal", orch.confirm_action(U1, res["proposal"]["token"])["error"])

    def test_t5_1c_reads(self):
        """T5.1c READ: list_policies, policy_simulate, case_detail (owner / follower), mailbox_report (FakeIMAP)."""
        c = self.conn
        r = v6.run_action(c, U1, "list_policies", {}, "chat")
        self.assertTrue(r["ok"]); self.assertEqual({p["key"] for p in r["result"]["policies"]}, {"domain:spam.test", "domain:blocked.test"})
        self.assertIn("modes", r["result"])
        r = v6.run_action(c, U1, "policy_simulate", {"limit": 5}, "chat")
        self.assertTrue(r["ok"]); self.assertEqual(r["result"]["items"][0]["verdict"], "noise")
        aid = _seed_case_action(c, U1, "spam.test", self.r1)
        r = v6.run_action(c, U1, "case_detail", {"case_id": "SPAM.test"}, "chat")
        self.assertTrue(r["ok"], r); d = r["result"]
        self.assertEqual((d["id"], d["kind"], d["actions"][0]["id"], len(d["mails"])), ("spam.test", "domain", aid, 1))
        self.assertNotIn("body", json.dumps(d))
        from src.modules import cases_v6
        cases_v6.follow(c, "spam.test", U2); c.commit()
        r = v6.run_action(c, U2, "case_detail", {"case_id": "spam.test"}, "chat")
        self.assertTrue(r["ok"] and r["result"]["follower"] and "mails" not in r["result"])
        with helpers.patched_imap(_fake_mailbox()):
            r = v6.run_action(c, U1, "mailbox_report", {"account_id": ACC}, "mcp")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["result"]["inbox"]["count"], 6)
        self.assertEqual(r["result"]["top_senders"][0]["from"], "friend@ok.test")
        with helpers.patched_imap(connect_error=OSError("sieť")):
            r = v6.run_action(c, U1, "mailbox_report", {"account_id": ACC}, "mcp")
        self.assertFalse(r["ok"]); self.assertIn("IMAP", r["error"])

    def test_t5_1d_writes_confirm(self):
        """T5.1d WRITE → návrh → confirm: policy/watch/unwatch/case_done/mute/set_role; audit actor=mcp."""
        c = self.conn

        def go(name, args, actor="mcp", uid=U1):
            res = v6.run_action(c, uid, name, args, actor)
            self.assertTrue(res["ok"], res)
            out = orch.confirm_action(uid, res["proposal"]["token"], actor=actor)
            self.assertTrue(out["ok"], out)
            return out["result"]
        go("set_sender_policy", {"key": "Boss@Firma.test", "verdict": "case", "reason": "VIP"})
        self.assertEqual(policy.get_policy(c, U1, "email:boss@firma.test")["verdict"], "case")
        self.assertEqual(helpers.audit_rows(c, action="policy_set")[-1]["actor"], "mcp")
        go("watch_sender", {"key": "partner.test"})
        self.assertEqual(policy.get_policy(c, U1, "domain:partner.test")["verdict"], "watch")
        self.assertEqual(db.get_case(c, "partner.test", U1)["watched"], 1)
        go("unwatch_sender", {"key": "partner.test"})
        self.assertIsNone(policy.get_policy(c, U1, "domain:partner.test"))
        self.assertEqual(db.get_case(c, "partner.test", U1)["watched"], 0)
        aid = _seed_case_action(c, U1, "spam.test", self.r1)
        out = go("case_done", {"action_id": aid})
        self.assertEqual(out["action"]["status"], "done")
        self.assertEqual(helpers.audit_rows(c, action="case_action_done")[-1]["actor"], "mcp")
        aid2 = _seed_case_action(c, U1, "blocked.test", self.r1)
        self.assertEqual(go("case_reject", {"action_id": aid2})["action"]["status"], "rejected")
        go("mute_event", {"role_id": "obchodnik", "event": "quota_warn"})
        row = c.execute("SELECT channel FROM notify_rules WHERE user_id=1 AND role_id='obchodnik' AND event='quota_warn'").fetchone()
        self.assertEqual(row["channel"], "none")
        def go_clovek(name, args):   # A9 (1. 12. 2026): set_role mení hranice poistky (rola správcu) → potvrdí len človek s overeným pôvodom
            res = v6.run_action(c, U1, name, args, "mcp")
            self.assertTrue(res["ok"], res)
            out = helpers.potvrd_ako_clovek(U1, res["proposal"]["token"], actor="mcp")
            self.assertTrue(out["ok"], out)
            return out["result"]
        out = go_clovek("set_role", {"user_id": U2, "role_id": "admin", "on": True})
        self.assertEqual(out["roles"], ["admin"]); self.assertIn("admin", roles.role_ids_for_user(c, U2))
        out = go_clovek("set_role", {"user_id": U2, "role_id": "admin", "on": False})
        self.assertEqual(out["roles"], [])
        # TTL: starý návrh vyprší
        res = v6.run_action(c, U1, "set_sender_policy", {"key": "old@x.test", "verdict": "noise"}, "chat")
        c.execute("UPDATE chat_proposals SET ts=? WHERE token=?", ((datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(), res["proposal"]["token"]))
        c.commit()
        self.assertIn("vypršal", orch.confirm_action(U1, res["proposal"]["token"])["error"])
        self.assertIsNone(policy.get_policy(c, U1, "email:old@x.test"))
        # reject_proposal
        res = v6.run_action(c, U1, "set_sender_policy", {"key": "rej@x.test", "verdict": "noise"}, "chat")
        self.assertFalse(v6.reject_proposal(c, U2, res["proposal"]["token"])["ok"])
        self.assertTrue(v6.reject_proposal(c, U1, res["proposal"]["token"])["ok"])

    def test_t5_1e_cleanup_proposal_dry_run_label(self):
        """T5.1e mailbox_cleanup: návrh nesie dry-run (počty per odosielateľ, MB); confirm = mbox záloha + zmazanie UNFLAGGED."""
        c = self.conn
        maintenance.set_config(c, U1, ACC, enabled=True, max_age_days=30, quota_warn_mb=250); c.commit()
        fake = _fake_mailbox()
        with helpers.patched_imap(fake):
            res = v6.run_action(c, U1, "mailbox_cleanup", {"account_id": ACC}, "chat")
            self.assertTrue(res["ok"], res)
            p = res["proposal"]
            self.assertTrue(p["destructive"])
            self.assertIn("dry-run", p["label"]); self.assertIn("3 správ", p["label"]); self.assertIn("domain:spam.test 2×", p["label"])
            self.assertIn("domain:blocked.test 1×", p["label"]); self.assertNotIn("_dry_run", json.dumps(p["args"]))
            self.assertEqual(len(fake.msgs), 6)                                   # dry-run nič nezmazal
            out = orch.confirm_action(U1, p["token"], actor="chat")
        self.assertTrue(out["ok"], out)
        r = out["result"]
        self.assertEqual((r["deleted"], set(fake.msgs)), (3, {3, 4, 5}))         # 3 = \Flagged ostal, 4 nový, 5 iný odosielateľ
        path = os.path.join(helpers.BASE_DIR, r["backup"])
        self.assertTrue(os.path.isfile(path)); import mailbox as _mb
        box = _mb.mbox(path); self.assertEqual(len(box), 3); box.close()
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        a = helpers.audit_rows(c, action="mailbox_cleanup")[-1]
        self.assertEqual((a["actor"], a["ok"]), ("chat", 1))
        cfg = maintenance.get_config(c, ACC)
        self.assertTrue(cfg["last_run"] and json.loads(cfg["last_result"])["deleted"] == 3)
        self.assertTrue(helpers.audit_rows(c, action="event:cleanup_report"))     # udalosť pre owner (web feed)
        # bez policy noise/block → nič
        c.execute("DELETE FROM sender_policy"); c.commit()
        with helpers.patched_imap(fake):
            self.assertEqual(maintenance.cleanup(c, U1, ACC, dry_run=True)["candidates"], 0)


class T5Maintenance(unittest.TestCase):
    def setUp(self):
        _base(self, "t5-maint")

    def tearDown(self):
        _teardown(self)

    def test_report_and_dry_run(self):
        """Údržba: report (priečinky, počty, MB, top), cleanup dry_run počet pred = po, readonly SELECT."""
        fake = _fake_mailbox()
        with helpers.patched_imap(fake):
            rep = maintenance.report(self.conn, U1, ACC)
            self.assertTrue(rep["ok"], rep)
            self.assertEqual([f["folder"] for f in rep["folders"]][0], "INBOX")
            self.assertEqual((rep["inbox"]["count"], rep["inbox"]["mb"]), (6, 0.01))
            self.assertEqual(rep["top_senders"][0], {"from": "friend@ok.test", "count": 1, "mb": 0.0})
            self.assertTrue(fake.readonly)
            self.assertFalse(rep["over_quota"])
            n0 = len(fake.msgs)
            dry = maintenance.cleanup(self.conn, U1, ACC, dry_run=True)
            self.assertTrue(dry["ok"] and dry["dry_run"])
            self.assertEqual((dry["candidates"], len(fake.msgs)), (3, n0))
            self.assertEqual(dry["per_sender"][0]["key"], "domain:spam.test")
            self.assertIn("max_age_days", maintenance.cleanup(self.conn, U1, ACC, dry_run=True, max_age_days=0)["error"])
            self.assertIn("cudzí", maintenance.cleanup(self.conn, U2, ACC)["error"])
            self.assertIn("cudzí", maintenance.report(self.conn, U2, ACC)["error"])
            with self.assertRaises(ValueError):
                maintenance.set_config(self.conn, U2, ACC, enabled=True)

    def test_import_quota_and_script(self):
        """import_v5_config idempotentne; quota_warn udalosť; scripts/mailbox_autoclean.run() dry-run zapíše last_run."""
        cfg_path = os.path.join(helpers.TMP_DIR, "autoclean-t5.json")
        with open(cfg_path, "w") as f:
            json.dump({"account_id": ACC, "user_id": U1, "max_age_days": 20, "quota_warn_mb": 1,
                       "from_contains": ["news.tipli.sk", "someone@x.test", "zlý kľúč"]}, f)
        imp = maintenance.import_v5_config(self.conn, cfg_path); self.conn.commit()
        self.assertEqual((imp["imported"], imp["config_added"], imp["policies_added"]), (True, 1, 2))
        imp2 = maintenance.import_v5_config(self.conn, cfg_path)
        self.assertEqual((imp2["config_added"], imp2["policies_added"]), (0, 0))
        self.assertEqual(policy.get_policy(self.conn, U1, "domain:news.tipli.sk")["source"], "user")
        self.assertFalse(maintenance.import_v5_config(self.conn, "/neexistuje.json")["imported"])
        cfg = maintenance.get_config(self.conn, ACC)
        self.assertEqual((cfg["enabled"], cfg["max_age_days"], cfg["quota_warn_mb"]), (1, 20, 1))
        self.conn.execute("UPDATE mailbox_maintenance SET quota_warn_mb=0 WHERE account_id=?", (ACC,))  # 0 MB → INBOX 0.01 MB je nad limitom
        self.conn.commit()
        with helpers.patched_imap(_fake_mailbox()):
            qc = maintenance.quota_check(self.conn)
        self.assertEqual((qc[0]["account_id"], qc[0]["over"]), (ACC, True))
        self.assertTrue(helpers.audit_rows(self.conn, action="event:quota_warn"))
        self.assertEqual(self.tg, [])                                             # notify.enabled=0 → len web feed
        maintenance._last_quota_check = None
        self.assertIsNone(maintenance.quota_tick(1000.0))                          # prvý tick = len nastaví čas
        self.assertIsNone(maintenance.quota_tick(1000.0 + 100))
        import importlib.util
        spec = importlib.util.spec_from_file_location("mailbox_autoclean", os.path.join(helpers.BASE_DIR, "scripts", "mailbox_autoclean.py"))
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        mod.LOG_PATH = os.path.join(helpers.TMP_DIR, "autoclean-t5.log")
        with helpers.patched_imap(_fake_mailbox()):
            rc, results = mod.run(dry_run=True, config_path=cfg_path)
        self.assertEqual((rc, len(results), results[0]["candidates"]), (0, 1, 3))
        cfg = maintenance.get_config(self.conn, ACC)
        self.assertTrue(cfg["last_run"] and json.loads(cfg["last_result"])["dry_run"])
        self.assertEqual(mod.run(dry_run=True, account="neexistuje", do_import=False)[0], 2)
        with helpers.patched_imap(connect_error=OSError("down")):
            self.assertEqual(mod.run(dry_run=True, do_import=False)[0], 1)


# ── T5.2 Telegram ────────────────────────────────────────────────────────────
class _Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body


class FakeTelegramHTTP:
    def __init__(self):
        self.updates, self.sent, self.calls = [], [], []

    def __call__(self, req, timeout=None):
        method = req.full_url.rsplit("/", 1)[-1]
        self.calls.append(method)
        q = urllib.parse.parse_qs((req.data or b"").decode())
        if method == "getUpdates":
            payload, self.updates = {"ok": True, "result": self.updates}, []
        elif method == "sendMessage":
            self.sent.append((q["chat_id"][0], q["text"][0])); payload = {"ok": True, "result": {}}
        else:
            payload = {"ok": False, "description": "unknown"}
        return _Resp(json.dumps(payload).encode())


def _upd(i, chat_id, text):
    return {"update_id": i, "message": {"message_id": i, "chat": {"id": chat_id}, "from": {"id": chat_id}, "text": text}}


class T5Telegram(unittest.TestCase):
    def setUp(self):
        _base(self, "t5-tg")
        db.set_settings(self.conn, {"notify.telegram_chat_id": "111"}, U1)
        db.set_settings(self.conn, {"notify.telegram_chat_id": "222"}, U2)
        self.http = FakeTelegramHTTP()
        self._urlopen = urllib.request.urlopen
        urllib.request.urlopen = self.http
        self.token_file = os.path.join(helpers.TMP_DIR, "tg-bot-t5.env")
        with open(self.token_file, "w") as f:
            f.write("TELEGRAM_BOT_TOKEN=123:FAKE-T5\n")

    def tearDown(self):
        urllib.request.urlopen = self._urlopen
        _teardown(self)

    def test_t5_2_gating_and_parse(self):
        """poll vypnutý bez poll_enabled / s tokenom pod ~/.claude/channels/; zapnutý len s vlastným tokenom."""
        c = self.conn
        self.assertFalse(telegram_in.poll_config(c)[0])
        db.set_settings(c, {"notify.poll_enabled": "1"}, U1)
        ok, reason, _ = telegram_in.poll_config(c)
        self.assertFalse(ok); self.assertIn("~/.claude/channels/", reason)        # default token_file = plugin Claude Code
        db.set_settings(c, {"notify.telegram_token_file": "~/.claude/channels/telegram/.env"}, U1)
        self.assertIn("iného systému", telegram_in.poll_config(c)[1])
        db.set_settings(c, {"notify.telegram_token_file": self.token_file}, U1)
        ok, reason, tok = telegram_in.poll_config(c)
        self.assertEqual((ok, tok), (True, "123:FAKE-T5"))
        db.set_settings(c, {"notify.poll_enabled": "0"}, U1)
        self.assertIsNone(telegram_in.start_from_settings())
        self.assertEqual(self.http.calls, [])                                     # žiadne API volanie pri vypnutom polle
        for text, exp in (("Šum foo@bar.test", ("sum", "foo@bar.test")), ("PRÍPAD firma.test", ("pripad", "firma.test")),
                          ("/pomoc@v6bot", ("pomoc", "")), ("Áno #abc", ("ano", "#abc")), ("hotovo #12", ("hotovo", "#12")),
                          ("report schránka acc-t5", ("report", "schránka acc-t5")), ("blabla", (None, ""))):
            self.assertEqual(telegram_in.parse(text), exp, text)

    def test_t5_2b_commands_and_denied(self):
        """8 príkazov → správne mapovanie; cudzí chat_id → bez odpovede + audit telegram_denied; user 2 vlastný scope."""
        c = self.conn
        aid = _seed_case_action(c, U1, "spam.test", self.r1)
        aid2 = _seed_case_action(c, U1, "blocked.test", self.r1)
        with helpers.patched_imap(_fake_mailbox()):
            replies, nxt = telegram_in.process_updates(c, [
                _upd(10, 111, "pomoc"), _upd(11, 111, f"hotovo #{aid}"), _upd(12, 111, f"zamietni {aid2}"),
                _upd(13, 111, "šum newsletter@x.test"), _upd(14, 111, "sleduj partner.test"), _upd(15, 111, "prípad spam.test"),
                _upd(16, 111, "report schránka"), _upd(17, 999, "hotovo #1"), _upd(18, 222, "report schranka acc-t5"),
                _upd(19, 111, "hotovo"), _upd(20, 111, "nie #neexistuje"), _upd(21, 111, ""), {"update_id": 22, "edited_message": {}},
            ])
        self.assertEqual(nxt, 23)
        by = {}
        for chat, text in replies:
            by.setdefault(chat, []).append(text)
        self.assertEqual(len(by["111"]), 9); self.assertEqual(len(by["222"]), 1); self.assertNotIn("999", by)
        r = by["111"]
        self.assertIn("Príkazy", r[0])
        self.assertTrue(r[1].startswith("📝 Návrh: Akcia prípadu → hotová") and "ano #" in r[1] and "30 min" in r[1])
        self.assertIn("zamietnutá", r[2]); self.assertIn("policy odosielateľa", r[3]); self.assertIn("Sledovať", r[4])
        self.assertTrue(r[5].startswith("🗂 spam.test (domain)") and f"#{aid}" in r[5] and "body" not in r[5])
        self.assertTrue(r[6].startswith("📊 ja@firma.test: INBOX 6 správ"))
        self.assertIn("Použi: hotovo", r[7]); self.assertIn("❌", r[8])
        self.assertIn("cudzí", by["222"][0])                                       # user 2 nesmie report účtu usera 1
        den = helpers.audit_rows(c, action="telegram_denied")
        self.assertEqual((len(den), den[0]["target"], den[0]["ok"], den[0]["actor"]), (1, "999", 0, "telegram"))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM chat_proposals WHERE user_id=1").fetchone()[0], 4)   # 4 návrhy, nič nevykonané
        self.assertIsNone(policy.get_policy(c, U1, "email:newsletter@x.test"))

    def test_t5_2c_confirm_flow_and_offset(self):
        """sum → token → ano #token vykoná (actor=telegram); nie #token zruší; run_once posiela odpovede + ukladá offset."""
        c = self.conn
        replies, _ = telegram_in.process_updates(c, [_upd(1, 111, "sum spam@promo.test")])
        token = replies[0][1].split("ano #", 1)[1].split()[0]
        self.assertIsNone(policy.get_policy(c, U1, "email:spam@promo.test"))
        replies, _ = telegram_in.process_updates(c, [_upd(2, 222, f"ano #{token}")])   # cudzí user → návrh patrí inému
        self.assertIn("inému", replies[0][1])
        replies, _ = telegram_in.process_updates(c, [_upd(3, 111, f"ÁNO #{token}")])
        self.assertIn("✅ vykonané: set_sender_policy", replies[0][1])
        self.assertEqual(policy.get_policy(c, U1, "email:spam@promo.test")["verdict"], "noise")
        self.assertEqual(helpers.audit_rows(c, action="policy_set")[-1]["actor"], "telegram")
        replies, _ = telegram_in.process_updates(c, [_upd(4, 111, f"ano #{token}")])
        self.assertIn("vypršal", replies[0][1])
        replies, _ = telegram_in.process_updates(c, [_upd(5, 111, "sleduj vip.test")])
        token2 = replies[0][1].split("nie #", 1)[1].split()[0]
        self.assertIn("zrušený", telegram_in.process_updates(c, [_upd(6, 111, f"nie #{token2}")])[0][0][1])
        self.assertIsNone(policy.get_policy(c, U1, "domain:vip.test"))
        # run_once: getUpdates(offset) → odpovede cez sendMessage → offset uložený; prázdny poll = 0
        db.set_settings(c, {"notify.poll_offset": "40"}, U1)
        self.http.updates = [_upd(40, 111, "pomoc"), _upd(41, 999, "pomoc")]
        n = telegram_in.run_once(c, "123:FAKE-T5")
        self.assertEqual((n, self.http.calls[:2]), (2, ["getUpdates", "sendMessage"]))
        self.assertEqual(self.http.sent, [("111", telegram_in.HELP)])
        self.assertEqual(db.get_setting(c, "notify.poll_offset", U1), "42")
        self.assertEqual(telegram_in.run_once(c, "123:FAKE-T5"), 0)
        self.assertEqual(len(helpers.audit_rows(c, action="telegram_denied")), 1)


# ── T5.3 MCP stdio + T5.4 Bearer (server 8772 nad tmp kópiou prod DB) ────────
class T5Server(unittest.TestCase):
    PORT = 8772

    def _http(self, path, data=None, cookie=None, bearer=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}{path}", method="POST" if data is not None else "GET")
        if data is not None:
            req.add_header("Content-Type", "application/json")
            req.add_header("Origin", f"http://127.0.0.1:{self.PORT}")   # V6 F5b: POST vyžaduje same-origin
        if cookie:
            req.add_header("Cookie", cookie)
        if bearer:
            req.add_header("Authorization", f"Bearer {bearer}")
        try:
            with urllib.request.urlopen(req, data=json.dumps(data).encode() if data is not None else None, timeout=15) as r:
                return r.status, json.loads(r.read() or b"{}"), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def _mcp(self, token, msgs, framed=False):
        """Spustí scripts/v6_mcp.py, pošle správy (newline alebo Content-Length rámce), vráti odpovede podľa id."""
        env = {**os.environ, "V6_API_TOKEN": token, "V6_API_URL": f"http://127.0.0.1:{self.PORT}"}
        proc = subprocess.Popen([sys.executable, os.path.join(helpers.BASE_DIR, "scripts", "v6_mcp.py")], env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        payload = b""
        for m in msgs:
            raw = json.dumps(m).encode()
            payload += (b"Content-Length: %d\r\n\r\n" % len(raw) + raw) if framed else raw + b"\n"
        out, err = proc.communicate(payload, timeout=120)
        self.assertEqual(proc.returncode, 0, err.decode()[-500:])
        resps = []
        if framed:
            self.assertTrue(out.startswith(b"Content-Length:"), out[:80])
            rest = out
            while rest.startswith(b"Content-Length:"):
                head, _, rest = rest.partition(b"\r\n\r\n")
                n = int(head.split(b":")[1]); resps.append(json.loads(rest[:n])); rest = rest[n:]
        else:
            resps = [json.loads(l) for l in out.splitlines() if l.strip()]
        return {r.get("id"): r for r in resps}

    def test_t5_3_4_mcp_and_bearer(self):
        helpers.redirect_audit_log()
        path = helpers.tmp_db("t5-server", from_prod=True)
        conn = helpers.init_db_isolated()
        from src.modules import auth
        email, pw = "t5-tester@test.local", "t5-heslo-1234567"
        self.assertTrue(auth.register("T5 Tester", email, pw, by_admin_user_id=1).get("ok"))
        uid = conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()[0]
        tw = api_tokens.create(conn, uid, "write", ["read", "write"])
        tr = api_tokens.create(conn, uid, "read", "read")
        conn.commit()
        self.assertEqual((api_tokens.verify(conn, tw["token"])[0], api_tokens.verify(conn, tr["token"])[1]), (uid, ["read"]))
        self.assertIsNone(api_tokens.verify(conn, "v6_zle")); self.assertIsNone(api_tokens.verify(conn, tw["token"][:-1] + "x"))
        with self.assertRaises(ValueError):
            api_tokens.norm_scopes(["admin"])
        conn.close()
        env = {**os.environ, "V6_DB_PATH": path, "V6_TEST_PORT": str(self.PORT)}
        proc = subprocess.Popen([sys.executable, "-m", "src.api.app"], cwd=helpers.BASE_DIR, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            for _ in range(60):
                try:
                    self._http("/api/health"); break
                except (urllib.error.URLError, ConnectionError, OSError):
                    if proc.poll() is not None:
                        self.fail("server skončil predčasne:\n" + (proc.stdout.read() or "")[-2000:])
                    time.sleep(0.5)
            W, R = tw["token"], tr["token"]
            # T5.4 Bearer
            self.assertEqual(self._http("/api/policy")[0], 401)
            self.assertEqual(self._http("/api/policy", bearer="v6_neplatny_token_xxxxxxxxxxxxxxxx")[0], 401)
            code, body, _ = self._http("/api/policy", bearer=R); self.assertEqual((code, body["ok"]), (200, True))
            code, body, _ = self._http("/api/auth/me", bearer=R); self.assertEqual((code, body["user"]["via"]), (200, "token"))
            self.assertEqual(self._http("/api/policy/set", {"key": "a@b.test", "verdict": "noise"}, bearer=R)[0], 403)
            code, body, _ = self._http("/api/chat/action", {"name": "list_policies", "args": {}}, bearer=R)
            self.assertEqual((code, body["ok"], body["kind"]), (200, True, "read"))
            code, body, _ = self._http("/api/chat/action", {"name": "set_sender_policy", "args": {"key": "a@b.test", "verdict": "noise"}}, bearer=R)
            self.assertEqual(code, 403); self.assertIn("write", body["error"])
            code, body, _ = self._http("/api/chat/action", {"name": "set_sender_policy", "args": {"key": "a@b.test", "verdict": "noise"}}, bearer=W)
            self.assertEqual((code, body["kind"]), (200, "write")); tok = body["proposal"]["token"]
            code, body, _ = self._http("/api/chat/confirm", {"token": tok}, bearer=R); self.assertEqual(code, 403)
            code, body, _ = self._http("/api/chat/confirm", {"token": tok}, bearer=W)
            self.assertEqual((code, body["ok"], body["action"]), (200, True, "set_sender_policy"))
            self.assertEqual(self._http("/api/tokens", bearer=W)[0], 403)
            self.assertEqual(self._http("/api/tokens", {"label": "x"}, bearer=W)[0], 403)
            self.assertEqual(self._http("/api/maintenance/config", bearer=R)[0], 200)
            self.assertEqual(self._http("/api/maintenance/report?account_id=example-org-example-org", bearer=R)[0], 400)   # cudzí účet
            code, body, _ = self._http("/api/maintenance/cleanup", {"account_id": "x", "dry_run": False}, bearer=W)
            self.assertEqual(code, 403)                                                       # ostré len admin + confirm:true
            # cookie session: správa tokenov
            code, body, hdr = self._http("/api/auth/login", {"email": email, "password": pw}); self.assertEqual(code, 200, body)
            sid = [v for v in hdr.get_all("Set-Cookie") or [] if v.startswith("sid=")][0].split(";")[0]
            code, body, _ = self._http("/api/tokens", {"label": "ui", "scopes": ["read"]}, cookie=sid)
            self.assertEqual((code, body["ok"], body["scopes"]), (200, True, ["read"])); self.assertTrue(body["token"].startswith("v6_"))
            code, body, _ = self._http("/api/tokens", cookie=sid)
            self.assertEqual((code, len(body["items"])), (200, 3)); self.assertNotIn("token", body["items"][0])
            code, body, _ = self._http("/api/tokens/revoke", {"id": tr["token_hash"][:12]}, cookie=sid); self.assertEqual((code, body["ok"]), (200, True))
            self.assertEqual(self._http("/api/policy", bearer=R)[0], 401)                    # odvolaný
            self.assertEqual(self._http("/api/tokens/revoke", {"id": tr["token_hash"][:12]}, cookie=sid)[0], 404)
            code, body, _ = self._http("/api/chat/actions", cookie=sid)
            self.assertEqual(code, 200); self.assertIn("mailbox_cleanup", {t["name"] for t in body["items"]})
            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.PORT}/tokens.js", headers={"Cookie": sid}), timeout=10) as r:
                self.assertEqual(r.status, 200); self.assertIn(b"window.Tokens", r.read())
            # T5.3 MCP stdio (newline framing)
            resp = self._mcp(W, [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_policies", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "mailbox_report", "arguments": {"account_id": "example-org-example-org"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "set_sender_policy", "arguments": {"key": "mcp@x.test", "verdict": "watch"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "nieco/ine"},
            ])
            self.assertEqual(resp[1]["result"]["protocolVersion"], "2024-11-05"); self.assertIn("tools", resp[1]["result"]["capabilities"])
            names = {t["name"] for t in resp[2]["result"]["tools"]}
            self.assertTrue({"confirm", "mailbox_report", "list_policies", "mailbox_cleanup", "mark_read"} <= names)
            self.assertEqual(next(t for t in resp[2]["result"]["tools"] if t["name"] == "mailbox_report")["inputSchema"]["required"], ["account_id"])
            r3 = json.loads(resp[3]["result"]["content"][0]["text"])
            self.assertFalse(resp[3]["result"]["isError"]); self.assertEqual(r3["result"]["policies"][0]["key"], "email:a@b.test")
            r4 = json.loads(resp[4]["result"]["content"][0]["text"])
            self.assertTrue(resp[4]["result"]["isError"]); self.assertFalse(r4["ok"]); self.assertIn("error", r4)   # cudzí/nedostupný účet → JSON ok:false
            r5 = json.loads(resp[5]["result"]["content"][0]["text"])
            self.assertEqual(r5["kind"], "write"); ptoken = r5["proposal"]["token"]
            self.assertEqual(resp[6]["error"]["code"], -32601)
            # confirm cez MCP (Content-Length rámce) + ping
            resp = self._mcp(W, [{"jsonrpc": "2.0", "id": 7, "method": "ping"},
                                 {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "confirm", "arguments": {"proposal_token": ptoken}}}], framed=True)
            self.assertEqual(resp[7]["result"], {})
            r8 = json.loads(resp[8]["result"]["content"][0]["text"]); self.assertTrue(r8["ok"] and r8["action"] == "set_sender_policy")
            # neplatný token → error; read scope → write odmietnutý
            resp = self._mcp("v6_neplatny_token_xxxxxxxxxxxxxxxx", [{"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "list_policies", "arguments": {}}},
                                                                    {"jsonrpc": "2.0", "id": 10, "method": "tools/list"}])
            self.assertTrue(resp[9]["result"]["isError"]); self.assertIn("401", resp[9]["result"]["content"][0]["text"])
            self.assertIn("error", resp[10])
            code, body, _ = self._http("/api/tokens", {"label": "read2", "scopes": "read"}, cookie=sid); R2 = body["token"]
            resp = self._mcp(R2, [{"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "set_sender_policy", "arguments": {"key": "z@z.test", "verdict": "noise"}}}])
            self.assertTrue(resp[11]["result"]["isError"]); self.assertIn("403", resp[11]["result"]["content"][0]["text"])
            resp = self._mcp("", [{"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "list_policies", "arguments": {}}}])
            self.assertIn("V6_API_TOKEN", resp[12]["result"]["content"][0]["text"])
            # audit actor=mcp v DB servera
            c2 = db.get_conn()
            try:
                self.assertEqual(c2.execute("SELECT actor FROM audit_log WHERE action='policy_set' ORDER BY id DESC LIMIT 1").fetchone()[0], "mcp")
            finally:
                c2.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
