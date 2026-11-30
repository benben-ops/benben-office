"""Komunikácia v2 – krok 10a (16. 11. 2026): volanie poistky zo sesterských projektov — ranný súhrn Ekonomiky (office-economy/app/eko_tg.py),
report zálohy (office-control/scripts/report-backup.py), monitor dropletov (projekt_4d1bf/monitor.py).
Skripty sa NESPÚŠŤAJÚ: moduly sa len načítajú a volajú sa ich funkcie s nahradeným `subprocess.run` (kontrola), nahradeným odoslaním
(žiadny Telegram, žiadne ssh), vymysleným tokenom a zápisom do logu v pamäti. Kód 3 = neodošle; kód 0, kód 2 a chyba kontroly = odošle."""
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import unittest
from unittest import mock

from tests import helpers
from src.store import db
from src.modules import notify

WORK = os.path.dirname(helpers.BASE_DIR)
EKO = os.path.join(WORK, "office-economy", "app", "eko_tg.py")
REPORT = os.path.join(WORK, "office-control", "scripts", "report-backup.py")
MONITOR = os.path.join(WORK, "projekt_4d1bf", "monitor.py")
CHAT = "7001234"
TEXT = "TAJNY-TEXT-SPRAVY"
TOKEN = "000000:VYMYSLENY-TOKEN"


def nacitaj(cesta, meno):
    spec = importlib.util.spec_from_file_location(meno, cesta)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def vysledok(kod, stdout='{"allowed": true}'):
    return subprocess.CompletedProcess(args=[], returncode=kod, stdout=stdout, stderr="")


class Odpoved:
    """Náhrada odpovede Telegramu (žiadna sieť)."""
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return b'{"ok": true}'


PRIPADY = (("kod0", lambda: vysledok(0), True), ("kod2", lambda: vysledok(2, '{"chyba": true}'), True),
           ("kod1", lambda: vysledok(1, ""), True), ("kod3", lambda: vysledok(3, '{"allowed": false, "reason": "adresát nie je osobou"}'), False))
CHYBY = (subprocess.TimeoutExpired("comm_check", 20), FileNotFoundError("comm_check.py"), OSError("x"))


