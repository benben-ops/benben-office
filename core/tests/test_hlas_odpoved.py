"""Krok K3 (19. 11. 2026, plans/plan-komunikacia-K3-hlas-implementacia-v1-2026-11-19.md) – src/modules/hlas_odpoved.py:
hlasová správa osoby → odpoveď textom AJ hlasom (ak má osoba povolený zvuk smerom von).
Nástroj na výrobu hlasu je NAPODOBENÝ (subprocess.run v module je nahradený – žiadny skutočný proces, žiadny zvuk), AI motor, SMTP, Telegram
aj upozornenia sú nahradené (príprava z tests/test_auto_sluzba.py a tests/tg_kanal_pomoc.py) – žiadna sieť, žiadna správa nikomu.
Overuje: formu vstupu pri príjme, rozhodnutie (hlas + povolený zvuk áno; nepovolený nie; text nie), text na prečítanie a jeho skrátenie,
výrobu (chýbajúce nastavenie, zlyhanie, časový strop), cestu služby (poradie text → hlas, zlyhanie hlasu text neblokuje, záznam, limit),
cestu centrály (príznak vo výsledku akcie + akcia hlas_odpoved), e-mail s prílohou, výsledok prieskumu a zhodu kanálov."""
import json
import os
import shutil
import subprocess
import sys
import time
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers, test_auto_odpoved as tao, test_auto_sluzba as tas, tg_kanal_pomoc as tkp   # noqa: E402
from src.store import db   # noqa: E402
from src.ai import orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.modules import auto_odpoved as ao, auto_rezim, auto_sluzba, case_auto, case_context, hlas_odpoved as ho   # noqa: E402
from src.modules import komunikacia as km, messages, messages_tg, prilohy_typy, tg_kanal, tg_kanal_von   # noqa: E402

U, H, CID, AUTO, CL = tas.U, tas.H, tas.CID, tas.AUTO, "claude"
TG_HELKA = 7000044
OGG = b"OggS" + b"\0" * 200
TMP = os.path.join(helpers.TMP_DIR, "hlas")
PRIECINOK = os.path.relpath(os.path.join(TMP, "hlas_von"), db.BASE_DIR)
PREPIS = ho.ZNACKA_PREPISU + "\nKedy bude uzávierka?"


class Nastroj:
    """Napodobenina nástroja hlas_z_textu.py: zapíše malý súbor s hlavičkou Ogg a vráti JSON; vie zlyhať alebo prekročiť čas."""

    def __init__(self):
        self.volania, self.chyba = [], None

    def __call__(self, cmd, **kw):
        self.volania.append({"cmd": list(cmd), "text": kw.get("input"), "kw": kw})
        if self.chyba == "cas":
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        if self.chyba:
            return subprocess.CompletedProcess(cmd, 2, "", "CHYBA: " + self.chyba + "\n")
        cesta = cmd[cmd.index("--von") + 1]
        with open(cesta, "wb") as f:
            f.write(OGG)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"subor": cesta, "sekundy": 5.7, "kodek": "opus", "kanaly": 1}) + "\n", "")


class Priprava:
    """Spoločné: priečinok hlasu v tests/_tmp, nastavenia nástroja (vymyslené súbory) a napodobenina nástroja."""

    def hlas_setup(self):
        shutil.rmtree(TMP, ignore_errors=True)
        os.makedirs(TMP, mode=0o700)
        self.nastroj_subor = os.path.join(TMP, "hlas_z_textu.py")
        with open(self.nastroj_subor, "w", encoding="utf-8") as f:
            f.write("# napodobenina – nikdy sa nespúšťa\n")
        self.nastroj = Nastroj()
        self._hlas_p = [mock.patch.object(ho, "PRIECINOK", PRIECINOK), mock.patch.object(messages_tg, "MEDIA_DIRS", (PRIECINOK,)),
                        mock.patch.object(ho.subprocess, "run", self.nastroj),
                        mock.patch.dict(db.APP_DEFAULTS, {ho.KEY_NASTROJ: self.nastroj_subor, ho.KEY_PYTHON: sys.executable})]
        for p in self._hlas_p:
            p.start()

    def hlas_teardown(self):
        for p in reversed(self._hlas_p):
            p.stop()
        shutil.rmtree(TMP, ignore_errors=True)

    def hlas_audit(self):
        return [(r["action"], r["actor"], r["detail"]) for r in self.conn.execute(
            "SELECT action, actor, detail FROM audit_log WHERE action LIKE 'hlas_%' ORDER BY id")]

    def subory(self):
        d = os.path.join(TMP, "hlas_von")
        return sorted(os.listdir(d)) if os.path.isdir(d) else []


