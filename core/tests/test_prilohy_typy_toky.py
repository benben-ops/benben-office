"""Komunikácia v2 – krok 4 (16. 11. 2026): prílohy podľa typu a smeru — toky. Pokračovanie tests/test_prilohy_typy.py (spoločná príprava `Zaklad`).
Overuje: odovzdanie zoznamu skutočných súborov z orchestrátorov (odpoveď, preposlanie, Telegram obrázok), smer dnu (nepovolený typ sa
nepredloží AI, nič sa nemaže, zásah v štíte bez názvu súboru), rozhovor nad správou bez zásahu ako doteraz, akcia len správca + audit, API.
Motor, odoslanie e-mailu a Telegram upozornenie sú NAHRADENÉ (príprava v Zaklad) — žiadne volanie AI, žiadna sieť, žiadne správy."""
import os
import unittest

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from tests.test_prilohy_typy import ATT, AUTO, CID, MP4, PDF, PNG, T, U, ZIAK, Zaklad, _H, _f   # noqa: E402
from src.store import db   # noqa: E402
from src.ai import orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.api import routes_comm   # noqa: E402
from src.modules import actions, auto_odpoved as ao, komunikacia as km, prilohy_typy as pt, stit   # noqa: E402


class TPrilohyTypyToky(Zaklad):
    # ── D4: orchestrátory odovzdávajú zoznam skutočných súborov ──
    def test_orchestrator_email_a_telegram(self):
        c = self.conn
        rowid = helpers.seed_mail(c, "acc-admin", 31, user_id=U, from_addr=CID, body="prosím doklad")
        subory = {"pdf": [{"path": _f("doklad.pdf", PDF), "filename": "doklad.pdf"}], "video": [{"path": _f("navod.mp4", MP4), "filename": "navod.mp4"}], "nic": []}
        self.vyber, self.spec = "pdf", None

        def _collect(conn, user_id, attach, errors=None):
            self.spec = attach
            return subory[self.vyber], 0, [f["filename"] for f in subory[self.vyber]]
        actions._collect_attach_files = _collect
        args = {"rowid": rowid, "body": "v prílohe", "attach": [{"att_id": 1}]}
        self.conn.execute("INSERT INTO attachments(id, email_id, user_id, filename, mime_type, size_bytes, is_inline, file_path, created_at) "
                          "VALUES (1, 'x', ?, 'doklad.pdf', 'application/pdf', 10, 0, 'data/attachments/x', '')", (U,)); c.commit()
        ok, err = orch._validate_write_args("send_reply", dict(args), c, U, actor=AUTO)
        self.assertFalse(ok); self.assertIn("vypnuté posielanie príloh", err)                                   # hlavný prepínač vypnutý ako dnes
        self._media(1)
        ok, err = orch._validate_write_args("send_reply", dict(args), c, U, actor=AUTO)
        self.assertTrue(ok, err); self.assertEqual(self.spec, [{"att_id": 1}])                                  # PDF prejde
        self.vyber = "video"
        ok, err = orch._validate_write_args("send_reply", dict(args), c, U, actor=AUTO)
        self.assertFalse(ok); self.assertIn("firewall:", err); self.assertIn("typu video", err)
        ok, err = orch._validate_write_args("send_reply", dict(args), c, U, actor="chat")                       # človek v aplikácii video pošle
        self.assertTrue(ok, err)
        self.vyber = "nic"                                                                                      # súbor sa nenašiel → počet ako doteraz
        self.assertTrue(orch._validate_write_args("send_reply", dict(args), c, U, actor=AUTO)[0])
        self._media(0)
        self.assertIn("vypnuté posielanie príloh", orch._validate_write_args("send_reply", dict(args), c, U, actor=AUTO)[1])
        self._media(1)
        # preposlanie: prílohy preposielaného mailu (ticket pre cudzieho adresáta nie je — skúša sa osoba ako adresát)
        frow, _ = self._mail_s_prilohami(32, [("zaznam.mp4", MP4)], from_addr="dodavatel@example.test")
        self.vyber = "video"
        ok, err = orch._validate_write_args("forward", {"rowid": frow, "to_addr": CID}, c, U, actor=AUTO)
        self.assertFalse(ok); self.assertIn("typu video", err); self.assertEqual(self.spec, [{"rowid": frow}])
        self.vyber = "pdf"
        self.assertTrue(orch._validate_write_args("forward", {"rowid": frow, "to_addr": CID}, c, U, actor=AUTO)[0])
        # Telegram: obrázok = príloha, typ podľa obsahu súboru
        obr, klip = _f("graf.png", PNG), _f("klip-ako.png", MP4)
        self.assertEqual(v6._firewall("tg", {"case_id": ZIAK, "text": "ahoj"}, c, U, AUTO, "navrh"), (True, None))
        ok, err = v6._firewall("tg", {"case_id": ZIAK, "text": "graf", "media": obr}, c, U, AUTO, "navrh")
        self.assertFalse(ok); self.assertIn("vypnuté posielanie príloh", err)                                   # žiak má prílohy vypnuté ako dnes
        self._media(1, self.ziak)
        self.assertEqual(v6._firewall("tg", {"case_id": ZIAK, "text": "graf", "media": obr}, c, U, AUTO, "navrh"), (True, None))
        ok, err = v6._firewall("tg", {"case_id": ZIAK, "text": "klip", "media": klip}, c, U, AUTO, "navrh")
        self.assertFalse(ok); self.assertIn("typu ostatné", err)                                                # video s príponou obrázka
        self.assertTrue(v6._firewall("tg", {"case_id": ZIAK, "text": "x", "media": os.path.join(ATT, "chyba.png")}, c, U, AUTO, "navrh")[0])   # ako dnes (chybu hlási odoslanie)

    # ── D5: smer dnu ──
    def test_dnu_nepredlozi_ai_a_zaznamena(self):
        c = self.conn
        rowid, cesty = self._mail_s_prilohami(41, [("zmluva-TAJNY-NAZOV.pdf", PDF), ("nahravka-TAJNY-NAZOV.mp4", MP4)])
        mail = c.execute("SELECT rowid, id, from_addr FROM emails WHERE rowid=?", (rowid,)).fetchone()
        atts = db.get_attachments(c, mail["id"], U)
        ok, pozn = pt.pre_ai(c, U, mail, atts)
        self.assertEqual((len(ok), pozn), (2, [])); self.assertEqual(self._audit(stit.NALEZ), [])               # predvolené: všetko ako doteraz
        pt.nastav(c, U, self.helka, "video", "dnu", 0, None, "test"); c.commit()
        for _ in range(2):                                                                                      # zásah sa zapíše raz
            ok, pozn = pt.pre_ai(c, U, mail, atts)
        self.assertEqual([a["filename"] for a in ok], ["zmluva-TAJNY-NAZOV.pdf"])
        self.assertEqual(pozn, ["príloha typu video nie je pre túto osobu povolená"])
        n = self._audit(stit.NALEZ)
        self.assertEqual([(x["actor"], x["target"], x["detail"]) for x in n], [("stit", CID, f"kanal=priloha zdroj=mail:{rowid} druh=typ-prilohy")])
        self.assertNotIn("TAJNY-NAZOV", n[0]["detail"])
        self.assertTrue(all(os.path.isfile(p) for p in cesty.values()))                                         # nič sa nemaže
        self.assertEqual(c.execute("SELECT COUNT(*) FROM attachments WHERE email_id=?", (mail["id"],)).fetchone()[0], 2)
        z = stit.zasahy(c, U)[0]
        self.assertEqual((z["kanal"], z["zachytene"], z["vysledok"]), ("príloha e-mailu", "príloha nepovoleného typu", "príloha ostala uložená, AI ju nedostala"))
        # rozhovor nad správou: AI nedostane názov ani priečinok zadržanej prílohy
        db.set_settings(c, {"mailchat.tool.read": "1"}, U); c.commit()
        r = actions.mail_chat(rowid, U, "Čo je v prílohách?")
        self.assertTrue(r["ok"], r)
        prompt, kw = self.calls[-1]["prompt"], self.calls[-1]["kw"]
        self.assertIn("zmluva-TAJNY-NAZOV.pdf", prompt); self.assertNotIn("nahravka-TAJNY-NAZOV", prompt)
        self.assertIn("príloha typu video nie je pre túto osobu povolená", prompt); self.assertIsNone(kw.get("read_dir"))
        # automatická odpoveď: motor dostane len povolené názvy + poznámku
        d = ao.navrh(c, U, CID)
        self.assertEqual(d.get("typ"), "odpoved", d)
        prompt = self.calls[-1]["prompt"]
        self.assertIn("zmluva-TAJNY-NAZOV.pdf", prompt); self.assertNotIn("nahravka-TAJNY-NAZOV", prompt)
        self.assertIn("(príloha typu video nie je pre túto osobu povolená)", prompt)
        self.assertEqual(len(self._audit(stit.NALEZ)), 1)
        # hlavný prepínač príjmu vypnutý → AI nedostane žiadnu prílohu
        km.nastav_opravnenie(c, U, self.helka, "test", "media_prijem", 0); c.commit()
        ok, pozn = pt.pre_ai(c, U, mail, atts)
        self.assertEqual((ok, len(pozn)), ([], 2)); self.assertIn("príjem príloh je vypnutý", pozn[0])
        # odosielateľ bez osoby = bez obmedzenia
        rowid2, _ = self._mail_s_prilohami(42, [("klip.mp4", MP4)], from_addr="neznamy@example.test")
        m2 = c.execute("SELECT rowid, id, from_addr FROM emails WHERE rowid=?", (rowid2,)).fetchone()
        ok, pozn = pt.pre_ai(c, U, m2, db.get_attachments(c, m2["id"], U))
        self.assertEqual((len(ok), pozn), (1, []))

    def test_mail_chat_bez_zasahu_ako_doteraz(self):
        c = self.conn
        rowid, _ = self._mail_s_prilohami(51, [("poznamka.txt", b"Dobry den, v prilohe udaje.\n"), ("klip.mp4", MP4)])
        r = actions.mail_chat(rowid, U, "Čo je v prílohách?")
        self.assertTrue(r["ok"], r)
        prompt = self.calls[-1]["prompt"]
        self.assertIn("poznamka.txt", prompt); self.assertIn("klip.mp4", prompt); self.assertNotIn("nie je pre túto osobu povolená", prompt)
        self.assertEqual(self._audit(stit.NALEZ), [])

    # ── D6 + D7: akcia a API ──
    def test_akcia_len_spravca_audit_api(self):
        c = self.conn
        a = {"osoba_id": self.helka, "typ": "video", "smer": "von", "povolene": True}
        r = self._act("osoba_priloha_set", a, uid=T)
        self.assertFalse(r["ok"]); self.assertIn("len admin", r["error"])
        r = self._act("osoba_priloha_set", a, actor=AUTO)
        self.assertFalse(r["ok"]); self.assertIn("AUTO", r["error"])
        for zle in ({**a, "typ": "film"}, {**a, "smer": "hore"}, {**a, "osoba_id": "nie"}, {**a, "max_mb": 500}, {"osoba_id": self.helka, "typ": "video", "smer": "von"}):
            self.assertFalse(self._act("osoba_priloha_set", zle)["ok"], zle)
        self.assertFalse(self._act("osoba_priloha_set", {**a, "smer": "dnu", "max_mb": 5})["ok"])
        self.assertEqual(self._audit(pt.AUDIT), []); self.assertEqual(c.execute("SELECT COUNT(*) FROM osoba_prilohy").fetchone()[0], 0)
        r = self._act("osoba_priloha_set", {**a, "max_mb": 50})
        self.assertTrue(r["ok"], r)
        self.assertTrue(self._act("osoba_priloha_set", {**a, "max_mb": 50})["ok"])                              # bez zmeny = bez auditu
        self.assertTrue(self._act("osoba_priloha_set", {"osoba_id": self.helka, "typ": "zvuk", "smer": "dnu", "povolene": False}, actor="claude")["ok"])
        au = self._audit(pt.AUDIT)
        self.assertEqual([(x["user_id"], x["actor"], x["target"], x["detail"]) for x in au],
                         [(U, "chat", self.helka, "Helka Testová: priloha_von_video: 0 → 1, velkost_video: 20 → 50"),
                          (U, "claude", self.helka, "Helka Testová: priloha_dnu_zvuk: 1 → 0")])
        self.assertEqual([z["action"] for z in km.zmeny_osoby(c, U, self.helka)], [pt.AUDIT, pt.AUDIT])
        admin = {"id": U, "role": "admin"}
        h = _H(admin, "/api/comm/osoba?id=" + self.helka); routes_comm.handle_get(h, "/api/comm/osoba")
        p = h.sent[1]["osoba"]["prilohy"]
        self.assertEqual(p["von"]["video"], {"povolene": 1, "max_mb": 50}); self.assertEqual(p["von"]["zvuk"], {"povolene": 0, "max_mb": 20})
        self.assertEqual(p["dnu"]["zvuk"]["povolene"], 0); self.assertEqual(p["dnu"]["video"]["povolene"], 1)
        h = _H(admin, "/api/comm/osoby"); routes_comm.handle_get(h, "/api/comm/osoby")
        osoby = {o["id"]: o for o in h.sent[1]["osoby"]}
        self.assertEqual(osoby[self.helka]["prilohy_von"], [])                                                  # hlavný prepínač vypnutý
        self._media(1)
        h = _H(admin, "/api/comm/osoby"); routes_comm.handle_get(h, "/api/comm/osoby")
        self.assertEqual({o["id"]: o for o in h.sent[1]["osoby"]}[self.helka]["prilohy_von"], ["obrazok", "dokument", "video"])
        h = _H({"id": T, "role": "user"}, "/api/comm/osoba?id=" + self.helka); routes_comm.handle_get(h, "/api/comm/osoba")
        self.assertEqual(h.sent[0], 403)


if __name__ == "__main__":
    unittest.main()
