"""T2 — F1 Sender policy (docs/TESTING-PROTOCOL.md T2.1–T2.6 + doplnky). Fake IMAP, dočasná DB, žiadna sieť.
T2.8 (doplnok): krátky server na 8772 nad tmp kópiou DB → login → GET /api/policy."""
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone, timedelta

from tests import helpers
from src.store import db, db_schema_v6
from src.modules import policy, policy_metrics, audit, actions
from src.api import routes_policy
from src.pipeline import sync as sync_mod

ACC = "acc-pol"
U = 1


class FakeHandler:
    """Minimálny náhradník za http Handler pre routes_policy (bez servera)."""

    def __init__(self, user, path="/api/policy"):
        self.user, self.path, self.sent = user, path, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


def _get(user, path):
    h = FakeHandler(user, path)
    assert routes_policy.handle_get(h, path.split("?")[0])
    return h.sent


def _post(user, path, payload):
    h = FakeHandler(user, path)
    assert routes_policy.handle_post(h, path, payload)
    return h.sent


class T2Policy(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t2")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=U, email="ja@firma.test")
        self.admin = {"id": U, "role": "admin", "email": "a@b"}

    def tearDown(self):
        self.conn.close()

    def _sp(self, key, verdict, scope="me", force=0, source="user", user_id=U):
        policy.set_policy(self.conn, user_id, key, verdict, source=source, scope=scope, force=force)
        self.conn.commit()

    def _res(self, addr, roles=()):
        return policy.resolve(self.conn, U, addr, None, roles)

    # ── T2.1 priorita ────────────────────────────────────────────────────────
    def test_t2_1_priority(self):
        """T2.1 priorita: email(me) › email(role) › domain force › email(all) › domain › sent › None (8 prípadov)."""
        # 1 neznámy
        self.assertEqual(self._res("x@nikde.test"), (None, None, None))
        # 2 doména (me) vs nič
        self._sp("domain:dodavatel.test", "noise")
        self.assertEqual(self._res("Obchod@Dodavatel.test")[:2], ("noise", "user"))
        # 3 email(me) prebije doménu
        self._sp("email:sef@dodavatel.test", "watch")
        self.assertEqual(self._res("sef@dodavatel.test"), ("watch", "user", "email:sef@dodavatel.test"))
        # 4 email(all) prebije obyčajnú doménu(me)
        self._sp("email:vip@dodavatel.test", "case", scope="all")
        self.assertEqual(self._res("vip@dodavatel.test")[0], "case")
        # 5 doména s force prebije email(all)
        self._sp("domain:dodavatel.test", "block", force=1)
        self.assertEqual(self._res("vip@dodavatel.test")[0], "block")
        # 6 ... ale nie email(me)
        self.assertEqual(self._res("sef@dodavatel.test")[0], "watch")
        # 7 email(role) prebije doménu force, email(me) prebije rolu
        self._sp("email:vip@dodavatel.test", "normal", scope="role:obchodnik")
        self.assertEqual(self._res("vip@dodavatel.test", roles=("obchodnik",))[0], "normal")
        self.assertEqual(self._res("vip@dodavatel.test", roles=())[0], "block")   # bez roly rola neplatí
        self._sp("email:vip@dodavatel.test", "watch")
        self.assertEqual(self._res("vip@dodavatel.test", roles=("obchodnik",))[0], "watch")
        # 8 sent-whitelist je až za doménou; scope me cudzieho usera sa neaplikuje
        self._sp("email:info@dodavatel.test", "normal", source="sent")
        self.assertEqual(self._res("info@dodavatel.test"), ("block", "user", "domain:dodavatel.test"))
        self._sp("email:sam@inde.test", "normal", source="sent")
        self.assertEqual(self._res("sam@inde.test"), ("normal", "sent", "email:sam@inde.test"))
        self._sp("email:cudzi@inde.test", "case", user_id=2)
        self.assertEqual(self._res("cudzi@inde.test"), (None, None, None))
        # validácia kľúčov
        self.assertEqual(policy.norm_key(" Niekto@Firma.SK "), "email:niekto@firma.sk")
        self.assertEqual(policy.norm_key("firma.sk"), "domain:firma.sk")
        with self.assertRaises(ValueError):
            policy.norm_key("domain:a@b")
        with self.assertRaises(ValueError):
            policy.set_policy(self.conn, U, "email:a@b.c", "zly")

    # ── T2.2 sent-whitelist ──────────────────────────────────────────────────
    def test_t2_2_sent_whitelist(self):
        """T2.2 adresy z priečinka Sent (special-use \\\\Sent) → policy normal/sent; vlastná adresa vynechaná;
        existujúca policy sa neprepíše; resolve → normal."""
        self._sp("email:znamy@partner.test", "watch")
        sent = {
            1: b"To: Prokop <prokop@partner.test>, znamy@partner.test\r\nCc: JA <ja@firma.test>\r\n\r\n",
            2: b"To: \"Novak, Jan\" <jan.novak@klient.test>\r\n\r\n",
            3: b"To: PROKOP@partner.test\r\n\r\n",
        }
        fake = helpers.FakeIMAP({}, sent=sent)
        acc = db.get_account(self.conn, ACC)
        with helpers.patched_imap(fake):
            res = policy.sent_whitelist_refresh(self.conn, acc)
        self.conn.commit()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["folder"], "Sent")
        self.assertEqual(res["added"], 2, res)          # prokop + jan (znamy existuje, ja = vlastná)
        self.assertEqual(self._res("prokop@partner.test"), ("normal", "sent", "email:prokop@partner.test"))
        self.assertEqual(self._res("jan.novak@klient.test")[0], "normal")
        self.assertEqual(self._res("znamy@partner.test")[0], "watch")   # neprepísané
        self.assertIsNone(policy.get_policy(self.conn, U, "email:ja@firma.test"))
        self.assertTrue(fake.logged_out)
        with helpers.patched_imap(fake):                # idempotentné
            res2 = policy.sent_whitelist_refresh(self.conn, acc)
        self.assertEqual(res2["added"], 0)
        # bez Sent priečinka → ok=False, žiadny zápis
        with helpers.patched_imap(helpers.FakeIMAP({})):
            res3 = policy.sent_whitelist_refresh(self.conn, acc)
        self.assertFalse(res3["ok"])

    # ── T2.3 hviezdička ──────────────────────────────────────────────────────
    def test_t2_3_star_to_watch(self):
        """T2.3 starred 0→1 (resync) → policy watch/star; 1→0 policy neruší; `case` sa neprepíše; nový mail s \\\\Flagged."""
        rid = helpers.seed_mail(self.conn, ACC, 11, user_id=U, from_addr="Star@Sender.test")
        n = sync_mod._resync_flags(self.conn, ACC, {11: "\\Seen \\Flagged"})
        self.assertEqual(n, 1)
        self.assertEqual(helpers.mail_row(self.conn, rid)["starred"], 1)
        p = policy.get_policy(self.conn, U, "email:star@sender.test")
        self.assertEqual((p["verdict"], p["source"]), ("watch", "star"))
        self.assertIn("star_policies=1", helpers.audit_rows(self.conn, action="resync_flags")[-1]["detail"])
        # odstránenie hviezdičky policy neruší
        sync_mod._resync_flags(self.conn, ACC, {11: "\\Seen"})
        self.assertEqual(helpers.mail_row(self.conn, rid)["starred"], 0)
        self.assertIsNotNone(policy.get_policy(self.conn, U, "email:star@sender.test"))
        # opakované 0→1 = žiadna zmena (idempotentné), user-zmena na case sa neprepíše
        sync_mod._resync_flags(self.conn, ACC, {11: "\\Seen \\Flagged"})
        self.assertEqual(policy.get_policy(self.conn, U, "email:star@sender.test")["source"], "star")
        self._sp("email:star@sender.test", "case")
        sync_mod._resync_flags(self.conn, ACC, {11: ""})
        sync_mod._resync_flags(self.conn, ACC, {11: "\\Flagged"})
        self.assertEqual(policy.get_policy(self.conn, U, "email:star@sender.test")["verdict"], "case")
        # nový mail, ktorý prišiel už s \\Flagged (fetch/upsert prvýkrát) → hook
        acc = db.get_account(self.conn, ACC)
        helpers.seed_mail(self.conn, ACC, 12, user_id=U, flags="\\Flagged", from_addr="novy@sender.test",
                          msg_id="<novy-12@sender.test>")
        metas = [{"id": "<novy-12@sender.test>", "user_id": U, "flags": "\\Flagged"},
                 {"id": "<neexistuje>", "user_id": U, "flags": "\\Flagged"}]
        self.assertEqual(sync_mod._star_hooks_for_new(self.conn, acc, metas), 1)
        self.assertEqual(policy.get_policy(self.conn, U, "email:novy@sender.test")["source"], "star")
        # UI hviezdička cez actions.flag (IMAP-first) → starred=1; policy vzniká až sync hookom (fetch/resync)
        rid3 = helpers.seed_mail(self.conn, ACC, 13, user_id=U, from_addr="klik@sender.test")
        fake = helpers.FakeIMAP({13: set()})
        with helpers.patched_imap(fake):
            self.assertTrue(actions.flag(rid3, U)["ok"])
        self.assertIn("\\Flagged", fake.msgs[13])
        self.assertEqual(helpers.mail_row(self.conn, rid3)["starred"], 1)

    # ── T2.4 mode gating ─────────────────────────────────────────────────────
    def _seed_decisions(self, verdict, agree, disagree, days_ago=1):
        ag_type = {"noise": "archive", "block": "delete", "watch": "flag", "case": "flag"}[verdict]
        dis_type = {"noise": "flag", "block": "flag", "watch": "delete", "case": "delete"}[verdict]
        ts = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
        for i, t in enumerate([ag_type] * agree + [dis_type] * disagree):
            mid = f"<dec-{verdict}-{i}-{uuid.uuid4().hex[:6]}@t>"
            helpers.seed_mail(self.conn, ACC, 1000 + i, user_id=U, msg_id=mid, from_addr=f"s{i}@{verdict}.test")
            self.conn.execute("UPDATE emails SET policy_verdict=? WHERE id=?", (verdict, mid))
            self.conn.execute("INSERT INTO decisions(id,user_id,email_id,type,state,recorded_at) VALUES (?,?,?,?,'executed',?)",
                              (str(uuid.uuid4()), U, mid, t, ts))
        self.conn.commit()

    def test_t2_4_mode_gating(self):
        """T2.4 agreement 0,85 → auto = 403 (+audit ok=0); 0,95 & 20 vzoriek → OK; list/label vždy OK; default label."""
        self.assertEqual(policy.get_modes(self.conn, U), {v: "label" for v in policy.GATED_VERDICTS})
        self._seed_decisions("noise", 17, 3)                       # 0.85 z 20
        m = policy_metrics.agreement(self.conn, U, "noise")
        self.assertEqual((m["samples"], m["agreement"]), (20, 0.85))
        self.assertFalse(m["auto_allowed"])
        code, body = _post(self.admin, "/api/policy/mode", {"verdict": "noise", "mode": "auto"})
        self.assertEqual(code, 403, body); self.assertIn("zhoda", body["error"])
        self.assertEqual(policy.get_mode(self.conn, U, "noise"), "label")
        self.assertEqual(helpers.audit_rows(self.conn, action="policy_mode")[-1]["ok"], 0)
        code, body = _post(self.admin, "/api/policy/mode", {"verdict": "noise", "mode": "list"})
        self.assertEqual(code, 200); self.assertEqual(policy.get_mode(self.conn, U, "noise"), "list")
        # block: 19/20 = 0.95 ale iba 20 vzoriek → OK; 19/19 = 1.0 ale 19 vzoriek → 403
        self._seed_decisions("block", 19, 1)
        code, body = _post(self.admin, "/api/policy/mode", {"verdict": "block", "mode": "auto"})
        self.assertEqual(code, 200, body); self.assertEqual(policy.get_mode(self.conn, U, "block"), "auto")
        self._seed_decisions("watch", 19, 0)
        code, body = _post(self.admin, "/api/policy/mode", {"verdict": "watch", "mode": "auto"})
        self.assertEqual(code, 403); self.assertIn("vzoriek 19", body["error"])
        # staré rozhodnutia (> 7 dní) sa nepočítajú
        self._seed_decisions("case", 25, 0, days_ago=9)
        self.assertEqual(policy_metrics.agreement(self.conn, U, "case")["samples"], 0)
        code, body = _post(self.admin, "/api/policy/mode", {"verdict": "normal", "mode": "auto"})
        self.assertEqual(code, 400)
        # metriky endpoint + owner-scoping (user 2 nevidí user 1)
        code, body = _get(self.admin, "/api/policy/metrics?days=7")
        self.assertEqual(code, 200); self.assertEqual(body["metrics"]["block"]["mode"], "auto")
        code, body = _get({"id": 2, "role": "user"}, "/api/policy/metrics")
        self.assertEqual(body["metrics"]["block"]["samples"], 0)

    # ── T2.5 simulate bez zápisu ─────────────────────────────────────────────
    def _counts(self):
        c = self.conn
        return tuple(c.execute(q).fetchone()[0] for q in (
            "SELECT COUNT(*) FROM sender_policy", "SELECT COUNT(*) FROM audit_log", "SELECT COUNT(*) FROM decisions",
            "SELECT COUNT(*) FROM emails WHERE policy_verdict IS NOT NULL", "SELECT COUNT(*) FROM mail_proposals",
            "SELECT COUNT(*) FROM settings", "SELECT total_changes()"))

    def test_t2_5_simulate_no_write(self):
        """T2.5 POST /api/policy/simulate → zoznam {email_id, from, verdict, source, would_do}; žiadny zápis."""
        self._sp("domain:noise.test", "noise")
        self._sp("email:vip@klient.test", "case")
        helpers.seed_mail(self.conn, ACC, 21, from_addr="news@noise.test", msg_id="<s21@t>")
        helpers.seed_mail(self.conn, ACC, 22, from_addr="vip@klient.test", msg_id="<s22@t>")
        helpers.seed_mail(self.conn, ACC, 23, from_addr="nikto@neznamy.test", msg_id="<s23@t>")
        helpers.seed_mail(self.conn, ACC, 24, from_addr="x@noise.test", msg_id="<s24@t>", folder="trash")
        before = self._counts()
        code, body = _post(self.admin, "/api/policy/simulate", {"limit": 10})
        self.assertEqual(code, 200); self.assertTrue(body["ok"])
        items = {i["from"]: i for i in body["items"]}
        self.assertEqual(set(items), {"news@noise.test", "vip@klient.test", "nikto@neznamy.test"})   # trash vynechaný
        self.assertEqual((items["news@noise.test"]["verdict"], items["news@noise.test"]["source"]), ("noise", "user"))
        self.assertIn("policy_verdict=noise", items["news@noise.test"]["would_do"])
        self.assertIsNone(items["nikto@neznamy.test"]["verdict"])
        self.assertIn("návrh", items["nikto@neznamy.test"]["would_do"])
        for k in ("email_id", "from", "verdict", "source", "would_do"):
            self.assertIn(k, items["vip@klient.test"])
        self.assertEqual(self._counts(), before)
        # would_do podľa režimu auto (len text, stále bez zápisu)
        self.assertEqual(policy.would_do("noise", "auto"), "vykonať: archive")
        self.assertEqual(policy.would_do("block", "auto"), "vykonať: trash")
        self.assertEqual(policy.would_do("watch", "auto"), "nič, len notifikácia")
        self.assertEqual(policy.would_do("noise", "list"), "len zobraziť")

    # ── T2.6 migrácia ────────────────────────────────────────────────────────
    def test_t2_6_migration_idempotent(self):
        """T2.6 sender_rules → sender_policy: delete→noise, mark_read→normal, archive→noise, none vynechané; 2× beh = rovnaký počet."""
        rows = [("email:a@x.test", "delete", 0.9), ("domain:y.test", "mark_read", 0.7),
                ("email:c@z.test", "archive", 0.6), ("email:d@z.test", "none", 0.5)]
        for k, a, c in rows:
            self.conn.execute("INSERT OR REPLACE INTO sender_rules(user_id,sender_key,action,confidence,hits,source,updated_at) VALUES (?,?,?,?,3,'learned',1)",
                              (U, k, a, c))
        self.conn.commit()
        n1 = db_schema_v6.migrate_sender_rules(self.conn); self.conn.commit()
        self.assertEqual(n1, 3)
        cnt = lambda: self.conn.execute("SELECT COUNT(*) FROM sender_policy").fetchone()[0]
        c1 = cnt()
        self.assertEqual(policy.get_policy(self.conn, U, "email:a@x.test")["verdict"], "noise")
        self.assertEqual(policy.get_policy(self.conn, U, "domain:y.test")["verdict"], "normal")
        self.assertEqual(policy.get_policy(self.conn, U, "email:c@z.test")["source"], "learned")
        self.assertEqual(policy.get_policy(self.conn, U, "email:c@z.test")["hits"], 3)
        # user medzitým zmení → migrácia (ensure pri init_db) to neprepíše
        self._sp("email:a@x.test", "watch")
        n2 = db_schema_v6.migrate_sender_rules(self.conn); self.conn.commit()
        self.assertEqual(n2, 0); self.assertEqual(cnt(), c1)
        db_schema_v6.ensure(self.conn)
        self.assertEqual(cnt(), c1)
        self.assertEqual(policy.get_policy(self.conn, U, "email:a@x.test")["verdict"], "watch")
        self.assertIn("kind", {c[1] for c in self.conn.execute("PRAGMA table_info(mail_proposals)")})

    # ── doplnky: endpointy set/delete/GET, návrhy, apply_verdict ─────────────
    def test_t2_7u_endpoints_and_proposals(self):
        """GET /api/policy, set/delete (audit, owner-scoping, scope all len admin), návrh → confirm/reject."""
        user2 = {"id": 2, "role": "user"}
        code, body = _post(self.admin, "/api/policy/set", {"key": "Firma.SK", "verdict": "noise", "force": True, "reason": "newsletter"})
        self.assertEqual(code, 200, body); self.assertEqual(body["policy"]["key"], "domain:firma.sk"); self.assertEqual(body["policy"]["force"], 1)
        a = helpers.audit_rows(self.conn, action="policy_set")
        self.assertEqual((len(a), a[0]["actor"], a[0]["ok"]), (1, "ui", 1))
        self.assertEqual(_post(self.admin, "/api/policy/set", {"key": "zly kluc", "verdict": "noise"})[0], 400)
        self.assertEqual(_post(user2, "/api/policy/set", {"key": "domain:q.test", "verdict": "noise", "scope": "all"})[0], 403)
        self.assertEqual(_post(self.admin, "/api/policy/set", {"key": "domain:q.test", "verdict": "watch", "scope": "all"})[0], 200)
        code, body = _get(self.admin, "/api/policy")
        self.assertEqual(code, 200)
        self.assertEqual({i["key"] for i in body["items"]}, {"domain:firma.sk", "domain:q.test"})
        self.assertEqual(body["modes"]["noise"], "label"); self.assertIn("metrics", body); self.assertEqual(body["proposals"], [])
        code, body = _get(user2, "/api/policy")           # user 2 vidí len scope all
        self.assertEqual([i["key"] for i in body["items"]], ["domain:q.test"])
        self.assertEqual(_post(user2, "/api/policy/delete", {"key": "domain:firma.sk"})[1]["deleted"], 0)   # cudzie nezmaže
        self.assertEqual(_post(self.admin, "/api/policy/delete", {"key": "domain:firma.sk"})[1]["deleted"], 1)
        self.assertEqual(len(helpers.audit_rows(self.conn, action="policy_delete")), 2)
        # návrh policy (F1.3) → potvrdenie zapíše policy source=user (ai→user), zamietnutie nie
        rid = helpers.seed_mail(self.conn, ACC, 31, from_addr="new@vendor.test", msg_id="<p31@t>")
        rid2 = helpers.seed_mail(self.conn, ACC, 32, from_addr="new@vendor.test", msg_id="<p32@t>")
        r = policy.propose_policy(self.conn, U, "<p31@t>", "domain:vendor.test", "noise", "reklamné maily", 0.8)
        self.conn.commit()
        self.assertTrue(r["ok"]); self.assertFalse(r["existing"])
        r2 = policy.propose_policy(self.conn, U, "<p32@t>", "domain:vendor.test", "noise", "dup")
        self.assertTrue(r2["existing"])                    # jeden návrh per kľúč
        props = _get(self.admin, "/api/policy")[1]["proposals"]
        self.assertEqual(len(props), 1); self.assertEqual(props[0]["key"], "domain:vendor.test"); self.assertEqual(props[0]["mail_rowid"], rid)
        # návrh policy sa akciou usera nad mailom neuzatvára (autoproc guard)
        with helpers.patched_imap(helpers.FakeIMAP({31: set()})):
            self.assertTrue(actions.mark_read(rid, U)["ok"])
        self.assertEqual(self.conn.execute("SELECT status FROM mail_proposals WHERE email_id='<p31@t>'").fetchone()[0], "pending")
        self.assertEqual(_post(user2, "/api/policy/confirm", {"email_id": "<p31@t>"})[0], 404)   # cudzí návrh
        code, body = _post(self.admin, "/api/policy/confirm", {"email_id": "<p31@t>"})
        self.assertEqual(code, 200, body); self.assertEqual(body["policy"]["source"], "user"); self.assertIn("ai→user", body["policy"]["reason"])
        self.assertEqual(self._res("kto@vendor.test")[0], "noise")
        self.assertEqual(_get(self.admin, "/api/policy")[1]["proposals"], [])
        self.assertEqual(_post(self.admin, "/api/policy/confirm", {"email_id": "<p31@t>"})[0], 404)   # už rozhodnuté
        policy.propose_policy(self.conn, U, "<p32@t>", "email:new@vendor.test", "block", "x"); self.conn.commit()
        self.assertEqual(_post(self.admin, "/api/policy/reject", {"email_id": "<p32@t>"})[1]["status"], "dismissed")
        self.assertIsNone(policy.get_policy(self.conn, U, "email:new@vendor.test"))
        # návrh akcie (autoproc) sa policy návrhom neprepíše; v UI zozname proposals kind=policy nefiguruje ako akcia
        self.conn.execute("INSERT OR REPLACE INTO mail_proposals(user_id,email_id,action,status,created_ts,kind) VALUES (?,?,?,'pending',1,'action')",
                          (U, "<p31@t>", "archive")); self.conn.commit()
        self.assertFalse(policy.propose_policy(self.conn, U, "<p31@t>", "domain:other.test", "noise")["ok"])
        from src.api import serialize
        ml = {m["id"]: m for m in serialize.mails_json(self.conn, U)}
        self.assertEqual(ml[str(rid)]["proposal"]["action"], "archive")
        self.assertIn("starred", ml[str(rid)]); self.assertIn("policy_verdict", ml[str(rid)])
        self.assertEqual(len(helpers.audit_rows(self.conn, action="policy_proposal_confirm")), 3)

    def test_t2_7v_apply_verdict_modes(self):
        """apply_verdict: list → nič; label → policy_verdict (+ai_category noise); auto noise → archív IMAP-first,
        auto block → kôš; watch auto → nič; IMAP zlyhanie → pending, DB nezmenená."""
        self._sp("domain:noise.test", "noise"); self._sp("domain:bad.test", "block"); self._sp("email:w@x.test", "watch")
        mk = lambda uid, addr: helpers.mail_row(self.conn, helpers.seed_mail(self.conn, ACC, uid, from_addr=addr, msg_id=f"<a{uid}@t>"))
        r1 = mk(41, "a@noise.test")
        db.set_settings(self.conn, {"policy.mode.noise": "list"}, U)
        out = policy.apply_verdict(self.conn, U, r1, "noise", "user", "domain:noise.test"); self.conn.commit()
        self.assertEqual((out["mode"], out["did"]), ("list", None))
        self.assertIsNone(helpers.mail_row(self.conn, r1["rowid"])["policy_verdict"])
        db.set_settings(self.conn, {"policy.mode.noise": "label"}, U)
        out = policy.apply_verdict(self.conn, U, r1, "noise", "user", "domain:noise.test"); self.conn.commit()
        row = helpers.mail_row(self.conn, r1["rowid"])
        self.assertEqual((out["did"], row["policy_verdict"], row["ai_category"], row["folder"]), (None, "noise", "noise", "INBOX"))
        self.assertEqual(policy.get_policy(self.conn, U, "domain:noise.test")["hits"], 1)
        db.set_settings(self.conn, {"policy.mode.noise": "auto", "policy.mode.block": "auto", "policy.mode.watch": "auto"}, U)
        r2, r3, r4 = mk(42, "b@noise.test"), mk(43, "c@bad.test"), mk(44, "w@x.test")
        fake = helpers.FakeIMAP({42: set(), 43: set(), 44: set()})
        with helpers.patched_imap(fake):
            o2 = policy.apply_verdict(self.conn, U, r2, "noise", "user", "domain:noise.test")
            o3 = policy.apply_verdict(self.conn, U, r3, "block", "user", "domain:bad.test")
            o4 = policy.apply_verdict(self.conn, U, r4, "watch", "user", "email:w@x.test")
        self.conn.commit()
        self.assertEqual((o2["did"], o2["ok"]), ("archive", True)); self.assertIn(42, fake.folders["All Mail"])
        self.assertEqual(helpers.mail_row(self.conn, r2["rowid"])["folder"], "archived")
        self.assertEqual((o3["did"], o3["ok"]), ("trash", True)); self.assertIn(43, fake.folders["Trash"])
        self.assertEqual(helpers.mail_row(self.conn, r3["rowid"])["folder"], "trash")
        self.assertEqual((o4["did"], helpers.mail_row(self.conn, r4["rowid"])["policy_verdict"]), (None, "watch"))
        self.assertEqual(helpers.audit_rows(self.conn, action="archive")[-1]["actor"], "policy")
        r5 = mk(45, "d@noise.test")
        with helpers.patched_imap(helpers.FakeIMAP({45: set()}, fail_all=True)):
            o5 = policy.apply_verdict(self.conn, U, r5, "noise", "user", "domain:noise.test")
        self.assertFalse(o5["ok"]); self.assertEqual(helpers.mail_row(self.conn, r5["rowid"])["folder"], "INBOX")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM pending_writes").fetchone()[0], 1)


