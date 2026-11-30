"""Komunikácia v2 – krok 4 (16. 11. 2026, plans/plan-komunikacia-v2-krok04-2026-11-16.md): prílohy podľa typu a smeru.
Overuje: rozpoznanie typu podľa obsahu (vrátane rozporu prípony), predvolené = dnešné správanie (PDF a obrázok prejde pri zapnutom hlavnom
prepínači, video nie), zakázaný typ a veľkosť nad limit → zamietnutie s dôvodom, hlavný prepínač vypnutý → dnešné zamietnutie, interný
adresát a človek bez obmedzenia, staré číselné volanie, odovzdanie zoznamu z orchestrátorov (e-mail, preposlanie, Telegram obrázok),
smer dnu (nepovolený typ sa nepredloží AI, nič sa nemaže, zásah v štíte bez názvu súboru), akcia len správca + audit, API, chýbajúca tabuľka.
Motor (engine.run_claude), odoslanie e-mailu a Telegram upozornenie sú NAHRADENÉ — žiadne volanie AI, žiadna sieť, žiadne správy.
Dočasná DB tests/_tmp/prilohytypy.db, súbory tests/_tmp/prilohytypy_att. PII: fiktívne adresy a chat_id.
Toky (orchestrátory, smer dnu, akcia, API) sú v tests/test_prilohy_typy_toky.py (limit 300 riadkov na súbor)."""
import json
import os
import shutil
import unittest
import zipfile

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from src.store import db   # noqa: E402
from src.ai import engine, orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.api import routes_comm   # noqa: E402
from src.modules import actions, auto_odpoved as ao, case_context, comm_firewall as fw   # noqa: E402
from src.modules import komunikacia as km, komunikacia_migracia as mig, notify, prilohy_typy as pt, stit   # noqa: E402

U, H, T = 1, 3, 5
CID = "helka@gmail.com"          # freemail → prípad = adresa
ADMIN_ACC = "ja-schranka@example.test"
ZIAK, TG_ZIAK = "ziak", 7000041
AUTO = "claude-auto"
ATT = os.path.join(helpers.TMP_DIR, "prilohytypy_att")
MB = 1024 * 1024
PDF, PNG, JPG = b"%PDF-1.4\n1 0 obj\n", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, b"\xff\xd8\xff\xe0" + b"\x00" * 16
MP4, EXE = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16, b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 16


class _H:
    """Náhrada HTTP handlera pre routes_comm.handle_get."""
    def __init__(self, user, path):
        self.user, self.path, self.sent = user, path, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype, code=200):
        self.sent = (code, json.loads(body))


def _f(name, data):
    os.makedirs(ATT, exist_ok=True)
    p = os.path.join(ATT, name)
    with open(p, "wb") as f:
        f.write(data)
    return p


