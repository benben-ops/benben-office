"""Centrála – jeden jasný stav navrchu karty a vlastná cesta ku karte (19. 11. 2026): src/modules/centrala_zhrnutie.py, dlaždica Portálu
len pre správcu, položka menu, mobilná obrazovka. Všetko nad dočasnou inštaláciou testov zapnutia (tests/test_centrala_zapnutie.Zaklad):
náhradné skripty balíka a náhradné príkazy, žiadny skutočný systemctl ani okno, žiadna sieť, nič sa neposiela.

  S1 stavová veta pre každú polohu (balík: nezapnutá → pripravená → beží → okno nebeží; mimo balíka; balík nie je)
  S2 poistka zákazov mimo balíka je vecná veta bez varovania; s balíkom upozornenie ostáva
  S3 nič viditeľné nenesie názov nastavenia: texty zhrnutia aj karta nakreslená v programe node (plná verzia) a čistiaca funkcia mobilu
  S4 dlaždica Portálu len správcovi; nesprávca dostane od služby 403
  S5 zapojenie súborov obrazovky (mapa STATIC, stránky, menu, Viac)
"""
import json
import os
import re
import shutil
import subprocess
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from tests.test_centrala_zapnutie import Zaklad, _H, _subor   # noqa: E402
from src.store import db   # noqa: E402
from src.api import routes_static   # noqa: E402
from src.modules import centrala, centrala_instalacia as ci, centrala_zapnutie as cz, centrala_zhrnutie as zh, portal   # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZAKAZANE = ("tmux", "centrala.", "auto.", "ai.motor")   # názvy nastavení (a programu okien) nesmú byť vo viditeľnom texte


def ui(*cesta):
    with open(os.path.join(BASE, "ui", *cesta), encoding="utf-8") as f:
        return f.read()


def karta():
    kod, d = _H().get()
    assert kod == 200, kod
    return d


class Z(Zaklad):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(db.APP_DEFAULTS, {"centrala.denied_log": ""}); p.start(); self.addCleanup(p.stop)   # nič z nastavení skutočnej inštalácie


