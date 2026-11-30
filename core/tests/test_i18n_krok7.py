"""Jazyková vrstva, krok 7 (23. 11. 2026): jazyk výstupov AI a drobnosti po behoch služby.

A. Jazyk výstupov AI (src/ai/jazyk_vystupov.py):
   - slovensky vráti pevný kus pokynu NEZMENENÝ (ten istý objekt) – zložený pokyn je znak po znaku ako pred krokom 7;
   - pri ai.jazyk_vystupov = en (alebo anglickej inštalácii bez nastavenia) pokyn žiada výstup po anglicky a slovenské určenie jazyka v ňom nie je;
   - každé slovenské určenie jazyka z tabuľky MIESTA je v dodanom texte svojho miesta práve raz (šablóna sa nezmenila potichu);
   - údaje vložené do pokynu (otázka, správa osoby) sa neprepisujú.
B. Drobnosti: audit poistky v jazyku inštalácie a dôvod volajúcemu v jeho jazyku; dôvod pravidla z obrazovky podľa kódu; dôvod nedoručenia
   za značkou; názov základného modulu; text so zdrojom a s kódom (stav kanála bota, príčina „balík tu nie je“); dôvod návrhu „spam“."""
import os
import unittest
from unittest import mock

from tests import helpers  # noqa: F401 – dočasné prostredie testov
from src import i18n, mods
from src.ai import jazyk_vystupov as jv, orchestrator
from src.api import routes_policy
from src.modules import (auto_odpoved as ao, centrala_zapnutie, centrala_zhrnutie, comm_firewall, media_gemini, preskumat_sluzba, prieskum,
                         stroj_aktualizacie, tg_cesty, tg_kanal)
from src.store import db

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EN_INST, SK_INST = {i18n.KLUC_NASTAVENIA: "en"}, {i18n.KLUC_NASTAVENIA: "sk"}
SLOVENSKY = ("slovens", "Slovenčina", "slovenčina")


def zdroj(cesta):
    with open(os.path.join(BASE, cesta), encoding="utf-8") as f:
        return f.read()


# miesto volania → kde je jeho pevný text (súbor pokynov alebo zdroj programu)
KDE = {"triage": "src/ai/prompts/triage.md", "case": "src/ai/prompts/case.md", "event": "src/ai/prompts/event.md", "draft": "src/ai/prompts/draft.md",
       "mail_chat": "src/ai/prompts/mail_chat.md", "mail_chat_otazka": "src/modules/actions.py", "rozhovor": "src/ai/orchestrator.py",
       "prehlad": "src/modules/actions_learning.py", "auto_odpoved": "src/modules/auto_odpoved.py", "preskumat": "src/modules/preskumat_sluzba.py",
       "prieskum": "src/modules/prieskum.py", "recenzia": "src/modules/reviews.py", "aktualizacie": "src/modules/stroj_aktualizacie.py",
       "ekonomika_rozbor": "src/mods/ekonomika/manifest.py", "ekonomika_rozhovor": "src/mods/ekonomika/manifest.py",
       "prepis_hlasu": "src/modules/media_gemini.py", "prepis_prilohy": "src/modules/media_gemini.py"}