class Zaklad(Priprava, tas.Zaklad):
    """Osoba Helka (prípad = jej e-mail) má navyše Telegram kontakt, zapnuté posielanie príloh a typ Zvuk smerom von; kanál osobného bota beží."""
    _draft = tao.TAutoOdpoved._draft

    def setUp(self):
        tas.Zaklad.setUp(self)
        self.hlas_setup()
        c = self.conn
        case_context.set_party(c, U, CID, "Helka", addresses=[CID, f"tg:{TG_HELKA}"], actor="test")
        km.pridaj_kanal(c, self.helka, "tg", TG_HELKA)
        km.nastav_opravnenie(c, U, self.helka, "test", "media_odoslanie", 1)
        db.set_settings(c, {"tg_kanal.enabled": "1"}, U)
        self.zvuk(1)
        self.tid = messages.create_thread(c, H, [U], "Test"); c.commit()
        self.n_tg = 800

    def tearDown(self):
        self.hlas_teardown()
        tas.Zaklad.tearDown(self)

    def zvuk(self, on):
        prilohy_typy.nastav(self.conn, U, self.helka, "zvuk", "von", on, None, "test"); self.conn.commit()

    def tg_dnu(self, text=PREPIS, forma=ho.FORMA_HLAS):
        self.n_tg += 1
        messages_tg.record_in(self.conn, U, TG_HELKA, self.n_tg, text, sender_name="Helka", forma=forma); self.conn.commit()

    def mail_so_zvukom(self, n, telo="Posielam hlasovku."):
        rowid = self._mail(n, telo)
        self.conn.execute("INSERT INTO attachments(email_id, user_id, filename, mime_type, size_bytes, is_inline, file_path, created_at) VALUES (?,?,?,?,?,0,?,'')",
                          (f"<test-acc-admin-{n}@example.test>", U, "nahravka.m4a", "audio/mp4", 2048, "data/attachments/1/x/nahravka.m4a"))
        self.conn.commit()
        return rowid

    def znamenie_auto(self):
        with mock.patch.object(case_auto, "PREDPRIPRAVA", True), mock.patch.object(case_auto, "_predpriprav", lambda *a: None):
            case_auto.mark_pending(self.conn, CID, U)

    def fronta(self):
        return [dict(r) for r in self.conn.execute("SELECT id, text, media_path, media_typ FROM tg_outbox ORDER BY id")]

    def akcia(self, args, actor=AUTO):
        r = v6.run_action(self.conn, U, "hlas_odpoved", dict(args), actor=actor)
        self.conn.commit()
        return orch.confirm_action(U, r["proposal"]["token"], actor=actor) if r.get("ok") else r