class Zaklad(unittest.TestCase):
    """Spoločná príprava (bez testov) — používa ju aj tests/test_prilohy_typy_toky.py."""
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("prilohytypy")
        shutil.rmtree(ATT, ignore_errors=True)
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin', email='ja@example.test', name='Správca' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka Testová", CID, "x"))
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (T, "Test User", "tester@example.test", "x"))
        c.execute("UPDATE modules SET enabled=1")
        for uid in (U, H):
            c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (uid, "msg"))
        helpers.seed_account(c, acc_id="acc-admin", user_id=U, email=ADMIN_ACC)
        db.set_settings(c, {"notify.telegram_chat_id": "1", "cases.auto": CID}, U)
        case_context.set_party(c, U, CID, "Helka", addresses=[CID], actor="test")
        db.upsert_case(c, ZIAK, {"kind": "domain", "title": "Žiak"}, U)
        case_context.set_party(c, U, ZIAK, "Žiak", addresses=[f"tg:{TG_ZIAK}"], actor="test")
        c.commit()
        mig.run(c, U); c.commit()
        self.helka = km.osoba_by_ucet(c, H)["id"]
        km.uprav_osobu(c, self.helka, auto=1)
        self.ziak = km.osoba_by_kanal(c, "tg", TG_ZIAK)["id"]
        km.nastav_osobu(c, U, self.ziak, "test", auto=1, charakter="ziak-9"); c.commit()
        self.calls = []
        self._run, self._smtp, self._tg, self._collect = engine.run_claude, actions.smtp_client.send_mail, notify.send_telegram, actions._collect_attach_files
        engine.run_claude = self._fake_engine
        actions.smtp_client.send_mail = lambda *a, **kw: self.fail("test nesmie odosielať e-mail")
        notify.send_telegram = lambda *a, **kw: True

    def tearDown(self):
        engine.run_claude, actions.smtp_client.send_mail, notify.send_telegram, actions._collect_attach_files = self._run, self._smtp, self._tg, self._collect
        self.conn.close()
        shutil.rmtree(ATT, ignore_errors=True)

    def _fake_engine(self, prompt, settings, **kw):
        self.calls.append({"prompt": prompt, "kw": kw})
        if "Vráť IBA JSON pole" in prompt:
            return "[]"
        return json.dumps({"typ": "odpoved", "text": "Pozriem sa na to.", "podpis": "", "dotaz": "posiela podklady", "dovod": "", "podklad": "", "istota": 0.8})

    def _media(self, on=1, osoba=None):
        km.nastav_opravnenie(self.conn, U, osoba or self.helka, "test", "media_odoslanie", on); self.conn.commit()

    def _act(self, name, args, actor="chat", uid=U):
        r = v6.run_action(self.conn, uid, name, args, actor=actor)
        return helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor) if r.get("ok") else r   # O6 (30. 11. 2026)

    def _audit(self, action):
        return self.conn.execute("SELECT user_id, actor, target, detail FROM audit_log WHERE action=? ORDER BY id", (action,)).fetchall()

    def _mail_s_prilohami(self, uid, subory, from_addr=CID):
        """Mail od osoby s prílohami [(názov, obsah)] na disku → (rowid, {názov: cesta})."""
        rowid = helpers.seed_mail(self.conn, "acc-admin", uid, user_id=U, from_addr=from_addr, subject="Podklady", body="Posielam podklady.")
        eid = self.conn.execute("SELECT id FROM emails WHERE rowid=?", (rowid,)).fetchone()["id"]
        cesty = {}
        for name, data in subory:
            cesty[name] = _f(f"{uid}-{name}", data)
            self.conn.execute("INSERT INTO attachments(email_id, user_id, filename, mime_type, size_bytes, is_inline, file_path, created_at) "
                              "VALUES (?,?,?,?,?,0,?,'')", (eid, U, name, "application/octet-stream", len(data), cesty[name]))
        self.conn.commit()
        return rowid, cesty


