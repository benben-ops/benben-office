"""Kontrola vykonaného (27. 11. 2026): mail „treba konať“, pri ktorom už konal automat, dostane „vybavené – auto“.
Tmp DB, žiadna sieť: odoslanie aj Telegram zachytené, AI vypnuté."""
import time
import unittest

from tests import helpers
from src.store import db
from src.api import serialize, counts
from src.modules import reviews, notify, kontrola_vykonaneho as kv, actions_done

SUBJ = "Používateľ {n} napísal recenziu na firmu Firma s.r.o."
BODY = "Výborne, máte novú 5‑hviezdičkovú recenziu\n\nJano Test\n\nTento používateľ odoslal len hodnotenie.\n"


class TKontrolaVykonaneho(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("kontrola_vykonaneho")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, acc_id="acc-k", user_id=1, email="me@example.test")
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        from src.modules import actions
        self._acc = actions._accounts
        actions._accounts = lambda: {"acc-k": {"id": "acc-k", "email": "me@example.test"}}
        db.set_settings(self.conn, {"reviews.enabled": "1", "reviews.mode": "auto", "reviews.to_addr": "obchod@example.test",
                                    "reviews.cc_self": "1", "reviews.ai": "0"}, 1)
        self.conn.commit()
        self.sent = []
        self._send, self._tg = reviews._send, notify.send_telegram
        reviews._send = lambda rowid, uid, body, subject, to_addr, cc: (self.sent.append(subject) or {"ok": True, "message_id": "<x>"})
        notify.send_telegram = lambda *a, **k: True

    def tearDown(self):
        from src.modules import actions
        reviews._send, notify.send_telegram, actions._accounts = self._send, self._tg, self._acc
        self.conn.close()

    def _mail(self, uid, from_addr, subject, kind="do", ts=None, body="x"):
        rid = helpers.seed_mail(self.conn, "acc-k", uid, user_id=1, from_addr=from_addr, subject=subject, body=body)
        self.conn.execute("UPDATE emails SET ai_kind=?, ai_category='act', ts=? WHERE rowid=?", (kind, ts or int(time.time()), rid))
        self.conn.commit()
        return rid

    def _m(self, rid):
        return next(m for m in serialize.mails(self.conn, serialize.accounts(self.conn, 1), 1) if m["id"] == str(rid))

    def test_priamy_zapis_po_odoslani_recenzie(self):
        rid = self._mail(1, reviews.SENDER, SUBJ.format(n="Jano"), body=BODY)
        res = reviews.process(1)
        self.assertTrue(res and res[0]["ok"])
        m = self._m(rid)
        self.assertTrue(m["handled"])
        self.assertEqual(m["handled_auto"]["kto"], kv.AKTER)
        self.assertIn("obchod@example.test", m["handled_auto"]["dovod"])
        self.assertEqual(m["ai_kind"], "do")                      # hodnotenie AI sa neprepisuje

    def test_poistka_najde_kopiu_a_stary_zaznam(self):
        povodny = self._mail(2, reviews.SENDER, SUBJ.format(n="Eva"), body=BODY)
        db.set_settings(self.conn, {f"reviews.sent.{povodny}": "1"}, 1)   # odoslané ešte pred zavedením priameho zápisu
        from src.modules import audit
        audit.log(self.conn, 1, reviews.ACTOR, "review_reply_sent", str(povodny), "acc-k", ok=True, detail="x", commit=True)
        kopia = self._mail(3, "me@example.test", "Recenzia Google: Eva (5★) – návrh odpovede")
        cudzi = self._mail(4, "niekto@inde.test", "Recenzia Google: Eva (5★) – návrh odpovede")   # rovnaký predmet, cudzí odosielateľ
        bezny = self._mail(5, "zakaznik@inde.test", "Dopyt na batériu")
        nalez = kv.skontroluj(user_id=1, zapis=False)                # skúška bez zápisu nič nemení
        self.assertEqual({r for r, _, _ in nalez[1]}, {povodny, kopia})
        self.assertFalse(self._m(kopia)["handled"])
        out = kv.skontroluj(user_id=1)
        self.assertEqual({(r, k) for r, k, _ in out[1]}, {(povodny, "recenzia_odoslana"), (kopia, "kopia_recenzie")})
        for rid in (povodny, kopia):
            self.assertTrue(self._m(rid)["handled_auto"])
        for rid in (cudzi, bezny):
            self.assertFalse(self._m(rid)["handled"])
        self.assertEqual(kv.skontroluj(user_id=1), {})              # druhý beh už nič nenájde

    def test_mail_mimo_okna_sa_neprechadza(self):
        stara = self._mail(6, "me@example.test", "Recenzia Google: Old (4★) – návrh odpovede", ts=int(time.time()) - 10 * 86400)
        self.assertEqual(kv.skontroluj(user_id=1), {})
        self.assertEqual({r for r, _, _ in kv.skontroluj(user_id=1, okno_dni=30)[1]}, {stara})

    def test_clovek_vrati_a_oznaci_sam(self):
        rid = self._mail(7, "me@example.test", "Recenzia Google: Ján (5★) – návrh odpovede")
        kv.skontroluj(user_id=1)
        self.assertTrue(self._m(rid)["handled_auto"])
        actions_done.set_done(rid, 1, "undone", actor="ui")
        self.assertFalse(self._m(rid)["handled"])
        self.assertIsNone(self._m(rid)["handled_auto"])
        actions_done.set_done(rid, 1, "done", actor="ui")
        m = self._m(rid)
        self.assertTrue(m["handled"])
        self.assertIsNone(m["handled_auto"])                       # vybavil človek → obyčajné „vybavené“

    def test_pravidlo_v_rezime_auto_ano_navrh_nie(self):
        auto = self._mail(10, "obchod@shop.test", "Objednávka 1")
        navrh = self._mail(11, "gsc@google.test", "Search Console")
        now = time.strftime("%Y-%m-%dT%H:%M:%S+01:00")
        for nazov, rezim, rid in (("pravidlo-a", "auto", auto), ("pravidlo-n", "navrh", navrh)):
            self.conn.execute("INSERT INTO mail_rules(user_id, nazov, podmienky, handler, rezim, zapnute, poradie, created_at, updated_at) "
                              "VALUES (1, ?, '{}', 'x.y', ?, 1, 0, ?, ?)", (nazov, rezim, now, now))
            self.conn.execute("INSERT OR IGNORE INTO automations(key, nazov, zdroj, zapnuta) VALUES (?, ?, 'mail', 1)", (nazov, "Pravidlo " + rezim))
            self.conn.execute("INSERT INTO automation_runs(key, user_id, started, status, trigger_ref) VALUES (?, 1, ?, 'ok', ?)", (nazov, now, f"mail:{rid}"))
        self.conn.commit()
        out = kv.skontroluj(user_id=1)
        self.assertEqual({(r, k) for r, k, _ in out[1]}, {(auto, "pravidlo_auto")})
        self.assertIn("Pravidlo auto", self._m(auto)["handled_auto"]["dovod"])
        self.assertFalse(self._m(navrh)["handled"])

    def test_okno_sekcie_treba_odpovedat(self):
        nova = self._mail(8, "a@inde.test", "Nový dopyt")
        stara = self._mail(9, "b@inde.test", "Starý dopyt", ts=int(time.time()) - 45 * 86400)
        ml = serialize.mails(self.conn, serialize.accounts(self.conn, 1), 1)
        self.assertFalse(next(m for m in ml if m["id"] == str(nova))["respond_old"])
        self.assertTrue(next(m for m in ml if m["id"] == str(stara))["respond_old"])
        c = counts.build(self.conn, ml, {"today": [], "week": [], "later": []}, [], 1)
        self.assertEqual((c["respond"], c["respond_old"], c["respond_days"]), (1, 1, counts.RESPOND_DAYS_DEFAULT))
        db.set_settings(self.conn, {counts.RESPOND_DAYS_SETTING: "0"}, 1); self.conn.commit()   # 0 = bez okna
        ml = serialize.mails(self.conn, serialize.accounts(self.conn, 1), 1)
        self.assertEqual(counts.build(self.conn, ml, {"today": [], "week": [], "later": []}, [], 1)["respond"], 2)


if __name__ == "__main__":
    unittest.main()
