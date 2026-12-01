"""T4 — F3 Prípady: level / owner rola / followers / udalosti (docs/TESTING-PROTOCOL.md T4.1–T4.3 + doplnky:
follow/unfollow endpointy, owner-scoping, state_change + note → follower, web feed, limit 20).
Dočasná DB, FakeIMAP, send_telegram zachytené monkeypatchom, žiadny claude/npx, žiadna sieť.
T4.6 (doplnok): server 8772 nad tmp kópiou prod DB → login → /api/case/followers|level|follow|events, /cases.js."""
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request

from tests import helpers
from src.store import db
from src.modules import actions, cases as cases_mod, cases_v6, notify, notify_matrix, policy, relevance, roles
from src.pipeline import sync as sync_mod
from src.api import routes_cases, serialize

ACC = "acc-cases"
U, F, N = 1, 2, 3          # owner (admin, všetky roly) · follower (obchodnik) · ne-follower (obchodnik)


class FakeHandler:
    def __init__(self, user, path):
        self.user, self.path, self.sent = user, path, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


def _get(user, path):
    h = FakeHandler(user, path)
    assert routes_cases.handle_get(h, path.split("?")[0])
    return h.sent


def _post(user, path, payload):
    h = FakeHandler(user, path)
    assert routes_cases.handle_post(h, path, payload)
    return h.sent


