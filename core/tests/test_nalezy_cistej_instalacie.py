"""Nálezy čistej inštalácie 0.18.3 (22. 11. 2026) – časť jadra:
  3  pravidlá recenzií sa do registra Automatizácie pri prvom zápise zapíšu VYPNUTÉ, kým inštalácia nemá adresu pre recenzie
     (reviews.to_addr); existujúci záznam registra sa nemení; texty registra nenesú názov schránky pôvodnej inštalácie
  5  veta pri štarte služby a poznámka v config/settings.example.json neradia proti návodu (žiadne 0.0.0.0, nginx, „4A-7“)
  6  program bun: inštaluje sa do účtu, nie správcom systému; úkon bez príkazu s odkazom na návod; „kým ho“ / „kým ich“
Dočasná DB (helpers.tmp_db → V6_DB_PATH), žiadna sieť."""
import json
import os
import unittest

from tests import helpers
from tests.test_stroj_stav import sken, PRAHY
from src.store import db
from src.modules import mail_rules as MR, automatizacia as A, stroj_stav, stroj_ukony

RECENZIE = ("recenzia-google", "recenzia-heureka-shoptet")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RegisterRecenzii(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("nalezy_register_recenzii")
        self.adresa = db.APP_DEFAULTS.get(MR.KLUC_ADRESY_RECENZII)
        self.addCleanup(lambda: db.APP_DEFAULTS.__setitem__(MR.KLUC_ADRESY_RECENZII, self.adresa))

    def _zapnute(self, conn):
        return {k: int(A.get_automation(conn, k)["zapnuta"]) for k in RECENZIE}

    def test_bez_adresy_vypnute_a_nespustia_sa(self):
        db.APP_DEFAULTS[MR.KLUC_ADRESY_RECENZII] = ""            # čistá inštalácia produktu: adresa pre recenzie nie je nastavená
        conn = helpers.init_db_isolated()
        # pôvodná inštalácia má „recenzia-google“ aj v súpise automatizácií (config/automatizacie-seed.json), produkt nie →
        # skúška prvého zápisu pravidlami pošty nad registrom bez položiek recenzií (v produkte to isté ako samotný štart)
        conn.execute("DELETE FROM automations WHERE key LIKE 'recenzia-%'"); conn.commit()
        self.assertEqual(MR.seed_default_rules(conn), 0)
        self.assertEqual(self._zapnute(conn), {"recenzia-google": 0, "recenzia-heureka-shoptet": 0})
        rules = {r["nazov"]: r for r in MR.list_rules(conn, 1, only_enabled=False)}
        self.assertEqual({n: rules[n]["zapnute"] for n in RECENZIE}, {n: 1 for n in RECENZIE})   # pravidlo ostáva, vypínač je register
        helpers.seed_account(conn, acc_id="acc-test", user_id=1)
        helpers.seed_mail(conn, "acc-test", 7, from_addr="info@heureka.sk", subject="Výsledky dotazníka z Heureky – obchod")
        conn.commit()
        self.assertEqual(MR.run_rule(conn, rules["recenzia-heureka-shoptet"]), [])                # vypnutá položka registra = žiadny beh
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM automation_runs WHERE key LIKE 'recenzia-%'").fetchone()[0], 0)
        # správca položku zapne na obrazovke Automatizácia → ďalší zápis registra pri štarte ju nevypne
        self.assertTrue(A.prepnut(conn, "recenzia-google", 1)); conn.commit()
        self.assertEqual(MR.seed_default_rules(conn), 0)
        self.assertEqual(self._zapnute(conn), {"recenzia-google": 1, "recenzia-heureka-shoptet": 0})
        # ostatné všeobecné položky registra sa zapisujú ako doteraz
        ine = [a for a in A.list_automations(conn) if a["key"] not in RECENZIE and a["zdroj"] == "mail" and a["key"] in {A.slug(r["nazov"]) for r in MR.DEFAULT_RULES}]
        self.assertTrue(all(int(a["zapnuta"]) == 1 for a in ine), ine)
        conn.close()

    def test_s_adresou_zapnute_ako_doteraz(self):
        db.APP_DEFAULTS[MR.KLUC_ADRESY_RECENZII] = "recenzie@example.test"
        conn = helpers.init_db_isolated()
        self.assertEqual(self._zapnute(conn), {"recenzia-google": 1, "recenzia-heureka-shoptet": 1})
        # existujúca inštalácia: záznam, ktorý už je, sa nemení ani po strate adresy (ani opačne)
        db.APP_DEFAULTS[MR.KLUC_ADRESY_RECENZII] = ""
        self.assertEqual(MR.seed_default_rules(conn), 0)
        self.assertEqual(self._zapnute(conn), {"recenzia-google": 1, "recenzia-heureka-shoptet": 1})
        conn.close()

    def test_adresa_v_nastaveniach_databazy_staci(self):
        db.APP_DEFAULTS[MR.KLUC_ADRESY_RECENZII] = ""
        conn = helpers.init_db_isolated()
        conn.execute("DELETE FROM automations WHERE key LIKE 'recenzia-%'")
        db.set_settings(conn, {MR.KLUC_ADRESY_RECENZII: "recenzie@example.test"}, 1); conn.commit()
        MR.seed_default_rules(conn)
        self.assertEqual(self._zapnute(conn), {"recenzia-google": 1, "recenzia-heureka-shoptet": 1})
        conn.close()

    def test_texty_registra_bez_schranky_povodnej_instalacie(self):
        for spec in MR.DEFAULT_RULES[:2]:
            self.assertEqual(spec.get("vyzaduje"), "reviews.to_addr", spec["nazov"])
            self.assertNotIn("obchod@", json.dumps(spec, ensure_ascii=False), spec["nazov"])
        kroky = []
        conn = helpers.init_db_isolated()
        helpers.seed_account(conn, acc_id="acc-test", user_id=1)
        helpers.seed_mail(conn, "acc-test", 9, from_addr="businessprofile-noreply@google.com", subject="Jana napísala recenziu na firmu")
        rowid = conn.execute("SELECT rowid FROM emails").fetchone()[0]
        db.set_settings(conn, {"reviews.sent.%d" % rowid: "2026-11-22T10:00:00"}, 1); conn.commit()
        res = MR._handler_reviews_google("google", {"rowid": rowid, "mail": {"from_addr": "businessprofile-noreply@google.com", "subject": "Jana napísala recenziu na firmu"}},
                                         {"conn": conn, "user_id": 1, "krok": lambda *a, **k: kroky.append((a, k))})
        self.assertEqual(res["status"], "ok")
        self.assertNotIn("obchod@", json.dumps(kroky, ensure_ascii=False)); self.assertIn("adresu pre recenzie", json.dumps(kroky, ensure_ascii=False))
        conn.close()


class VetyProtiNavodu(unittest.TestCase):
    ZAKAZANE = ("0.0.0.0", "nginx", "4A-7", "LAN", "po logine")

    def test_veta_pri_starte(self):
        from src.api import app
        for zle in self.ZAKAZANE:
            self.assertNotIn(zle, app.VETA_LEN_TENTO_POCITAC)
        self.assertIn("127.0.0.1", app.VETA_LEN_TENTO_POCITAC); self.assertIn("adresu služby nemeň", app.VETA_LEN_TENTO_POCITAC)
        with open(os.path.join(ROOT, "src", "api", "app.py"), encoding="utf-8") as f:
            zdroj = f.read()
        self.assertNotIn("prepni server.host", zdroj); self.assertNotIn("0.0.0.0 pre LAN", zdroj)
        self.assertIn('print("  " + VETA_LEN_TENTO_POCITAC)', zdroj)

    def test_poznamka_vo_vzore_nastaveni(self):
        with open(os.path.join(ROOT, "config", "settings.example.json"), encoding="utf-8") as f:
            vzor = json.load(f)
        p = vzor["server"]["_host_note"]
        for zle in self.ZAKAZANE:
            self.assertNotIn(zle, p)
        self.assertEqual(vzor["server"]["host"], "127.0.0.1")
        self.assertIn("install/sys01-system.sh", p); self.assertIn("nemeň", p)


class ProgramBun(unittest.TestCase):
    def _bez(self, *programy):
        s = sken()
        for n in programy:
            s["programy"][n] = {"pritomny": False}
        return s

    def test_riadok_a_ukon(self):
        v = stroj_stav.vyhodnot(self._bez("bun"), PRAHY)
        riadok = next(x for x in v["riadky"] if x["nazov"] == "bun")
        self.assertIn("Inštaluje sa do účtu inštalácie, nie správcom systému.", riadok["veta"]); self.assertNotIn("Doplní ho správca systému", riadok["veta"])
        self.assertEqual(len(v["ukony"]), 1)
        u = v["ukony"][0]
        self.assertEqual((u["ukon"], u["prikaz"], u["poznamka"]), ("Doinštaluj program bun", None, stroj_ukony.VETA_BUN))
        self.assertIn("bez práv správcu systému", u["poznamka"]); self.assertIn("INSTALL.md, krok C5", u["poznamka"])
        self.assertNotIn("sudo", u["veta"] + u["poznamka"])
        # balík systému: veta aj príkaz ako doteraz
        v = stroj_stav.vyhodnot(self._bez("tmux"), PRAHY)
        self.assertIn("Doplní ho správca systému.", next(x for x in v["riadky"] if x["nazov"] == "tmux")["veta"])
        self.assertEqual((v["ukony"][0]["prikaz"], v["ukony"][0]["poznamka"]), ("sudo apt install tmux", ""))

    def test_profil(self):
        def P(*programy):
            return stroj_stav.verdikt(self._bez(*programy))["prisposobenia"]
        self.assertEqual(P("bun"), ["Chýba bun – centrála sa nedá zapnúť, kým ho účet inštalácie nemá. " + stroj_ukony.VETA_BUN + " Jadro áno."])
        self.assertEqual(P("unzip"), ["Chýba unzip – centrála sa nedá zapnúť, kým ho správca systému nedoplní; jadro áno."])
        self.assertEqual(P("tmux", "unzip")[0], "Chýba tmux, unzip – centrála sa nedá zapnúť, kým ich správca systému nedoplní; jadro áno.")
        oba = P("tmux", "bun")
        self.assertEqual(len(oba), 2); self.assertNotIn("bun", oba[0]); self.assertTrue(oba[1].startswith("Chýba bun"))
        self.assertNotIn("správca systému nedoplní", oba[1])


if __name__ == "__main__":
    unittest.main()
