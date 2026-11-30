"""Jazyková vrstva, krok 0 (22. 11. 2026): generátor slovníka scripts/i18n_slovnik.py a kontrola prevodu scripts/i18n_kontrola.py.

Malé vzorové projekty v dočasnom priečinku + testy nad skutočným projektom: slovník je aktuálny voči registru, každý obalený text má
preklad, v prevedených súboroch nie je slovenský text mimo prekladovej funkcie a prekladová funkcia v slovenčine vracia texty
prevedených súborov nezmenené. V kópii bez registra (produkt: bez i18n/ a scripts/i18n_lib/) beží len časť, ktorá register nepotrebuje."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))
try:
    import i18n_kontrola
    CHYBA = None
except ImportError as e:      # kópia bez nástroja kontroly
    CHYBA = str(e)
try:
    import i18n_slovnik       # generátor slovníka je vývojový nástroj zdroja – v produkte nie je
except ImportError:
    i18n_slovnik = None
MA_REGISTER = CHYBA is None and i18n_slovnik is not None and i18n_kontrola.ma_register(BASE)


def zaznam(sk, en, stav="skontrolovany", **dalsie):
    return dict({"id": "x", "sk": sk, "en": en, "stav": stav, "miesta": []}, **dalsie)


REGISTER = {
    "ui_a": [zaznam("Uložiť", "Save"), zaznam("Názov", "Title"), zaznam("mail", "email", pocet=["mail", "maily"], en_pocet={"one": "email", "other": "emails"}),
             zaznam("maily", "emails", pocet=["mail", "maily"], en_pocet={"one": "email", "other": "emails"}), zaznam("Rozpracované", "Draft", stav="prelozeny"),
             zaznam("porovnávaná hodnota", "", stav="neprekladat"), zaznam("Meno firmy Príklad", "Company Example", poznamka="SUKROMNY-UDAJ: meno firmy")],
    "ui_b": [zaznam("Názov", "Name"), zaznam("Zrušiť", "Cancel")],
    "sluzba_x": [zaznam("Názov", "Name"), zaznam("neplatný e-mail", "invalid email"), zaznam("vec", "item", en_pocet={"one": "item", "other": "items"})],
}


def zapis(koren, cesta, text):
    plna = os.path.join(koren, cesta)
    os.makedirs(os.path.dirname(plna), exist_ok=True)
    with open(plna, "w", encoding="utf-8") as f:
        f.write(text if isinstance(text, str) else json.dumps(text, ensure_ascii=False))


def spusti(funkcia, *args):
    von = io.StringIO()
    with contextlib.redirect_stdout(von):
        kod = funkcia(*args)
    return kod, von.getvalue()


@unittest.skipIf(CHYBA or i18n_slovnik is None, "generátor slovníka nie je v tejto kópii (vývojový nástroj zdroja)")
class TSlovnik(unittest.TestCase):
    def setUp(self):
        self.koren = tempfile.mkdtemp(prefix="i18n-slovnik-")
        self.addCleanup(shutil.rmtree, self.koren, True)
        for obl, zaznamy in REGISTER.items():
            zapis(self.koren, "i18n/register/%s.json" % obl, {"oblast": obl, "zaznamy": zaznamy})
        zapis(self.koren, "i18n/register/_vyradene.json", {"oblast": "_vyradene", "zaznamy": [zaznam("Starý text", "Old text")]})

    def slovnik(self, oblast):
        with open(os.path.join(self.koren, "src", "i18n", "en", oblast + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def test_01_vyroba_a_tvar(self):
        kod, vypis = spusti(i18n_slovnik.main, ["--koren", self.koren])
        self.assertEqual(kod, 0, vypis)
        a, b, x = self.slovnik("ui_a"), self.slovnik("ui_b"), self.slovnik("sluzba_x")
        self.assertEqual(a["texty"], {"Uložiť": "Save", "mail": "email", "maily": "emails"})        # len skontrolované, bez súkromného údaja
        self.assertEqual((a["kontext"], b["kontext"]), ({"Názov": "Title"}, {"Názov": "Name"}))      # rôzne znenia na obrazovke → s menom oblasti
        self.assertEqual(a["pocet"], {"mail": ["email", "emails"], "maily": ["email", "emails"]})
        self.assertEqual((x["texty"]["Názov"], x["kontext"]), ("Name", {}))                          # služba je samostatný priestor
        self.assertEqual(x["pocet"], {"vec": ["item", "items"]})
        self.assertIn("súkromný údaj v texte (1): ui_a x", vypis)
        self.assertFalse(os.path.exists(os.path.join(self.koren, "src", "i18n", "en", "_vyradene.json")))

    def test_02_kontrola_aktualnosti(self):
        spusti(i18n_slovnik.main, ["--koren", self.koren])
        self.assertEqual(spusti(i18n_slovnik.main, ["--koren", self.koren, "--kontrola"])[0], 0)
        REG = [zaznam("Zrušiť", "Abort"), zaznam("Názov", "Name")]
        zapis(self.koren, "i18n/register/ui_b.json", {"oblast": "ui_b", "zaznamy": REG})             # zmena znenia v registri
        zapis(self.koren, "src/i18n/en/ui_stara.json", {"oblast": "ui_stara", "texty": {}})          # oblasť, ktorá v registri už nie je
        kod, vypis = spusti(i18n_slovnik.main, ["--koren", self.koren, "--kontrola"])
        self.assertEqual(kod, 1)
        self.assertIn("NESEDÍ  src/i18n/en/ui_b.json", vypis)
        self.assertIn("NESEDÍ  src/i18n/en/ui_stara.json", vypis)
        spusti(i18n_slovnik.main, ["--koren", self.koren])
        self.assertEqual(spusti(i18n_slovnik.main, ["--koren", self.koren, "--kontrola"])[0], 0)
        self.assertEqual(self.slovnik("ui_b")["texty"]["Zrušiť"], "Abort")

    def test_03_rovna_uvodzovka_a_nejednotne_tvary_su_chyba(self):
        zapis(self.koren, "i18n/register/ui_b.json", {"oblast": "ui_b", "zaznamy": [
            zaznam("Zavrieť okno", 'Close "window"'), zaznam("mail", "message", en_pocet={"one": "message", "other": "messages"})]})
        kod, vypis = spusti(i18n_slovnik.main, ["--koren", self.koren])
        self.assertEqual(kod, 1)
        self.assertIn("rovná úvodzovka", vypis)
        self.assertIn("rôzne anglické tvary podľa počtu", vypis)

    def test_04_kontrola_a_obalene_texty_maju_preklad(self):
        spusti(i18n_slovnik.main, ["--koren", self.koren])
        zapis(self.koren, "ui/a.js", "// komentár: Tx('toto sa nekontroluje')\nel.textContent = Tx('Uložiť') + Tx(' Zrušiť ') + Tx(premenna);\n"
              "x = Tx('Názov', null, 'ui_b'); y = Tx('Názov'); z = Tx('bez prekladu');\nw = n + ' ' + Txn(n, n === 1 ? 'mail' : 'maily') + Txn(n, ['mail', 'kusy']);\n")
        zapis(self.koren, "ui/a.html", '<h1 data-i18n>Uložiť</h1><b data-i18n="ui_a">Názov</b><i data-i18n>Chýba</i>'
              '<button title="Zrušiť" data-i18n-attr="title">x</button><p>bez označenia sa tu nekontroluje</p>')
        zapis(self.koren, "src/m.py", 'from src.i18n import Tx, Txn, Tx_, Txi\nA = Tx_("neplatný e-mail")\n'
              'def f(n, x):\n    return Tx("  neplatný e-mail "), Txi("chýba v službe"), Tx("Uložiť"), Tx(x), Txn(n, ("vec", "veci")), Tx("Názov", _kontext="sluzba_x")\n')
        chyby, overene, premenne = i18n_kontrola.kontrola_a(self.koren)
        self.assertEqual(sorted(c.split(" – ")[0] for c in chyby),
                         ["src/m.py:4 Tx", "src/m.py:4 Txi", "src/m.py:4 Txn", "ui/a.html:1 data-i18n", "ui/a.js:3 Tx", "ui/a.js:3 Tx", "ui/a.js:4 Txn"])
        self.assertTrue(any("rôzne znenie: doplň meno oblasti (ui_a, ui_b)" in c for c in chyby))   # Tx('Názov') bez mena oblasti
        self.assertTrue(any("„Uložiť“ nemá preklad" in c and c.startswith("src/m.py") for c in chyby))   # text obrazovky služba nepozná
        self.assertEqual(premenne, 2)
        self.assertEqual(spusti(i18n_kontrola.main, ["--koren", self.koren])[0], 1)

    @unittest.skipUnless(MA_REGISTER, "kópia bez registra")
    def test_05_kontrola_b_prevedeny_subor(self):
        import i18n_register
        for f in ("nastavenie.json", "pravidla.json"):
            shutil.copy(os.path.join(BASE, "i18n", f), os.path.join(self.koren, "i18n", f))
        shutil.rmtree(os.path.join(self.koren, "i18n", "register"))
        zapis(self.koren, "ui/login.html", '<html><body><h1 data-i18n>Prihlásenie</h1><label>Meno bez označenia</label>'
              '<input title="Zadaj heslo" data-i18n-attr="title"><script src="/login.js"></script></body></html>')
        zapis(self.koren, "ui/login.js", "a.textContent = Tx('Uložiť zmeny'); toast('Chyba spojenia so serverom');\n"
              "b.title = `Naozaj ${Tx('zmazať')}?`; if (stav === Tx('zrušené')) c = Tx('Zmazať ${n} správ?', {n});\n")
        zapis(self.koren, "src/modules/auth.py", 'from src.i18n import Tx\ndef f(x):\n    if x == Tx("áno"):\n        raise ValueError("neplatné meno")\n'
              '    return {"error": Tx("neplatný e-mail")}\n')
        zapis(self.koren, "i18n/prevedene.json", {"subory": ["ui/login.html", "ui/login.js", "src/modules/auth.py", "ui/neexistuje.js"]})
        self.assertEqual(spusti(i18n_register.main, ["--obnov", "--koren", self.koren])[0], 0)
        chyby, pocet = i18n_kontrola.kontrola_b(self.koren)
        self.assertEqual(pocet, 4)
        mimo = sorted(c.split(" – ")[0] for c in chyby if "mimo prekladovej funkcie" in c)
        self.assertEqual(mimo, ['src/modules/auth.py:4 „neplatné meno“', 'ui/login.html:1 „Meno bez označenia“', 'ui/login.js:1 „Chyba spojenia so serverom“',
                                'ui/login.js:2 „Naozaj ${1}?“'])
        self.assertEqual(sorted(c.split(" – ")[0] for c in chyby if "nesmie byť v prekladovej funkcii" in c), ['src/modules/auth.py:3 „áno“', 'ui/login.js:2 „zrušené“'])
        self.assertEqual(sum("register neprechádza" in c for c in chyby), 1)
        self.assertEqual(len(chyby), 7, chyby)

    def test_06_kontrola_d_zastupne_miesta(self):
        """Zástupné miesto, ktoré vrstva nedosadí (zložená zátvorka v mene; meno bez kľúča v objekte hodnôt), je chyba – nález behu 2c (22. 11. 2026)."""
        zapis(self.koren, "ui/a.js", "// Tx('v komentári ${(a||{}).b}')\n"
              "a = Tx('Zmazať ${n} správ?', {n}) + Tx('Účet: ${esc(u.meno)} · ${1}', {'esc(u.meno)': esc(u.meno), 1: x}) + Tx('bez miest');\n"
              "b = Tx('za ${(s.stats||{}).dni||180} d', {'(s.stats||{}).dni||180': (s.stats || {}).dni || 180});\n"
              "c = Tx('Od: ${esc(m.od)}', {'esc(m.from)': esc(m.od)}) + Tx('spolu ${pocet}') + Tx('s premennou ${x}', hodnoty);\n"
              "d = Txn(n, ['${n} mail', '${n} maily', '${n} mailov'], {n}) + Txn(n, n === 1 ? '${n} vec' : '${k} veci', {n: n});\n")
        with open(os.path.join(self.koren, "ui/a.js"), encoding="utf-8") as f:
            nalezy, neoverene = i18n_kontrola.miesta_js(f.read())
        self.assertEqual([(r, m, t) for r, m, t, _ in nalezy], [(3, "Tx", "za ${(s.stats||{}).dni||180} d"), (4, "Tx", "Od: ${esc(m.od)}"), (4, "Tx", "spolu ${pocet}"), (5, "Txn", "${k} veci")])
        self.assertIn("zloženou zátvorkou", nalezy[0][3])
        self.assertIn("${esc(m.od)} nemá kľúč", nalezy[1][3])
        self.assertEqual(neoverene, 1)
        self.assertEqual(i18n_kontrola._js_kluce("{n, 'a(b, c)': f(b, {x: 1}), 2: `${y}`, \"z\": [1, 2]}"), {"n", "a(b, c)", "2", "z"})
        self.assertIsNone(i18n_kontrola._js_kluce("hodnoty"))
        chyby, _ = i18n_kontrola.kontrola_d(self.koren)
        self.assertEqual(len(chyby), 4, chyby)
        kod, vypis = spusti(i18n_kontrola.main, ["--koren", self.koren])
        self.assertEqual(kod, 1)
        self.assertIn("(d) zástupné miesta textov obrazovky: chýb 4, 1 volaní", vypis)

    def test_07_vrstva_dosadi_len_miesta_bez_zlozenej_zatvorky(self):
        """Dôvod kontroly (d): funkcia dosad vo vrstve hľadá ${…} bez zložených zátvoriek – výraz v ui/assets/i18n.js sa nesmie potichu zmeniť."""
        with open(os.path.join(BASE, "ui", "assets", "i18n.js"), encoding="utf-8") as f:
            self.assertIn("replace(/\\$\\{([^{}]+)\\}/g, (m, k) => (k in h ? h[k] : m))", f.read())
        self.assertEqual(i18n_kontrola.MIESTO.pattern, r"\$\{([^{}]+)\}")


@unittest.skipIf(CHYBA, "nástroj kontroly prevodu nie je v tejto kópii: %s" % CHYBA)
class SkutocnyProjekt(unittest.TestCase):
    def test_01_kontrola_prevodu_bez_chyb(self):
        kod, vypis = spusti(i18n_kontrola.main, ["--koren", BASE])
        self.assertEqual(kod, 0, vypis[-4000:])
        self.assertIn("(a) texty v prekladovej funkcii", vypis)
        if MA_REGISTER:
            self.assertIn("(c) slovník voči registru: sedí", vypis)

    @unittest.skipUnless(MA_REGISTER, "kópia bez registra")
    def test_02_slovencina_prevedenych_suborov_je_bez_zmeny(self):
        """Každý text registra, ktorý leží v prevedenom súbore, vráti prekladová funkcia v slovenčine nezmenený (služba aj obrazovka)."""
        from src import i18n
        with open(os.path.join(BASE, "i18n", "prevedene.json"), encoding="utf-8") as f:
            prevedene = set(json.load(f)["subory"])
        texty = {}
        for obl, zaznamy in i18n_slovnik.nacitaj_register(BASE).items():
            for z in zaznamy:
                if z.get("stav") != "neprekladat" and any(m.get("subor") in prevedene for m in z.get("miesta", [])):
                    texty.setdefault("ui" if obl.startswith("ui_") else "sluzba", []).append(z["sk"])
        self.assertGreaterEqual(len(texty.get("ui", [])), 40)
        self.assertGreaterEqual(len(texty.get("sluzba", [])), 30)
        i18n.nastav_jazyk(None)
        for t in texty["sluzba"]:
            self.assertIs(i18n.Tx(t), t)
            self.assertIs(i18n.Txi(" " + t)[1:] == t and i18n.Tx_(t), t)
        if shutil.which("node"):
            skript = ("const vm=require('vm'),fs=require('fs');const g={document:{currentScript:{dataset:{}},documentElement:{},addEventListener(){}},WeakMap,"
                      "console};g.window=g;vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),g);const t=JSON.parse(fs.readFileSync(0,'utf8'));"
                      "const zle=t.filter(x=>g.Tx(x)!==x||g.Tx(x,null,'ui_prihlasenie_portal')!==x||g.Txn(3,x)!==x);console.log(JSON.stringify(zle));")
            v = subprocess.run(["node", "-e", skript, os.path.join(BASE, "ui", "assets", "i18n.js")], input=json.dumps(texty["ui"]),
                               capture_output=True, text=True, timeout=60)
            self.assertEqual((v.returncode, v.stdout.strip()), (0, "[]"), v.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
