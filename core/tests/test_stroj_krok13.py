"""Hardvér a systém – krok 13 plánu v2: platnosť certifikátu webu a malé grafy za 14 a 90 dní
(src/modules/stroj_certifikat.py, src/modules/stroj_grafy.py, scripts/stroj_sken.py, obrazovky).
ŽIADNE spojenie von v testoch nevznikne: spojenie je vždy nahradené záchytom (parameter `spoj` / `certifikat`), a navyše sú počas
každého testu nahradené socket.socket.connect, socket.create_connection, ssl.SSLContext.wrap_socket a urllib.request.urlopen
počítadlom – test na konci overí, že k sieti nesiahlo nič. Certifikáty sú vymyslené (poskladané v teste, žiadny skutočný), skeny
tiež; všetko sa zapisuje do tests/_tmp. Žiadna správa neodíde (OFFICE_AI_NOTIFY je "0").
C1 bez verejnej adresy s https: žiadne spojenie, žiadny riadok          C2 vypínač vypnutý / nenastavený / neplatný: žiadne spojenie
C3 do 14 dní oranžová, do 3 dní červená, vypršaný červená, prah sa dá prepísať, úkon, upozornenie
C4 zlyhanie spojenia nezhodí sken a ukáže „nedá sa zistiť“              C5 len sken z časovača; výsledok ukáže až ďalší sken
C6 spojenie: len meno, port a limit; nič sa neposiela                   C7 starý výsledok a výsledok inej adresy neplatia
C8 čítanie dátumu z certifikátu (oba tvary dátumu, chybný tvar)
G1 rady sedia so známymi dennými súbormi                                G2 málo údajov = veta, nie prázdny graf
G3 grafy nič nezapisujú a chybný súbor ich nezhodí                      U1 obrazovky v node (plná aj mobil)
Z1 čistota nových súborov a zapojenie"""
import contextlib
import datetime
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import time
import unittest
import urllib.request
from unittest import mock

from tests import helpers
from tests.test_stroj_stav import PRAHY, T0, riadok, sken
from src.modules import stroj_certifikat as C, stroj_grafy as G, stroj_stav, stroj_ukony, stroj_upozornenia, stroj_verzie as V

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEN, GB = 86400, 1024 ** 3
WEB = "portal.skusobna-instalacia.sk"          # vymyslené meno – nikdy sa naň nespája (spojenie je v testoch nahradené)

from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402 – jazyková vrstva (22. 11. 2026): ui/m/m_stroj.js volá Tx() a I18N

NODE = VRSTVA + r"""
const fs = require('fs'), vm = require('vm');
const U = JSON.parse(fs.readFileSync(0, 'utf8')), UI = process.env.UI, src = f => fs.readFileSync(UI + '/' + f, 'utf8');
function plna(grafy) { const box = Object.assign({ console, setTimeout }, i18nVrstva(UI)); box.window = box; vm.runInNewContext((grafy ? src('grafy.js') : '') + '\n' + src('stroj.js'), box); return box.Stroj; }
class P {
  constructor(t, c, x) { this.tag = t; this.className = c || ''; this.t = x == null ? '' : String(x); this.deti = []; this.innerHTML = ''; }
  append(...xs) { for (const x of xs) this.deti.push(typeof x === 'string' ? new P('#text', '', x) : x); }
  set textContent(v) { this.deti = []; this.t = v == null ? '' : String(v); }
  get textContent() { return [this.t, ...this.deti.map(d => d.textContent)].filter(Boolean).join(' '); }
  vsetky(von = []) { von.push(this); for (const d of this.deti) d.vsetky(von); return von; }
}
function mobil(grafy) {
  const M = { el: (t, c, x) => new P(t, c, x), btn: (c, x) => new P('button', c, x), api: async () => null, toast: () => {}, st: { user: { role: 'admin' }, cur: 'stroj' }, screen: () => {} };
  const box = Object.assign({ M, console, Set }, i18nVrstva(UI)); box.window = box;
  vm.runInNewContext((grafy ? src('grafy.js') : '') + '\n' + src('m/m_stroj.js'), box);
  return d => { const main = new P('main'); M.stroj.kresli(main, d, ''); const v = main.vsetky();
    return { text: main.textContent, kresby: v.filter(x => x.innerHTML).map(x => [x.className, x.innerHTML]), triedy: [...new Set(v.map(x => x.className))], tabulky: v.filter(x => x.tag === 'table').length }; };
}
const out = { plna: {}, mobil: {}, bez: {} }, S = plna(true), m = mobil(true);
for (const k of Object.keys(U)) { out.plna[k] = S.html(U[k]); out.mobil[k] = m(U[k]); }
out.bez.plna = plna(false).html(U.plny); out.bez.mobil = mobil(false)(U.plny);
console.log(JSON.stringify(out));
"""


def citaj(*cesta):
    with open(os.path.join(*cesta), encoding="utf-8") as f:
        return f.read()