# ── forma vstupu a rozhodnutie ───────────────────────────────────────────────
class TRozhodnutie(Zaklad):
    def test_hlas_dnu_a_povoleny_zvuk_ano(self):
        self.tg_dnu()
        r = ho.rozhodni(self.conn, U, CID)
        self.assertEqual((r["treba"], r["kanal"], r["osoba_id"]), (True, "tg", self.helka), r)
        self.assertTrue(r["vstup"].startswith("msg:")); self.assertFalse(r["text_odisiel"])

    def test_hlas_dnu_a_nepovoleny_zvuk_nie(self):
        self.tg_dnu()
        self.zvuk(0)
        r = ho.rozhodni(self.conn, U, CID)
        self.assertFalse(r["treba"]); self.assertIn("Zvuk v smere von", r["dovod"])
        self.zvuk(1)
        km.nastav_opravnenie(self.conn, U, self.helka, "test", "media_odoslanie", 0); self.conn.commit()   # hlavný prepínač príloh je nadradený
        r = ho.rozhodni(self.conn, U, CID)
        self.assertFalse(r["treba"]); self.assertIn("vypnuté posielanie príloh", r["dovod"])

    def test_text_dnu_nie(self):
        self.tg_dnu("Kedy bude uzávierka?", ho.FORMA_TEXT)
        r = ho.rozhodni(self.conn, U, CID)
        self.assertEqual((r["treba"], r["dovod"]), (False, "posledná správa osoby nebola hlasová"))
        self.tg_dnu()                                       # hlasová …
        self.assertTrue(ho.rozhodni(self.conn, U, CID)["treba"])
        self.tg_dnu("ešte doplním písomne", ho.FORMA_TEXT)  # … a po nej písaná: rozhoduje POSLEDNÁ správa
        self.assertFalse(ho.rozhodni(self.conn, U, CID)["treba"])
        self.tg_dnu(ho.ZNACKA_PREPISU + " napísané rukou", ho.FORMA_TEXT)   # označenie v texte nerozhoduje, keď je uložená forma
        self.assertFalse(ho.rozhodni(self.conn, U, CID)["treba"])

    def test_stary_zaznam_bez_formy_sa_posudi_podla_oznacenia_prepisu(self):
        self.tg_dnu(PREPIS, None)                           # správa spred K3 (alebo z mosta): v údajoch správy forma nie je
        meta = json.loads(self.conn.execute("SELECT meta FROM msg_messages WHERE direction='in' ORDER BY id DESC LIMIT 1").fetchone()["meta"])
        self.assertNotIn("forma", meta)
        self.assertTrue(ho.rozhodni(self.conn, U, CID)["treba"])
        self.tg_dnu("Obyčajná správa", None)
        self.assertFalse(ho.rozhodni(self.conn, U, CID)["treba"])

    def test_forma_telegram_a_zhoda_oznacenia(self):
        self.assertEqual(ho.forma_telegram({"voice": {"file_id": "x"}}), "hlas")
        self.assertEqual(ho.forma_telegram({"audio": {"file_id": "x"}}), "hlas")                         # zvukový súbor bez textu
        self.assertEqual(ho.forma_telegram({"audio": {"file_id": "x"}, "caption": "pesnička"}), "priloha")
        self.assertEqual(ho.forma_telegram({"photo": [{"file_id": "x"}], "caption": "pozri"}), "priloha")
        self.assertEqual(ho.forma_telegram({"text": "ahoj"}), "text")
        with open(os.path.join(db.BASE_DIR, "src", "modules", "tg_kanal_prijem.py"), encoding="utf-8") as f:
            self.assertIn(ho.ZNACKA_PREPISU, f.read())       # označenie prepisu pri príjme = to, podľa ktorého sa posudzujú staré záznamy

    def test_email_so_zvukovou_prilohou_bez_textu(self):
        rowid = self.mail_so_zvukom(401)
        r = ho.rozhodni(self.conn, U, CID)
        self.assertEqual((r["treba"], r["kanal"], r["ref"], r["vstup"]), (True, "email", str(rowid), f"mail:{rowid}"), r)
        time.sleep(1.05)
        self.mail_so_zvukom(402, "Dobrý deň, v prílohe posielam nahrávku z porady, prosím o jej prepis a o zoznam úloh, ktoré z nej vyplývajú. Ďakujem.")
        self.assertFalse(ho.rozhodni(self.conn, U, CID)["treba"])           # zvuk ako príloha k písanému textu nie je hlasová správa
        time.sleep(1.05)
        self._mail(403, "Krátko.")
        self.assertFalse(ho.rozhodni(self.conn, U, CID)["treba"])           # bez zvukovej prílohy

    def test_zhoda_kanalov(self):
        """Tá istá osoba, hlasová správa cez Telegram aj e-mail → rovnaké rozhodnutie; chat hlasový vstup nemá; bez povoleného zvuku nikde."""
        for povoleny in (1, 0):
            self.zvuk(povoleny)
            vysledky = {}
            self.tg_dnu()
            vysledky["tg"] = ho.rozhodni(self.conn, U, CID)
            time.sleep(1.05)
            self.mail_so_zvukom(410 + povoleny)
            vysledky["email"] = ho.rozhodni(self.conn, U, CID)
            self.assertEqual((vysledky["tg"]["kanal"], vysledky["email"]["kanal"]), ("tg", "email"))
            self.assertEqual({v["treba"] for v in vysledky.values()}, {bool(povoleny)}, vysledky)
            self.assertEqual(len({v["dovod"] for v in vysledky.values()}), 1)                              # aj dôvod je rovnaký
            time.sleep(1.05)
        messages.send(self.conn, H, self.tid, "Kedy bude uzávierka?"); self.conn.commit()
        self.zvuk(1)
        r = ho.rozhodni(self.conn, U, CID)
        self.assertEqual((r["kanal"], r["treba"]), ("chat", False))