class TVeta(Z):
    def test_balik_od_cistej_instalacie_po_beziacu_centralu(self):
        z = karta()["zhrnutie"]
        self.assertEqual((z["poloha"], z["ton"], z["stit"]), ("nezapnuta", "neviem", "nezapnutá"))
        self.assertEqual(z["veta"], "Centrála ešte nie je zapnutá. Prihlásenie ešte chýba (to isté prihlásenie používa aj AI motor). "
                                    "Zostávajú 4 kroky: prihlásenie a programy, robot, príprava, doplnok Telegram.")
        self.assertEqual(z["vysvetlenie"], "AI motor spúšťa služba na jednotlivé úlohy; centrála je stály asistent správcu s vlastným robotom na Telegrame. "
                                           "Prihlásenie majú spoločné.")
        _subor(os.path.join(self.claude, ".credentials.json"), "{}")       # prihlásenie hotové → počet a názvy krokov zo skutočných riadkov
        self.assertEqual(karta()["zhrnutie"]["veta"], "Centrála ešte nie je zapnutá. Prihlásenie je hotové (používa ho aj AI motor). Zostávajú 3 kroky: robot, príprava, doplnok Telegram.")
        with mock.patch.object(cz, "_prog", lambda m: None):                # prihlásenie je, chýba program
            self.assertIn("Prihlásenie je hotové (používa ho aj AI motor), chýba však potrebný program. Zostávajú 4 kroky: prihlásenie a programy, robot, príprava, doplnok Telegram.", karta()["zhrnutie"]["veta"])
        self.priprav_vsetko()
        z = karta()["zhrnutie"]
        self.assertEqual((z["poloha"], z["stit"], z["veta"]), ("pripravena", "pripravená", "Všetko je pripravené. Centrálu môžete zapnúť."))
        self.assertIn("Zotrvanie účtu ešte nie je zapnuté", z["dalej"])    # odporúčanie, nie podmienka zapnutia
        d = _H().post("zapni", okno="skuska")[1]
        self.assertTrue(d["ukon"]["ok"], d["ukon"])
        z = d["zhrnutie"]
        self.assertEqual((z["poloha"], z["ton"], z["stit"], z["veta"]), ("bezi", "ok", "beží", "Centrála beží."))
        os.remove(os.path.join(self.koren, "bezi"))                        # okno spadlo, nastavenie ostáva zapnuté
        z = karta()["zhrnutie"]
        self.assertEqual((z["poloha"], z["ton"], z["stit"], z["veta"]), ("nebezi", "pozor", "nebeží", "Centrála je zapnutá, ale jej okno nebeží."))
        self.assertIn("Zapnúť centrálu", z["dalej"])
        with mock.patch.object(centrala, "_tmux", lambda: None):
            self.assertEqual(karta()["zhrnutie"]["veta"], "Centrála je zapnutá; či jej okno beží, sa nedá zistiť.")

    def test_jeden_krok_a_tvary_poctu(self):
        self.assertEqual([zh._pocet(n) for n in (1, 2, 4, 5)], ["Zostáva 1 krok", "Zostávajú 2 kroky", "Zostávajú 4 kroky", "Zostáva 5 krokov"])
        riadky = [{"id": i, "splnene": i != "doplnok"} for i in ("program", "robot", "subory", "doplnok", "zotrvanie", "centrala")]
        z = zh.zhrnutie({"ma": False}, {"rezim": "balik", "riadky": riadky}, {"stav": "nezname"}, True)
        self.assertEqual(z["veta"], "Centrála ešte nie je zapnutá. Prihlásenie je hotové (používa ho aj AI motor). Zostáva 1 krok: doplnok Telegram.")

    def test_mimo_balika(self):
        self.ma_centralu()                                                 # zapnutá podľa nastavenia, súbor služby balíka neexistuje
        z = karta()["zhrnutie"]
        self.assertEqual((z["poloha"], z["ton"]), ("mimo_nebezi", "pozor"))
        self.assertEqual(z["veta"], "Centrála je zapnutá mimo balíka zapnutia, ale jej okno nebeží; odtiaľto sa nezapína ani nevypína.")
        _subor(os.path.join(self.koren, "bezi"))
        z = karta()["zhrnutie"]
        self.assertEqual((z["poloha"], z["ton"], z["stit"]), ("mimo_bezi", "ok", "beží"))
        self.assertEqual(z["veta"], "Centrála beží – spustená mimo balíka zapnutia; odtiaľto sa nezapína ani nevypína.")
        with mock.patch.object(centrala, "_tmux", lambda: None):
            self.assertEqual(karta()["zhrnutie"]["veta"], "Centrála je zapnutá mimo balíka zapnutia; či jej okno beží, sa nedá zistiť; odtiaľto sa nezapína ani nevypína.")

    def test_balik_nie_je(self):
        os.remove(os.path.join(self.setup, "zapni-centralu.sh"))
        z = karta()["zhrnutie"]
        self.assertEqual((z["poloha"], z["stit"]), ("bez_balika", "nemá"))
        self.assertEqual(z["veta"], "Táto inštalácia zatiaľ centrálu nemá a balík na jej zapnutie tu nie je.")
        self.assertIn("Úlohy kancelárie robí služba", z["dalej"])
        self.ma_centralu(); _subor(cz.cesty()["jednotka"], "")             # zapnutá cez balík, ktorý už v inštalácii nie je
        self.assertEqual(karta()["zhrnutie"]["poloha"], "balik_chyba_zapnuta")

    def test_balik_cudzej_instalacie_a_chyba_udajov(self):
        shutil.rmtree(os.path.join(self.ctrl, "skripty"))
        z = karta()["zhrnutie"]
        self.assertEqual(z["veta"], "Táto inštalácia zatiaľ centrálu nemá a balík na jej zapnutie sa tu nedá použiť.")
        self.assertIn("nepatrí k tejto inštalácii", z["dalej"])
        self.assertEqual(zh.zhrnutie({"chyba": "X"}, {"chyba": "Y"}, None)["veta"], "Stav centrály sa nepodarilo zistiť.")
        self.assertIn("zatiaľ centrálu nemá", zh.zhrnutie({"ma": False}, {"chyba": "Y"}, {"stav": "nezname"})["veta"])
        d = {"instalacia": {"ma": True}, "zapnutie": {"rezim": "balik", "riadky": "zle"}, "stav": {}}   # chyba skladania nesmie zhodiť kartu
        self.assertEqual(zh.dopln(d)["zhrnutie"], {"chyba": "AttributeError"})