class T4Cases(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t4")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=U, email="ja@firma.test")
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        for uid, name in ((F, "Follower"), (N, "Nesleduje")):
            self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (?,?,?,'','user')",
                              (uid, name, f"u{uid}@test.local"))
        self.conn.commit()
        for uid in (F, N):
            roles.assign(self.conn, uid, ["obchodnik"])
            notify_matrix.ensure_defaults(self.conn, uid, "obchodnik")
        self.conn.commit()
        self.owner, self.follower, self.other = {"id": U, "role": "admin"}, {"id": F, "role": "user"}, {"id": N, "role": "user"}
        self.sent = []
        self._orig_send = notify.send_telegram

        def _fake_send(text, user_id=1, conn=None, chat_id=None):
            self.sent.append((user_id, chat_id, text))
            return True
        notify.send_telegram = _fake_send

    def tearDown(self):
        notify.send_telegram = self._orig_send
        self.conn.close()

    def _n_cases(self):
        return self.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]

    def _case(self, cid, uid=U):
        return db.get_case(self.conn, cid, uid)

    # ── T4.1 ─────────────────────────────────────────────────────────────────
    def test_t4_1_star_creates_level2_once(self):
        """T4.1 hviezdička (resync) → prípad level 2 vznikne raz; id podľa freemail pravidla; owner rola = max relevancia."""
        rid = helpers.seed_mail(self.conn, ACC, 11, user_id=U, from_addr="Klient@Firma-Zakaznik.test")
        m = helpers.mail_row(self.conn, rid)
        relevance.set_many(self.conn, m["id"], U, {"obchodnik": "act", "spravca_shopu": "high", "admin": "noise"})
        self.conn.commit()
        self.assertEqual(sync_mod._resync_flags(self.conn, ACC, {11: "\\Seen \\Flagged"}), 1)
        c = self._case("firma-zakaznik.test")
        self.assertIsNotNone(c)
        self.assertEqual((c["level"], c["kind"], c["watched"], c["blocked"], c["owner_role_id"]), (2, "domain", 1, 0, "spravca_shopu"))
        self.assertEqual(policy.get_policy(self.conn, U, "email:klient@firma-zakaznik.test")["source"], "star")   # F1 ostáva
        n, a = self._n_cases(), len(helpers.audit_rows(self.conn, action="case_star"))
        self.assertEqual(a, 1)
        # zrušenie hviezdičky prípad neruší; opakované označenie = nič nové (idempotentné)
        sync_mod._resync_flags(self.conn, ACC, {11: "\\Seen"})
        self.assertEqual(self._case("firma-zakaznik.test")["level"], 2)
        sync_mod._resync_flags(self.conn, ACC, {11: "\\Seen \\Flagged"})
        res = cases_v6.ensure_case_from_star(self.conn, U, m)
        self.assertEqual((res["ok"], res["created"], res["changed"], res["id"]), (True, False, False, "firma-zakaznik.test"))
        self.assertEqual((self._n_cases(), len(helpers.audit_rows(self.conn, action="case_star"))), (n, 1))
        # owner rola sa po prvom nastavení neprepisuje (relevancia sa zmenila)
        relevance.set_many(self.conn, m["id"], U, {"admin": "crit"}); self.conn.commit()
        cases_v6.ensure_case_from_star(self.conn, U, m)
        self.assertEqual(self._case("firma-zakaznik.test")["owner_role_id"], "spravca_shopu")
        # freemail → prípad podľa e-mailu; bez relevancie → fallback prvá rola usera
        helpers.seed_mail(self.conn, ACC, 12, user_id=U, from_addr="Osoba@Gmail.com", msg_id="<g12@gmail.com>")
        sync_mod._resync_flags(self.conn, ACC, {12: "\\Flagged"})
        c2 = self._case("osoba@gmail.com")
        self.assertEqual((c2["kind"], c2["level"], c2["owner_role_id"]), ("email", 2, "obchodnik"))
        self.assertIsNone(self._case("gmail.com"))
        # existujúci prípad level 1 (V5 watch) → hviezdička povýši na 2 a doplní owner rolu
        cases_mod.watch_case("dodavatel.test", U)
        self.assertEqual(self._case("dodavatel.test")["level"] or 1, 1)
        helpers.seed_mail(self.conn, ACC, 13, user_id=U, from_addr="obchod@dodavatel.test", msg_id="<d13@dodavatel.test>")
        sync_mod._resync_flags(self.conn, ACC, {13: "\\Flagged"})
        c3 = self._case("dodavatel.test")
        self.assertEqual((c3["level"], c3["watched"], c3["owner_role_id"]), (2, 1, "obchodnik"))
        # nový mail, ktorý prišiel už s \Flagged (fetch hook) → prípad
        helpers.seed_mail(self.conn, ACC, 14, user_id=U, flags="\\Flagged", from_addr="x@novy-flag.test", msg_id="<n14@novy-flag.test>")
        self.assertEqual(sync_mod._star_hooks_for_new(self.conn, db.get_account(self.conn, ACC),
                                                      [{"id": "<n14@novy-flag.test>", "user_id": U, "flags": "\\Flagged"}]), 1)
        self.assertEqual(self._case("novy-flag.test")["level"], 2)
        # user bez rolí → owner rola None; prípad patrí jemu, nie userovi 1
        roles.assign(self.conn, N, []); self.conn.commit()
        helpers.seed_account(self.conn, "acc-n", user_id=N, email="n@test.local")
        helpers.seed_mail(self.conn, "acc-n", 15, user_id=N, from_addr="a@cudzi.test", msg_id="<c15@cudzi.test>")
        sync_mod._resync_flags(self.conn, "acc-n", {15: "\\Flagged"})
        self.assertEqual(self._case("cudzi.test", N)["owner_role_id"], None)
        self.assertIsNone(self._case("cudzi.test", U))
        # bez odosielateľa → nič
        self.assertFalse(cases_v6.ensure_case_from_star(self.conn, U, {"rowid": None, "from_addr": "", "domain": ""})["ok"])

    # ── T4.2 ─────────────────────────────────────────────────────────────────
    def test_t4_2_follower_gets_new_mail(self):
        """T4.2 follower dostane udalosť new_mail (matica, vlastný chat_id); ne-follower nie; web kanál = feed; unfollow."""
        for uid, chat in ((U, "111"), (F, "222"), (N, "333")):
            db.set_settings(self.conn, {"notify.enabled": "1", "notify.telegram_chat_id": chat}, uid)
        cid = "zakaznik.test"
        base = int(time.time())

        def _mail(uid_no, ts):
            rid = helpers.seed_mail(self.conn, ACC, uid_no, user_id=U, from_addr=f"klient@{cid}", unread=1, ts=ts,
                                    msg_id=f"<z{uid_no}@{cid}>", subject=f"Objednávka {uid_no}")
            relevance.set_many(self.conn, helpers.mail_row(self.conn, rid)["id"], U, {"obchodnik": "act"})
            self.conn.commit()

        _mail(21, base)
        cases_mod.watch_case(cid, U)
        self.assertTrue(cases_v6.follow(self.conn, cid, F))
        self.assertFalse(cases_v6.follow(self.conn, cid, F))          # idempotentné
        self.conn.commit()
        self.assertEqual(cases_v6.notify_user_ids(self.conn, cid, U), [U, F])
        self.assertEqual(cases_v6.followers(self.conn, cid), [F])
        pending = notify.pending_cases(self.conn, U)
        self.assertIn(cid, pending)
        self.assertTrue(notify.notify_case(U, cid, pending[cid], None))
        self.assertEqual(sorted((s[0], s[1]) for s in self.sent), [(U, "111"), (F, "222")])
        self.assertIn(cid, self.sent[0][2])
        # web feed: owner aj follower majú event:new_mail_case, ne-follower nič
        self.assertEqual([e["event"] for e in cases_v6.events(self.conn, F, cid)], ["new_mail_case"])
        self.assertEqual([e["event"] for e in cases_v6.events(self.conn, U, cid)], ["new_mail_case"])
        self.assertEqual(cases_v6.events(self.conn, N, cid), [])
        # follower prepne kanál na web → žiadny Telegram, feed áno; dedup (2. beh bez novej pošty = nič)
        notify_matrix.set_rule(self.conn, F, "obchodnik", "new_mail_case", "web", "act"); self.conn.commit()
        self.sent.clear()
        _mail(22, base + 5)
        pending = notify.pending_cases(self.conn, U)
        self.assertIn(cid, pending)
        self.assertTrue(notify.notify_case(U, cid, pending[cid], None))
        self.assertEqual([s[0] for s in self.sent], [U])
        self.assertEqual(len(cases_v6.events(self.conn, F, cid)), 2)
        self.assertNotIn(cid, notify.pending_cases(self.conn, U))
        # len web príjemcovia → stále „doručené" (dedup sa zapíše, udalosť sa neopakuje každý beh)
        notify_matrix.set_rule(self.conn, U, "obchodnik", "new_mail_case", "web", "act")
        for rid_ in ("spravca_shopu", "admin"):
            notify_matrix.set_rule(self.conn, U, rid_, "new_mail_case", "none", "act")
        self.conn.commit()
        self.sent.clear()
        _mail(23, base + 10)
        pending = notify.pending_cases(self.conn, U)
        self.assertTrue(notify.notify_case(U, cid, pending[cid], None))
        self.assertEqual(self.sent, [])
        self.assertNotIn(cid, notify.pending_cases(self.conn, U))
        self.assertEqual(len(cases_v6.events(self.conn, U, cid)), 3)
        # unfollow → follower už nedostáva
        self.assertTrue(cases_v6.unfollow(self.conn, cid, F)); self.assertFalse(cases_v6.unfollow(self.conn, cid, F)); self.conn.commit()
        _mail(24, base + 15)
        pending = notify.pending_cases(self.conn, U)
        notify.notify_case(U, cid, pending[cid], None)
        self.assertEqual(len(cases_v6.events(self.conn, F, cid)), 3)
        self.assertEqual(len(cases_v6.events(self.conn, U, cid)), 4)

    # ── T4.3 ─────────────────────────────────────────────────────────────────
    def test_t4_3_flag_from_case_imap_first(self):
        """T4.3 hviezdička z UI (actions.flag) → IMAP \\Flagged najprv; po OK starred=1 + policy watch/star + prípad level 2;
        IMAP zlyhanie → DB, policy aj prípad nezmenené; case_actions_view nesie starred pre UI."""
        rid = helpers.seed_mail(self.conn, ACC, 31, user_id=U, from_addr="partner@partner.test")
        fake = helpers.FakeIMAP({31: set()})
        with helpers.patched_imap(fake):
            self.assertTrue(actions.flag(rid, U)["ok"])
        self.assertIn("\\Flagged", fake.msgs[31])
        self.assertEqual(helpers.mail_row(self.conn, rid)["starred"], 1)
        c = self._case("partner.test")
        self.assertEqual((c["level"], c["watched"], c["owner_role_id"]), (2, 1, "obchodnik"))
        self.assertEqual(policy.get_policy(self.conn, U, "email:partner@partner.test")["source"], "star")
        self.assertEqual(len(helpers.audit_rows(self.conn, action="case_star")), 1)
        with helpers.patched_imap(fake):   # opakovaný flag (už starred) → žiadny nový hook
            self.assertTrue(actions.flag(rid, U)["ok"])
            self.assertTrue(actions.unflag(rid, U)["ok"])
        self.assertEqual(len(helpers.audit_rows(self.conn, action="case_star")), 1)
        self.assertEqual(self._case("partner.test")["level"], 2)     # unflag prípad neruší
        # IMAP zlyhá → pending_writes, žiadny prípad ani policy
        rid2 = helpers.seed_mail(self.conn, ACC, 32, user_id=U, from_addr="x@zlyha.test", msg_id="<f32@zlyha.test>")
        fake2 = helpers.FakeIMAP({32: set()}, fail_uids=(32,))
        with helpers.patched_imap(fake2):
            res = actions.flag(rid2, U)
        self.assertFalse(res["ok"]); self.assertTrue(res.get("pending"))
        self.assertEqual(helpers.mail_row(self.conn, rid2)["starred"], 0)
        self.assertIsNone(self._case("zlyha.test"))
        self.assertIsNone(policy.get_policy(self.conn, U, "email:x@zlyha.test"))
        # UI detail prípadu: akcia nesie email_rowid + starred (hviezdička pri akcii)
        db.add_case_action(self.conn, U, "partner.test", helpers.mail_row(self.conn, rid)["id"], "reply", "odpovedať")
        db.add_case_action(self.conn, U, "partner.test", None, "task", "bez správy")
        self.conn.commit()
        v = {x["kind"]: x for x in cases_mod.case_actions_view(self.conn, U, "partner.test")}
        self.assertEqual((v["reply"]["email_rowid"], v["reply"]["starred"]), (rid, False))
        self.assertIsNone(v["task"]["starred"])
        with helpers.patched_imap(fake):
            actions.flag(rid, U)
        self.assertTrue(cases_mod.case_actions_view(self.conn, U, "partner.test")[0]["starred"])

    # ── T4.4 endpointy + owner-scoping ───────────────────────────────────────
    def test_t4_4_endpoints_and_owner_scoping(self):
        """follow/unfollow/level/owner_role/followers/events; user 2 nevidí ani nemení prípady user 1 (404); audit; serialize."""
        cid = "firma.test"
        cases_mod.watch_case(cid, U)
        code, body = _get(self.owner, f"/api/case/followers?case_id={cid}")
        self.assertEqual(code, 200)
        self.assertEqual((body["followers"], body["level"], body["is_follower"], body["owner_role_id"]), ([], 1, False, None))
        # cudzí user: nič nevidí, nič nezmení
        self.assertEqual(_get(self.follower, f"/api/case/followers?case_id={cid}")[0], 404)
        self.assertEqual(_get(self.follower, f"/api/case/events?case_id={cid}")[0], 404)
        self.assertEqual(_post(self.follower, "/api/case/level", {"case_id": cid, "level": 2})[0], 404)
        self.assertEqual(_post(self.follower, "/api/case/owner_role", {"case_id": cid, "role_id": "obchodnik"})[0], 404)
        self.assertEqual(_post(self.follower, "/api/case/note", {"case_id": cid, "note": "x"})[0], 404)
        self.assertEqual((self._case(cid)["level"] or 1, self._case(cid)["owner_role_id"], self._case(cid)["notes"]), (1, None, None))
        self.assertEqual(_post(self.follower, "/api/case/follow", {"case_id": "nikde.test"})[0], 404)
        self.assertEqual(_post(self.follower, "/api/case/follow", {})[0], 400)
        self.assertEqual(_get(self.owner, "/api/case/followers")[0], 400)
        # follow → follower vidí followers/events, stále nemení
        # A8 (bezpečnostné opravy – vlna 2, 1. 12. 2026): sledovateľa pridáva vlastník prípadu (alebo správca), samoprihlásenie je zrušené
        self.assertEqual(_post(self.follower, "/api/case/follow", {"case_id": cid})[0], 404)
        code, body = _post(self.owner, "/api/case/follow", {"case_id": cid, "user_id": F})
        self.assertEqual(code, 200); self.assertTrue(body["changed"]); self.assertEqual(body["followers"], [F])
        self.assertEqual(_get(self.follower, f"/api/case/followers?case_id={cid}")[1]["followers_detail"], [])   # zoznam mien vidí len owner
        self.assertTrue(_get(self.follower, f"/api/case/followers?case_id={cid}")[1]["is_follower"])
        self.assertFalse(_post(self.owner, "/api/case/follow", {"case_id": cid, "user_id": F})[1]["changed"])
        code, body = _get(self.owner, f"/api/case/followers?case_id={cid}")
        self.assertEqual(body["followers"], [F]); self.assertEqual(body["followers_detail"][0]["name"], "Follower")
        self.assertEqual(_get(self.follower, f"/api/case/followers?case_id={cid}")[0], 200)
        self.assertEqual(_get(self.follower, f"/api/case/events?case_id={cid}")[1]["items"][0]["action"], "case_follow")
        self.assertEqual(_post(self.follower, "/api/case/level", {"case_id": cid, "level": 2})[0], 404)
        self.assertEqual(_get(self.other, f"/api/case/followers?case_id={cid}")[0], 404)
        # owner: level, owner_role (validácia), note
        code, body = _post(self.owner, "/api/case/level", {"case_id": cid, "level": 2})
        self.assertEqual((code, body["level"]), (200, 2))
        self.assertEqual(_post(self.owner, "/api/case/level", {"case_id": cid, "level": 3})[0], 400)
        self.assertEqual(_post(self.owner, "/api/case/level", {"case_id": cid, "level": "x"})[0], 400)
        code, body = _post(self.owner, "/api/case/owner_role", {"case_id": cid, "role_id": "Spravca_Shopu"})
        self.assertEqual((code, body["owner_role_id"]), (200, "spravca_shopu"))
        self.assertEqual(_post(self.owner, "/api/case/owner_role", {"case_id": cid, "role_id": "neexistuje"})[0], 400)
        self.assertEqual(self._case(cid)["owner_role_id"], "spravca_shopu")
        code, body = _post(self.owner, "/api/case/owner_role", {"case_id": cid, "role_id": ""})
        self.assertEqual((code, body["owner_role_id"]), (200, None))
        acts = [r["action"] for r in helpers.audit_rows(self.conn, target=cid)]
        for a in ("case_follow", "case_level", "case_owner_role"):
            self.assertIn(a, acts)
        self.assertEqual(sum(1 for r in helpers.audit_rows(self.conn, action="case_level") if r["ok"]), 1)   # 400 → bez auditu
        # serialize: prípad nesie level/owner_role_id/followers/is_follower; user 2 nevidí prípady user 1
        cs = {c["id"]: c for c in serialize.cases(self.conn, U)}
        self.assertEqual((cs[cid]["level"], cs[cid]["followers"], cs[cid]["is_follower"], cs[cid]["owner_role_id"]), (2, [F], False, None))
        self.assertEqual(serialize.cases(self.conn, F), [])
        # unfollow
        code, body = _post(self.follower, "/api/case/unfollow", {"case_id": cid})
        self.assertEqual((code, body["changed"], body["is_follower"]), (200, True, False))
        self.assertEqual(_get(self.follower, f"/api/case/followers?case_id={cid}")[0], 404)
        self.assertEqual(_get(self.owner, f"/api/case/followers?case_id={cid}")[1]["followers"], [])

    # ── T4.5 state_change + note → follower ──────────────────────────────────
    def test_t4_5_state_change_and_note_notify_follower(self):
        """Zmena stavu akcie (set_case_action_status) a poznámka → udalosť pre owner + followers podľa matice:
        default web (feed), follower s telegram + notify.enabled → send_telegram; ne-follower nič; limit 20."""
        cid = "servis.test"
        cases_mod.watch_case(cid, U)
        cases_v6.follow(self.conn, cid, F); self.conn.commit()
        rid = helpers.seed_mail(self.conn, ACC, 51, user_id=U, from_addr=f"dielna@{cid}", unread=1)
        eid = helpers.mail_row(self.conn, rid)["id"]
        self.assertTrue(db.add_case_action(self.conn, U, cid, eid, "reply", "odpovedať")); self.conn.commit()
        aid = self.conn.execute("SELECT id FROM case_actions WHERE case_id=?", (cid,)).fetchone()[0]
        res = cases_mod.set_case_action_status(U, aid, "done")
        self.assertTrue(res["ok"])
        ev_f = cases_v6.events(self.conn, F, cid)
        self.assertEqual([e["event"] for e in ev_f], ["state_change"]); self.assertIn("hotová", ev_f[0]["detail"])
        self.assertEqual([e["event"] for e in cases_v6.events(self.conn, U, cid)], ["state_change"])
        self.assertEqual(cases_v6.events(self.conn, N, cid), [])
        self.assertEqual(self.sent, [])                                  # default kanál web
        # follower: state_change → telegram (+ notify.enabled) ; owner ostáva web
        notify_matrix.set_rule(self.conn, F, "obchodnik", "state_change", "telegram")
        db.set_settings(self.conn, {"notify.enabled": "1", "notify.telegram_chat_id": "222"}, F)
        self.assertTrue(cases_mod.set_case_action_status(U, aid, "rejected")["ok"])
        self.assertEqual([(s[0], s[1]) for s in self.sent], [(F, "222")]); self.assertIn("zamietnutá", self.sent[0][2])
        self.assertEqual(len(cases_v6.events(self.conn, F, cid)), 2)
        # notify.enabled=0 → telegram nie, feed áno
        db.set_settings(self.conn, {"notify.enabled": "0"}, F); self.sent.clear()
        self.assertTrue(cases_mod.set_case_action_status(U, aid, "accepted")["ok"])
        self.assertEqual(self.sent, []); self.assertEqual(len(cases_v6.events(self.conn, F, cid)), 3)
        # poznámka (endpoint) → uložená + udalosť note pre followera
        code, body = _post(self.owner, "/api/case/note", {"case_id": cid, "note": "  Zavolať   v pondelok "})
        self.assertEqual((code, body["notes"]), (200, "Zavolať v pondelok"))
        self.assertEqual(self._case(cid)["notes"], "Zavolať v pondelok")
        evs = cases_v6.events(self.conn, F, cid)
        self.assertEqual((evs[0]["event"], "Zavolať" in evs[0]["detail"]), ("note", True))
        code, body = _get(self.follower, f"/api/case/events?case_id={cid}")
        self.assertEqual((code, len(body["items"]), body["items"][0]["event"]), (200, 4, "note"))
        self.assertEqual(_get(self.owner, f"/api/case/events?case_id={cid}")[1]["items"][0]["action"], "case_note")
        for i in range(25):
            cases_v6.record_web_event(self.conn, F, cid, "note", f"x{i}")
        self.conn.commit()
        self.assertEqual(len(_get(self.follower, f"/api/case/events?case_id={cid}")[1]["items"]), 20)
        # ne-follower bez udalostí; state_change/note sú v EVENTS, matica F2 (seed) ostáva 5 udalostí per rola
        self.assertEqual(cases_v6.events(self.conn, N, cid), [])
        self.assertIn("state_change", notify_matrix.EVENTS); self.assertIn("note", notify_matrix.EVENTS)
        self.assertEqual(len(notify_matrix.SEED_RULES), 5)