class TPrijem(Priprava, tkp.Zaklad):
    """Príjem kanálom osobného bota ukladá formu vstupu; hlas odíde po texte ako hlasová správa (sendVoice)."""
    DB = "hlas_kanal"

    def setUp(self):
        tkp.Zaklad.setUp(self)
        self.hlas_setup()
        km.nastav_osobu(self.conn, U, self.osoba, "test", auto=1)
        for kluc in ("odoslanie", "media_odoslanie"):
            km.nastav_opravnenie(self.conn, U, self.osoba, "test", kluc, 1)
        prilohy_typy.nastav(self.conn, U, self.osoba, "zvuk", "von", 1, None, "test")
        self.conn.commit()

    def tearDown(self):
        self.hlas_teardown()
        tkp.Zaklad.tearDown(self)

    def test_forma_pri_prijme_a_poradie_text_potom_hlas(self):
        self.zapni()
        self.tg.files = {"hlas": OGG}
        self.tg.updates = [tkp.sprava(1, 61, "píšem text"), tkp.sprava(2, 62, voice={"file_id": "hlas", "file_size": len(OGG)})]
        tg_kanal.cyklus(self.conn)
        dnu = self.spravy("in")
        self.assertEqual([json.loads(m["meta"])["forma"] for m in dnu], ["text", "hlas"])
        self.assertIn(ho.ZNACKA_PREPISU, dnu[1]["body"])
        self.assertTrue(ho.rozhodni(self.conn, U, tkp.CID)["treba"])
        self.assertEqual(self.nastroj.volania, [])                                    # samotné rozhodnutie nič nevyrába
        messages_tg.send(self.conn, U, tkp.CID, "Uzávierka bude v piatok.", actor=AUTO); self.conn.commit()   # textová odpoveď (odoslaná cesta)
        r = ho.po_texte(U, tkp.CID, "Uzávierka bude v piatok.", AUTO, over_text=True)
        self.assertEqual((r["stav"], r["kanal"], r["sekundy"]), ("odoslany", "tg", 5.7), r)
        tg_kanal._token = tkp.TOKEN; tg_kanal._state["stav"] = "bezi"
        self.assertEqual(tg_kanal_von.krok(self.conn, tkp.TOKEN), 2)
        odoslania = [(m, p) for m, p in self.tg.calls if m.startswith("send")]
        self.assertEqual([m for m, _ in odoslania], ["sendMessage", "sendVoice"])     # najprv text, potom hlasová správa
        self.assertEqual(odoslania[0][1]["text"], "Uzávierka bude v piatok.")
        self.assertIn(OGG, odoslania[1][1]["_telo"]); self.assertIn(ho.POPIS_TG.encode(), odoslania[1][1]["_telo"])
        self.assertEqual(self.audit("comm_deny"), [])                                 # poistka pri doručení zvuk povolila
        self.assertEqual([a["actor"] for a in self.audit("tg_send_hlas")], [AUTO])
        self.assertEqual(case_auto.count_today(self.conn, tkp.CID, U), 1)             # hlas sa do limitu odpovedí nepočíta druhýkrát

    def test_nepovoleny_zvuk_zastavi_poistka_aj_pri_doruceni(self):
        self.zapni()
        self.tg.files = {"hlas": OGG}
        self.tg.updates = [tkp.sprava(1, 63, voice={"file_id": "hlas", "file_size": len(OGG)})]
        tg_kanal.cyklus(self.conn)
        messages_tg.send(self.conn, U, tkp.CID, "Text.", actor=AUTO); self.conn.commit()
        self.assertEqual(ho.po_texte(U, tkp.CID, "Text.", AUTO)["stav"], "odoslany")   # zaradené vo fronte
        prilohy_typy.nastav(self.conn, U, self.osoba, "zvuk", "von", 0, None, "test"); self.conn.commit()   # správca zvuk medzitým vypol
        tg_kanal._token = tkp.TOKEN; tg_kanal._state["stav"] = "bezi"
        self.assertEqual(tg_kanal_von.krok(self.conn, tkp.TOKEN), 1)                  # text áno, hlas nie
        self.assertEqual([m for m, _ in self.tg.calls if m.startswith("send")], ["sendMessage"])
        self.assertEqual(len(self.audit("comm_deny")), 1)


