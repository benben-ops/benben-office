"""Centrála – krok 3 (19. 11. 2026): časť „Zapnutie centrály“ – src/modules/centrala_zapnutie.py (stav), centrala_zapnutie_ukony.py (úkony)
a cesta /api/centrala. Všetko nad dočasnou inštaláciou v tests/_tmp/zapnutie: náhradné skripty balíka, náhradné príkazy systemctl, loginctl,
tmux a bun, dočasný domovský priečinok a dočasný priečinok nastavení programu Claude. Žiadny skutočný systemctl ani tmux, žiadny program
claude (jeho „cesta“ je obyčajný nespustiteľný súbor), žiadna sieť, nič sa neposiela."""
import json
import logging
import os
import shutil
import stat
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from src.store import db   # noqa: E402
from src.api import routes_centrala, routes_static, routes_v6b   # noqa: E402
from src.modules import ai_motor, centrala, centrala_instalacia as ci, centrala_parovanie, centrala_zapnutie as cz, centrala_zapnutie_ukony as uk   # noqa: E402

KLUC = "12345678:AAH" + "x" * 30 + "_-9"          # vymyslený kľúč v tvare kľúča robota
KLUC2 = "87654321:BBQ" + "y" * 32
UDAJE = {"nazov": "Skúšobná kancelária", "oslovenie": "pani Jana", "jazyk": "slovenčina"}   # tri údaje do inštrukcií centrály (vymyslené)
PRIPRAV = "zapni --priprav\nzapni --nainstaluj-doplnok\n"                                  # stopa úkonu Pripraviť: súbory a hneď aj doplnok
ZAPNI = r'''#!/bin/sh
# náhrada zapni-centralu.sh: zapisuje stopu a robí len to, čo testy potrebujú, v dočasnej inštalácii
echo "zapni $*" >> "$OFFICE_ROOT/stopa"
C="$OFFICE_ROOT/controller"; U="$HOME/.config/systemd/user"
case "$1" in
  --priprav) mkdir -p "$C/.claude" "$U"
     [ -e "$C/CLAUDE.md" ] || printf '# instrukcie %s\n(%s) Jazyk: %s\n' "${CENTRALA_NAZOV:-{{NAZOV_INSTALACIE\}\}}" "${CENTRALA_OSLOVENIE:-{{OSLOVENIE_SPRAVCU\}\}}" "${CENTRALA_JAZYK:-{{JAZYK\}\}}" > "$C/CLAUDE.md"
     printf '%s' '{"enabledPlugins": {"telegram@claude-plugins-official": true}, "permissions": {"deny": ["a", "b", "c"]}}' > "$C/.claude/settings.local.json"
     : > "$U/benben-office-controller.service"; echo "vytvorené: súbory centrály" ;;
  --dopln-instrukcie) [ -n "${CENTRALA_NAZOV:-}" ] && [ -n "${CENTRALA_OSLOVENIE:-}" ] && [ -n "${CENTRALA_JAZYK:-}" ] || { echo "CHYBA: chýba hodnota"; exit 1; }
     cp "$C/CLAUDE.md" "$C/CLAUDE.md.bak-skuska"
     sed -i -e "s/{{NAZOV_INSTALACIE}}/$CENTRALA_NAZOV/" -e "s/{{OSLOVENIE_SPRAVCU}}/$CENTRALA_OSLOVENIE/" -e "s/{{JAZYK}}/$CENTRALA_JAZYK/" -e '/{{PAMAT/d' "$C/CLAUDE.md"
     echo "controller/CLAUDE.md: doplnené" ;;
  --nainstaluj-doplnok) [ -e "$OFFICE_ROOT/zlyhaj-doplnok" ] && { echo "CHYBA: inštalácia doplnku zlyhala"; exit 1; }
     mkdir -p "$CLAUDE_CONFIG_DIR/plugins/cache/claude-plugins-official/telegram/0.0.7"; : > "$CLAUDE_CONFIG_DIR/plugins/cache/claude-plugins-official/telegram/0.0.7/server.ts"
     echo "doplnok Telegram je nainštalovaný pre projekt centrály" ;;
  --nastav-okno) [ -e "$OFFICE_ROOT/zlyhaj-nastav" ] && { echo "CHYBA: zápis nastavenia zlyhal"; exit 1; }
     printf '{"centrala.tmux_session": "%s", "centrala.permissions_file": "%s", "ine": "x"}' "$2" "$C/.claude/settings.local.json" > "$OFFICE_ROOT/core/config/local-defaults.json"
     echo "centrala.tmux_session → $2" ;;
  --zapni-sluzbu) [ -e "$OFFICE_ROOT/zlyhaj" ] && { echo "CHYBA: služba sa nezapla"; exit 1; }
     : > "$OFFICE_ROOT/bezi"; echo "active" ;;
  *) exit 2 ;;
esac
'''
VYPNI = r'''#!/bin/sh
echo "vypni $*" >> "$OFFICE_ROOT/stopa"
[ "$1" = "--ano" ] || exit 2
rm -f "$OFFICE_ROOT/bezi"
printf '{"centrala.tmux_session": "", "ine": "x"}' > "$OFFICE_ROOT/core/config/local-defaults.json"
echo "služba zastavená a vypnutá"
'''
PRIKAZ = '#!/bin/sh\necho "{meno} $*" >> "{koren}/prikazy"\n{telo}\n'
TELA = {"tmux": '[ "$1" = has-session ] && [ -e "{koren}/bezi" ] && exit 0\nexit 1',
        "systemctl": '[ "$1 $2" = "--user is-active" ] || exit 9\n[ -e "{koren}/bezi" ] && {{ echo active; exit 0; }}\necho inactive; exit 3',
        "loginctl": '[ "$1" = show-user ] || exit 9\necho "Linger=no"', "bun": "exit 0"}