class T4Server(unittest.TestCase):
    """T4.6 (doplnok): server na 8772 nad tmp kópiou produkčnej DB → login → /api/case/* + /cases.js."""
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

    def test_t4_6_server_case_endpoints(self):
        helpers.redirect_audit_log()
        path = helpers.tmp_db("t4-server", from_prod=True)
        conn = helpers.init_db_isolated()
        from src.modules import auth
        email, pw = "t4-tester@test.local", "t4-heslo-1234567"
        self.assertTrue(auth.register("T4 Tester", email, pw, by_admin_user_id=1).get("ok"))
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
            cid = "t4-smoke.test"
            self.assertEqual(self._http(f"/api/case/followers?case_id={cid}")[0], 401)
            code, body, hdr = self._http("/api/auth/login", {"email": email, "password": pw})
            self.assertEqual(code, 200, body)
            sid = [v for v in hdr.get_all("Set-Cookie") or [] if v.startswith("sid=")][0].split(";")[0]
            self.assertEqual(self._http(f"/api/case/followers?case_id={cid}", cookie=sid)[0], 404)
            self.assertEqual(self._http("/api/case/followers", cookie=sid)[0], 400)
            code, body, _ = self._http("/api/case_action", {"type": "watch", "id": cid}, cookie=sid)
            self.assertEqual(code, 200, body); self.assertTrue(body["ok"])
            code, body, _ = self._http(f"/api/case/followers?case_id={cid}", cookie=sid)
            self.assertEqual(code, 200, body); self.assertEqual((body["followers"], body["level"]), ([], 1))
            code, body, _ = self._http("/api/case/level", {"case_id": cid, "level": 2}, cookie=sid)
            self.assertEqual((code, body["level"]), (200, 2))
            code, body, _ = self._http("/api/case/follow", {"case_id": cid}, cookie=sid)
            self.assertEqual((code, body["changed"], body["is_follower"]), (200, True, True))
            code, body, _ = self._http(f"/api/case/events?case_id={cid}", cookie=sid)
            self.assertEqual(code, 200); self.assertEqual([e["action"] for e in body["items"]], ["case_follow", "case_level"])
            req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}/cases.js", headers={"Cookie": sid})
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual(r.status, 200); self.assertIn(b"window.Cases", r.read())
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