# ── text na prečítanie a výroba ──────────────────────────────────────────────
class TTextAVyroba(Zaklad):
    def test_text_bez_podpisu_odkazov_tabuliek_a_znaciek(self):
        surovy = ("Ahoj **Helka**, uzávierka bude v piatok 🙂\n\n| stĺpec | hodnota |\n|---|---|\n| a | 1 |\n- prvý bod\n2. druhý bod\n"
                  "Podrobnosti: https://example.org/dlhy/odkaz a [návod](https://example.org/navod).\nhttps://example.org/len-odkaz\n\n"
                  + ao.RIADOK_ASISTENT + "\n\nS pozdravom\nBoňo")
        t, skratene = ho.text_na_citanie(surovy)
        self.assertFalse(skratene)
        self.assertEqual(t, "Ahoj Helka, uzávierka bude v piatok. prvý bod. druhý bod. Podrobnosti: a návod.")
        for zle in ("http", "|", "*", "🙂", "Boňo", "asistent", "stĺpec"):
            self.assertNotIn(zle, t)

    def test_skratenie_na_cele_vety(self):
        vety = [f"Toto je veta číslo {i}, ktorá niečo hovorí." for i in range(1, 80)]
        t, skratene = ho.text_na_citanie(" ".join(vety))
        self.assertTrue(skratene); self.assertLessEqual(len(t), ho.MAX_ZNAKOV); self.assertTrue(t.endswith(" " + ho.ZAVER))
        telo = t[:-len(ho.ZAVER) - 1]
        self.assertTrue(telo.endswith("hovorí."))                                     # končí celou vetou, nie v strede
        self.assertEqual(telo, " ".join(vety[:telo.count("veta číslo")]))             # úvodné vety bez zmeny
        t, skratene = ho.text_na_citanie("slovo " * 1000)                              # jedna veta dlhšia než hranica: rez na hranici slova
        self.assertTrue(skratene); self.assertLessEqual(len(t), ho.MAX_ZNAKOV); self.assertIn("slovo… " + ho.ZAVER, t)
        self.assertEqual(ho.text_na_citanie("Krátka odpoveď."), ("Krátka odpoveď.", False))

    def test_vyroba_vola_nastroj_s_cistym_textom(self):
        v = ho.vyrob(self.conn, "Uzávierka **bude** v piatok.\n\n" + ao.RIADOK_ASISTENT + "\n\nBoňo")
        self.assertTrue(v["ok"], v)
        self.assertEqual((v["sekundy"], v["skratene"], v["velkost"], self.subory()), (5.7, False, len(OGG), [v["nazov"]]))
        self.assertEqual(ho.subor(v["nazov"]), v["subor"]); self.assertIsNone(ho.subor("../" + v["nazov"])); self.assertIsNone(ho.subor("iny.ogg"))
        volanie = self.nastroj.volania[0]
        self.assertEqual(volanie["cmd"][:3], [sys.executable, self.nastroj_subor, "-"])                # interpreter z nastavení, bez -I / -s
        self.assertEqual(volanie["cmd"][3:], ["--von", v["subor"], "--json"])
        self.assertEqual(volanie["text"], "Uzávierka bude v piatok.")                                  # text ide štandardným vstupom, bez podpisu
        self.assertEqual(volanie["kw"]["timeout"], ho.STROP_S); self.assertNotIn("PYTHONNOUSERSITE", volanie["kw"]["env"])

    def test_chybajuce_nastavenie_zlyhanie_a_casovy_strop(self):
        with mock.patch.dict(db.APP_DEFAULTS, {ho.KEY_NASTROJ: ""}):
            v = ho.vyrob(self.conn, "Text.")
            self.assertEqual((v["ok"], self.nastroj.volania), (False, [])); self.assertIn("nie je nastavená", v["dovod"])
            self.assertFalse(ho.stav_pre_kartu(self.conn)["nastaveny"])
        with mock.patch.dict(db.APP_DEFAULTS, {ho.KEY_PYTHON: "/neexistuje/python3"}):
            self.assertIn("interpreter nástroja neexistuje", ho.vyrob(self.conn, "Text.")["dovod"])
        self.assertTrue(ho.stav_pre_kartu(self.conn)["nastaveny"])
        self.nastroj.chyba = "text je dlhší než 2000 znakov"
        v = ho.vyrob(self.conn, "Text.")
        self.assertFalse(v["ok"]); self.assertIn("kódom 2: CHYBA: text je dlhší", v["dovod"])
        self.nastroj.chyba = "cas"
        self.assertIn(f"neodpovedal do {ho.STROP_S} s", ho.vyrob(self.conn, "Text.")["dovod"])
        self.nastroj.chyba = None
        self.assertIn("neostal text", ho.vyrob(self.conn, "https://example.org/x 🙂")["dovod"])
        with mock.patch.object(ho.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "{}", "")):   # nástroj tvrdí úspech, súbor nie je
            self.assertIn("nevyrobil platný zvukový súbor", ho.vyrob(self.conn, "Text.")["dovod"])
        self.assertEqual(self.subory(), [])                                            # po neúspechu neostáva žiadny súbor

    def test_stare_subory_sa_mazu(self):
        v = ho.vyrob(self.conn, "Prvá.")
        stary = time.time() - (ho.DNI + 1) * 86400
        os.utime(v["subor"], (stary, stary))
        v2 = ho.vyrob(self.conn, "Druhá.")
        self.assertEqual(self.subory(), [v2["nazov"]])


