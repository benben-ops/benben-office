"""Krok 3 centrály (18. 11. 2026) – src/modules/auto_sluzba.py, režim `sluzba`: zamietacie cesty. Pri každej platí: nič neodíde,
zápis do auditu (`auto_sluzba_zamietnute` / `auto_sluzba_chyba`, dôvod bez adries), znamenie dostane centrála, správcovi nejde súhrn.
Cesty: denný limit, hodinový limit, prednosť človeka, osoba s vypnutým odosielaním, osoba neaktívna, Auto vypnuté, cudzí adresát,
kanál bez povolenia, chyba odoslania (nič sa neopakuje), chyba motora, značka „vybavuje služba“ po čase. Príprava: tests/test_auto_sluzba.py."""
import json
import os
import time
import unittest

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests.test_auto_sluzba import Zaklad, U, H, CID, SL   # noqa: E402
from src.store import db   # noqa: E402
from src.modules import actions, audit, auto_odpoved as ao, auto_rezim, auto_sluzba, case_auto   # noqa: E402
from src.modules import comm_firewall as fw, komunikacia as km, messages   # noqa: E402


class TZamietnutia(Zaklad):
    def over(self, dovod, fn=None, akcia=auto_rezim.AUDIT_ZAMIETNUTE):
        """Jedna zamietacia cesta: nič neodíde, zápis do auditu s dôvodom, znamenie dostane centrála, žiadny súhrn."""
        pred = len(self.sluzba_audit())
        case_auto.zrus_pending(self.conn, CID, U)
        self.signal()
        self.assertEqual(self.znamenie(), (False, True))
        r = fn() if fn else auto_sluzba.spracuj(CID, U)
        z = self.sluzba_audit()
        self.assertEqual((r["vysledok"], len(z), self.sent, self.suhrny), ("chyba" if akcia == auto_rezim.AUDIT_CHYBA else "zamietnute", pred + 1, [], []), (dovod, r))
        self.assertTrue(any(a == akcia and dovod in d for a, d in z), (dovod, z))
        self.assertEqual(self.znamenie(), (True, False), dovod)                 # znamenie OSTÁVA – prevezme centrála
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM tg_outbox").fetchone()[0], 0)
        self.assertNotIn(CID, json.dumps(z, ensure_ascii=False))                # v dôvode nie je adresa

    def test_limity_a_karta_osoby(self):
        km.nastav_osobu(self.conn, U, self.helka, "test", limit_den=1)
        audit.log(self.conn, U, SL, "auto_reply", CID, None, ok=True, detail="email x"); self.conn.commit()   # počítadlo ráta aktéra služby
        self.over("denný limit 1 vyčerpaný")
        km.nastav_osobu(self.conn, U, self.helka, "test", limit_den=40, limit_hod=1); self.conn.commit()
        self.assertEqual(case_auto.count_hour(self.conn, self.helka, U), 1)
        self.over("hodinový limit osoby 1 vyčerpaný")
        self.conn.execute("DELETE FROM audit_log WHERE action='auto_reply'"); self.conn.commit()
        tid = messages.create_thread(self.conn, H, [U], "Test"); self.conn.commit()
        messages.send(self.conn, H, tid, "otázka v chate"); messages.send(self.conn, U, tid, "ručná odpoveď správcu"); self.conn.commit()
        self.over("prednosť človeka")
        messages.send(self.conn, H, tid, "ďalšia otázka"); self.conn.commit()
        km.nastav_opravnenie(self.conn, U, self.helka, "test", "odoslanie", 0); self.conn.commit()
        self.over("vypnuté odoslanie")
        km.nastav_opravnenie(self.conn, U, self.helka, "test", "odoslanie", 1)
        km.uprav_osobu(self.conn, self.helka, aktivny=0); self.conn.commit()
        self.over("príznak auto")                                               # osoba neaktívna
        km.uprav_osobu(self.conn, self.helka, aktivny=1, auto=0); self.conn.commit()
        self.over("príznak auto")                                               # Auto vypnuté
        self.assertEqual(self.calls, [])                                        # motor sa pri zamietnutí nevolal

    def test_poistka_pri_odoslani_a_chyba(self):
        def s_navrhom(uprav):
            def fn():
                r = ao.navrh(self.conn, U, CID)
                uprav(r); self.conn.commit()
                return auto_sluzba.vybav(self.conn, U, CID, r)
            return fn
        self.over("nie je v žiadnej povolenej skupine", s_navrhom(                # cudzí adresát
            lambda r: self.conn.execute("UPDATE emails SET from_addr='cudzi@inde.test' WHERE rowid=?", (int(r["ref"]),))))
        self.conn.execute("UPDATE emails SET from_addr=?", (CID,))
        g = fw.groups(self.conn, U)
        bez = json.loads(json.dumps(g)); bez["AUTO"]["kanaly"] = ["tg"]
        self.over("nemá povolený kanál email", s_navrhom(lambda r: db.set_settings(self.conn, {fw.GROUPS_KEY: json.dumps(bez)}, U)))
        db.set_settings(self.conn, {fw.GROUPS_KEY: json.dumps(g)}, U)
        self.assertEqual(self.stav()[-1], "novy")                               # zamietnutý návrh ostáva centrále
        pokusy = []
        def zlyhaj(*a, **kw):
            pokusy.append(1); raise OSError("SMTP spojenie zlyhalo")
        actions.smtp_client.send_mail = zlyhaj
        self.over("", akcia=auto_rezim.AUDIT_CHYBA)                             # chyba odoslania: nič sa neopakuje
        self.assertEqual((len(pokusy), self.stav()[-1], self._audit("auto_reply")), (1, "novy", []))
        self.outputs = [RuntimeError("x"), RuntimeError("y")]
        self.over("motor zlyhal", akcia=auto_rezim.AUDIT_CHYBA)

    def test_znacku_po_case_preberie_centrala(self):
        self.signal()
        db.set_settings(self.conn, {case_auto.SLUZBA_PREFIX + CID: str(int(time.time()) - case_auto.SLUZBA_MAX_SEC + 60)}, U)
        case_auto.tick(U, send_fn=lambda t: True, upozorni_fn=lambda t: True)
        self.assertEqual(self.znamenie(), (False, True))                        # služba má ešte čas – centrála znamenie nedostane
        db.set_settings(self.conn, {case_auto.SLUZBA_PREFIX + CID: str(int(time.time()) - case_auto.SLUZBA_MAX_SEC - case_auto.PREDPRIPRAVA_ODKLAD - 5)}, U)
        case_auto.tick(U, send_fn=lambda t: True, upozorni_fn=lambda t: True)
        self.assertEqual(self.znamenie(), (True, False))
        self.assertIn("nevybavila", self.sluzba_audit()[0][1]); self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