def _subor(cesta, obsah="x", prava=0o600):
    os.makedirs(os.path.dirname(cesta), exist_ok=True)
    with open(cesta, "w", encoding="utf-8") as f:
        f.write(obsah)
    os.chmod(cesta, prava)


class _H:
    def __init__(self, role="admin", via=None):
        self._u, self.out = {"id": 1, "name": "t", "email": "t@x", "role": role}, None
        if via:
            self._u["via"] = via

    def _auth_user(self):
        return self._u

    def get(self):
        assert routes_centrala.handle_get(self, "/api/centrala")
        return self.out

    def post(self, action, **extra):
        assert routes_centrala.handle_post(self, "/api/centrala", dict(action=action, **extra))
        return self.out

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.text = body
        self.out = (code, json.loads(body) if body else None)


class Zaklad(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("zapnutie")
        db.init_db()
        self.d = os.path.join(helpers.TMP_DIR, "zapnutie")
        shutil.rmtree(self.d, ignore_errors=True)
        self.koren, self.domov, self.bin = (os.path.join(self.d, x) for x in ("inst", "domov", "bin"))
        self.jadro, self.setup, self.ctrl = (os.path.join(self.koren, x) for x in ("core", os.path.join("install", "controller-setup"), "controller"))
        self.claude = os.path.join(self.domov, "nastavenia-claude")
        for p in (os.path.join(self.jadro, "src"), os.path.join(self.jadro, "config"), os.path.join(self.ctrl, "skripty"), self.setup, self.bin, self.claude):
            os.makedirs(p)
        self.nastavenia = os.path.join(self.jadro, "config", "local-defaults.json")
        _subor(os.path.join(self.setup, "zapni-centralu.sh"), ZAPNI, 0o700); _subor(os.path.join(self.setup, "vypni-centralu.sh"), VYPNI, 0o700)
        _subor(os.path.join(self.setup, "start-controller.sh"), "#!/bin/sh\nexit 0\n", 0o700)
        for meno, telo in TELA.items():
            _subor(os.path.join(self.bin, meno), PRIKAZ.format(meno=meno, koren=self.koren, telo=telo.format(koren=self.koren)), 0o700)
        self.program = os.path.join(self.bin, "program-claude"); _subor(self.program, "nespustiteľný súbor", 0o600)   # „program claude“ sa nikdy nespúšťa
        self.stopa, self.prikazy, self.kluc = os.path.join(self.koren, "stopa"), os.path.join(self.koren, "prikazy"), os.path.join(self.claude, "channels", "telegram", ".env")
        self.pristup = os.path.join(self.claude, "channels", "telegram", "access.json")
        p = mock.patch.object(centrala_parovanie, "OVERENIE_S", 0); p.start(); self.addCleanup(p.stop)
        prog = lambda m: "/bin/bash" if m == "bash" else (os.path.join(self.bin, m) if os.path.isfile(os.path.join(self.bin, m)) else None)   # noqa: E731
        env = {"HOME": self.domov, "CLAUDE_CONFIG_DIR": self.claude, "OFFICE_LOCAL_DEFAULTS": self.nastavenia}
        prazdne = {"centrala.tmux_session": "", "centrala.permissions_file": "", "centrala.docs_dir": "", "centrala.setup_dir": ""}
        for p in (mock.patch.dict(os.environ, env), mock.patch.dict(db.APP_DEFAULTS, prazdne), mock.patch.dict(db.LOCAL_DEFAULTS, prazdne),
                  mock.patch.object(cz, "_jadro", lambda: self.jadro), mock.patch.object(cz, "_prog", prog), mock.patch.object(cz, "_ucet", lambda: "ucet-sluzby"),
                  mock.patch.object(cz, "_skupiny", lambda: {"ucet-sluzby", "users"}), mock.patch.object(centrala, "_tmux", lambda: os.path.join(self.bin, "tmux")),
                  mock.patch.object(ai_motor, "binary", lambda: self.program)):
            p.start(); self.addCleanup(p.stop)
        os.environ.pop("TELEGRAM_STATE_DIR", None)

    def citaj(self, cesta):
        if not os.path.exists(cesta):
            return ""
        with open(cesta, encoding="utf-8") as f:
            return f.read()

    def ma_centralu(self, okno="skuska"):
        p = mock.patch.dict(db.APP_DEFAULTS, {ci.KEY: okno}); p.start(); self.addCleanup(p.stop)

    def priprav_vsetko(self, sparovane=True):
        """Stav „pripravené“: prihlásenie, kľúč, súbory centrály, doplnok a (ak sparovane) spárovaný účet Telegram sú na mieste (riadky 1–4 splnené)."""
        _subor(os.path.join(self.claude, ".credentials.json"), "{}")
        self.assertEqual(_H().post("priprav", **UDAJE)[1]["ukon"]["ok"], True)      # Pripraviť hneď nainštaluje aj doplnok (náhradný skript)
        self.assertEqual(_H().post("uloz_kluc_robota", hodnota=KLUC)[1]["ukon"]["ok"], True)
        if sparovane:
            _subor(self.pristup, json.dumps({"dmPolicy": "allowlist", "allowFrom": ["1234567"], "groups": {}, "pending": {}}))

    def audit(self):
        conn = db.get_conn()
        try:
            return [dict(r) for r in conn.execute("SELECT actor, action, ok, target, detail FROM audit_log WHERE action LIKE 'centrala_%' ORDER BY id")]
        finally:
            conn.close()


class TStav(Zaklad):
    def test_balik_chyba(self):
        shutil.rmtree(self.setup)
        s = cz.stav()
        self.assertEqual((s["rezim"], s["riadky"], s["poistky"]), ("balik_chyba", [], [])); self.assertEqual(s["veta"], "balík zapnutia nie je v tejto inštalácii")
        self.assertFalse(any(v for k, v in s["ukony"].items() if k != "zapni_dovod"))
        for akcia, extra in (("priprav", {}), ("uloz_kluc_robota", {"hodnota": KLUC}), ("zapni", {"okno": "skuska"}), ("vypni", {})):
            kod, r = _H().post(akcia, **extra)
            self.assertEqual((kod, r["ok"]), (409, False), akcia); self.assertIn("balík zapnutia nie je", r["error"])
        self.assertFalse(os.path.exists(self.stopa)); self.assertFalse(os.path.exists(self.kluc))

    def test_balik_cudzej_instalacie_alebo_iny_subor_nastaveni(self):
        os.rename(self.jadro, os.path.join(self.koren, "jadro"))
        with mock.patch.object(cz, "_jadro", lambda: os.path.join(self.koren, "jadro")):
            self.assertEqual(cz.stav()["rezim"], "balik_chyba")            # skripty balíka by zapisovali do <koreň>/core – tá tu nie je
        os.rename(os.path.join(self.koren, "jadro"), self.jadro)
        self.assertEqual(cz.stav()["rezim"], "balik")
        with mock.patch.dict(os.environ, {"OFFICE_LOCAL_DEFAULTS": os.path.join(self.d, "iny.json")}):
            s = cz.stav(); self.assertEqual(s["rezim"], "balik_chyba"); self.assertIn("iného súboru", s["veta"])
        with mock.patch.dict(db.APP_DEFAULTS, {"centrala.setup_dir": os.path.join(self.d, "niet")}):
            self.assertEqual(cz.stav()["rezim"], "balik_chyba")            # nastavenie centrala.setup_dir má prednosť pred odvodením

    def test_mimo_balika_len_stav(self):
        self.ma_centralu()                                                 # centrála podľa nastavenia je, súbor služby balíka neexistuje
        s = cz.stav()
        self.assertEqual((s["rezim"], s["veta"], s["riadky"]), ("mimo_balika", "centrála nebeží – spustená mimo balíka", []))
        self.assertFalse(any(v for k, v in s["ukony"].items() if k != "zapni_dovod")); self.assertEqual([p["id"] for p in s["poistky"]], ["ucet", "povolenia", "odosielatelia"])
        _subor(os.path.join(self.koren, "bezi"))
        kod, d = _H().get()
        self.assertEqual((kod, d["zapnutie"]["rezim"], d["zapnutie"]["veta"]), (200, "mimo_balika", "centrála beží – spustená mimo balíka"))
        with mock.patch.object(centrala, "_tmux", lambda: None):
            self.assertEqual(cz.stav()["veta"], "stav centrály sa nedá zistiť – spustená mimo balíka")
        for akcia, extra in (("priprav", {}), ("uloz_kluc_robota", {"hodnota": KLUC, "nahradit": True}), ("zapni", {"okno": "skuska"}), ("vypni", {})):
            kod, r = _H().post(akcia, **extra)
            self.assertEqual(kod, 409, akcia); self.assertIn("mimo balíka", r["error"])
        self.assertFalse(os.path.exists(self.stopa)); self.assertFalse(os.path.exists(self.kluc)); self.assertTrue(os.path.exists(os.path.join(self.koren, "bezi")))
        self.assertNotIn("systemctl", self.citaj(self.prikazy)); self.assertNotIn("loginctl", self.citaj(self.prikazy))   # mimo balíka sa číta len okno

    def test_cista_instalacia_potom_pripravene(self):
        s = cz.stav()
        self.assertEqual((s["rezim"], s["veta"]), ("balik", "centrála je vypnutá – úlohy kancelárie robí služba"))
        self.assertEqual([r["id"] for r in s["riadky"]], ["program", "robot", "subory", "doplnok", "zotrvanie", "centrala"])
        self.assertEqual([r["splnene"] for r in s["riadky"]], [False] * 6); self.assertTrue(all(r["text"] and r["kto"] for r in s["riadky"]))
        u = s["ukony"]; self.assertEqual((u["priprav"], u["kluc"], u["kluc_existuje"], u["zapni"], u["vypni"]), (True, True, False, False, False)); self.assertIn("najprv treba splniť", u["zapni_dovod"])
        self.assertEqual(s["prikaz_zotrvanie"], "sudo loginctl enable-linger ucet-sluzby"); self.assertNotIn("parovanie", s)   # ručný postup v termináli už nie je
        self.assertEqual((u["polia_instrukcii"], u["dopln_instrukcie"], u["doplnok"], u["doplnok_dovod"], u["sparuj"], u["len_povolenych"]), (True, False, False, "najprv stlač Pripraviť", True, False))
        self.assertEqual((s["doplnok_pripraveny"], s["sparovanie"], s["prikaz_okno"]), (False, {"hotove": False, "cakaju": 0, "bezi": False}, ""))
        self.assertEqual(_H().post("zapni", okno="skuska")[0], 409); self.assertFalse(os.path.exists(self.stopa))   # Zapnúť až po riadkoch 1–3 a doplnku
        self.priprav_vsetko()
        s = cz.stav()
        self.assertEqual([r["splnene"] for r in s["riadky"]], [True, True, True, True, False, False])
        u = s["ukony"]; self.assertEqual((u["priprav"], u["kluc_existuje"], u["zapni"], u["vypni"], u["zapni_dovod"]), (False, True, True, False, ""))
        self.assertEqual({p["id"]: p["stav"] for p in s["poistky"]}, {"ucet": "ok", "povolenia": "ok", "odosielatelia": "ok"}); self.assertIn("3 zákazov", s["poistky"][1]["text"])
        self.assertEqual(_H().post("priprav")[0], 409)                     # už nie je čo pripraviť
        os.chmod(self.kluc, 0o644)
        self.assertFalse(cz.stav()["riadky"][1]["splnene"])                 # kľúč s inými právami než 600 nie je „splnené“
        _subor(os.path.join(self.claude, "settings.json"), json.dumps({"enabledPlugins": {cz.DOPLNOK: True}}))
        r4 = cz.stav()["riadky"][3]; self.assertFalse(r4["splnene"]); self.assertIn("na úrovni účtu", r4["text"])

    def test_poistky_upozornenia(self):
        with mock.patch.object(cz, "_skupiny", lambda: {"users", "sudo"}):
            p = {x["id"]: x for x in cz.stav()["poistky"]}
        self.assertEqual((p["ucet"]["stav"], p["povolenia"]["stav"], p["odosielatelia"]["stav"]), ("pozor", "pozor", "pozor"))
        self.assertIn("sudo", p["ucet"]["text"]); self.assertIn("chýba", p["povolenia"]["text"])
        self.assertNotIn("sudo ", self.citaj(self.prikazy))                 # skupiny sa zisťujú zo zoznamu, nič sa nespúšťa

    def test_program_claude_sa_nespusta_a_kluc_sa_necita(self):
        self.priprav_vsetko()
        skutocny = open
        def strazca(cesta, *a, **k):                                        # zoznam prístupu doplnku sa číta (von idú len počty – tests/test_centrala_doplnenie.py), kľúč a prihlásenie nie
            if os.path.basename(str(cesta)) in (".env", ".credentials.json"):
                raise AssertionError("obsah súboru sa nesmie čítať: " + os.path.basename(str(cesta)))
            return skutocny(cesta, *a, **k)
        with mock.patch("builtins.open", strazca), mock.patch.object(ai_motor, "_run", side_effect=AssertionError("claude sa nesmie spustiť")):
            self.assertEqual(_H().get()[1]["zapnutie"]["rezim"], "balik")
        self.assertEqual(self.citaj(self.program), "nespustiteľný súbor"); self.assertNotIn("claude", self.citaj(self.prikazy))


class TKluc(Zaklad):
    def test_ulozenie_prava_a_ziadny_unik(self):
        zachytene = []
        class Zachyt(logging.Handler):
            def emit(self, rec):
                zachytene.append(rec.getMessage() + " " + repr(rec.args))
        zh = Zachyt(level=logging.DEBUG); logging.getLogger().addHandler(zh); self.addCleanup(logging.getLogger().removeHandler, zh)
        h = _H(); kod, d = h.post("uloz_kluc_robota", hodnota="  " + KLUC + " \n")
        self.assertEqual((kod, d["ukon"]["ok"], d["ukon"]["druh"]), (200, True, "uloz_kluc_robota"))
        self.assertEqual(self.citaj(self.kluc), "TELEGRAM_BOT_TOKEN=" + KLUC + "\n")
        self.assertEqual(stat.S_IMODE(os.stat(self.kluc).st_mode), 0o600); self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.kluc)).st_mode), 0o700)
        self.assertEqual(os.listdir(os.path.dirname(self.kluc)), [".env"])   # dočasný súbor neostal
        a = self.audit()
        self.assertEqual([(x["action"], x["ok"], x["detail"]) for x in a], [("centrala_uloz_kluc_robota", 1, "novy")])
        for miesto, text in (("odpoveď", h.text), ("audit", json.dumps(a)), ("súbor záznamu", self.citaj(os.path.join(helpers.TMP_DIR, "actions.log"))), ("log", "\n".join(zachytene))):
            self.assertNotIn(KLUC, text, miesto); self.assertNotIn(KLUC.split(":")[1], text, miesto)
        self.assertTrue(cz.stav()["riadky"][1]["splnene"])

    def test_zly_tvar_odmietnuty(self):
        for zly in ("", None, 12345, "abc", "123:kratke", "12345678:" + "x" * 30 + " medzera", "12345678:" + "x" * 30 + "\nDRUHY=1", ["x"], KLUC + "$(id)"):
            h = _H(); kod, r = h.post("uloz_kluc_robota", hodnota=zly)
            self.assertEqual((kod, r["ok"]), (400, False), repr(zly)); self.assertIn("nemá tvar", r["error"])
            if isinstance(zly, str) and len(zly) > 8:
                self.assertNotIn(zly, h.text)
        self.assertFalse(os.path.exists(self.kluc)); self.assertNotIn(KLUC, json.dumps(self.audit()))

    def test_prepis_len_s_priznakom(self):
        self.assertTrue(_H().post("uloz_kluc_robota", hodnota=KLUC)[1]["ukon"]["ok"])
        for priznak in ({}, {"nahradit": False}, {"nahradit": "ano"}, {"nahradit": 1}):
            kod, r = _H().post("uloz_kluc_robota", hodnota=KLUC2, **priznak)
            self.assertEqual(kod, 409, priznak); self.assertIn("už uložený", r["error"])
        self.assertIn(KLUC, self.citaj(self.kluc))
        h = _H(); kod, d = h.post("uloz_kluc_robota", hodnota=KLUC2, nahradit=True)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True)); self.assertEqual(self.citaj(self.kluc), "TELEGRAM_BOT_TOKEN=" + KLUC2 + "\n")
        self.assertEqual(stat.S_IMODE(os.stat(self.kluc).st_mode), 0o600); self.assertNotIn(KLUC2, h.text); self.assertEqual(self.audit()[-1]["detail"], "nahradeny")

    def test_chyba_zapisu_bez_hodnoty(self):
        _subor(os.path.join(self.claude, "channels"), "súbor namiesto priečinka")
        h = _H(); kod, d = h.post("uloz_kluc_robota", hodnota=KLUC)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, False)); self.assertIn("nepodarilo uložiť", d["ukon"]["error"]); self.assertNotIn(KLUC, h.text + json.dumps(self.audit()))