# ── služba odosiela sama ─────────────────────────────────────────────────────
class TSluzba(Zaklad):
    def test_telegram_text_potom_hlas_zaznam_a_limit(self):
        self.tg_dnu(); self.znamenie_auto()
        self.outputs = [tao._j("odpoved", "Uzávierka bude v piatok.")]
        r = auto_sluzba.spracuj(CID, U)
        self.assertEqual((r["vysledok"], r["typ"], r["kanal"], r["hlas"], r["dnes"]), ("odoslane", "odpoved", "tg", "odoslany", 1), r)
        f = self.fronta()
        self.assertEqual(len(f), 2)
        self.assertEqual((f[0]["text"], f[0]["media_path"]), ("Uzávierka bude v piatok.", None))        # 1. text
        self.assertEqual((f[1]["text"], f[1]["media_typ"]), (ho.POPIS_TG, "zvuk"))                      # 2. hlasová správa
        self.assertTrue(f[1]["media_path"].endswith(".ogg")); self.assertEqual(os.path.basename(f[1]["media_path"]), self.subory()[0])
        self.assertEqual(self.nastroj.volania[0]["text"], "Uzávierka bude v piatok.")
        a = self.hlas_audit()
        self.assertEqual([(x[0], x[1]) for x in a], [(ho.AUDIT_ODOSLANY, "sluzba-auto")])
        for cast in ("kanal=tg ", "sekundy=5.7 ", "skratene=0 ", f"ref=tgout:{f[1]['id']} ", "vstup=msg:", "navrh="):
            self.assertIn(cast, a[0][2])
        self.assertEqual(case_auto.count_effective(self.conn, CID, U), 1)                               # jedna odpoveď = jedno počítanie
        self.assertEqual(len(self.suhrny), 1); self.assertIn("🔊 Osobe odišla aj hlasová správa (5.7 s)", self.suhrny[0][0])
        self.assertEqual(self.sent, [])                                                                 # žiadny e-mail

    def test_zlyhanie_nastroja_text_neblokuje(self):
        self.nastroj.chyba = "piper zlyhal"
        self.tg_dnu(); self.znamenie_auto()
        r = auto_sluzba.spracuj(CID, U)
        self.assertEqual((r["vysledok"], r["hlas"]), ("odoslane", "nevyrobeny"), r)
        self.assertEqual([x["text"] for x in self.fronta()], ["Uzávierka bude v piatok."])              # text odišiel, hlas nie
        a = self.hlas_audit()
        self.assertEqual(a[0][0], ho.AUDIT_NEVYROBENY); self.assertIn("dovod=nástroj skončil s kódom 2: CHYBA: piper zlyhal", a[0][2])
        self.assertIn("🔇", self.suhrny[0][0]); self.assertIn("text áno", self.suhrny[0][0])
        self.assertEqual(self.znamenie(), (False, False))                                               # odpoveď je vybavená ako bez hlasu

    def test_chybajuce_nastavenie_a_vypnuty_kanal(self):
        self.tg_dnu(); self.znamenie_auto()
        with mock.patch.dict(db.APP_DEFAULTS, {ho.KEY_NASTROJ: "", ho.KEY_PYTHON: ""}):                 # produkt: nástroj nie je nastavený
            r = auto_sluzba.spracuj(CID, U)
        self.assertEqual((r["vysledok"], r["hlas"], len(self.fronta()), self.nastroj.volania), ("odoslane", "nevyrobeny", 1, []))
        self.assertIn("nie je nastavená", self.hlas_audit()[0][2])
        db.set_settings(self.conn, {"tg_kanal.enabled": "0"}, U)                                        # hlas vie doručiť len kanál osobného bota
        self.tg_dnu(); self.znamenie_auto()
        r = auto_sluzba.spracuj(CID, U)
        self.assertEqual((r["vysledok"], r["hlas"], len(self.fronta())), ("odoslane", "neodoslany", 2))
        self.assertEqual(self.hlas_audit()[-1][0], ho.AUDIT_NEODOSLANY); self.assertIn("kanál osobného bota je vypnutý", self.hlas_audit()[-1][2])
        self.assertEqual(self.subory(), [])                                                             # neodoslaný súbor sa zmaže

    def test_text_dnu_a_nepovoleny_zvuk_bez_hlasu_a_bez_zaznamu(self):
        self.tg_dnu("Kedy bude uzávierka?", ho.FORMA_TEXT); self.znamenie_auto()
        r = auto_sluzba.spracuj(CID, U)
        self.assertEqual(r["vysledok"], "odoslane"); self.assertNotIn("hlas", r)
        self.zvuk(0)
        self.tg_dnu(); self.znamenie_auto()
        r = auto_sluzba.spracuj(CID, U)
        self.assertEqual(r["vysledok"], "odoslane"); self.assertNotIn("hlas", r)
        self.assertEqual((len(self.fronta()), self.nastroj.volania, self.hlas_audit()), (2, [], []))
        self.assertNotIn("🔊", self.suhrny[-1][0]); self.assertNotIn("🔇", self.suhrny[-1][0])

    def test_pevne_potvrdenie_ide_aj_hlasom_a_text_ai_nie(self):
        self.tg_dnu(); self.znamenie_auto()
        self.outputs = [tao._j("eskalacia", tas.AI_TEXT, dovod="treba rozhodnutie")]
        r = auto_sluzba.spracuj(CID, U)
        self.assertEqual((r["vysledok"], r["typ"], r["hlas"]), ("odoslane", "eskalacia", "odoslany"), r)
        self.assertEqual(self.fronta()[0]["text"], ao.PEVNE["odovzdane"])
        self.assertEqual(self.nastroj.volania[0]["text"], ao.PEVNE["odovzdane"])                        # číta sa to, čo odišlo – nie text AI
        self.assertNotIn(tas.AI_TEXT, json.dumps(self.nastroj.volania[0]["cmd"]))

    def test_zamietnuty_text_hlas_nevyraba(self):
        self.tg_dnu(); self.znamenie_auto()
        km.nastav_opravnenie(self.conn, U, self.helka, "test", "odoslanie", 0); self.conn.commit()
        r = auto_sluzba.spracuj(CID, U)
        self.assertNotEqual(r["vysledok"], "odoslane")
        self.assertEqual((self.fronta(), self.nastroj.volania, self.hlas_audit()), ([], [], []))        # bez textu nikdy hlas

    def test_email_hlas_ako_priloha_nadvazujucej_odpovede(self):
        rowid = self.mail_so_zvukom(420); self.znamenie_auto()
        self.outputs = [tao._j("odpoved", "Nahrávku som dostal, ozvem sa.", podpis="Boňo")]
        r = auto_sluzba.spracuj(CID, U)
        self.assertEqual((r["vysledok"], r["kanal"], r["hlas"]), ("odoslane", "email", "odoslany"), r)
        self.assertEqual(len(self.sent), 2)
        self.assertFalse(self.sent[0]["kw"].get("attachments")); self.assertIn("Nahrávku som dostal", self.sent[0]["body"])   # 1. text bez prílohy
        pril = self.sent[1]["kw"]["attachments"]
        self.assertEqual([(p["filename"], p["mime_type"], os.path.basename(p["path"])) for p in pril], [(ho.NAZOV_PRILOHY, "audio/ogg", self.subory()[0])])
        self.assertTrue(self.sent[1]["body"].startswith(ho.TEXT_EMAIL)); self.assertEqual(self.sent[1]["to"], CID)
        self.assertEqual(self.nastroj.volania[0]["text"], "Nahrávku som dostal, ozvem sa.")             # bez riadku asistenta a podpisu
        self.assertIn("kanal=email ", self.hlas_audit()[0][2]); self.assertIn(f"vstup=mail:{rowid} ", self.hlas_audit()[0][2])
        self.assertEqual(case_auto.count_effective(self.conn, CID, U), 1)
        self.zvuk(0)                                                                                    # bez povoleného zvuku poistka prílohu nepustí
        ok, err = orch._validate_write_args("send_reply", {"rowid": rowid, "body": "x", "attach": [{"hlas": self.subory()[0]}]}, self.conn, U, actor=AUTO)
        self.assertFalse(ok); self.assertIn("zvuk", err)
        ok, err = orch._validate_write_args("send_reply", {"rowid": rowid, "body": "x", "attach": [{"hlas": "nie-je.ogg"}]}, self.conn, U, actor=AUTO)
        self.assertFalse(ok); self.assertIn("hlasový súbor neexistuje", err)