class TKlienti(unittest.TestCase):
    def setUp(self):
        self._cwd, self._path = os.getcwd(), list(sys.path)

    def tearDown(self):
        os.chdir(self._cwd); sys.path[:] = self._path

    def _over_volanie(self, run, zdroj, akcia, adresat):
        argv = run.call_args[0][0]
        self.assertTrue(argv[1].endswith(os.path.join("office-core", "scripts", "comm_check.py")), argv)
        self.assertEqual(argv[2:], ["--zdroj", zdroj, "--kanal", "tg", "--adresat", adresat, "--akcia", akcia])
        self.assertNotIn(TEXT, " ".join(argv)); self.assertNotIn(TOKEN, " ".join(argv))
        self.assertIsNotNone(run.call_args[1].get("timeout"))

    @unittest.skipUnless(os.path.isfile(EKO), "projekt office-economy nie je k dispozícii")
    def test_ekonomika_ranny_suhrn(self):
        helpers.redirect_audit_log(); helpers.tmp_db("commsys_eko")
        conn = helpers.init_db_isolated(); conn.close()
        mod = nacitaj(EKO, "eko_tg_test")
        self.assertTrue(mod.COMM_CHECK.endswith(os.path.join("office-core", "scripts", "comm_check.py")))
        for nazov, vyroba, ma_odist in PRIPADY:
            with self.subTest(nazov), mock.patch.object(mod.subprocess, "run", return_value=vyroba()) as run, \
                    mock.patch.object(notify, "_token", return_value=TOKEN), \
                    mock.patch.object(mod.urllib.request, "urlopen", return_value=Odpoved()) as von, contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(mod.send_html(TEXT, CHAT), ma_odist)
                self.assertEqual(von.call_count, 1 if ma_odist else 0)
                self._over_volanie(run, "ekonomika", "ranny_suhrn", CHAT)
                self.assertNotIn(TOKEN, out.getvalue())
                if not ma_odist:
                    self.assertIn("NEODOŠLE", out.getvalue()); self.assertIn("adresát nie je osobou", out.getvalue())
        for chyba in CHYBY:   # kontrola sa nespustila = odoslať ako doteraz + varovanie
            with self.subTest(type(chyba).__name__), mock.patch.object(mod.subprocess, "run", side_effect=chyba), \
                    mock.patch.object(notify, "_token", return_value=TOKEN), \
                    mock.patch.object(mod.urllib.request, "urlopen", return_value=Odpoved()) as von, contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertTrue(mod.send_html(TEXT, CHAT)); self.assertEqual(von.call_count, 1)
                self.assertIn("odosielam ako doteraz", out.getvalue())
        with mock.patch.object(mod.subprocess, "run", return_value=vysledok(0)) as run, mock.patch.object(notify, "_token", return_value=TOKEN), \
                mock.patch.object(notify, "_chat_id", return_value="7005555"), \
                mock.patch.object(mod.urllib.request, "urlopen", return_value=Odpoved()), contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(mod.send_html(TEXT, None))   # bez zadaného chatu = chat správcu zo služby; kontroluje sa skutočný adresát
            self._over_volanie(run, "ekonomika", "ranny_suhrn", "7005555")

    @unittest.skipUnless(os.path.isfile(REPORT), "projekt office-control nie je k dispozícii")
    def test_report_zalohy(self):
        mod = nacitaj(REPORT, "report_backup_test")
        self.assertEqual(str(mod.COMM_CHECK), os.path.join(helpers.BASE_DIR, "scripts", "comm_check.py"))

        def beh(run_kw, argv=("report-backup.py",)):
            zapis, poslane = [], []
            with mock.patch.object(mod, "fetch", side_effect=RuntimeError("test – bez ssh")), mock.patch.object(mod, "log", side_effect=zapis.append), \
                    mock.patch.object(mod, "send", side_effect=lambda t: poslane.append(t) or True), mock.patch.object(mod.time, "sleep"), \
                    mock.patch.object(mod.subprocess, "run", **run_kw) as run, mock.patch.object(sys, "argv", list(argv)), \
                    contextlib.redirect_stdout(io.StringIO()):
                kod = mod.main()
            return kod, zapis, poslane, run

        for nazov, vyroba, ma_odist in PRIPADY:
            with self.subTest(nazov):
                kod, zapis, poslane, run = beh({"return_value": vyroba()})
                self.assertEqual(len(poslane), 1 if ma_odist else 0); self.assertEqual(kod, 0 if ma_odist else 1)
                self._over_volanie(run, "report-backup", "report_zalohy", mod.CHAT_ID)
                self.assertEqual(any(z.startswith("DENY poistka") for z in zapis), not ma_odist)
                self.assertEqual(any(z.startswith("SENT ok=True") for z in zapis), ma_odist)
        for chyba in CHYBY:
            with self.subTest(type(chyba).__name__):
                kod, zapis, poslane, _ = beh({"side_effect": chyba})
                self.assertEqual((kod, len(poslane)), (0, 1)); self.assertTrue(any(z.startswith("WARN poistka") for z in zapis))
        kod, zapis, poslane, run = beh({"return_value": vysledok(3)}, argv=("report-backup.py", "--dry-run"))   # skúška nanečisto: bez kontroly, bez odoslania
        self.assertEqual((kod, len(poslane), run.call_count), (0, 0, 0))
        kod, zapis, poslane, run = beh({"return_value": vysledok(0)}, argv=("report-backup.py", "--test"))
        self.assertEqual(len(poslane), 1); self.assertTrue(poslane[0].startswith("TEST · ")); self.assertEqual(run.call_count, 1)

    @unittest.skipUnless(os.path.isfile(MONITOR), "projekt projekt_4d1bf nie je k dispozícii")
    def test_monitor_dropletov(self):
        mod = nacitaj(MONITOR, "droplet_monitor_test")   # načítanie číta len droplets.json; main() sa nevolá (žiadny ping, žiadne HTTP)
        self.assertEqual(str(mod.COMM_CHECK), os.path.join(helpers.BASE_DIR, "scripts", "comm_check.py"))
        for nazov, vyroba, ma_odist in PRIPADY:
            with self.subTest(nazov), mock.patch.object(mod, "load_token", return_value=TOKEN), mock.patch.dict(mod.CFG, {"admin_chat_id": int(CHAT)}), \
                    mock.patch.object(mod.subprocess, "run", return_value=vyroba()) as run, \
                    mock.patch.object(mod.urllib.request, "urlopen", return_value=Odpoved()) as von, contextlib.redirect_stdout(io.StringIO()) as out:
                mod.send_dm(TEXT)
                self.assertEqual(von.call_count, 1 if ma_odist else 0)
                self._over_volanie(run, "projekt_4d1bf", "droplet_monitor", CHAT)
                self.assertNotIn(TOKEN, out.getvalue())
        for chyba in CHYBY:
            with self.subTest(type(chyba).__name__), mock.patch.object(mod, "load_token", return_value=TOKEN), \
                    mock.patch.dict(mod.CFG, {"admin_chat_id": int(CHAT)}), mock.patch.object(mod.subprocess, "run", side_effect=chyba), \
                    mock.patch.object(mod.urllib.request, "urlopen", return_value=Odpoved()) as von, contextlib.redirect_stdout(io.StringIO()) as out:
                mod.send_dm(TEXT)
                self.assertEqual(von.call_count, 1); self.assertIn("odosielam ako doteraz", out.getvalue())
        with mock.patch.object(mod, "load_token", return_value=None), mock.patch.object(mod.subprocess, "run") as run, \
                mock.patch.object(mod.urllib.request, "urlopen") as von:   # bez tokenu sa neposiela ani nekontroluje (ako doteraz)
            mod.send_dm(TEXT)
            self.assertEqual((run.call_count, von.call_count), (0, 0))


if __name__ == "__main__":
    unittest.main()