class TPoistky(Z):
    def test_mimo_balika_vecna_veta_s_balikom_upozornenie(self):
        p = {x["id"]: x for x in karta()["zapnutie"]["poistky"]}            # balík, súbor povolení ešte neexistuje → upozornenie ostáva
        self.assertEqual(p["povolenia"]["stav"], "pozor"); self.assertIn("chýba", p["povolenia"]["text"])
        self.ma_centralu()
        povolenia = os.path.join(self.koren, "povolenia.json"); _subor(povolenia, json.dumps({"permissions": {"allow": ["x"]}}))
        with mock.patch.dict(db.APP_DEFAULTS, {"centrala.permissions_file": povolenia}):
            self.assertIn("žiadny zákaz", {x["id"]: x for x in cz.stav()["poistky"]}["povolenia"]["text"])   # modul stavu sa nemení
            p = {x["id"]: x for x in karta()["zapnutie"]["poistky"]}
            self.assertEqual((p["povolenia"]["stav"], p["povolenia"]["text"]), ("info", "zákazy tejto centrály sa spravujú mimo balíka zapnutia a odtiaľto sa nečítajú"))
            _subor(povolenia, json.dumps({"permissions": {"deny": ["a", "b"]}}))
            p = {x["id"]: x for x in karta()["zapnutie"]["poistky"]}
            self.assertEqual((p["povolenia"]["stav"], p["povolenia"]["text"]), ("ok", "súbor povolení centrály má 2 zákazov"))
        self.assertEqual({x["id"]: x for x in karta()["zapnutie"]["poistky"]}["povolenia"]["stav"], "info")   # súbor povolení nie je nastavený