# ── odosiela centrála cez akcie ──────────────────────────────────────────────
class TCentrala(Zaklad):
    def setUp(self):
        super().setUp()
        self.rezim(auto_rezim.CENTRALA)

    def test_auto_send_nesie_priznak_a_akcia_posle_hlas(self):
        self.tg_dnu()
        d = self._draft()
        r = self.akcia({"navrh": d["token_navrhu"]})                                                    # pred odoslaním textu sa hlas poslať nedá
        self.assertFalse(r["ok"]); self.assertIn("ešte neodišiel", r["error"])
        res = self._send(d["token_navrhu"])
        self.assertTrue(res["ok"], res)
        h = res["result"]["hlas"]
        self.assertEqual((h["treba"], h["akcia"], h["args"]["navrh"]), (True, "hlas_odpoved", d["token_navrhu"]), h)
        self.assertEqual((len(self.fronta()), self.nastroj.volania), (1, []))                           # auto_send centrály hlas sám neposiela
        r = v6.run_action(self.conn, U, "hlas_odpoved", {"navrh": d["token_navrhu"], "text": "iný text"}, actor=AUTO)
        self.assertFalse(r["ok"]); self.assertIn("nesmie meniť text", r["error"])
        r = v6.run_action(self.conn, U, "hlas_odpoved", {"navrh": d["token_navrhu"]}, actor="chat")
        self.assertFalse(r["ok"]); self.assertIn("len pre centrálu", r["error"])
        r = self.akcia({"navrh": d["token_navrhu"]})
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["result"]["stav"], r["result"]["kanal"], r["result"]["sekundy"]), ("odoslany", "tg", 5.7))
        f = self.fronta()
        self.assertEqual([x["text"] for x in f], ["Uzávierka bude v piatok.", ho.POPIS_TG]); self.assertEqual(f[1]["media_typ"], "zvuk")
        self.assertEqual([(x[0], x[1]) for x in self.hlas_audit()], [(ho.AUDIT_ODOSLANY, AUTO)])
        stages = [a["detail"].split(" ")[0] for a in self._audit("comm_allow") if "akcia=tg_send" in a["detail"]]
        self.assertEqual(stages.count("stage=navrh"), 2); self.assertEqual(stages.count("stage=vykonanie"), 2)   # text aj hlas cez poistku v oboch stupňoch
        self.assertEqual(case_auto.count_effective(self.conn, CID, U), 1)
        r = self.akcia({"navrh": d["token_navrhu"]})                                                    # ten istý hlas sa nepošle dvakrát
        self.assertFalse(r["ok"]); self.assertIn("už odišiel", r["error"]); self.assertEqual(len(self.fronta()), 2)

    def test_text_dnu_priznak_nie_a_akcia_zamietnuta(self):
        self.tg_dnu("Kedy bude uzávierka?", ho.FORMA_TEXT)
        d = self._draft()
        res = self._send(d["token_navrhu"])
        self.assertEqual(res["result"]["hlas"], {"treba": False, "dovod": "posledná správa osoby nebola hlasová"})
        r = self.akcia({"navrh": d["token_navrhu"]})
        self.assertFalse(r["ok"]); self.assertIn("hlas sa neposiela", r["error"])
        r = self.akcia({"navrh": d["token_navrhu"], "case_id": CID})
        self.assertFalse(r["ok"]); self.assertIn("práve jedno", r["error"])
        self.assertEqual((len(self.fronta()), self.nastroj.volania, self.hlas_audit()), (1, [], []))

    def test_tg_send_po_suhlase_spravcu_a_hlas_podla_case_id(self):
        self.tg_dnu()
        r = v6.run_action(self.conn, U, "tg_send", {"case_id": CID, "text": "Podklad posielam zajtra."}, actor=CL); self.conn.commit()
        res = orch.confirm_action(U, r["proposal"]["token"], actor=CL)
        self.assertTrue(res["ok"], res)
        h = res["result"]["hlas"]
        self.assertEqual((h["treba"], h["args"]), (True, {"case_id": CID, "text": "Podklad posielam zajtra."}), h)
        r = self.akcia({"case_id": CID}, actor=CL)
        self.assertFalse(r["ok"]); self.assertIn("povinný text", r["error"])
        r = self.akcia(h["args"], actor=CL)
        self.assertTrue(r["ok"], r); self.assertEqual(self.nastroj.volania[0]["text"], "Podklad posielam zajtra.")
        f = self.fronta()
        self.assertEqual((len(f), f[1]["media_typ"]), (2, "zvuk"))
        res = orch.confirm_action(U, v6.run_action(self.conn, U, "tg_send", {"case_id": CID, "text": "x", "media": f[1]["media_path"]}, actor=CL)["proposal"]["token"], actor=CL)
        self.assertNotIn("hlas", res.get("result") or {})                                               # správa s prílohou príznak nenesie

    def test_email_a_chat_priznak(self):
        rowid = self.mail_so_zvukom(430)
        r = v6.run_action(self.conn, U, "send_reply", {"rowid": rowid, "body": "Dostal som."}, actor=CL); self.conn.commit()
        res = orch.confirm_action(U, r["proposal"]["token"], actor=CL)
        self.assertTrue(res["ok"], res)
        h = res["result"]["hlas"]
        self.assertEqual((h["treba"], h["args"]["case_id"]), (True, CID), h)
        r = self.akcia({"case_id": CID, "text": "Dostal som."}, actor=CL)
        self.assertTrue(r["ok"], r); self.assertEqual(r["result"]["kanal"], "email")
        self.assertEqual(len(self.sent), 2); self.assertEqual(self.sent[1]["kw"]["attachments"][0]["filename"], ho.NAZOV_PRILOHY)
        r = v6.run_action(self.conn, U, "msg_send", {"thread_id": self.tid, "body": "Ahoj"}, actor=CL); self.conn.commit()
        res = orch.confirm_action(U, r["proposal"]["token"], actor=CL)
        if res.get("ok"):                                                                               # chat: príznak vždy „nie“
            self.assertFalse(res["result"]["hlas"]["treba"])


