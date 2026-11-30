"""Načítanie priečinka Odoslané hneď po odoslaní z aplikácie (18. 11. 2026, src/pipeline/sync_sent.po_odoslani).
Bez siete: samotné načítanie je nahradené, overuje sa len spustenie na pozadí a vypnutie pri behoch bez vonkajších účinkov."""
import os
import threading
import unittest
from unittest import mock

from src.pipeline import sync_sent

ACC = {"id": "acc-test", "user_id": 1}


class SentPoOdoslani(unittest.TestCase):
    def test_bez_vonkajsich_ucinkov_sa_nespusta(self):
        with mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "0"}), mock.patch.object(sync_sent, "sync_all") as s:
            self.assertFalse(sync_sent.po_odoslani(ACC))
            s.assert_not_called()

    def test_spusti_nacitanie_uctu_na_pozadi(self):
        hotovo, volania = threading.Event(), []

        def nahrada(conn, accounts, days=None):
            volania.append([a["id"] for a in accounts]); hotovo.set(); return {}

        env = {k: v for k, v in os.environ.items() if k != "OFFICE_AI_NOTIFY"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sync_sent, "PO_ODOSLANI_S", 0), \
                mock.patch.object(sync_sent, "sync_all", nahrada), mock.patch.object(sync_sent.db, "get_conn", lambda: mock.Mock()):
            self.assertTrue(sync_sent.po_odoslani(ACC))
            self.assertTrue(hotovo.wait(5))
        self.assertEqual(volania, [["acc-test"]])

    def test_chyba_nacitania_nic_nepokazi(self):
        hotovo = threading.Event()

        def zla(conn, accounts, days=None):
            hotovo.set(); raise RuntimeError("server nedostupný")

        env = {k: v for k, v in os.environ.items() if k != "OFFICE_AI_NOTIFY"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sync_sent, "PO_ODOSLANI_S", 0), \
                mock.patch.object(sync_sent, "sync_all", zla), mock.patch.object(sync_sent.db, "get_conn", lambda: mock.Mock()):
            self.assertTrue(sync_sent.po_odoslani(ACC))
            self.assertTrue(hotovo.wait(5))
        self.assertFalse(sync_sent.po_odoslani(None))


if __name__ == "__main__":
    unittest.main()