class TPrilohyTypy(Zaklad):
    # ── D2: rozpoznanie typu podľa obsahu ──
    def test_typ_suboru(self):
        docx = os.path.join(ATT, "zmluva.docx"); os.makedirs(ATT, exist_ok=True)
        with zipfile.ZipFile(docx, "w") as z:
            z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("word/document.xml", "<w/>")
        obycajny_zip = os.path.join(ATT, "archiv.zip")
        with zipfile.ZipFile(obycajny_zip, "w") as z:
            z.writestr("a.txt", "x")
        shutil.copy(obycajny_zip, os.path.join(ATT, "falosny.docx"))
        pripady = [
            ("faktura.pdf", PDF, "dokument"), ("foto.png", PNG, "obrazok"), ("foto.jpg", JPG, "obrazok"), ("anim.gif", b"GIF89a" + b"\x00" * 8, "obrazok"),
            ("foto.webp", b"RIFF\x10\x00\x00\x00WEBPVP8 ", "obrazok"), ("klip.mp4", MP4, "video"), ("klip.mov", b"\x00\x00\x00\x14ftypqt  ", "video"),
            ("klip.webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 8, "video"), ("hlas.mp3", b"ID3\x03\x00" + b"\x00" * 8, "zvuk"), ("hlas.ogg", b"OggS\x00" + b"\x00" * 8, "zvuk"),
            ("hlas.wav", b"RIFF\x10\x00\x00\x00WAVEfmt ", "zvuk"), ("stary.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8, "dokument"),
            ("poznamka.txt", "Dobrý deň, posielam údaje.\n".encode("utf-8"), "dokument"), ("data.csv", b"a;b\n1;2\n", "dokument"), ("data.json", b'{"a": 1}', "dokument"),
            # rozpor prípony a obsahu / neznámy obsah = ostatné
            ("faktura-exe.pdf", EXE, "ostatne"), ("program.exe", EXE, "ostatne"), ("video-ako-doklad.pdf", MP4, "ostatne"), ("doklad.mp4", PDF, "ostatne"),
            ("binarne.txt", b"\x00\x01\x02\x03binarne", "ostatne"), ("bez-pripony-neznamy", b"\x7fELF\x02\x01", "ostatne"),
            # obsah bez prípony alebo s inou príponou toho istého typu = podľa obsahu
            ("sken", PDF, "dokument"), ("png-ako.jpg", PNG, "obrazok"),
        ]
        for name, data, typ in pripady:
            self.assertEqual(pt.typ_suboru(_f(name, data), name), typ, name)
        self.assertEqual(pt.typ_suboru(docx, "zmluva.docx"), "dokument")
        self.assertEqual(pt.typ_suboru(obycajny_zip, "archiv.zip"), "ostatne")
        self.assertEqual(pt.typ_suboru(os.path.join(ATT, "falosny.docx"), "falosny.docx"), "ostatne")           # zip bez obsahu kancelárskeho dokumentu
        self.assertEqual(pt.typ_suboru(os.path.join(ATT, "nie-je.pdf"), "nie-je.pdf"), "ostatne")               # súbor chýba
        self.assertEqual(pt.typ_suboru(_f("ulozene-pod-id.bin", PDF), "faktura.pdf"), "dokument")               # rozhoduje pôvodný názov, nie názov na disku
        o = pt.opis([{"path": _f("a.pdf", PDF), "filename": "a.pdf"}, {"path": os.path.join(ATT, "chyba.pdf"), "filename": "chyba.pdf"}])
        self.assertEqual(o, [{"typ": "dokument", "size_bytes": len(PDF), "filename": "a.pdf"}])

    # ── D3: predvolené = dnešné správanie ──
    def test_predvolene_ako_dnes(self):
        c = self.conn
        p = pt.povolenia(c, self.helka)
        self.assertEqual({t: v["povolene"] for t, v in p["von"].items()}, {"obrazok": 1, "dokument": 1, "video": 0, "zvuk": 0, "ostatne": 0})
        self.assertTrue(all(v["povolene"] == 1 and v["max_mb"] is None for v in p["dnu"].values()))
        self.assertTrue(all(v["max_mb"] == pt.MAX_MB_VON == 20 for v in p["von"].values()))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM osoba_prilohy").fetchone()[0], 0)                      # čítanie nič nezapisuje
        pdf, obr, video = {"typ": "dokument", "size_bytes": 300000}, {"typ": "obrazok", "size_bytes": 2 * MB}, {"typ": "video", "size_bytes": MB}
        # hlavný prepínač vypnutý (predvolené) → dnešné zamietnutie, pri čísle aj pri zozname
        for att in (2, [pdf, obr], [video]):
            r = fw.check(c, AUTO, "email", CID, attachments=att)
            self.assertFalse(r["allowed"]); self.assertIn("vypnuté posielanie príloh (karta osoby)", r["reason"])
        self.assertTrue(fw.check(c, AUTO, "email", CID)["allowed"])                                             # bez príloh ako doteraz
        self.assertTrue(fw.check(c, AUTO, "email", CID, attachments=[])["allowed"])                             # prázdny zoznam = bez príloh
        self._media(1)
        r = fw.check(c, AUTO, "email", CID, attachments=[pdf, obr])                                             # PDF a obrázok prejde ako dnes
        self.assertTrue(r["allowed"], r); self.assertEqual(r["group"], "AUTO"); self.assertTrue(r["cc_add"])
        r = fw.check(c, AUTO, "email", CID, attachments=2)                                                      # staré číselné volanie ako dnes
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "AUTO")
        r = fw.check(c, AUTO, "email", CID, attachments=[pdf, video])
        self.assertFalse(r["allowed"]); self.assertIn("osoba nemá povolené prílohy typu video (karta osoby)", r["reason"]); self.assertIn(CID, r["reason"])
        self.assertFalse(fw.check(c, "claude", "email", CID, attachments=[video])["allowed"])                    # centrála = tiež AI
        r = fw.check(c, AUTO, "email", CID, attachments=[{"typ": "dokument", "size_bytes": 21 * MB}])
        self.assertFalse(r["allowed"]); self.assertIn("príloha je väčšia než povolených 20 MB", r["reason"])
        self.assertTrue(fw.check(c, AUTO, "email", CID, attachments=[{"typ": "dokument", "size_bytes": 20 * MB}])["allowed"])
        for zle in ([{"typ": "nieco"}], ["retazec"], [{"size_bytes": 5}]):                                      # nečitateľná položka = ostatné → zamietnuté
            self.assertIn("ostatné", fw.check(c, AUTO, "email", CID, attachments=zle)["reason"])
        self.assertIn("veľkosť prílohy sa nedá zistiť", fw.check(c, AUTO, "email", CID, attachments=[{"typ": "dokument"}])["reason"])
        r = fw.check(c, "chat", "email", CID, attachments=[video])                                              # človek v aplikácii sa neobmedzuje
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "ADMIN")

    def test_interny_a_neznamy_adresat(self):
        c = self.conn
        sprava = km.osoba_by_ucet(c, U)
        km.pridaj_kanal(c, sprava["id"], "email", ADMIN_ACC); c.commit()
        self.assertEqual(km.opravnenia(c, sprava)["media_odoslanie"], 0)
        velke_video = [{"typ": "video", "size_bytes": 90 * MB}, {"typ": "ostatne", "size_bytes": 1}]
        self.assertEqual(fw.check(c, "claude", "email", ADMIN_ACC, attachments=velke_video)["group"], "INTERNE")  # interný adresát bez obmedzenia
        self.assertEqual(fw.check(c, "claude", "email", ADMIN_ACC, attachments=3)["group"], "INTERNE")
        a = fw.check(c, "claude", "email", "cudzi@example.test", attachments=1)                                 # adresát bez osoby: zoznam = to isté ako číslo
        b = fw.check(c, "claude", "email", "cudzi@example.test", attachments=velke_video)
        self.assertEqual((a["allowed"], a["reason"]), (b["allowed"], b["reason"])); self.assertIn("žiadnej povolenej skupine", a["reason"])

    def test_nastavenie_typu_a_velkosti(self):
        c = self.conn
        self._media(1)
        video = [{"typ": "video", "size_bytes": 5 * MB}]
        self.assertFalse(fw.check(c, AUTO, "email", CID, attachments=video)["allowed"])
        r = pt.nastav(c, U, self.helka, "video", "von", 1, None, "test"); c.commit()
        self.assertEqual((r["povolene"], r["max_mb"], r["zmenene"]), (1, 20, True))
        self.assertTrue(fw.check(c, AUTO, "email", CID, attachments=video)["allowed"])                          # účastník školenia: video áno
        pt.nastav(c, U, self.helka, "video", "von", 1, 2, "test"); c.commit()
        self.assertIn("väčšia než povolených 2 MB", fw.check(c, AUTO, "email", CID, attachments=video)["reason"])
        pt.nastav(c, U, self.helka, "video", "von", 1, 0, "test"); c.commit()                                   # 0 = späť na predvolenú veľkosť
        self.assertEqual(pt.povolenia(c, self.helka)["von"]["video"], {"povolene": 1, "max_mb": 20})
        pt.nastav(c, U, self.helka, "obrazok", "von", 0, None, "test"); c.commit()                              # Damius naopak: obrázky nie
        self.assertIn("typu obrázok", fw.check(c, AUTO, "email", CID, attachments=[{"typ": "obrazok", "size_bytes": 10}])["reason"])
        self.assertEqual(pt.povolenia(c, self.ziak)["von"]["obrazok"]["povolene"], 1)                           # iná osoba bez zmeny
        self.assertEqual(pt.povolene_typy(c, self.helka, "von"), ["dokument", "video"])
        for zle in (("film", "von", 1, None), ("video", "hore", 1, None), ("video", "von", "možno", None), ("video", "von", 1, 500),
                    ("video", "von", 1, "veľa"), ("video", "dnu", 1, 5)):
            with self.assertRaises(ValueError):
                pt.nastav(c, U, self.helka, *zle, "test")
        with self.assertRaises(ValueError):
            pt.nastav(c, U, "neexistuje", "video", "von", 1, None, "test")

    def test_chybajuca_tabulka(self):
        """Kód z disku nad DB spred reštartu služby (tabuľka ešte nevznikla): platia predvolené, poistka nespadne, zápis hlási jasnú chybu."""
        c = self.conn
        c.execute("DROP TABLE osoba_prilohy"); c.commit()
        self._media(1)
        self.assertEqual(pt.povolenia(c, self.helka), pt.predvolene())
        self.assertTrue(fw.check(c, AUTO, "email", CID, attachments=[{"typ": "dokument", "size_bytes": 10}])["allowed"])
        self.assertIn("typu video", fw.check(c, AUTO, "email", CID, attachments=[{"typ": "video", "size_bytes": 10}])["reason"])
        with self.assertRaises(ValueError):
            pt.nastav(c, U, self.helka, "video", "von", 1, None, "test")
        from src.store import db_schema_komunikacia
        db_schema_komunikacia.ensure(c)                                                                         # štart služby tabuľku vytvorí (idempotentne)
        db_schema_komunikacia.ensure(c)
        self.assertTrue(pt.nastav(c, U, self.helka, "video", "von", 1, None, "test")["zmenene"])


if __name__ == "__main__":
    unittest.main()