class TJazykVystupovAI(unittest.TestCase):
    def test_01_slovensky_sa_pokyn_nemeni(self):
        with mock.patch.dict(db.APP_DEFAULTS, {**SK_INST, jv.KLUC_NASTAVENIA: ""}):
            self.assertEqual(jv.kod(), "sk")
            for kluc in jv.MIESTA:
                text = "ľubovoľný kus pokynu po slovensky (slovenčina) " + kluc
                self.assertIs(jv.pokyn(kluc, text), text, kluc)
            with i18n.v_jazyku("en"):                      # jazyk prihláseného jazyk výstupov AI nemení
                self.assertIs(jv.pokyn("draft", "x (slovenčina)"), jv.pokyn("draft", "x (slovenčina)"))
                self.assertEqual(jv.pokyn("prieskum", "výsledok po slovensky. "), "výsledok po slovensky. ")

    def test_02_nastavenie_a_jazyk_instalacie(self):
        for inst, ai, cakam in (("sk", "", "sk"), ("en", "", "en"), ("sk", "en", "en"), ("en", "sk", "sk"), ("en", "de", "en"), ("sk", " EN ", "en")):
            with mock.patch.dict(db.APP_DEFAULTS, {i18n.KLUC_NASTAVENIA: inst, jv.KLUC_NASTAVENIA: ai}):
                self.assertEqual(jv.kod(), cakam, (inst, ai))
        bez = {k: v for k, v in db.APP_DEFAULTS.items() if k != jv.KLUC_NASTAVENIA}
        with mock.patch.dict(db.APP_DEFAULTS, {**bez, **EN_INST}, clear=True):      # nastavenie nie je zadané vôbec → jazyk inštalácie
            self.assertEqual(jv.kod(), "en")
        self.assertEqual(db.APP_DEFAULTS.get(jv.KLUC_NASTAVENIA), "")              # predvolene prázdne = riadi sa jazykom inštalácie

    def test_03_kazde_urcenie_jazyka_je_v_dodanom_texte_prave_raz(self):
        self.assertEqual(set(KDE), set(jv.MIESTA))
        for kluc, (nahrady, _veta) in jv.MIESTA.items():
            text = zdroj(KDE[kluc])
            for sk, _ine in nahrady:
                hladam = sk if KDE[kluc].endswith(".md") else sk.replace('"', '\\"') if sk.replace('"', '\\"') in text else sk
                self.assertEqual(text.count(hladam), 1, "%s: „%s“ má byť v %s práve raz" % (kluc, sk, KDE[kluc]))
            pouzite = any(('"%s"' % kluc) in zdroj(c) and "jazyk_vystupov" in zdroj(c) for c in set(KDE.values()) | {"src/pipeline/triage.py", "src/modules/cases.py",
                          "src/modules/actions_events.py"} if c.endswith(".py"))
            self.assertTrue(pouzite, "miesto %s sa v programe nepoužíva" % kluc)

    def test_04_anglicky_vystup_ziada_anglictinu_a_slovenske_urcenie_zmizne(self):
        with mock.patch.dict(db.APP_DEFAULTS, {**SK_INST, jv.KLUC_NASTAVENIA: "en"}):
            for kluc, (nahrady, veta) in jv.MIESTA.items():
                kus = " … ".join(sk for sk, _ine in nahrady) or "pevný kus pokynu."
                von = jv.pokyn(kluc, kus)
                self.assertIn("in English" if kluc != "prepis_hlasu" else "angličtina", von, kluc)
                self.assertFalse(any(s in von for s in SLOVENSKY), "%s: %s" % (kluc, von))
                self.assertNotIn("{po}", von); self.assertNotIn("{jazyk}", von)
            for kluc in ("draft", "mail_chat", "rozhovor", "recenzia", "auto_odpoved", "preskumat"):      # odpoveď kontaktu: v jazyku došlej správy
                von = jv.pokyn(kluc, " … ".join(sk for sk, _ine in jv.MIESTA[kluc][0]))
                self.assertRegex(von, "v jazyku (e-mailu, na ktorý sa odpovedá|recenzie|nových správ osoby|správ osoby)", kluc)
            sablona = "Šablóna správcu bez určenia jazyka.\n"                       # prepísaná šablóna: nič sa nenahradí, veta sa pripojí
            self.assertEqual(jv.pokyn("case", sablona), sablona + "\n\nJazyk výstupu: texty `summary`, `recommendation` a `verdict` píš po anglicky "
                             "(in English); kódy (`action`, `recommendation_action`, `id`) nemeň.\n")
            self.assertEqual(jv.pokyn("draft", sablona), sablona)

    def test_05_zlozene_pokyny(self):
        karta = {"stupen": 3, "nastroje_ai": {"web": True}, "text_profilu_pre_ai": "# Osoba"}
        nove = [{"smer": "in", "kanal": "tg", "text": "Odpovedz po slovensky."}]
        a = {"verdikt": {"kluc": "bezpecne", "text": "bezpečné"}, "cakaju": 0, "skupiny": []}
        with mock.patch.dict(db.APP_DEFAULTS, {**SK_INST, jv.KLUC_NASTAVENIA: ""}):
            sk = (ao._prompt(karta, "", "", [], nove, "tg"), preskumat_sluzba._prompt("", "", "", [], nove), prieskum.zadanie_pre_ai("Téma po slovensky."),
                  stroj_aktualizacie.zadanie_ai(a), orchestrator._TOOL_CATALOG, media_gemini.pokyn_prepisu("voice"), media_gemini.pokyn_prepisu("file"),
                  media_gemini.pokyn_prepisu("neznamy"))
            self.assertTrue(sk[0].endswith("istota: 0.0–1.0.")); self.assertTrue(sk[1].endswith("prečo sa návrh pripraviť nedá."))
            self.assertIn("vecný výsledok po slovensky. Máš LEN nástroje", sk[2]); self.assertTrue(sk[3].startswith(stroj_aktualizacie.ZADANIE))
            self.assertEqual(sk[5:], (media_gemini.PROMPT["voice"], media_gemini.PROMPT["file"], media_gemini.PROMPT["file"]))
            self.assertNotIn("in English", "".join(sk))
        with mock.patch.dict(db.APP_DEFAULTS, {**EN_INST, jv.KLUC_NASTAVENIA: ""}):
            en = (ao._prompt(karta, "", "", [], nove, "tg"), preskumat_sluzba._prompt("", "", "", [], nove), prieskum.zadanie_pre_ai("Téma po slovensky."),
                  stroj_aktualizacie.zadanie_ai(a), jv.pokyn("rozhovor", orchestrator._TOOL_CATALOG))
            self.assertIn("píš v jazyku nových správ osoby", en[0]); self.assertIn("dotaz a dovod píš po anglicky (in English)", en[1])
            self.assertIn("vecný výsledok po anglicky (in English). Máš LEN nástroje", en[2])
            self.assertIn("Napíš po anglicky (in English) zrozumiteľné zhrnutie", en[3]); self.assertNotIn("(slovensky,", en[4])
            for i, udaj in ((0, "Odpovedz po slovensky."), (1, "Odpovedz po slovensky."), (2, "Téma po slovensky.")):      # údaje sa neprepisujú
                self.assertIn(udaj, en[i])
            self.assertEqual(len(en[0]) - len(sk[0]), len(jv._dosad(jv.MIESTA["auto_odpoved"][1], "en")))      # pribudla len veta o jazyku
            self.assertIn("osoba nemá povolený web", ao._prompt({**karta, "nastroje_ai": {}}, "", "", [], nove, "tg"))     # predpísané slová ostávajú


