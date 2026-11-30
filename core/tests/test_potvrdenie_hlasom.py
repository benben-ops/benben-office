"""Zápis potvrdený hlasom (26. 11. 2026): hlasová služba volá POST /api/chat/confirm s reláciou používateľa a poľom actor = "hlas";
akcia nesie v audite aktéra „hlas“ a každé potvrdenie má vlastný riadok auditu. Bez AI motora, bez skutočnej pošty (FakeIMAP).
Spustenie: python3 -m unittest tests.test_potvrdenie_hlasom -v"""
import os
import unittest

from tests import helpers
from tests.test_f4_chat_mcp import _base, _teardown, U1
from src.ai import orchestrator as orch, orchestrator_v6 as v6

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class PotvrdenieHlasom(unittest.TestCase):
    def setUp(self):
        _base(self, "potvrdenie_hlasom")

    def tearDown(self):
        _teardown(self)

    def test_akter_hlas_je_v_audite_akcie(self):
        res = v6.run_action(self.conn, U1, "flag_mail", {"rowid": self.r1}, "chat")
        with helpers.patched_imap(helpers.FakeIMAP(flags={1: []})):
            out = helpers.potvrd_ako_clovek(U1, res["proposal"]["token"], actor="hlas")   # O6 (30. 11. 2026): potvrdenie hlasom ide vždy s reláciou používateľa
        self.assertTrue(out["ok"], out)
        self.assertEqual(helpers.audit_rows(self.conn, action="flag")[-1]["actor"], "hlas")

    def test_cesta_potvrdenia_pozna_hovor(self):
        with open(os.path.join(BASE, "src", "api", "app.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('z_hovoru = akter == "chat" and payload.get("actor") == "hlas"', src)      # len prihlásená relácia, nie token
        self.assertIn('audit.log(conn, uid, "hlas", "potvrdenie_hlasom"', src)                    # vlastný riadok auditu pre každé potvrdenie
        self.assertNotIn("hlas", orch.VYHRADENI_AKTERI)


if __name__ == "__main__":
    unittest.main()
