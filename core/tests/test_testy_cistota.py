"""Testy nepíšu do dát nainštalovanej služby a upracú po sebe (nálezy skúšky čistej inštalácie 0.18.0, 20. 11. 2026).

C1 záznam akcií pri behu testov nikdy nie je logs/actions.log inštalácie – ani v podprocese, ktorý test spustí.
C2 helpers.redirect_audit_log naozaj prepne súbor (zapisovač si nedrží ten, ktorý otvoril ako prvý).
C3 helpers.prilohy_do_docasneho: príloha uložená testom je v tests/_tmp, po teste sa koreň vráti.
C4 run_tests.uprac_pamat zmaže len priečinok v pamäti, na ktorý odkaz ukazuje; iný cieľ nechá.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests import helpers, run_tests
from src.modules import audit, messages
from src.store import db

OSTRY = os.path.join(helpers.BASE_DIR, "logs", "actions.log")


class Cistota(unittest.TestCase):
    def test_c1_zaznam_akcii_mimo_instalacie(self):
        self.assertNotEqual(os.path.realpath(audit.ACTIONS_LOG), os.path.realpath(OSTRY))
        self.assertTrue(os.environ.get("OFFICE_ACTIONS_LOG"))
        p = subprocess.run([sys.executable, "-c", "import unittest; from src.modules import audit; print(audit.ACTIONS_LOG)"],
                           capture_output=True, text=True, cwd=helpers.BASE_DIR, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), os.environ["OFFICE_ACTIONS_LOG"])
        self.assertNotEqual(os.path.realpath(p.stdout.strip()), os.path.realpath(OSTRY))
        p = subprocess.run([sys.executable, "-c", "from src.modules import audit; print(audit.ACTIONS_LOG)"], capture_output=True, text=True,
                           cwd=helpers.BASE_DIR, timeout=30, env={k: v for k, v in os.environ.items() if k != "OFFICE_ACTIONS_LOG"})
        self.assertEqual(p.stdout.strip(), OSTRY)                       # služba (bez testov a bez premennej) píše ako doteraz

    def test_c2_presmerovanie_naozaj_prepne_subor(self):
        helpers.tmp_db("cistota")
        conn = helpers.init_db_isolated()
        self.addCleanup(conn.close)
        self.addCleanup(helpers.redirect_audit_log)
        a, b = (os.path.join(helpers.TMP_DIR, "cistota_%s.log" % x) for x in "ab")
        for f in (a, b):
            if os.path.exists(f):
                os.remove(f)
        helpers.redirect_audit_log(a); audit.log(conn, 1, "ui", "skuska_a", "x", None, ok=True)
        helpers.redirect_audit_log(b); audit.log(conn, 1, "ui", "skuska_b", "x", None, ok=True)
        with open(a, encoding="utf-8") as f:
            ta = f.read()
        with open(b, encoding="utf-8") as f:
            tb = f.read()
        self.assertIn("skuska_a", ta); self.assertNotIn("skuska_b", ta); self.assertIn("skuska_b", tb)

    def test_c3_prilohy_do_docasneho(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("cistota")
        conn = helpers.init_db_isolated()
        self.addCleanup(conn.close)
        conn.execute("UPDATE users SET role='admin' WHERE id=1")
        conn.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (3, 'Druhý', 'druhy@example.test', 'x', '', 'user')")
        for uid in (1, 3):
            conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?, 'msg', 1, '')", (uid,))
        conn.commit()
        povodny = db.BASE_DIR

        class Vnutri(unittest.TestCase):
            def runTest(inner):
                koren = helpers.prilohy_do_docasneho(inner)
                tid = messages.create_thread(conn, 3, [1])
                a = messages.save_attachment(conn, 3, tid, "skuska.pdf", b"%PDF-1.4 cistota")
                conn.commit()
                self.assertTrue(koren.startswith(helpers.TMP_DIR + os.sep))
                self.assertTrue(os.path.isfile(os.path.join(koren, "data", "attachments", "3", "msg-%d" % tid, "1_skuska.pdf")))
                self.assertFalse(os.path.exists(os.path.join(povodny, "data", "attachments", "3", "msg-%d" % tid, "1_skuska.pdf")))
                self.assertIsNotNone(messages.get_attachment(conn, 1, a["id"]))
        vysl = unittest.TestResult(); Vnutri().run(vysl)
        self.assertTrue(vysl.wasSuccessful(), vysl.errors + vysl.failures)
        self.assertEqual(db.BASE_DIR, povodny)                          # po teste je koreň späť

    @unittest.skipUnless(os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK), "stroj nemá zapisovateľný /dev/shm")
    def test_c4_upratanie_pamate(self):
        ciel = "/dev/shm/office-tests-%d-skuska%d" % (os.getuid(), os.getpid())
        os.makedirs(os.path.join(ciel, "pod"), mode=0o700); self.addCleanup(lambda: os.path.isdir(ciel) and __import__("shutil").rmtree(ciel))
        with tempfile.TemporaryDirectory(dir=helpers.TMP_DIR) as d:
            odkaz, iny = os.path.join(d, "_tmp"), os.path.join(d, "na-disku")
            os.makedirs(iny); os.symlink(ciel, odkaz)
            self.assertFalse(run_tests.uprac_pamat(iny, odkaz))                               # odkaz ukazuje inam → nič
            self.assertFalse(run_tests.uprac_pamat(iny, iny))                                 # nie je odkaz → nič
            self.assertTrue(os.path.isdir(ciel) and os.path.isdir(iny) and os.path.islink(odkaz))
            os.remove(odkaz); os.symlink(iny, odkaz)
            self.assertFalse(run_tests.uprac_pamat(iny, odkaz))                               # cieľ mimo pamäte → nič
            self.assertTrue(os.path.isdir(iny))
            os.remove(odkaz); os.symlink(ciel, odkaz)
            self.assertTrue(run_tests.uprac_pamat(ciel, odkaz))
            self.assertFalse(os.path.exists(ciel)); self.assertFalse(os.path.lexists(odkaz))

    @unittest.skipUnless(os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK), "stroj nemá zapisovateľný /dev/shm")
    def test_c5_upratanie_pri_skonceni_procesu(self):
        """25. 11. 2026: priečinok v pamäti sa zmaže pri skončení procesu aj bez run_tests.py (python3 -m unittest discover) a pri SIGTERM;
        len priečinok, na ktorý odkaz ukazuje a ktorý založil alebo prevzal tento proces; živý súbežný beh sa nechá."""
        import shutil
        import signal
        import subprocess
        import sys
        zaklad = "/dev/shm/office-tests-%d-skuskac5-%d" % (os.getuid(), os.getpid())
        self.addCleanup(lambda: [shutil.rmtree(zaklad + p, ignore_errors=True) for p in ("a", "b", "c", "d", "e")])
        kod = ("import sys, time; sys.path.insert(0, %r); from tests import run_tests as r; "
               "print(r.prevezmi_pamat(sys.argv[1], sys.argv[2]), flush=True); time.sleep(float(sys.argv[3]))") % helpers.BASE_DIR

        def proces(odkaz, ciel, spanok="0"):
            return subprocess.Popen([sys.executable, "-c", kod, odkaz, ciel, spanok], stdout=subprocess.PIPE, text=True, cwd=helpers.BASE_DIR,
                                    env=dict(os.environ, OFFICE_AI_NOTIFY="0"))
        with tempfile.TemporaryDirectory(dir=helpers.TMP_DIR) as d:
            def odkaz(meno, ciel):
                cesta = os.path.join(d, meno); os.symlink(ciel, cesta); return cesta
            # a) priečinok ešte nie je → proces ho založí a pri bežnom skončení zmaže aj s odkazom
            o = odkaz("a", zaklad + "a"); p = proces(o, zaklad + "a"); vystup = p.communicate(timeout=60)[0]
            self.assertEqual((p.returncode, vystup.strip()), (0, zaklad + "a"))
            self.assertFalse(os.path.exists(zaklad + "a")); self.assertFalse(os.path.lexists(o))
            # b) ukončenie signálom (timeout) → upratané, kód 128 + 15
            o = odkaz("b", zaklad + "b"); p = proces(o, zaklad + "b", "30")
            self.assertEqual(p.stdout.readline().strip(), zaklad + "b"); self.assertTrue(os.path.isdir(zaklad + "b"))
            p.send_signal(signal.SIGTERM); p.wait(timeout=30); p.stdout.close()
            self.assertEqual(p.returncode, 128 + signal.SIGTERM); self.assertFalse(os.path.exists(zaklad + "b")); self.assertFalse(os.path.lexists(o))
            # c) priečinok živého súbežného behu (značka živého procesu) sa nechá
            def znacka(ciel, pid):
                os.makedirs(ciel)
                with open(os.path.join(ciel, run_tests.ZNACKA_BEHU), "w", encoding="ascii") as f:
                    f.write(str(pid))
            znacka(zaklad + "c", os.getpid())
            o = odkaz("c", zaklad + "c"); p = proces(o, zaklad + "c")
            self.assertEqual(p.communicate(timeout=60)[0].strip(), "None"); self.assertTrue(os.path.isdir(zaklad + "c")); self.assertTrue(os.path.islink(o))
            # d) priečinok bez značky (neznámy pôvod) sa nechá
            os.makedirs(zaklad + "d"); o = odkaz("d", zaklad + "d"); p = proces(o, zaklad + "d")
            self.assertEqual(p.communicate(timeout=60)[0].strip(), "None"); self.assertTrue(os.path.isdir(zaklad + "d"))
            # e) priečinok prerušeného behu (značka procesu, ktorý už nebeží) sa prevezme a zmaže
            mrtvy = subprocess.Popen([sys.executable, "-c", "pass"]); mrtvy.wait()
            znacka(zaklad + "e", mrtvy.pid)
            o = odkaz("e", zaklad + "e"); p = proces(o, zaklad + "e")
            self.assertEqual(p.communicate(timeout=60)[0].strip(), zaklad + "e"); self.assertFalse(os.path.exists(zaklad + "e"))
            # odkaz na iný priečinok (iná kópia, disk) → nič
            self.assertIsNone(run_tests.prevezmi_pamat(odkaz("f", d), d)); self.assertIsNone(run_tests.prevezmi_pamat(odkaz("g", zaklad + "x"), zaklad + "a"))
        self.assertEqual(run_tests.ciel_pamate("/x").split("-")[:3], ["/dev/shm/office", "tests", str(os.getuid())])
        self.assertNotEqual(run_tests.ciel_pamate("/x"), run_tests.ciel_pamate("/y"))

    @unittest.skipUnless(os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK), "stroj nemá zapisovateľný /dev/shm")
    def test_c6_n4_odkaz_do_pamate_aj_bez_run_tests(self):
        """Nález N4 opakovanej skúšky 0.18.11: chýbajúci alebo prázdny obyčajný tests/_tmp sa nahradí odkazom do pamäte (volá to aj
        tests/helpers.py pri načítaní); priečinok na disku s dátami sa nechá a run_tests.py to povie; pôvodná inštalácia (fixtures) nie."""
        import shutil
        with mock.patch.dict(os.environ, {"OFFICE_TESTS_ON_DISK": "", "OFFICE_TESTS_IN_MEMORY": ""}), \
                tempfile.TemporaryDirectory(dir=helpers.TMP_DIR) as d:
            for pripad in ("chyba", "prazdny", "plny", "fixtures"):
                base = os.path.join(d, pripad); tests = os.path.join(base, "tests"); tmp = os.path.join(tests, "_tmp")
                os.makedirs(tests)
                ciel = run_tests.ciel_pamate(base); self.addCleanup(shutil.rmtree, ciel, True)
                if pripad in ("prazdny", "plny"):
                    os.mkdir(tmp)
                if pripad == "plny":
                    with open(os.path.join(tmp, "stary.db"), "w", encoding="ascii") as f:
                        f.write("x")
                if pripad == "fixtures":
                    os.mkdir(os.path.join(tests, "fixtures"))
                vysl = run_tests.docasne_do_pamate(tests, base)
                if pripad in ("chyba", "prazdny"):
                    self.assertEqual(vysl, ciel, pripad)
                    self.assertTrue(os.path.islink(tmp) and os.readlink(tmp) == ciel and os.path.isdir(ciel), pripad)
                    self.assertEqual(run_tests.docasne_do_pamate(tests, base), ciel)          # druhé volanie (helpers po run_tests) nič nemení
                    self.assertIsNone(run_tests.tmp_na_disku(tests))
                    self.assertTrue(run_tests.uprac_pamat(ciel, tmp)); self.assertFalse(os.path.lexists(tmp))
                elif pripad == "plny":
                    self.assertIsNone(vysl)
                    self.assertTrue(os.path.isdir(tmp) and not os.path.islink(tmp) and os.listdir(tmp) == ["stary.db"])
                    self.assertIn("tests/_tmp je priečinok na disku", run_tests.tmp_na_disku(tests))
                else:
                    self.assertIsNone(vysl); self.assertFalse(os.path.lexists(tmp))
        with open(os.path.join(helpers.BASE_DIR, "tests", "helpers.py"), encoding="utf-8") as f:
            self.assertIn("if _run_tests.docasne_do_pamate() is None:", f.read())   # helpers.py to volá pri načítaní


if __name__ == "__main__":
    unittest.main()