class TDrobnosti(unittest.TestCase):
    def test_10_poistka_audit_v_jazyku_instalacie_dovod_v_jazyku_volajuceho(self):
        zapis = []
        log = lambda *a, **k: zapis.append(k.get("detail"))      # noqa: E731
        with mock.patch.dict(db.APP_DEFAULTS, SK_INST), i18n.v_jazyku("en"), mock.patch.object(comm_firewall.audit, "log", log):
            d = comm_firewall._pravidla(None, 1, "claude", "fax", ["x"], [], None, None, {})["reason"]
            self.assertEqual((d, d.audit), ("unknown channel fax", "neznámy kanál fax"))
            vnoreny = comm_firewall.Tx("neoverený pôvod aktéra {actor}: {1}", actor="ui", **{"1": d})
            self.assertEqual((vnoreny, vnoreny.audit), ("unverified origin of actor ui: unknown channel fax", "neoverený pôvod aktéra ui: neznámy kanál fax"))
            comm_firewall._log(None, 1, "claude", "fax", ["x"], [], None, {"allowed": False, "group": None, "reason": d}, "vykonanie", {"log": True})
            self.assertEqual(zapis, ["stage=vykonanie skupina=- kanal=fax actor=claude akcia=- to=x cc=- dovod=neznámy kanál fax"])
            self.assertIs(type(comm_firewall._von(d)), str); self.assertEqual(comm_firewall._von(d), "unknown channel fax")
            s = comm_firewall._spoj(comm_firewall.Tx("platný ticket do "), "2026-11-24")
            self.assertEqual((s, s.audit), ("ticket valid until 2026-11-24", "platný ticket do 2026-11-24"))
            self.assertEqual(comm_firewall._chyba(ValueError(d)).audit, "neznámy kanál fax")
        with mock.patch.dict(db.APP_DEFAULTS, EN_INST), i18n.v_jazyku("sk"):      # anglická inštalácia, slovensky prihlásený: audit anglicky
            d = comm_firewall.Tx("chýba adresát")
            self.assertEqual((d, d.audit), ("chýba adresát", "recipient is missing") if d.audit != "missing recipient" else ("chýba adresát", "missing recipient"))
        with mock.patch.dict(db.APP_DEFAULTS, SK_INST):                           # slovenčina na slovenskej inštalácii: obe znenia rovnaké
            d = comm_firewall.Tx("chýba adresát")
            self.assertEqual((d, d.audit, comm_firewall.error_text({"reason": None})), ("chýba adresát", "chýba adresát", "firewall: zamietnuté"))

    def test_11_dovod_pravidla_z_obrazovky_podla_kodu(self):
        with mock.patch.dict(db.APP_DEFAULTS, SK_INST), i18n.v_jazyku("en"):      # anglicky prihlásený na slovenskej inštalácii → uloží sa slovensky
            self.assertEqual(routes_policy._dovod({"reason_kod": "bulk"}), "hromadne z výberu")
            self.assertEqual(routes_policy._dovod({"reason_kod": "group", "reason_nazov": "Faktúry"}), 'zo skupiny „Faktúry"')
            self.assertEqual(routes_policy._dovod({"reason": "newsletter"}), "newsletter")          # voľný text ako doteraz
            self.assertEqual(routes_policy._dovod({"reason_kod": "nezname", "reason": "x"}), "x")
            self.assertIsNone(routes_policy._dovod({}))
        with mock.patch.dict(db.APP_DEFAULTS, EN_INST):
            self.assertEqual(routes_policy._dovod({"reason_kod": "bulk"}), "bulk from selection")
            self.assertEqual(routes_policy._dovod({"reason_kod": "group", "reason_nazov": "Faktúry"}), "from the group “Faktúry”")
        for subor, kod in (("ui/bulk.js", "reason_kod:'bulk'"), ("ui/groups.js", "reason_kod:'group', reason_nazov:g.name")):
            self.assertIn(kod, zdroj(subor)); self.assertNotIn("reason:Tx(", zdroj(subor))

    def test_12_dovod_nedorucenia_za_znackou(self):
        telo = "Text správy" + tg_cesty.NEDORUCENE + "kontakt robota zablokoval"
        okno = "Text" + tg_cesty.NEDORUCENE + tg_cesty.DOVOD_OKNO
        cudzie = "Text" + tg_cesty.NEDORUCENE + "Forbidden: xyz"
        self.assertIs(tg_cesty.telo_na_vypis(telo), telo)                          # slovensky bez zmeny
        with i18n.v_jazyku("en"):
            self.assertEqual(tg_cesty.telo_na_vypis(telo), "Text správy" + tg_cesty.NEDORUCENE + tg_cesty.dovod_text("kontakt robota zablokoval"))
            self.assertNotIn("zablokoval", tg_cesty.telo_na_vypis(telo)); self.assertIn("⚠️ nedoručené – ", tg_cesty.telo_na_vypis(telo))   # značka ostáva
            self.assertTrue(tg_cesty.telo_na_vypis(okno).endswith("(Telegram rule)"))
            self.assertEqual(tg_cesty.telo_na_vypis(cudzie), cudzie); self.assertEqual(tg_cesty.telo_na_vypis("bez značky"), "bez značky")
            self.assertIsNone(tg_cesty.telo_na_vypis(None))
        for subor in ("ui/msgwidget.js", "ui/messages.js", "ui/m/m_spravy.js"):
            self.assertIn("Tx('Prílohy: ')", zdroj(subor))
        self.assertIn("P.tgStav(sys)", zdroj("ui/m/m_spravy_vlakno.js")); self.assertIn("Tx('Od: ')", zdroj("ui/msgwidget.js"))

    def test_13_zakladny_modul_v_karte_moduly(self):
        self.assertEqual((db.CORE_NAZOV, db.CORE_POPIS), ("Jadro (e-maily, úlohy, kalendár)", "Základný modul — vždy aktívny"))   # do tabuľky slovensky
        riadok = {"key": "core", "name": db.CORE_NAZOV, "description": db.CORE_POPIS}
        self.assertEqual(mods.pre_spravu(dict(riadok)), riadok)
        with i18n.v_jazyku("en"):
            en = mods.pre_spravu(dict(riadok))
            self.assertEqual((en["name"], en["description"]), (i18n.Tx(db.CORE_NAZOV), i18n.Tx(db.CORE_POPIS)))
            self.assertFalse(en["name"].startswith("[")); self.assertNotEqual(en["name"], db.CORE_NAZOV)
            self.assertEqual(mods.pre_spravu({"key": "core", "name": "Vlastný názov"})["name"], "Vlastný názov")      # zmenený názov je údaj

    def test_14_text_so_zdrojom_a_s_kodom(self):
        with mock.patch.dict(db.APP_DEFAULTS, SK_INST):
            t = tg_kanal.Txi("zapnuté, BEZ práva odpovedať")
            self.assertEqual((t, i18n.zdroj(t)), ("zapnuté, BEZ práva odpovedať", ["zapnuté, BEZ práva odpovedať", {}]))
            self.assertIs(i18n.pre_citatela(t), t); self.assertEqual(i18n.pre_citatela("obyčajný text"), "obyčajný text"); self.assertIsNone(i18n.pre_citatela(None))
            p = tg_kanal.Txi("token patrí botovi @{1}, očakávaný je @{ocak}", ocak="moj_bot", **{"1": "iny_bot"})
            with i18n.v_jazyku("en"):
                self.assertEqual(i18n.pre_citatela(t), i18n.Tx("zapnuté, BEZ práva odpovedať")); self.assertNotIn("BEZ", i18n.pre_citatela(t))
                self.assertIn("@iny_bot", i18n.pre_citatela(p)); self.assertIn("@moj_bot", i18n.pre_citatela(p)); self.assertNotIn("očakávaný", i18n.pre_citatela(p))
                neznamy = i18n.so_zdrojom("text starej verzie", "text, ktorý v slovníku nie je")
                self.assertEqual(i18n.pre_citatela(neznamy), "text starej verzie")                     # nikdy [chýbajúci preklad]
        # stav zapísaný službou a prečítaný iným procesom si zdroj pamätá; navonok (JSON) je to obyčajný text bez nových kľúčov
        ulozene = {}
        with mock.patch.object(tg_kanal, "_state", {**tg_kanal._state, "dovod": t, "spojenie": p}), \
                mock.patch.object(tg_kanal.db, "set_settings", lambda conn, d, u: ulozene.update(d)), mock.patch.object(tg_kanal, "_zapisane", (None, 0.0)):
            tg_kanal._zapis_stav(None, teraz=1000.0)
        with mock.patch.object(tg_kanal.db, "get_setting", lambda conn, k, u: ulozene[tg_kanal.STAV_KEY]):
            d = tg_kanal.stav_sluzby(None, teraz=1001.0)
        self.assertNotIn("zdroje", d); self.assertEqual((d["dovod"], d["spojenie"]), (str(t), str(p)))
        self.assertEqual(i18n.zdroj(d["spojenie"]), ["token patrí botovi @{1}, očakávaný je @{ocak}", {"ocak": "moj_bot", "1": "iny_bot"}])
        # kód príčiny: zhrnutie centrály sa rozhoduje podľa kódu, znenie vety ostáva
        veta = i18n.s_kodom("ľubovoľné znenie", "bez_balika")
        self.assertEqual((veta, veta.kod, getattr("obyčajný text", "kod", None)), ("ľubovoľné znenie", "bez_balika", None))
        self.assertIn('s_kodom(Tx(BEZ_BALIKA), "bez_balika")', zdroj("src/modules/centrala_zapnutie.py"))
        self.assertIn('getattr(zapnutie.get("veta"), "kod", None) == "bez_balika"', zdroj("src/modules/centrala_zhrnutie.py"))
        self.assertTrue(hasattr(centrala_zapnutie, "s_kodom") and centrala_zhrnutie)

    def test_15_dovod_navrhu_spam_je_v_registri(self):
        self.assertIn('Txi("AI triage: spam ({round(aconf * 100)} %)"', zdroj("src/modules/autoproc.py"))
        with mock.patch.dict(db.APP_DEFAULTS, SK_INST):
            self.assertEqual(i18n.Txi("AI triage: spam ({round(aconf * 100)} %)", **{"round(aconf * 100)": 85}), "AI triage: spam (85 %)")
        with mock.patch.dict(db.APP_DEFAULTS, EN_INST):
            self.assertEqual(i18n.Txi("AI triage: spam ({round(aconf * 100)} %)", **{"round(aconf * 100)": 85}), "AI triage: spam (85%)")


if __name__ == "__main__":
    unittest.main()