class TBezNazvovNastaveni(Z):
    def polohy(self):
        """Prehľady karty v polohách: balík nezapnutá, balík pripravená, mimo balíka (nebeží / beží), balík nie je."""
        out = [("nezapnuta", karta())]
        with mock.patch.dict(db.APP_DEFAULTS, {"ai.motor_ui": "0"}):
            out.append(("prihlasenie vypnute", karta()))
        self.priprav_vsetko(); out.append(("pripravena", karta()))
        self.ma_centralu(); os.remove(cz.cesty()["jednotka"]); out.append(("mimo nebezi", karta()))
        _subor(os.path.join(self.koren, "bezi")); out.append(("mimo bezi", karta()))
        return out

    def test_texty_zhrnutia_a_poistiek(self):
        for meno, d in self.polohy():
            texty = [str(v) for v in d["zhrnutie"].values()] + [p["text"] + p["nazov"] for p in d["zapnutie"]["poistky"]]
            for zle in ZAKAZANE:
                self.assertFalse([t for t in texty if zle in t], (meno, zle))

    def test_karta_nakreslena_v_node(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("chýba program node (kontrola obrazovky)")
        polohy = self.polohy()
        with mock.patch.dict(db.APP_DEFAULTS, {"centrala.upozornit_min": "0", "auto.zapis": ""}):
            db.set_settings(db.get_conn(), {"auto.zapis": "nezmysel"}, 1)   # chybná hodnota prepínača → služba ju hlási s názvom nastavenia
            polohy.append(("chybna hodnota", karta()))
        os.remove(os.path.join(self.setup, "zapni-centralu.sh"))
        with mock.patch.dict(db.APP_DEFAULTS, {ci.KEY: ""}):
            polohy.append(("balik nie je", karta()))
        self.assertIn("centrala.", json.dumps(polohy, ensure_ascii=False))   # služba názvy v údajoch má (pre vývojára) – obrazovka ich nesmie ukázať
        from tests.i18n_obrazovka_node import VRSTVA   # jazyková vrstva (22. 11. 2026): ui/m/m_nastavenia.js volá Tx() a I18N
        skript = VRSTVA + r"""
const fs = require('fs'), vm = require('vm');
const box = { innerHTML: '' };
global.window = global; global.document = { getElementById: id => id === 'centralaBox' ? box : null, addEventListener(){} };
Object.assign(global, i18nVrstva(process.env.UI));   // 22. 11. 2026 (krok 2d): súbory centrály plnej verzie volajú Tx() a I18N
for (const f of ['centrala_pohlad.js', 'centrala_zapnutie.js', 'centrala.js']) vm.runInThisContext(fs.readFileSync(process.env.UI + '/' + f, 'utf8'), f);
global.M = { el(){}, btn(){}, api(){}, toast(){}, dvakrat(){}, st: {}, screen(){} }; Object.assign(global, i18nVrstva(process.env.UI));
vm.runInThisContext(fs.readFileSync(process.env.UI + '/m/m_nastavenia.js', 'utf8'), 'm_nastavenia.js');
const out = {};
for (const [meno, d] of JSON.parse(fs.readFileSync(0, 'utf8'))) {
  Centrala.draw(d);
  const text = box.innerHTML.replace(/ title="[^"]*"/g, '').replace(/<pre[^>]*>[\s\S]*?<\/pre>/g, '').replace(/<[^>]+>/g, ' ');
  out[meno] = { text, html: box.innerHTML, mobil: [d.instalacia.dovod, (d.stav.okno || {}).dovod, d.zapis.chyba, (d.zapnutie.ukony || {}).prihlas_dovod].map(M.nastavenia.cisti) };
}
console.log(JSON.stringify(out));
"""
        r = subprocess.run([node, "-e", skript], input=json.dumps(polohy, ensure_ascii=False), capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(BASE, "ui")))
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        out = json.loads(r.stdout)
        self.assertEqual(len(out), 7)
        for meno, o in out.items():
            for zle in ZAKAZANE:
                self.assertNotIn(zle, o["text"], (meno, zle, o["text"][max(0, o["text"].find(zle) - 150):o["text"].find(zle) + 60])); self.assertFalse([t for t in o["mobil"] if zle in t], (meno, zle))
            self.assertIn("cen-zhr-veta", o["html"], meno)
            self.assertNotIn("centrála je vypnutá", o["text"], meno); self.assertNotIn("Táto inštalácia centrálu nemá.", o["text"], meno)   # žiadne dve tvrdenia naraz
        self.assertIn("Zostávajú 4 kroky", out["nezapnuta"]["text"]); self.assertIn("Všetko je pripravené", out["pripravena"]["text"])
        self.assertIn("Prihlásiť sa teraz nedá: prihlásenie z obrazovky je v tejto inštalácii vypnuté.", out["prihlasenie vypnute"]["text"])
        self.assertIn("mimo balíka", out["mimo bezi"]["text"]); self.assertNotIn("žiadny zákaz", out["mimo bezi"]["text"])
        self.assertIn("nastavenie inštalácie má neznámu hodnotu „nezmysel“ – služba sa správa ako pri hodnote „centrála“.", out["chybna hodnota"]["text"])
        self.assertNotIn("Zapnutie centrály", out["balik nie je"]["text"])  # bez balíka nie je čo zapínať – stav hovorí veta navrchu
        html = out["nezapnuta"]["html"]                                    # zapnutie hneď pod stavom, nad tabuľkou „Kto robí čo“
        self.assertLess(html.index("cen-zhr-veta"), html.index("Zapnutie centrály")); self.assertLess(html.index("Zapnutie centrály"), html.index("Kto robí čo"))

    def test_zdroj_obrazoviek_bez_nazvov_nastaveni(self):
        for subor in (("centrala.js",), ("centrala_zapnutie.js",), ("centrala_pohlad.js",), ("m", "m_nastavenia.js"), ("m", "m_centrala_zapnutie.js"), ("m", "m_centrala.js")):
            kod = re.sub(r"/\*.*?\*/", "", ui(*subor), flags=re.S)
            kod = "\n".join(re.sub(r"\s//.*$", "", riadok) for riadok in kod.splitlines())
            for zle in ("tmux", "centrala."):
                self.assertNotIn(zle, kod, (subor, zle))
            self.assertNotIn("style=", kod, subor)
            self.assertLessEqual(len(ui(*subor).splitlines()), 250, subor)