class TOpravnenie(Zaklad):
    def test_nespravca_a_pristupovy_kluc_rozhrania(self):
        self.priprav_vsetko(); pred = self.citaj(self.stopa)
        for akcia, extra in (("priprav", {}), ("uloz_kluc_robota", {"hodnota": KLUC2, "nahradit": True}), ("zapni", {"okno": "skuska"}), ("vypni", {})):
            self.assertEqual(_H("user").post(akcia, **extra)[0], 403, akcia)
            self.assertEqual(_H("admin", via="token").post(akcia, **extra)[0], 403, akcia)
        self.assertEqual(_H("user").get()[0], 403)
        self.assertIn("/api/centrala", routes_v6b.TOKEN_NEVER)             # prístupový kľúč rozhrania sa k POST na túto cestu nedostane vôbec
        self.assertEqual(self.citaj(self.stopa), pred); self.assertIn(KLUC, self.citaj(self.kluc)); self.assertFalse(ci.ma())
        self.assertEqual(_H().post("hocico")[0], 400)


class TZapnutie(Zaklad):
    def test_zapnutie_nacitanie_bez_restartu_a_vypnutie(self):
        self.priprav_vsetko()
        self.assertFalse(ci.ma())
        for zly in ("zlý názov", "a" * 41, "x;rm", "../x"):
            self.assertEqual(_H().post("zapni", okno=zly)[0], 400, zly)
        self.assertEqual(self.citaj(self.stopa), PRIPRAV)                    # neplatný názov nič nespustil
        h = _H(); kod, d = h.post("zapni", okno="skuska")
        self.assertEqual(kod, 200); self.assertEqual((d["ukon"]["ok"], d["ukon"]["error"]), (True, ""), d["ukon"]); self.assertIn("active", d["ukon"]["vystup"])
        self.assertEqual(self.citaj(self.stopa), PRIPRAV + "zapni --nastav-okno skuska\nzapni --zapni-sluzbu\n")
        self.assertTrue(ci.ma()); self.assertEqual(db.APP_DEFAULTS["centrala.tmux_session"], "skuska")           # načítané bez reštartu jadra
        self.assertEqual(db.APP_DEFAULTS["centrala.permissions_file"], os.path.join(self.ctrl, ".claude", "settings.local.json")); self.assertNotIn("ine", db.APP_DEFAULTS)
        z = d["zapnutie"]; self.assertEqual((z["rezim"], z["veta"], z["okno"]), ("balik", "centrála beží", "skuska")); self.assertTrue(z["riadky"][5]["splnene"])
        self.assertEqual((z["ukony"]["zapni"], z["ukony"]["vypni"], z["ukony"]["zapni_dovod"]), (False, True, "centrála už beží"))
        self.assertTrue(d["instalacia"]["ma"]); self.assertEqual(d["stav"]["okno"]["stav"], "bezi")                 # zvyšok karty hneď ráta s centrálou
        a = self.audit()[-1]; self.assertEqual((a["action"], a["ok"], a["actor"]), ("centrala_zapni", 1, "ui")); self.assertIn("okno=skuska", a["detail"])
        self.assertEqual(_H().post("uloz_kluc_robota", hodnota=KLUC2, nahradit=True)[0], 409)                       # kľúč sa pri bežiacej centrále nemení
        self.assertEqual(_H().post("zapni", okno="skuska")[0], 409)
        kod, d = _H().post("vypni")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True)); self.assertTrue(self.citaj(self.stopa).endswith("vypni --ano\n"))
        self.assertFalse(ci.ma()); self.assertEqual(db.APP_DEFAULTS["centrala.tmux_session"], ""); self.assertFalse(d["instalacia"]["ma"])
        self.assertEqual((d["zapnutie"]["rezim"], d["zapnutie"]["ukony"]["vypni"], d["zapnutie"]["ukony"]["zapni"]), ("balik", False, True))
        self.assertEqual(_H().post("vypni")[0], 409)
        prikazy = self.citaj(self.prikazy)
        self.assertTrue(all(r.startswith(("tmux has-session", "systemctl --user is-active", "loginctl show-user")) for r in prikazy.splitlines()), prikazy)

    def test_zlyhanie_sluzby_nastavenie_ostava_a_da_sa_vypnut(self):
        self.priprav_vsetko(); _subor(os.path.join(self.koren, "zlyhaj"))
        kod, d = _H().post("zapni", okno="skuska")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, False)); self.assertIn("služba centrály sa nezapla", d["ukon"]["error"]); self.assertIn("CHYBA", d["ukon"]["vystup"])
        self.assertTrue(ci.ma()); self.assertEqual(d["zapnutie"]["veta"], "centrála je zapnutá, ale okno nebeží"); self.assertTrue(d["zapnutie"]["ukony"]["vypni"] and d["zapnutie"]["ukony"]["zapni"])
        self.assertEqual(self.audit()[-1]["ok"], 0)
        self.assertTrue(_H().post("vypni")[1]["ukon"]["ok"]); self.assertFalse(ci.ma())

    def test_zlyhanie_zapisu_nastavenia(self):
        self.priprav_vsetko(); _subor(os.path.join(self.koren, "zlyhaj-nastav"))
        kod, d = _H().post("zapni", okno="skuska")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, False)); self.assertIn("zápis nastavenia zlyhal", d["ukon"]["error"])
        self.assertFalse(ci.ma()); self.assertNotIn("--zapni-sluzbu", self.citaj(self.stopa))

    def test_nacitanie_nastavenia(self):
        c = cz.cesty()
        self.assertEqual(uk.nacitaj_nastavenie(c), {"ok": True, "zmenene": []})                                      # súbor neexistuje = prázdne hodnoty
        _subor(self.nastavenia, json.dumps({"centrala.tmux_session": "okno-a", "centrala.docs_dir": 5, "auto.odosiela": "nasucho"}))
        self.assertEqual(uk.nacitaj_nastavenie(c), {"ok": True, "zmenene": ["centrala.tmux_session"]})
        self.assertEqual((db.APP_DEFAULTS["centrala.tmux_session"], db.LOCAL_DEFAULTS["centrala.tmux_session"], db.APP_DEFAULTS["centrala.docs_dir"]), ("okno-a", "okno-a", ""))
        self.assertNotEqual(db.APP_DEFAULTS.get("auto.odosiela"), "nasucho")                                         # iné kľúče sa bez reštartu nemenia
        _subor(self.nastavenia, "{pokazené")
        r = uk.nacitaj_nastavenie(c); self.assertFalse(r["ok"]); self.assertEqual(db.APP_DEFAULTS["centrala.tmux_session"], "okno-a")

    def test_sucasny_ukon_sa_odmietne(self):
        self.assertTrue(uk._zamok.acquire(blocking=False)); self.addCleanup(lambda: uk._zamok.locked() and uk._zamok.release())
        kod, r = _H().post("priprav"); self.assertEqual(kod, 409); self.assertIn("prebieha iný úkon", r["error"])
        uk._zamok.release()

    def test_casovy_limit_skriptu(self):
        _subor(os.path.join(self.setup, "zapni-centralu.sh"), "#!/bin/sh\nsleep 5\n", 0o700)
        with mock.patch.dict(uk.LIMIT, {"priprav": 1}):
            kod, d = _H().post("priprav", **UDAJE)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, False)); self.assertIn("neskončil do 1 sekúnd", d["ukon"]["vystup"])