class TPrieskum(Zaklad):
    """Výsledok prieskumu odoslaný službou ide tiež hlasom (zhrnutie bez odkazov)."""

    def test_potvrdenie_aj_vysledok_hlasom(self):
        from tests import test_prieskum as tp
        from src.modules import prieskum
        p = mock.patch.dict(db.APP_DEFAULTS, {"centrala.tmux_session": ""}); p.start(); self.addCleanup(p.stop)
        spravy, povodne = [], prieskum.ODOSLI_FN
        prieskum.ODOSLI_FN = lambda text, klav: spravy.append(text) or True
        self.addCleanup(lambda: (setattr(prieskum, "ODOSLI_FN", povodne), prieskum._BEZIACE.clear()))
        for n in ("websearch", "webfetch"):
            km.nastav_strop(self.conn, U, self.helka, n, 1, "test")
        self.conn.commit()
        self.tg_dnu(ho.ZNACKA_PREPISU + "\nVyhľadaj mi na internete dopyt po službe."); self.znamenie_auto()
        self.outputs = [tp._p()]
        r = auto_sluzba.spracuj(CID, U)
        self.assertEqual((r["vysledok"], r["typ"], r["hlas"]), ("odoslane", "prieskum", "odoslany"), r)
        self.outputs = [tp._v()]
        self.assertEqual(prieskum.tick(sync=True), 1)
        f = self.fronta()
        self.assertEqual(len(f), 4, spravy)
        self.assertEqual([bool(x["media_path"]) for x in f], [False, True, False, True])                # potvrdenie + hlas, výsledok + hlas
        self.assertEqual(f[0]["text"], ao.PEVNE["prieskum"]); self.assertTrue(f[2]["text"].startswith(prieskum.HLAVICKA))
        citane = self.nastroj.volania[1]["text"]
        self.assertIn("Dopyt po službe existuje", citane); self.assertNotIn("http", citane); self.assertTrue(citane.endswith("Zdroje sú v texte správy."))
        self.assertIn("🔊 Výsledok odišiel aj ako hlasová správa.", spravy[-1])
        self.assertEqual([x[0] for x in self.hlas_audit()], [ho.AUDIT_ODOSLANY] * 2)


if __name__ == "__main__":
    import unittest
    unittest.main()