class TCesta(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("centrala_cesta")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("INSERT OR REPLACE INTO users(id, name, email, role) VALUES (1, 'správca', 's@example.com', 'admin')")
        self.conn.execute("INSERT OR REPLACE INTO users(id, name, email, role) VALUES (2, 'bežný', 'b@example.com', 'user')")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_dlazdica_portalu_len_spravcovi(self):
        with mock.patch.dict(db.LOCAL_DEFAULTS, {"portal.dlazdice": []}):
            spravca, bezny, neznamy = (portal.prehlad(self.conn, u)["dlazdice"] for u in (1, 2, 99))
            t = [x for x in spravca if x["id"] == "centrala"]
            self.assertEqual(len(t), 1)
            self.assertEqual((t[0]["typ"], t[0]["nazov"], t[0]["m"]), ("pohlad", "Centrála", "centrala")); self.assertTrue(t[0]["popis"] and len(t[0]["popis"]) <= 70)
            self.assertEqual([x["id"] for x in spravca][-2:], ["centrala", "settings"])          # pred Nastaveniami
            for dl in (bezny, neznamy):
                self.assertNotIn("centrala", [x["id"] for x in dl]); self.assertEqual(dl[-1]["id"], "settings")
            self.assertEqual(portal.nastav_uvod(self.conn, 1, "centrala")["uvod"], "centrala")   # správca si ju môže dať ako úvodnú stránku
            with self.assertRaises(ValueError):
                portal.nastav_uvod(self.conn, 2, "centrala")
            self.conn.execute("UPDATE users SET role='user' WHERE id=1"); self.conn.commit()     # odobratá rola → dlaždica aj úvodná stránka preč
            self.assertEqual(portal.prehlad(self.conn, 1)["uvod"], "")

    def test_nespravca_403(self):
        for h in (_H("user"), _H("")):
            self.assertEqual(h.get(), (403, {"ok": False, "error": "forbidden"}))
            self.assertEqual(h.post("zrus_znamenie", id="x", ts=1)[0], 403)

    def test_zapojenie_suborov(self):
        self.assertEqual(routes_static.STATIC["/centrala_pohlad.js"][0], "centrala_pohlad.js"); self.assertEqual(routes_static.STATIC["/m/m_centrala.js"][0], "m/m_centrala.js")
        index, mindex = ui("index.html"), ui("m", "index.html")
        self.assertLess(index.index('<script src="centrala.js">'), index.index('<script src="centrala_pohlad.js">'))
        self.assertLess(mindex.index('<script src="/m/m_nastavenia.js">'), mindex.index('<script src="/m/m_centrala.js">')); self.assertLess(mindex.index('<script src="/m/m_centrala.js">'), mindex.index('<script src="/m/m_start.js">'))
        app = ui("app.js")
        self.assertIn("CentralaPohlad.navItem()", app); self.assertIn("state.view==='centrala'", app)
        self.assertLess(app.index("CentralaPohlad.navItem()"), app.index("id:'settings'"))     # položka menu nad Nastaveniami
        pohlad = ui("centrala_pohlad.js")
        for text in ("C.admin ? { id: 'centrala'", "Túto časť vidí len správca.", "má vlastnú položku v menu", 'data-view="centrala"', "/api/auth/me"):
            self.assertIn(text, pohlad, text)
        self.assertIn("M.ma('centrala')", ui("m", "m_viac.js")); self.assertIn("=== 'admin' && M.ma('centrala')", ui("m", "m_viac.js"))
        self.assertIn("M.go('centrala')", ui("m", "m_nastavenia.js")); self.assertIn("Túto časť vidí len správca.", ui("m", "m_centrala.js"))
        self.assertIn(".cen-odkaz-b { min-height: 44px", ui("styles.css")); self.assertIn(".m-cen-veta", ui("m", "m.css"))
        self.assertIn("/api/centrala", __import__("src.api.routes_v6b", fromlist=["x"]).TOKEN_NEVER)


if __name__ == "__main__":
    unittest.main()