def _prvok(znacka, obsah):
    n = len(obsah)
    dlzka = bytes([n]) if n < 128 else bytes([0x80 | ((n.bit_length() + 7) // 8)]) + n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([znacka]) + dlzka + obsah


def certifikat(plati_do, dlhy_rok=False, verzia=True):
    """Vymyslený certifikát v tvare DER s daným koncom platnosti (krátky tvar dátumu s dvojciferným rokom, alebo dlhý so štvorciferným)."""
    od = _prvok(0x17, time.strftime("%y%m%d%H%M%SZ", time.gmtime(plati_do - 90 * DEN)).encode())
    do = _prvok(0x18, time.strftime("%Y%m%d%H%M%SZ", time.gmtime(plati_do)).encode()) if dlhy_rok else _prvok(0x17, time.strftime("%y%m%d%H%M%SZ", time.gmtime(plati_do)).encode())
    telo = (_prvok(0xA0, _prvok(2, b"\x02")) if verzia else b"") + _prvok(2, b"\x01") + _prvok(0x30, b"") + _prvok(0x30, b"v" * 300) + _prvok(0x30, od + do) + _prvok(0x30, b"") + _prvok(0x30, b"k" * 90)
    return _prvok(0x30, _prvok(0x30, telo) + _prvok(0x30, b"") + _prvok(3, b"\0" + b"p" * 64))


def strom(priecinok):
    """Odtlačok priečinka: názvy, veľkosti a časy zmeny všetkých súborov."""
    out = {}
    for koren, _d, subory in os.walk(priecinok):
        for s in subory:
            st = os.stat(os.path.join(koren, s))
            out[os.path.relpath(os.path.join(koren, s), priecinok)] = (st.st_size, st.st_mtime_ns)
    return out


class TStrojKrok13(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, "stroj_krok13")
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.makedirs(self.tmp)
        self.dir = os.path.join(self.tmp, "skeny-stroja")
        os.makedirs(os.path.join(self.dir, "skeny"))
        self.local = {"stroj.priecinok": self.dir, V.KLUC: "1", C.KLUC_ADRESA: "https://%s" % WEB}
        self.volania = []
        zakaz = AssertionError("test sa pokúsil o spojenie von")
        self.siet = [mock.Mock(side_effect=zakaz) for _ in range(4)]
        self.zaplaty = [mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "0"}), mock.patch.object(socket.socket, "connect", self.siet[0]),
                        mock.patch.object(socket, "create_connection", self.siet[1]), mock.patch.object(ssl.SSLContext, "wrap_socket", self.siet[2]),
                        mock.patch.object(urllib.request, "urlopen", self.siet[3])]
        for z in self.zaplaty:
            z.start()

    def tearDown(self):
        for s in self.siet:                               # skutočné spojenie von nevzniklo v žiadnom teste
            s.assert_not_called()
        for z in reversed(self.zaplaty):
            z.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ── pomôcky ──
    def zachyt(self, der=None, chyba=None):
        def spoj(host, port, limit):
            self.volania.append((host, port, limit))
            if chyba:
                raise chyba
            return der
        return spoj

    def over(self, plati_do=None, teraz=T0, zdroj="casovac", local=None, **k):
        if plati_do is not None:
            k["der"] = certifikat(plati_do)
        return C.over(self.local if local is None else local, self.dir, zdroj, teraz=teraz, spoj=self.zachyt(**k))

    def sken(self, local=None):
        """Vymyslený sken, ktorý nesie to, čo by zber prečítal z priečinka skenov (nastavenie adresy + posledný výsledok)."""
        s = sken()
        s["certifikat"] = C.citaj(stroj_stav.nastavenia(self.local if local is None else local)["certifikat"], self.dir)
        return s

    def vyh(self, teraz=T0, local=None, prahy=None):
        return stroj_stav.vyhodnot(self.sken(local), prahy or PRAHY, teraz)

    def cert(self, **k):
        return riadok(self.vyh(**k), "Certifikát webu")

    def ma_riadok(self, v):
        return any(r["nazov"].startswith("Certifikát webu") for r in v["riadky"])

    def skript(self):
        spec = importlib.util.spec_from_file_location("stroj_sken_skript_krok13", os.path.join(ROOT, "scripts", "stroj_sken.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def beh(self, argv, s, base, certifikat):
        out = io.StringIO()
        zber = lambda cfg: dict(s, certifikat=C.citaj(cfg.get("certifikat"), cfg.get("priecinok")))   # to isté, čo robí skutočný zber
        with contextlib.redirect_stdout(out):
            kod = self.skript().main(argv, zber=zber, base=base, env={}, system="Linux", odosli=lambda t: True, stiahni=lambda a, l: b"{}", certifikat=certifikat)
        return kod, out.getvalue()

    def instalacia(self, **navyse):
        base = os.path.join(self.tmp, "inst")
        os.makedirs(os.path.join(base, "config"), exist_ok=True)
        with open(os.path.join(base, "config", "local-defaults.json"), "w", encoding="utf-8") as f:
            json.dump(dict({"stroj.priecinok": self.dir}, **navyse), f)
        return base

    def dnesny(self):
        """Vymyslený sken s dnešným časom (skript berie čas overenia zo skutočných hodín)."""
        s, teraz = sken(), int(time.time())
        s.update(cas_ts=teraz, cas=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(teraz)))
        s["zalohy"]["posledna_ts"] = teraz - 3600
        return s, teraz

    def den(self, pred_dni, volne_gb=None, pamat=None, zataz=None, text=None):
        """Zapíše denný súbor skenu spred `pred_dni` dní (len údaje, ktoré grafy čítajú). → dátum súboru."""
        datum = (datetime.date.fromtimestamp(T0) - datetime.timedelta(days=pred_dni)).isoformat()
        d = {"cas_ts": T0 - pred_dni * DEN, "ulozisko": {"body": [] if volne_gb is None else [{"volne": int(volne_gb * GB)}, {"volne": int((volne_gb + 100) * GB)}, {"sietovy": True}]},
             "pamat": {"dostupna_pct": pamat, "zataz15_na_jadro": zataz}}
        with open(os.path.join(self.dir, "skeny", "sken-%s.json" % datum), "w", encoding="utf-8") as f:
            f.write(json.dumps(d) if text is None else text)
        return datum

    # ── C1 ──
    def test_c1_bez_verejnej_adresy_ziadne_spojenie_ziadny_riadok(self):
        for adresa in (None, "", "http://%s" % WEB, "https://", "https://office.example.com", "https://web.example", "https://localhost:8443", "ftp://%s" % WEB,
                       "https://zle meno.sk", "https://%s:99999" % WEB, 5):
            local = dict(self.local, **{C.KLUC_ADRESA: adresa}) if adresa is not None else {k: v for k, v in self.local.items() if k != C.KLUC_ADRESA}
            self.assertIsNone(C.nastavenie(local), adresa); self.assertIsNone(stroj_stav.nastavenia(local)["certifikat"], adresa)
            self.assertEqual(self.over(T0 + 30 * DEN, local=local), {"overene": 0, "dovod": "inštalácia nemá verejnú adresu s https"}, adresa)
            self.assertIsNone(self.sken(local)["certifikat"], adresa)
            self.assertFalse(self.ma_riadok(self.vyh(local=local)), adresa)                # bez verejnej adresy sa riadok neukáže
        self.assertEqual(self.volania, []); self.assertFalse(os.path.exists(os.path.join(self.dir, C.SUBOR)))
        self.assertFalse(self.ma_riadok(stroj_stav.vyhodnot(sken(), PRAHY, T0)))           # starší sken bez údaja riadok nemá
        self.assertEqual(stroj_stav.nastavenia(self.local)["chyby"], [])
        self.assertEqual(C.nastavenie(self.local), {"host": WEB, "port": 443, "rezim": "zapnute"})
        self.assertEqual(C.nastavenie(dict(self.local, **{C.KLUC_ADRESA: "HTTPS://%s:8443/cesta/" % WEB.upper()})), {"host": WEB, "port": 8443, "rezim": "zapnute"})
        self.assertEqual(stroj_stav.sken_cfg("/srv/x", stroj_stav.nastavenia(self.local))["certifikat"]["host"], WEB)

    # ── C2 ──
    def test_c2_vypnute_overenie_ziadne_spojenie(self):
        for hodnota, rezim, dovod in (("0", "vypnute", "overenie je vypnuté nastavením inštalácie"), (None, "nenastavene", "overenie nie je nastavené"),
                                      (1, "neplatne", "nastavenie overenia má neplatnú hodnotu")):
            local = {k: v for k, v in self.local.items() if k != V.KLUC}
            if hodnota is not None:
                local[V.KLUC] = hodnota
            self.assertEqual(C.nastavenie(local)["rezim"], rezim)
            self.assertEqual(self.over(T0 + 30 * DEN, local=local), {"overene": 0, "dovod": dovod})
            r = self.cert(local=local)
            self.assertEqual((r["skupina"], r["hodnota"], r["stav"]), ("Služby a časovače", "nedá sa zistiť", "neviem"))
            self.assertIn(dovod, r["veta"]); self.assertIn(V.KLUC, r["veta"])
        self.assertEqual(self.volania, []); self.assertFalse(os.path.exists(os.path.join(self.dir, C.SUBOR)))
        # vypnuté overenie neplatí ani so starším výsledkom z času, keď bolo zapnuté
        self.assertEqual(self.over(T0 + 30 * DEN), {"overene": 1, "dovod": ""})
        self.assertEqual(self.cert(local=dict(self.local, **{V.KLUC: "0"}))["stav"], "neviem"); self.assertEqual(self.cert()["stav"], "ok")

    # ── C3 ──
    def test_c3_prahy_14_a_3_dni(self):
        self.assertEqual(stroj_stav.PRAHY[C.PRAH], ("dní do konca platnosti certifikátu webu", (14, 3), "<=", "dní"))
        for dni, stav in ((120, "ok"), (15, "ok"), (14, "pozor"), (4, "pozor"), (3, "zle"), (1, "zle"), (0, "zle"), (-2, "zle")):
            self.assertEqual(self.over(T0 + dni * DEN), {"overene": 1, "dovod": ""}, dni)
            r = self.cert()
            self.assertEqual((r["skupina"], r["nazov"], r["stav"]), ("Služby a časovače", "Certifikát webu", stav), dni)
            if dni > 0:
                self.assertEqual(r["hodnota"], "platí do %s (ešte %d %s)" % (stroj_ukony.datum(T0 + dni * DEN), dni, stroj_ukony.dni_slovo(dni)), dni)
            self.assertIn(WEB, r["veta"]); self.assertIn("nič sa pri tom neposiela", r["veta"])
        self.assertIn("vypršalo %s (pred 2 dňami)" % stroj_ukony.datum(T0 - 2 * DEN), self.cert()["hodnota"])
        self.over(T0); self.assertIn("dnes je posledný deň", self.cert()["hodnota"])
        self.assertEqual(self.volania[0], (WEB, 443, 5)); self.assertEqual(len(self.volania), 9)
        d = json.loads(citaj(self.dir, C.SUBOR))
        self.assertEqual((d["ok"], d["plati_do_ts"], d["host"], d["port"], d["cas_ts"]), (True, T0, WEB, 443, T0))
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.dir, C.SUBOR)).st_mode), 0o600)
        # dni sa počítajú ku dňu vyhodnotenia, nie ku dňu overenia: ten istý výsledok o dva dni neskôr
        self.over(T0 + 16 * DEN); self.assertEqual(self.cert()["stav"], "ok"); self.assertEqual(self.cert(teraz=T0 + 2 * DEN)["stav"], "pozor")
        # prah sa dá prepísať nastavením inštalácie; neplatný prah je viditeľná chyba
        vlastne = stroj_stav.nastavenia(dict(self.local, **{"stroj.prahy": {C.PRAH: [30, 10]}}))
        self.assertEqual((vlastne["prahy"][C.PRAH], vlastne["chyby"]), ([30, 10], []))
        self.assertEqual(self.cert(prahy=vlastne["prahy"])["stav"], "pozor")
        self.assertTrue(stroj_stav.nastavenia(dict(self.local, **{"stroj.prahy": {C.PRAH: [3, 14]}}))["chyby"])
        # oranžová aj červená: celkový stav, úkon v „Čo treba spraviť“ (bez príkazu – spôsob obnovy závisí od brány webu)
        self.over(T0 + 10 * DEN); v = self.vyh()
        self.assertEqual(v["stav"], "pozor"); u = [x for x in v["ukony"] if x["ukon"] == "Obnov bezpečnostný certifikát webu"]
        self.assertEqual((len(u), u[0]["stav"], u[0]["prikaz"]), (1, "pozor", None)); self.assertIn("brána webu", u[0]["poznamka"]); self.assertIn("Certifikát webu: platí do", u[0]["veta"])
        self.over(T0 + 2 * DEN); v = self.vyh()
        self.assertEqual((v["stav"], [x["stav"] for x in v["ukony"]]), ("zle", ["zle"])); self.assertIn("Treba zasiahnuť: Certifikát webu.", v["veta"])
        # červený riadok ide do upozornenia správcovi ako každý iný
        local, spravy = dict(self.local, **{"stroj.upozornenia": "1"}), []
        stroj_stav.uloz(self.sken(), stroj_stav.nastavenia(local), "casovac")
        self.assertEqual(stroj_upozornenia.po_skene(local, self.dir, "casovac", teraz=T0, odosli=lambda t: spravy.append(t) or True)["odoslane"], 1)
        self.assertIn("Certifikát webu", spravy[0]); self.assertIn("Obnov bezpečnostný certifikát webu", spravy[0])

    # ── C4 ──
    def test_c4_zlyhanie_spojenia_nezhodi_sken(self):
        for chyba, der, dovod in ((OSError("sieť je nedostupná"), None, "na vlastnú adresu sa nepodarilo spojiť"), (socket.gaierror("meno"), None, "na vlastnú adresu sa nepodarilo spojiť"),
                                  (ConnectionRefusedError(), None, "na vlastnú adresu sa nepodarilo spojiť"), (TimeoutError(), None, "web na vlastnej adrese neodpovedal do 5 s"),
                                  (ssl.SSLError("x"), None, "web na vlastnej adrese neponúkol šifrované spojenie s certifikátom"), (RuntimeError("x"), None, "overenie zlyhalo (RuntimeError)"),
                                  (None, b"toto nie je certifikat", "certifikát nemá očakávaný tvar"), (None, None, "certifikát nemá očakávaný tvar"),
                                  (None, b"\x30" * (C.DER_MAX + 1), "certifikát nemá očakávaný tvar")):
            self.assertEqual(C.over(self.local, self.dir, "casovac", teraz=T0, spoj=self.zachyt(der=der, chyba=chyba)), {"overene": 0, "dovod": dovod}, dovod)
            d = json.loads(citaj(self.dir, C.SUBOR))
            self.assertEqual((d["ok"], d["dovod"], "plati_do_ts" in d), (False, dovod, False))
            v = self.vyh(); r = riadok(v, "Certifikát webu")
            self.assertEqual((r["hodnota"], r["stav"], v["stav"]), ("nedá sa zistiť", "neviem", "ok"), dovod)     # sivá – celkový stav nezhoršuje ani nezlepšuje
            self.assertIn("sa nepodarilo: " + dovod, r["veta"]); self.assertFalse([x for x in v["ukony"] if "certifikát" in x["ukon"]])
        # spojenie, ktoré neodpovie, zastaví limit – sken naň nečaká
        with mock.patch.object(C, "LIMIT_S", 0.2):
            zac = time.monotonic()
            self.assertEqual(C.over(self.local, self.dir, "casovac", teraz=T0, spoj=lambda h, p, l: time.sleep(3))["overene"], 0)
            self.assertLess(time.monotonic() - zac, 2)
        # celý beh z časovača: spojenie zlyhá → sken je zapísaný, návratový kód 0
        base, (s, _t) = self.instalacia(**{V.KLUC: "1", C.KLUC_ADRESA: "https://%s" % WEB}), self.dnesny()
        kod, out = self.beh(["--zdroj", "casovac"], s, base, self.zachyt(chyba=OSError("bez siete")))
        self.assertEqual(kod, 0); self.assertIn("Sken zapísaný", out); self.assertIn("stav: v poriadku", out)
        self.assertEqual(json.loads(citaj(self.dir, C.SUBOR))["ok"], False)
        self.assertIn("certifikat overeny=0 dovod=na vlastnú adresu sa nepodarilo spojiť", citaj(self.dir, "sken.log"))
        # zápis výsledku zlyhá (priečinok skenov zmizol) → žiadna výnimka
        self.assertEqual(C.over(self.local, os.path.join(self.tmp, "nie-je"), "casovac", teraz=T0, spoj=self.zachyt(der=certifikat(T0)))["overene"], 0)
        with mock.patch.object(stroj_stav, "_zapis", side_effect=OSError("disk")):
            self.assertIn("overenie zlyhalo (OSError", self.over(T0 + DEN)["dovod"])

    # ── C5 ──
    def test_c5_len_sken_z_casovaca_a_vysledok_az_dalsi_sken(self):
        for zdroj in ("tlacidlo", "instalator", "hlasenia", "aktualizacia", "rucne"):
            self.assertEqual(self.over(T0 + 30 * DEN, zdroj=zdroj), {"overene": 0, "dovod": "sken nespustil denný časovač"}, zdroj)
        self.assertEqual(self.volania, []); self.assertFalse(os.path.exists(os.path.join(self.dir, C.SUBOR)))
        base, (s, teraz) = self.instalacia(**{V.KLUC: "1", C.KLUC_ADRESA: "https://%s:8443" % WEB}), self.dnesny()
        spoj = self.zachyt(der=certifikat(teraz + 10 * DEN))
        for zdroj in ("tlacidlo", "hlasenia", "aktualizacia", "rucne"):
            self.assertEqual(self.beh(["--zdroj", zdroj], s, base, spoj)[0], 0, zdroj)
        self.assertEqual(self.volania, [])
        r = riadok(json.loads(citaj(self.dir, "posledny.json"))["vyhodnotenie"], "Certifikát webu")
        self.assertEqual(r["stav"], "neviem"); self.assertIn("Overenie zatiaľ neprebehlo", r["veta"])
        # sken z časovača: najprv sa uloží sken (ešte bez výsledku), až potom spojenie; výsledok ukáže ďalší sken (aj z tlačidla)
        self.assertEqual(self.beh(["--zdroj", "casovac"], s, base, spoj)[0], 0)
        self.assertEqual(self.volania, [(WEB, 8443, 5)])
        self.assertEqual(riadok(json.loads(citaj(self.dir, "posledny.json"))["vyhodnotenie"], "Certifikát webu")["stav"], "neviem")
        self.assertEqual(self.beh(["--zdroj", "tlacidlo"], s, base, spoj)[0], 0)
        self.assertEqual(len(self.volania), 1)
        p = json.loads(citaj(self.dir, "posledny.json")); r = riadok(p["vyhodnotenie"], "Certifikát webu")
        self.assertEqual((r["stav"], p["vyhodnotenie"]["stav"]), ("pozor", "pozor")); self.assertIn("(ešte 10 dní)", r["hodnota"]); self.assertIn(WEB + ":8443", r["veta"])
        self.assertEqual(p["certifikat"]["host"], WEB)
        # s --dir (skúšky nad iným priečinkom) a bez náhrady spojenia sa skript nespája vôbec
        skutocne = mock.Mock(side_effect=AssertionError("skutočné spojenie"))
        with mock.patch.object(C, "spoj", skutocne):
            self.assertEqual(self.beh(["--zdroj", "casovac", "--dir", self.dir], s, base, None)[0], 0)
            self.assertEqual(self.beh(["--zdroj", "casovac"], s, base, None)[0], 0)
        skutocne.assert_not_called()

    # ── C6 ──
    def test_c6_spojenie_len_meno_port_limit_a_nic_sa_neposiela(self):
        self.over(T0 + 30 * DEN, local=dict(self.local, **{C.KLUC_ADRESA: "https://%s:8443/app?x=1#y" % WEB}))
        self.assertEqual(self.volania, [(WEB, 8443, C.LIMIT_S)]); self.assertEqual(C.LIMIT_S, 5)
        # skutočná funkcia spojenia nad náhradou siete: jedno spojenie na meno a port, prečítanie certifikátu, nič sa neposiela
        der, sifrovane, spojenie, ctx = certifikat(T0 + 30 * DEN), mock.MagicMock(), mock.MagicMock(), mock.MagicMock()
        sifrovane.__enter__.return_value.getpeercert.return_value = der
        ctx.wrap_socket.return_value = sifrovane
        with mock.patch.object(socket, "create_connection", return_value=spojenie) as cc, mock.patch.object(ssl, "create_default_context", return_value=ctx):
            self.assertEqual(C.spoj(WEB, 443, 5), der)
        cc.assert_called_once_with((WEB, 443), timeout=5)
        ctx.wrap_socket.assert_called_once_with(spojenie.__enter__.return_value, server_hostname=WEB)
        self.assertEqual([c[0] for c in sifrovane.__enter__.return_value.method_calls], ["getpeercert"])
        self.assertEqual(spojenie.__enter__.return_value.method_calls, [])                 # na spojení sa nič neposiela ani nečíta
        text = citaj(ROOT, "src", "modules", "stroj_certifikat.py")
        for zakazane in ("urllib.request", "urlopen", ".send(", ".sendall(", ".write(", "http.client", "subprocess", "open("):
            self.assertNotIn(zakazane, text, zakazane)
        self.assertEqual(text.count("create_connection("), 1); self.assertEqual(text.count("wrap_socket("), 1)

    # ── C7 ──
    def test_c7_stary_vysledok_a_ina_adresa(self):
        self.over(T0 + 60 * DEN)
        self.assertEqual(self.cert(teraz=T0 + 3 * DEN)["stav"], "ok")
        r = self.cert(teraz=T0 + 3 * DEN + 60)
        self.assertEqual(r["stav"], "neviem"); self.assertIn("je staršie než 3 dni", r["veta"])
        for adresa in ("https://iny.skusobna-instalacia.sk", "https://%s:8443" % WEB):                    # výsledok inej adresy sa nepoužije
            r = self.cert(local=dict(self.local, **{C.KLUC_ADRESA: adresa}))
            self.assertEqual(r["stav"], "neviem"); self.assertIn("Overenie zatiaľ neprebehlo", r["veta"])
        for text in ("", "{", "[1]", json.dumps({"host": WEB, "port": 443, "cas_ts": "včera", "ok": True, "plati_do_ts": T0}),
                     json.dumps({"host": WEB, "port": 443, "cas_ts": T0, "ok": True, "plati_do_ts": None})):       # nečitateľný alebo neúplný súbor
            with open(os.path.join(self.dir, C.SUBOR), "w", encoding="utf-8") as f:
                f.write(text)
            self.assertEqual(self.cert()["stav"], "neviem", text)

    # ── C8 ──
    def test_c8_datum_z_certifikatu(self):
        for ts in (T0, T0 + 400 * DEN + 12345, T0 - 20 * 365 * DEN):
            for dlhy in (False, True):
                for verzia in (False, True):
                    self.assertEqual(C.koniec_platnosti(certifikat(ts, dlhy, verzia)), ts, (ts, dlhy, verzia))
        self.assertEqual(time.gmtime(C.koniec_platnosti(certifikat(T0 - 30 * 365 * DEN)))[0], 1997)             # krátky tvar: roky 50–99 patria do minulého storočia
        dobry = certifikat(T0)
        for zly in (b"", None, "text", dobry[:40], dobry[:-10], b"\x30\x84" + b"\xff" * 4 + dobry, dobry.replace(b"Z", b"X"), _prvok(0x30, _prvok(0x30, _prvok(2, b"\x01")))):
            with self.assertRaises(ValueError):
                C.koniec_platnosti(zly)

    # ── G1 ──
    def test_g1_rady_sedia_s_dennymi_subormi(self):
        ocakavane = {}
        for i in range(20):
            if i == 5:
                continue                                                                               # deň bez skenu
            ocakavane[self.den(i, 40 + i * 0.5, None if i == 7 else 30.0 + i, round(0.1 * i, 2))] = (40 + i * 0.5, None if i == 7 else 30.0 + i, round(0.1 * i, 2))
        pred = strom(self.dir)
        g = G.rady(self.dir, T0 + 600)
        self.assertEqual(strom(self.dir), pred)                                                        # len číta
        self.assertEqual(g["popisy"], [{"kluc": "volne_gb", "nazov": "Voľné miesto na disku", "jednotka": "GB"}, {"kluc": "pamat_pct", "nazov": "Dostupná pamäť", "jednotka": "%"},
                                       {"kluc": "zataz", "nazov": "Zaťaženie na jadro (15 min)", "jednotka": ""}])
        self.assertEqual([(o["dni"], len(o["datumy"]), o["merani"], o["veta"]) for o in g["okna"]], [(14, 14, 13, None), (90, 90, 19, None)])
        dnes = datetime.date.fromtimestamp(T0)
        for o in g["okna"]:
            self.assertEqual(o["datumy"], [(dnes - datetime.timedelta(days=i)).isoformat() for i in range(o["dni"] - 1, -1, -1)])
            for j, kluc in enumerate(("volne_gb", "pamat_pct", "zataz")):
                self.assertEqual(o["rady"][kluc], [ocakavane[d][j] if d in ocakavane else None for d in o["datumy"]], (o["dni"], kluc))
        o14, o90 = g["okna"]
        self.assertEqual(o14["rady"]["volne_gb"][-1], 40.0); self.assertIsNone(o14["rady"]["volne_gb"][-6]); self.assertIsNone(o14["rady"]["pamat_pct"][-8])
        self.assertEqual(o90["rady"]["volne_gb"][:70], [None] * 70); self.assertEqual(o90["rady"]["volne_gb"][70], 49.5)   # najmenej voľného miesta z meraných diskov
        json.dumps(g)                                                                                  # obrazovke idú len čísla, dátumy a pevné názvy
        self.assertEqual({type(v) for o in g["okna"] for r in o["rady"].values() for v in r}, {float, type(None)})
        self.assertEqual((G.OKNA, G.MIN_BODOV), ((14, 90), 3))

    # ── G2 ──
    def test_g2_malo_udajov_je_veta(self):
        g = G.rady(self.dir, T0)
        self.assertEqual([(o["merani"], o["rady"]) for o in g["okna"]], [(0, None), (0, None)])
        self.assertEqual(g["okna"][0]["veta"], "Zatiaľ málo údajov – graf za 14 dní potrebuje aspoň 3 dni so skenom, zatiaľ nie je žiadny.")
        self.den(0, 50, 50.0, 0.1)
        self.assertEqual(G.rady(self.dir, T0)["okna"][1]["veta"], "Zatiaľ málo údajov – graf za 90 dní potrebuje aspoň 3 dni so skenom, zatiaľ je 1.")
        self.den(1, 51, 50.0, 0.1)
        g = G.rady(self.dir, T0)
        self.assertEqual([o["rady"] for o in g["okna"]], [None, None]); self.assertIn("zatiaľ sú 2.", g["okna"][0]["veta"])
        # tri dni so skenom: graf za 14 dní áno; graf za 90 dní až keď denné súbory siahajú ďalej než 14 dní
        self.den(13, 52, None, 0.3)
        g = G.rady(self.dir, T0)
        self.assertIsNone(g["okna"][0]["veta"]); self.assertEqual(g["okna"][0]["rady"]["volne_gb"], [52.0] + [None] * 11 + [51.0, 50.0])
        self.assertIsNone(g["okna"][0]["rady"]["pamat_pct"])                                           # rad s menej než troma údajmi sa nekreslí
        self.assertEqual(g["okna"][1]["rady"], None)
        self.assertEqual(g["okna"][1]["veta"], "Zatiaľ málo údajov – denné skeny nesiahajú ďalej než 14 dní dozadu; graf za 90 dní by ukazoval to isté čo graf za 14 dní.")
        self.den(14, 53, 40.0, 0.4)
        g = G.rady(self.dir, T0)
        self.assertIsNone(g["okna"][1]["veta"]); self.assertEqual(g["okna"][1]["rady"]["volne_gb"][-15:-12], [53.0, 52.0, None])
        self.den(95, 99, 99.0, 9.0)                                                                    # starší než najdlhšie okno sa neráta
        self.assertEqual(G.rady(self.dir, T0)["okna"][1]["merani"], 4)

    # ── G3 ──
    def test_g3_chybny_subor_nezhodi_a_prehlad(self):
        for i in range(1, 6):
            self.den(i, 60 - i, 40.0, 0.2)
        self.den(6, text="{ toto nie je json"); self.den(7, text="[1, 2]"); divne = [self.den(8, text=json.dumps({"ulozisko": "x", "pamat": [1], "cas_ts": True}))]
        divne.append(self.den(9, text=json.dumps({"ulozisko": {"body": [{"volne": "veľa"}, {"volne": -5}, {"volne": True}, 7]}, "pamat": {"dostupna_pct": "x", "zataz15_na_jadro": False}})))
        with open(os.path.join(self.dir, "skeny", "poznamka.txt"), "w", encoding="utf-8") as f:
            f.write("x")
        g = G.rady(self.dir, T0)
        self.assertEqual(g["okna"][0]["merani"], 7)                                                    # tri súbory sú slovníky bez údajov, dva sa nedajú čítať
        self.assertEqual(g["okna"][0]["rady"]["volne_gb"], [None] * 8 + [55.0, 56.0, 57.0, 58.0, 59.0, None])
        with mock.patch.object(G, "SUBOR_MAX", 10):                                                    # priveľký súbor sa nečíta
            self.assertEqual(G.rady(self.dir, T0)["okna"][0]["merani"], 0)
        for zle in (None, "", os.path.join(self.tmp, "nie-je")):
            self.assertEqual([o["merani"] for o in G.rady(zle, T0)["okna"]], [0, 0])
        with mock.patch.object(G, "_rady", side_effect=RuntimeError("x")):
            self.assertIsNone(G.rady(self.dir, T0))
        # prehľad pre obrazovku: grafy len so skenom; služba pridá aj dnešný denný súbor
        for datum in divne:                                                                            # súbory s cudzím tvarom údajov sú skúška pre grafy, nie pre kartu História
            os.unlink(os.path.join(self.dir, "skeny", "sken-%s.json" % datum))
        self.assertNotIn("grafy", stroj_stav.prehlad(self.local, T0)); self.assertNotIn("grafy", stroj_stav.prehlad({}, T0))
        stroj_stav.uloz(sken(), stroj_stav.nastavenia(self.local), "casovac")
        pred = strom(self.dir)
        d = stroj_stav.prehlad(self.local, T0 + 600)
        self.assertEqual(strom(self.dir), pred)
        self.assertEqual((d["grafy"]["okna"][0]["rady"]["volne_gb"][-1], d["grafy"]["okna"][0]["rady"]["pamat_pct"][-1], d["grafy"]["okna"][0]["rady"]["zataz"][-1]), (50.0, 50.0, 0.12))

    # ── U1 ──
    def test_u1_obrazovky_plna_aj_mobil(self):
        self.over(T0 + 10 * DEN)
        stroj_stav.uloz(self.sken(), stroj_stav.nastavenia(self.local), "casovac")
        malo = stroj_stav.prehlad(self.local, T0 + 600)                                                # jediný denný súbor
        for i in range(1, 20):
            self.den(i, 50 + i, 30.5, 0.25)
        plny = stroj_stav.prehlad(self.local, T0 + 600)
        cast = json.loads(json.dumps(plny)); cast["grafy"]["okna"][0]["rady"]["zataz"] = None        # jeden rad s málo údajmi
        stary = {k: v for k, v in plny.items() if k != "grafy"}                                       # odpoveď staršej služby
        vstup = {"plny": plny, "malo": malo, "cast": cast, "stary": stary, "bez_grafov": dict(plny, grafy=None), "chyba": {"ok": False, "error": "forbidden"}}
        if not shutil.which("node"):   # 20. 11. 2026: čistý systém program node nemá → test sa preskočí, nie zlyhá (vzor test_f18_flow)
            self.skipTest("chýba program node (kontrola obrazoviek)")
        p = subprocess.run([shutil.which("node"), "-e", NODE], input=json.dumps(vstup), capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(ROOT, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout.strip().splitlines()[-1])
        h, m = o["plna"], o["mobil"]
        d0, d13 = datetime.date.fromtimestamp(T0), datetime.date.fromtimestamp(T0) - datetime.timedelta(days=13)
        cisla = "%d. %d. 63 GB → %d. %d. 50 GB · najmenej 50 GB · najviac 63 GB" % (d13.day, d13.month, d0.day, d0.month)
        # certifikát: bežný riadok skenu a úkon na oboch obrazovkách
        for text in ("Certifikát webu", "(ešte 10 dní)", "Obnov bezpečnostný certifikát webu", "Certifikát obnovuje brána webu", WEB):
            self.assertIn(text, h["plny"], text); self.assertIn(text, m["plny"]["text"], text)
        # grafy: šesť kresieb (tri údaje × dve okná), pod každou čísla
        self.assertEqual(h["plny"].count("Vývoj za 14 a 90 dní"), 1); self.assertEqual(h["plny"].count('<svg class="vg"'), 6); self.assertEqual(h["plny"].count('class="vg-ciara"'), 6)
        self.assertEqual(len(m["plny"]["kresby"]), 6); self.assertEqual({k[0] for k in m["plny"]["kresby"]}, {"vy-graf"}); self.assertTrue(all('class="vg-ciara"' in k[1] for k in m["plny"]["kresby"]))
        for text in ("Voľné miesto na disku", "Dostupná pamäť", "Zaťaženie na jadro (15 min)", cisla, "30,5 %", "0,25 → ", "najmenej 0,12 · najviac 0,25"):
            self.assertIn(text, h["plny"], text); self.assertIn(text, m["plny"]["text"], text)
        self.assertIn("Posledných 14 dní", h["plny"]); self.assertIn("Posledných 90 dní", h["plny"]); self.assertIn("dní so skenom: 14", h["plny"]); self.assertIn("dní so skenom: 20", h["plny"])
        self.assertIn("Vývoj – posledných 14 dní", m["plny"]["text"]); self.assertIn("Vývoj – posledných 90 dní", m["plny"]["text"]); self.assertEqual(m["plny"]["tabulky"], 0)
        self.assertEqual(len(re.findall(r"data-str-act=", h["plny"])), 1)                              # jediná akcia obrazovky ostáva sken
        # málo údajov: veta namiesto grafu – žiadna kresba, žiadny prázdny graf
        for k, viet in (("malo", 2),):
            self.assertEqual(h[k].count("<svg"), 0); self.assertEqual(m[k]["kresby"], [])
            self.assertEqual(h[k].count("Zatiaľ málo údajov – graf za"), viet); self.assertEqual(m[k]["text"].count("Zatiaľ málo údajov – graf za"), viet)
            self.assertIn("zatiaľ je 1.", h[k]); self.assertIn("Vývoj za 14 a 90 dní", h[k])
        self.assertEqual(h["cast"].count("<svg"), 5); self.assertEqual(len(m["cast"]["kresby"]), 5)
        self.assertEqual(h["cast"].count("Zatiaľ málo údajov."), 1); self.assertEqual(m["cast"]["text"].count("Zatiaľ málo údajov."), 1)
        # staršia odpoveď služby, grafy None a chyba obrazovku nezhodia a kartu neukážu
        for k in ("stary", "bez_grafov", "chyba"):
            self.assertNotIn("Vývoj", h[k], k); self.assertNotIn("Vývoj", m[k]["text"], k); self.assertEqual(h[k].count("<svg"), 0)
        self.assertIn("Certifikát webu", h["stary"])
        # bez spoločného kreslenia grafov (súbor sa nenačítal) ostávajú čísla
        self.assertEqual(o["bez"]["plna"].count("<svg"), 0); self.assertIn(cisla, o["bez"]["plna"]); self.assertEqual(o["bez"]["mobil"]["kresby"], []); self.assertIn(cisla, o["bez"]["mobil"]["text"])
        # mobil: žiadna nová trieda – len triedy, ktoré mobilný štýl má, a trieda kresby s pevnými hodnotami
        mcss, vcss = citaj(ROOT, "ui", "m", "m.css"), citaj(ROOT, "ui", "vysledky.css")
        nove = set(m["plny"]["triedy"]) - set(m["stary"]["triedy"])
        self.assertEqual(nove, {"vy-graf"})
        for trieda in ("m-card", "m-lbl", "m-sub", "m-str-r", "m-str-n"):
            self.assertIn("." + trieda + "{", mcss, trieda); self.assertIn(trieda, m["plny"]["triedy"])
        for pravidlo in (".vy-graf { margin: 4px 0; }", "svg.vg { display:block; width:100%; height:48px; }", ".vy, .str-grafy, .m-main { --vg-a:"):
            self.assertIn(pravidlo, vcss, pravidlo)
        for subor in ("ui/m/m_stroj.js", "ui/stroj.js"):
            self.assertNotIn("style=", citaj(ROOT, subor), subor); self.assertNotIn("var(--", citaj(ROOT, subor), subor)
        html = citaj(ROOT, "ui", "m", "index.html")
        self.assertIn('src="/grafy.js"', html); self.assertIn('href="/vysledky.css"', html); self.assertIn("grafy.js", citaj(ROOT, "ui", "index.html"))

    # ── Z1 ──
    def test_z1_cistota_a_zapojenie(self):
        for rel in ("src/modules/stroj_certifikat.py", "src/modules/stroj_grafy.py", "tests/test_stroj_krok13.py"):
            text = citaj(ROOT, rel)
            self.assertIsNone(re.search(r"(?<!\d)\d{9,13}(?!\d)", text), rel)
            self.assertNotIn("/" + "home/", text, rel)
            self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", text), rel)
            self.assertIsNone(re.search(r"(?<!\d)(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}", text), rel)
        for rel, najviac in (("src/modules/stroj_certifikat.py", 250), ("src/modules/stroj_grafy.py", 250), ("src/modules/stroj_stav.py", 800), ("src/modules/stroj_sken.py", 800),
                             ("src/modules/stroj_ukony.py", 800), ("scripts/stroj_sken.py", 250), ("ui/stroj.js", 250), ("ui/m/m_stroj.js", 250), ("ui/grafy.js", 250)):
            self.assertLessEqual(len(citaj(ROOT, rel).splitlines()), najviac, rel)
        for rel, n in (("src/modules/stroj_certifikat.py", 5), ("src/modules/stroj_grafy.py", 3)):
            self.assertGreaterEqual(citaj(ROOT, rel).count("# HARDCODED"), n, rel)
        self.assertEqual((C.LIMIT_S, C.PLATNOST_DNI, C.PORT, C.ZDROJ), (5, 3, 443, "casovac"))
        # grafy nepoznajú sieť ani databázu a nič nezapisujú; sken a vyhodnotenie nové moduly volajú
        text = citaj(ROOT, "src", "modules", "stroj_grafy.py")
        for zakazane in ("socket", "urllib", "src.store", "_zapis", "os.remove", "os.unlink", '"w"', "subprocess"):
            self.assertNotIn(zakazane, text, zakazane)
        self.assertNotIn("src.store", citaj(ROOT, "src", "modules", "stroj_certifikat.py"))
        self.assertIn("stroj_certifikat.citaj(", citaj(ROOT, "src", "modules", "stroj_sken.py")); self.assertIn("stroj_certifikat.riadok(", citaj(ROOT, "src", "modules", "stroj_stav.py"))
        self.assertIn("stroj_grafy.rady(", citaj(ROOT, "src", "modules", "stroj_stav.py")); self.assertIn("stroj_certifikat.over(", citaj(ROOT, "scripts", "stroj_sken.py"))
        self.assertNotIn("stroj_certifikat.over(", citaj(ROOT, "src", "modules", "stroj_stav.py") + citaj(ROOT, "src", "modules", "stroj_sken.py") + citaj(ROOT, "src", "api", "routes_stroj.py"))
        vzor = citaj(ROOT, "config", "local-defaults.example.json")
        self.assertIn("certifikat_dni", vzor); self.assertIn("certifikat.json", vzor)
        self.assertIsNone(C.nastavenie(json.loads(vzor)))                                              # vzorová adresa z príkladu nastavení nie je adresou inštalácie


if __name__ == "__main__":
    unittest.main()