class T2Server(unittest.TestCase):
    """T2.8 (doplnok): server na 8772 nad tmp kópiou produkčnej DB → login → GET /api/policy 200 + POST simulate."""
    PORT = 8772

    def _http(self, path, data=None, cookie=None):
        url = f"http://127.0.0.1:{self.PORT}{path}"
        req = urllib.request.Request(url, method="POST" if data is not None else "GET")
        if data is not None:
            req.add_header("Content-Type", "application/json")
            req.add_header("Origin", f"http://127.0.0.1:{self.PORT}")   # V6 F5b: POST vyžaduje same-origin
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(req, data=json.dumps(data).encode() if data is not None else None, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}"), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def test_t2_8_server_policy_endpoint(self):
        helpers.redirect_audit_log()
        path = helpers.tmp_db("t2-server", from_prod=True)
        conn = helpers.init_db_isolated()
        from src.modules import auth
        email, pw = "t2-tester@test.local", "t2-heslo-1234567"
        self.assertTrue(auth.register("T2 Tester", email, pw, by_admin_user_id=1).get("ok"))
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
            self.assertEqual(self._http("/api/policy")[0], 401)
            code, body, hdr = self._http("/api/auth/login", {"email": email, "password": pw})
            self.assertEqual(code, 200, body)
            sid = [v for v in hdr.get_all("Set-Cookie") or [] if v.startswith("sid=")][0].split(";")[0]
            code, body, _ = self._http("/api/policy", cookie=sid)
            self.assertEqual(code, 200, body); self.assertTrue(body["ok"])
            self.assertEqual(body["items"], []); self.assertEqual(body["modes"]["noise"], "label")
            code, body, _ = self._http("/api/policy/simulate", {"limit": 5}, cookie=sid)
            self.assertEqual(code, 200); self.assertEqual(body["items"], [])     # nový user nemá maily
            code, body, _ = self._http("/api/policy/mode", {"verdict": "block", "mode": "auto"}, cookie=sid)
            self.assertEqual(code, 403)
            req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}/policy.js", headers={"Cookie": sid})
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual(r.status, 200); self.assertIn(b"window.Policy", r.read())
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