class TPrihlasenie(Zaklad):
    """Prihlásenie centrály z karty = funkcie src/modules/ai_motor.py nad náhradným programom (tests/test_ai_motor.FAKE; súbor prihlásenia
    zapisuje do dočasného priečinka nastavení). Skutočný program claude sa nespustí."""

    def setUp(self):
        super().setUp()
        from tests import test_ai_motor as tam
        self.nahrada, self.stopa_programu = os.path.join(self.bin, "claude"), os.path.join(self.bin, "stopa")
        fake = tam.FAKE.replace('m = os.path.join(d, "prihlaseny")', 'm = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], ".credentials.json")').replace('open(m, "w").close()', 'open(m, "w").write("{}")')
        self.assertIn(".credentials.json", fake); self.assertIn('write("{}")', fake)
        tam._spustitelny(self.nahrada, fake)
        for p in (mock.patch.object(ai_motor, "binary", lambda: self.nahrada), mock.patch.dict(db.APP_DEFAULTS, {"ai.motor_ui": "1"})):
            p.start(); self.addCleanup(p.stop)
        self.addCleanup(ai_motor.login_cancel)

    def test_prihlasenie_odkazom_a_kodom(self):
        s = cz.stav()
        self.assertEqual((s["ukony"]["prihlas"], s["prihlasenie"]), (True, {"caka": False, "url": ""})); self.assertIn("prihlásenie centrály (používa ho aj AI motor služby)", s["riadky"][0]["text"])
        self.assertFalse(os.path.exists(self.stopa_programu))               # zisťovanie stavu program nespúšťa
        kod, d = _H().post("prihlas_start")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon")); self.assertEqual(d["zapnutie"]["prihlasenie"], {"caka": True, "url": "https://prihlasenie.test/authorize?state=abc"})
        h = _H(); kod, d = h.post("prihlas_kod", kod="zly-kod")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, False)); self.assertIn("nepodarilo", d["ukon"]["error"]); self.assertFalse(d["zapnutie"]["riadky"][0]["splnene"])
        self.assertTrue(_H().post("prihlas_start")[1]["ukon"]["ok"])
        h = _H(); kod, d = h.post("prihlas_kod", kod="KOD-123")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon")); self.assertIn("používa centrála aj AI motor", d["ukon"]["vystup"])
        z = d["zapnutie"]; self.assertEqual((z["ukony"]["prihlas"], z["prihlasenie"]["caka"]), (False, False))
        self.assertTrue(z["riadky"][0]["splnene"]); self.assertEqual(z["riadky"][0]["text"], "prihlásené – to isté prihlásenie používa centrála aj AI motor")
        self.assertNotIn("KOD-123", h.text + json.dumps(self.audit())); self.assertEqual(self.audit()[-1]["action"], "centrala_prihlas_kod")
        self.assertEqual(_H().post("prihlas_start")[0], 409)                # už prihlásené

    def test_zrusenie(self):
        self.assertTrue(_H().post("prihlas_start")[1]["zapnutie"]["prihlasenie"]["caka"])
        kod, d = _H().post("prihlas_zrus"); self.assertEqual((kod, d["ukon"]["ok"], d["zapnutie"]["prihlasenie"]["caka"]), (200, True, False))

    def test_odmietnutie_pri_beziacej_centrale_a_mimo_balika(self):
        _subor(os.path.join(self.setup, "..", "..", "controller", "CLAUDE.md"), "# i"); _subor(cz.cesty()["jednotka"], "")
        self.ma_centralu(); _subor(os.path.join(self.koren, "bezi"))        # centrála beží (s balíkom)
        s = cz.stav(); self.assertEqual(s["rezim"], "balik"); self.assertFalse(s["ukony"]["prihlas"]); self.assertIn("keď centrála nebeží", s["ukony"]["prihlas_dovod"])
        for akcia, extra in (("prihlas_start", {}), ("prihlas_kod", {"kod": "KOD-123"})):
            kod, r = _H().post(akcia, **extra); self.assertEqual((kod, r["ok"]), (409, False), akcia)
        with mock.patch.object(centrala, "_tmux", lambda: None):            # stav okna sa nedá zistiť = rovnako bezpečný režim
            self.assertEqual(_H().post("prihlas_start")[0], 409)
        os.remove(cz.cesty()["jednotka"])                                   # „spustená mimo balíka“ – len stav
        self.assertEqual(cz.stav()["rezim"], "mimo_balika"); self.assertEqual(_H().post("prihlas_start")[0], 409)
        self.assertEqual(_H("user").post("prihlas_start")[0], 403); self.assertEqual(_H("admin", via="token").post("prihlas_kod", kod="KOD-123")[0], 403)
        self.assertFalse(os.path.exists(self.stopa_programu), "program sa pri odmietnutí nesmie spustiť"); self.assertFalse(os.path.exists(cz.cesty()["prihlasenie"]))

    def test_vypnute_v_instalacii(self):
        with mock.patch.dict(db.APP_DEFAULTS, {"ai.motor_ui": ""}):
            s = cz.stav(); self.assertFalse(s["ukony"]["prihlas"]); self.assertIn("vypnuté", s["ukony"]["prihlas_dovod"]); self.assertEqual(_H().post("prihlas_start")[0], 409)
        self.assertFalse(os.path.exists(self.stopa_programu))


