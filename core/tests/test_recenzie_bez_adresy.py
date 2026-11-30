"""Google recenzie na inštalácii BEZ adresy pre recenzie (nastavenie reviews.to_addr prázdne) – 22. 11. 2026.

Predvolene je pravidlo zapnuté (reviews.enabled = „1“). Bez adresy nemá komu písať: nesmie odísť nič – ani e-mail, ani správa
správcovi, ani zadanie pre AI motor – a nesmie vzniknúť záznam o návrhu. Predtým vetva bez adresy poslala správcovi návrh
a spracovanie si neoznačila, takže to isté upozornenie spracovala pri každom behu pošty znova.
R1 bez adresy: dva behy = nič neodišlo, AI sa nevolala, žiadny záznam, upozornenie neoznačené
R2 po doplnení adresy sa to isté upozornenie spracuje raz (nič sa nestratí)
R3 s adresou sa nič nemení: režim návrh ďalej píše správcovi, režim auto odosiela
Dočasná databáza, žiadna sieť: odoslanie, správa aj AI motor sú nahradené."""
import unittest
from unittest import mock

from tests import helpers
from src.store import db
from src.modules import notify, reviews

PREDMET = "Používateľ {n} napísal recenziu na firmu Example Shop s.r.o."
TELO = """Výborne, máte novú 5‑hviezdičkovú recenziu

Prečítať recenziu
<https://business.google.com/n/1/reviews/AAA?fid=2>

Alex Example

Rýchle doručenie, dobrá komunikácia

Odpovedzte na recenziu
<https://business.google.com/n/1/reviews/AAA?fid=3>
"""


class RecenzieBezAdresy(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("recenzie_bez_adresy")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, acc_id="acc-r", user_id=1, email="me@example.test")
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        from src.modules import actions
        from src.ai import engine
        self.sent, self.tg, self.ai = [], [], []
        for ciel, meno, nahrada in (
                (actions, "_accounts", lambda: {"acc-r": {"id": "acc-r", "email": "me@example.test"}}),
                (reviews, "_send", lambda rowid, uid, body, subject, to_addr, cc: (self.sent.append(to_addr) or {"ok": True, "message_id": "<x>"})),
                (notify, "send_telegram", lambda text, user_id=1, conn=None, chat_id=None, **kw: (self.tg.append(text) or True)),
                (engine, "run_claude", lambda prompt, *a, **kw: (self.ai.append(prompt) or "{}"))):
            p = mock.patch.object(ciel, meno, nahrada); p.start(); self.addCleanup(p.stop)
        for predvolene in (reviews.DEFAULTS, db.APP_DEFAULTS):              # inštalácia bez adresy v nastaveniach inštalácie (obe miesta, kde sa číta)
            p = mock.patch.dict(predvolene, {"reviews.to_addr": ""}); p.start(); self.addCleanup(p.stop)
        self.addCleanup(self.conn.close)
        db.set_settings(self.conn, {"reviews.enabled": "1", "reviews.mode": "auto", "reviews.to_addr": "", "reviews.cc_self": "1", "reviews.ai": "1"}, 1)
        self.conn.commit()
        self.rowid = helpers.seed_mail(self.conn, "acc-r", 1, user_id=1, from_addr=reviews.SENDER, subject=PREDMET.format(n="Alex"), body=TELO, unread=1)

    def zaznamy(self):
        return self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action LIKE 'review_reply%'").fetchone()[0]

    def test_r1_bez_adresy_nic_neodide(self):
        self.assertTrue(reviews.enabled(self.conn, 1))                      # pravidlo je zapnuté – nič nerobí len preto, že chýba adresa
        self.assertEqual(len(reviews.candidates(self.conn, 1)), 1)
        for rezim in ("auto", "propose"):
            db.set_settings(self.conn, {"reviews.mode": rezim}, 1); self.conn.commit()
            for _ in range(2):                                              # dva behy pošty po sebe
                self.assertEqual(reviews.process(1), [], rezim)
        self.assertEqual((self.sent, self.tg, self.ai), ([], [], []))
        self.assertEqual(self.zaznamy(), 0)
        self.assertIsNone(db.get_setting(self.conn, "reviews.sent.%d" % self.rowid, 1))

    def test_r2_po_doplneni_adresy_sa_spracuje_raz(self):
        self.assertEqual(reviews.process(1), [])
        db.set_settings(self.conn, {"reviews.to_addr": "shop@example.test", "reviews.ai": "0"}, 1); self.conn.commit()
        vysledok = reviews.process(1)
        self.assertEqual([(x["ok"], x["to"]) for x in vysledok], [(True, "shop@example.test")])
        self.assertEqual(self.sent, ["shop@example.test"]); self.assertEqual(len(self.tg), 1)
        self.assertEqual(reviews.process(1), []); self.assertEqual(len(self.sent), 1)

    def test_r3_s_adresou_bez_zmeny(self):
        db.set_settings(self.conn, {"reviews.to_addr": "shop@example.test", "reviews.mode": "propose", "reviews.ai": "0"}, 1); self.conn.commit()
        vysledok = reviews.process(1)
        self.assertEqual((len(vysledok), vysledok[0]["ok"], self.sent, len(self.tg)), (1, True, [], 1))
        self.assertIn("režim návrh", self.tg[0]); self.assertIn("shop@example.test", self.tg[0]); self.assertEqual(self.zaznamy(), 1)


if __name__ == "__main__":
    unittest.main()