class TObrazovka(unittest.TestCase):
    def test_subory_obrazovky(self):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        def ui(*cesta):
            with open(os.path.join(base, "ui", *cesta), encoding="utf-8") as f:
                return f.read()
        self.assertEqual(routes_static.STATIC["/centrala_zapnutie.js"][0], "centrala_zapnutie.js"); self.assertEqual(routes_static.STATIC["/m/m_centrala_zapnutie.js"][0], "m/m_centrala_zapnutie.js")
        self.assertIn('<script src="centrala_zapnutie.js">', ui("index.html")); self.assertIn('<script src="/m/m_centrala_zapnutie.js">', ui("m", "index.html"))
        self.assertIn("CentralaZapnutie.html(d)", ui("centrala.js")); self.assertIn("M.centralaZapnutie.vloz(", ui("m", "m_nastavenia.js"))
        for js in (ui("centrala_zapnutie.js"), ui("m", "m_centrala_zapnutie.js")):
            for text in ("Zapnutie centrály", "uloz_kluc_robota", "password", "Naozaj zapnúť?", "Naozaj vypnúť?", "nahradiť uložený kľúč", "AI motor", "prikaz_zotrvanie", "balik", "prihlas_start", "prihlas_kod", "prihlas_zrus", "Prihlásiť centrálu",
                         "dopln_instrukcie", "Doplniť inštrukcie", "nainstaluj_doplnok", "sparuj", "Spárovať", "len_povolenych", "instrukcie_navrh", "prikaz_okno"):
                self.assertIn(text, js)
            for zle in ("style=", ".style.", "confirm(", "localStorage", "console.log", "/plugin install", "/telegram:access", "v plnej verzii"):
                self.assertNotIn(zle, js)                                  # ručný postup v termináli na karte už nie je
        self.assertIn("Prihlásenie je spoločné s centrálou; spravuje sa v Nastavenia › Centrála.", ui("ai_motor.js")); self.assertNotIn("Nastavenia › AI motor", ui("centrala_zapnutie.js"))
        self.assertIn("sparovanie", ui("centrala_zapnutie.js")); self.assertIn(".cz-btn { min-height: 44px", ui("styles.css")); self.assertIn(".m-cz-kod", ui("m", "m.css"))
        for subor in (os.path.join(base, "src", "modules", m) for m in ("centrala_zapnutie.py", "centrala_zapnutie_ukony.py", "centrala_parovanie.py", "centrala_instrukcie.py")):
            with open(subor, encoding="utf-8") as f:
                kod = f.read()
            self.assertLessEqual(len(kod.splitlines()), 250); self.assertNotIn("shell=True", kod); self.assertNotIn('"claude"', kod)


if __name__ == "__main__":
    unittest.main()


class ProgramMimoPath(unittest.TestCase):
    """19. 11. 2026: program nainštalovaný do domovského priečinka (napr. bun) sa nájde, aj keď ho služba nemá v PATH."""

    def test_program_v_domovskom_priecinku(self):
        import tempfile
        from unittest import mock
        from src.modules import centrala_zapnutie as cz
        with tempfile.TemporaryDirectory() as dom:
            os.makedirs(os.path.join(dom, ".bun", "bin"))
            p = os.path.join(dom, ".bun", "bin", "skusobny-program-xyz")
            open(p, "w").write("#!/bin/sh\n"); os.chmod(p, 0o755)
            with mock.patch.object(cz, "_domov", lambda: dom), mock.patch.dict(os.environ, {"PATH": "/nonexistent"}):
                self.assertEqual(cz._prog("skusobny-program-xyz"), p)
                self.assertIsNone(cz._prog("program-ktory-nie-je-xyz"))
