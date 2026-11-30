"""Toky pošty a odpovedí (17. 11. 2026, plans/mapa-tokov-posta-odpovede-v1-2026-11-17.md §5 – časť služba).
Dočasná DB (tests/_tmp/toky.db), falošný IMAP (helpers.FakeIMAP), žiadna sieť (smtp_client.send_mail nahradený záznamom),
žiadny AI motor (engine.run_claude nahradený), OFFICE_AI_NOTIFY=0.
S5      Hotovo / zrušenie Hotovo: decisions done → undone, mail zmizne z „Treba odpovedať“ a vráti sa; návrh sa nemení.
S6+S9   gen_reply: 1 návrh (status draft, email_id = Message-ID, source button), žiadne decisions; uloženie úprav návrhu nemení stav
        mailu; m.draft v serialize.mails aj mail_detail = id otvoreného návrhu.   S10: úprava odoslaného / zahodeného návrhu → chyba.
S7      gen_reply dvakrát → jeden návrh s tým istým id (prepísaný); staršie duplicitné návrhy v DB sa nemenia (žiadna migrácia).
S11+S12 odoslanie návrhu: status sent, decisions reply + done, prečítané (DB + IMAP \\Seen); druhé odoslanie → chyba, SMTP 1×;
        ďalší otvorený návrh k tomu istému mailu sa uzavrie tiež.
S13+S14 send_reply z detailu po gen_reply: reply + done, unread=0 + \\Seen, mail zmizne z výberu „treba odpovedať“ (counts),
        návrh z gen_reply → sent (nedá sa odoslať druhýkrát).
S15     send_reply s vybavene=False: reply áno, done nie, otvorený návrh ostáva; návrh sa po takej odpovedi dá odoslať
        (zámerná druhá odpoveď – send_reply_draft neodmieta).
S16     zahodenie návrhu: status dismissed, mail bez zmeny, m.draft None.
S17     preposlanie: decisions forward, mail ostáva nezodpovedaný a nevybavený, návrh ostáva otvorený.
S25     vlastníctvo: cudzí mail / cudzí návrh → nenájdené, bez zápisu; cudzí návrh sa nedostane do m.draft.
S26+S27 node: mailStateChips (app.js) a sendReply (app_asistent.js) nad stubom – stav v pamäti + prekreslenie bez obnovenia stránky.
"""
import json
import os
import shutil
import subprocess
import unittest

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402
from tests.i18n_obrazovka_node import s_vrstvou  # noqa: E402 – jazyková vrstva (22. 11. 2026): prevedené súbory obrazovky volajú Tx() a I18N
from src.store import db  # noqa: E402
from src.api import serialize, counts  # noqa: E402
from src.ai import engine  # noqa: E402
from src.modules import actions, actions_done  # noqa: E402

ACC = "acc-test"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _stav(conn, uid=1):
    """(COUNTS, zoznam mailov podľa rowid) – to isté, čo dostane obrazovka v /data.js."""
    accts = serialize.accounts(conn, uid)
    ml = serialize.mails(conn, accts, uid)
    cnt = counts.build(conn, ml, serialize.tasks(conn, uid), serialize.cases(conn, uid), uid)
    return cnt, {m["id"]: m for m in ml}


class TokyOdpovede(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("toky")
        self.conn = c = helpers.init_db_isolated()
        helpers.seed_account(c, ACC, user_id=1)
        helpers.seed_account(c, "acc-other", user_id=2, email="other@example.test")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhy', 'd@x.test', '', 'user')")
        # M = mail „treba odpovedať“ (neprečítaný), M2 = druhý taký (prečítaný), W = „čaká sa“, X = cudzí používateľ
        self.m = helpers.seed_mail(c, ACC, 41, flags="", from_addr="partner@firma.test", subject="Dopyt", body="Prosím o ponuku.")
        self.m2 = helpers.seed_mail(c, ACC, 42, flags="\\Seen", from_addr="iny@firma.test", subject="Otázka", body="Kedy dodáte?")
        self.w = helpers.seed_mail(c, ACC, 43, flags="\\Seen", from_addr="caka@firma.test", subject="Čakáme", body="Ozveme sa.")
        self.x = helpers.seed_mail(c, "acc-other", 6, user_id=2, flags="", from_addr="x@y.test", subject="Cudzí", body="x")
        for rid, kind in ((self.m, "do"), (self.m2, "do"), (self.w, "wait"), (self.x, "do")):
            c.execute("UPDATE emails SET ai_kind=?, ai_category='high', ai_done=1, ai_verdict='Treba odpovedať', ai_confidence=0.8 WHERE rowid=?",
                      (kind, rid))
        c.commit()
        self.mid = helpers.mail_row(c, self.m)["id"]
        self.mid2 = helpers.mail_row(c, self.m2)["id"]
        self.ai, self.sent = [], []
        self._run, self._smtp = engine.run_claude, actions.smtp_client.send_mail
        engine.run_claude = lambda prompt, settings, **kw: (self.ai.append(prompt) or f"Návrh odpovede č. {len(self.ai)}")
        actions.smtp_client.send_mail = lambda acc, to, subj, body, **kw: (self.sent.append({"to": to, "subj": subj, "body": body, "kw": kw}) or f"<odoslane-{len(self.sent)}@local>")
        self.fake = helpers.FakeIMAP({41: set(), 42: {"\\Seen"}, 43: {"\\Seen"}})

    def tearDown(self):
        engine.run_claude, actions.smtp_client.send_mail = self._run, self._smtp
        self.conn.close()

    # ── pomôcky ──
    def _dec(self, email_id, uid=1):
        return [r["type"] for r in self.conn.execute(
            "SELECT type FROM decisions WHERE user_id=? AND email_id=? ORDER BY recorded_at, rowid", (uid, email_id))]

    def _draft(self, did):
        return self.conn.execute("SELECT * FROM reply_drafts WHERE id=?", (did,)).fetchone()

    def _open(self, email_id, uid=1):
        return [r["id"] for r in self.conn.execute(
            "SELECT id FROM reply_drafts WHERE user_id=? AND email_id=? AND status='draft' ORDER BY created_ts, rowid", (uid, email_id))]

    # ── S6 + S9 + S10 ──
    def test_s6_s9_navrh_a_ulozenie_nemenia_stav_mailu(self):
        cnt0, ml0 = _stav(self.conn)
        self.assertEqual((cnt0["respond"], cnt0["waiting"]), (2, 1))
        self.assertIsNone(ml0[str(self.m)]["draft"])
        self.assertIsNone(serialize.mail_detail(self.conn, self.m, 1)["draft"])
        res = actions.gen_reply(self.m, 1)
        self.assertTrue(res["ok"] and res["saved_to_drafts"])
        self.assertEqual((res["to"], res["subject"], res["draft"]), ("partner@firma.test", "Re: Dopyt", "Návrh odpovede č. 1"))
        d = self._draft(res["draft_id"])
        self.assertEqual((d["status"], d["email_id"], d["source"], d["body"], d["user_id"]), ("draft", self.mid, "button", "Návrh odpovede č. 1", 1))
        self.assertEqual(self._dec(self.mid), [])                               # návrh nie je rozhodnutie
        self.assertEqual(self.sent, [])                                         # nič sa neodoslalo
        cnt1, ml1 = _stav(self.conn)
        m = ml1[str(self.m)]
        self.assertEqual((cnt1["respond"], m["replied"], m["handled"], m["unread"]), (2, False, False, True))
        self.assertEqual(m["draft"], res["draft_id"])                          # m.draft = id otvoreného návrhu
        self.assertIsNone(ml1[str(self.m2)]["draft"])
        self.assertEqual(serialize.mail_detail(self.conn, self.m, 1)["draft"], res["draft_id"])
        self.assertEqual([x["id"] for x in serialize.drafts(self.conn, 1)], [res["draft_id"]])
        # S9: uloženie úprav
        up = actions.update_reply_draft(1, res["draft_id"], "partner@firma.test", "Re: Dopyt (upravené)", "Upravený text")
        self.assertEqual((up["ok"], up["draft_id"], up["recipient_changed"]), (True, res["draft_id"], False))
        d = self._draft(res["draft_id"])
        self.assertEqual((d["status"], d["subject"], d["body"]), ("draft", "Re: Dopyt (upravené)", "Upravený text"))
        self.assertEqual(self._dec(self.mid), [])
        cnt2, ml2 = _stav(self.conn)
        m = ml2[str(self.m)]
        self.assertEqual((cnt2["respond"], m["replied"], m["handled"], m["unread"], m["draft"]), (2, False, False, True, res["draft_id"]))
        self.assertTrue(actions.update_reply_draft(1, res["draft_id"], "cudzi@inde.test")["recipient_changed"])   # iný príjemca → upozornenie
        # S10: odoslaný / zahodený návrh sa nedá upraviť
        self.conn.execute("UPDATE reply_drafts SET status='sent' WHERE id=?", (res["draft_id"],)); self.conn.commit()
        bad = actions.update_reply_draft(1, res["draft_id"], body="x")
        self.assertFalse(bad["ok"]); self.assertIn("sent", bad["error"])
        self.conn.execute("UPDATE reply_drafts SET status='dismissed' WHERE id=?", (res["draft_id"],)); self.conn.commit()
        self.assertIn("dismissed", actions.update_reply_draft(1, res["draft_id"], body="x")["error"])

    # ── S7 ──
    def test_s7_gen_reply_dvakrat_jeden_navrh(self):
        r1 = actions.gen_reply(self.m, 1)
        actions.update_reply_draft(1, r1["draft_id"], "kolega@inde.test", "Iný predmet", "Ručne upravené")
        r2 = actions.gen_reply(self.m, 1)
        self.assertEqual(r2["draft_id"], r1["draft_id"])                        # ten istý návrh, nie ďalší
        self.assertEqual(self._open(self.mid), [r1["draft_id"]])
        d = self._draft(r1["draft_id"])
        self.assertEqual((d["body"], d["to_addr"], d["subject"], d["recipient_changed"], d["source"], d["status"]),
                         ("Návrh odpovede č. 2", "partner@firma.test", "Re: Dopyt", 0, "button", "draft"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM reply_drafts WHERE user_id=1").fetchone()[0], 1)
        self.assertEqual(self._dec(self.mid), [])
        # návrh z asistenta ostáva samostatnou cestou (replace_open len pri gen_reply) – gen_reply potom prepíše najnovší otvorený
        a = actions.save_reply_draft(1, self.m2, "Text asistenta", source="assistant")
        b = actions.save_reply_draft(1, self.m2, "Druhý text asistenta", source="assistant")
        self.assertNotEqual(a["draft_id"], b["draft_id"])
        self.conn.execute("UPDATE reply_drafts SET created_ts=100 WHERE id=?", (a["draft_id"],))
        self.conn.execute("UPDATE reply_drafts SET created_ts=200 WHERE id=?", (b["draft_id"],)); self.conn.commit()
        r3 = actions.gen_reply(self.m2, 1)
        self.assertEqual(r3["draft_id"], b["draft_id"])                         # prepísaný najnovší
        self.assertEqual(self._draft(a["draft_id"])["body"], "Text asistenta")  # starší duplicitný návrh sa nemení ani nemaže
        self.assertEqual(sorted(self._open(self.mid2)), sorted([a["draft_id"], b["draft_id"]]))
        self.assertEqual(_stav(self.conn)[1][str(self.m2)]["draft"], b["draft_id"])   # zoznam ukazuje najnovší otvorený
        # iný mail = vlastný návrh
        self.assertNotEqual(actions.gen_reply(self.w, 1)["draft_id"], r1["draft_id"])

    # ── S13 + S14 ──
    def test_s13_send_reply_ucinky_a_uzavretie_navrhov(self):
        g = actions.gen_reply(self.m, 1)
        extra = actions.save_reply_draft(1, self.m, "Návrh z asistenta", source="assistant")["draft_id"]   # druhý otvorený k tomu istému mailu
        iny = actions.gen_reply(self.m2, 1)["draft_id"]                                                 # návrh k inému mailu
        cnt0, _ = _stav(self.conn)
        with helpers.patched_imap(self.fake):
            res = actions.send_reply(self.m, 1, "Dobrý deň, ponuku posielam.")
        self.assertTrue(res["ok"]); self.assertEqual(res["to"], "partner@firma.test")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual((self.sent[0]["to"], self.sent[0]["subj"], self.sent[0]["kw"].get("in_reply_to")), ("partner@firma.test", "Re: Dopyt", self.mid))
        self.assertEqual(self._dec(self.mid), ["reply", "done"])
        self.assertEqual(helpers.mail_row(self.conn, self.m)["unread"], 0)
        self.assertIn("\\Seen", self.fake.msgs[41])                              # S14: prečítané aj na serveri
        cnt1, ml1 = _stav(self.conn)
        m = ml1[str(self.m)]
        self.assertEqual((m["replied"], m["handled"], m["unread"], m["draft"]), (True, True, False, None))
        self.assertEqual(cnt1["respond"], cnt0["respond"] - 1)                  # zmizne z „Treba odpovedať“
        self.assertEqual(cnt1["respond_total"], cnt0["respond_total"])          # v Triage ostáva
        self.assertEqual(cnt1["triage"], cnt0["triage"] - 1)
        for did in (g["draft_id"], extra):                                      # všetky otvorené návrhy k mailu uzavreté
            d = self._draft(did)
            self.assertEqual((d["status"], d["sent_message_id"]), ("sent", res["message_id"]))
            self.assertTrue(d["sent_ts"])
        self.assertEqual(self._draft(iny)["status"], "draft")                   # návrh k inému mailu nedotknutý
        self.assertEqual([x["id"] for x in serialize.drafts(self.conn, 1)], [iny])
        self.assertIsNone(serialize.mail_detail(self.conn, self.m, 1)["draft"])
        # uzavretý návrh sa nedá odoslať druhýkrát
        with helpers.patched_imap(self.fake):
            again = actions.send_reply_draft(1, g["draft_id"])
        self.assertFalse(again["ok"]); self.assertIn("sent", again["error"])
        self.assertEqual(len(self.sent), 1)
        # prázdne telo → chyba, bez zápisu
        self.assertFalse(actions.send_reply(self.m2, 1, "  ")["ok"])
        self.assertEqual(self._dec(self.mid2), [])

    # ── S11 + S12 ──
    def test_s11_s12_odoslanie_navrhu(self):
        g = actions.gen_reply(self.m, 1)
        dup = actions.save_reply_draft(1, self.m, "Iný návrh", source="mailchat")["draft_id"]
        with helpers.patched_imap(self.fake):
            res = actions.send_reply_draft(1, g["draft_id"])
        self.assertTrue(res["ok"])
        self.assertEqual((len(self.sent), self.sent[0]["body"], self.sent[0]["subj"]), (1, "Návrh odpovede č. 1", "Re: Dopyt"))
        d = self._draft(g["draft_id"])
        self.assertEqual((d["status"], d["sent_message_id"]), ("sent", res["message_id"])); self.assertTrue(d["sent_ts"])
        self.assertEqual(self._dec(self.mid), ["reply", "done"])
        self.assertEqual(helpers.mail_row(self.conn, self.m)["unread"], 0)
        self.assertIn("\\Seen", self.fake.msgs[41])
        cnt, ml = _stav(self.conn)
        self.assertEqual((cnt["respond"], ml[str(self.m)]["replied"], ml[str(self.m)]["handled"], ml[str(self.m)]["draft"]), (1, True, True, None))
        # S12: opakované odoslanie toho istého návrhu aj druhého návrhu k tomu istému mailu
        with helpers.patched_imap(self.fake):
            for did in (g["draft_id"], dup):
                r = actions.send_reply_draft(1, did)
                self.assertFalse(r["ok"]); self.assertIn("sent", r["error"])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self._dec(self.mid), ["reply", "done"])

    # ── S15 + send_reply_draft po odoslanej odpovedi ──
    def test_s15_odpoved_bez_vybavenia_a_druha_odpoved(self):
        g = actions.gen_reply(self.m, 1)
        with helpers.patched_imap(self.fake):
            res = actions.send_reply(self.m, 1, "Odovzdal som správcovi.", vybavene=False)
        self.assertTrue(res["ok"])
        self.assertEqual(self._dec(self.mid), ["reply"])                        # zodpovedané, nie vybavené
        cnt, ml = _stav(self.conn)
        m = ml[str(self.m)]
        self.assertEqual((m["replied"], m["handled"], cnt["respond"]), (True, False, 1))
        self.assertEqual((self._draft(g["draft_id"])["status"], m["draft"]), ("draft", g["draft_id"]))   # návrh správcu ostáva otvorený
        # k mailu už odpoveď existuje (decisions reply) – odoslanie návrhu sa NEodmieta (zámerná druhá odpoveď); potom je návrh uzavretý
        with helpers.patched_imap(self.fake):
            r2 = actions.send_reply_draft(1, g["draft_id"])
        self.assertTrue(r2["ok"])
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self._dec(self.mid), ["reply", "reply", "done"])
        self.assertEqual(self._draft(g["draft_id"])["status"], "sent")
        with helpers.patched_imap(self.fake):
            self.assertFalse(actions.send_reply_draft(1, g["draft_id"])["ok"])
        self.assertEqual(len(self.sent), 2)

    # ── S5 ──
    def test_s5_hotovo_a_zrusenie(self):
        g = actions.gen_reply(self.m, 1)
        cnt0, _ = _stav(self.conn)
        res = actions_done.set_done(self.m, 1, "done")
        self.assertEqual((res["ok"], res["handled"]), (True, True))
        cnt1, ml1 = _stav(self.conn)
        m = ml1[str(self.m)]
        self.assertEqual((cnt1["respond"], m["handled"], m["replied"], m["unread"]), (cnt0["respond"] - 1, True, False, True))
        self.assertEqual(cnt1["triage_total"], cnt0["triage_total"])            # v Triage ostáva
        self.assertEqual((m["draft"], self._draft(g["draft_id"])["status"]), (g["draft_id"], "draft"))   # Hotovo návrh nezatvára
        self.assertEqual(self._dec(self.mid), ["done"])
        res = actions_done.set_done(self.m, 1, "undone")
        self.assertEqual((res["ok"], res["handled"]), (True, False))
        cnt2, ml2 = _stav(self.conn)
        self.assertEqual((cnt2["respond"], ml2[str(self.m)]["handled"]), (cnt0["respond"], False))
        self.assertEqual(self._dec(self.mid), ["done", "undone"])
        # „čaká sa“: Hotovo ho zo zoznamu vyradí
        actions_done.set_done(self.w, 1, "done")
        self.assertEqual(_stav(self.conn)[0]["waiting"], cnt0["waiting"] - 1)
        self.assertFalse(actions_done.set_done(self.x, 1, "done")["ok"])        # cudzí mail

    # ── S16 ──
    def test_s16_zahodenie_navrhu(self):
        g = actions.gen_reply(self.m, 1)
        cnt0, _ = _stav(self.conn)
        self.assertTrue(actions.dismiss_reply_draft(1, g["draft_id"])["ok"])
        self.assertEqual(self._draft(g["draft_id"])["status"], "dismissed")
        cnt1, ml1 = _stav(self.conn)
        m = ml1[str(self.m)]
        self.assertEqual((cnt1["respond"], m["replied"], m["handled"], m["draft"]), (cnt0["respond"], False, False, None))
        self.assertEqual(self._dec(self.mid), [])
        self.assertEqual(serialize.drafts(self.conn, 1), [])
        r = actions.send_reply_draft(1, g["draft_id"])                          # zahodený sa neodošle
        self.assertFalse(r["ok"]); self.assertIn("dismissed", r["error"]); self.assertEqual(self.sent, [])
        # po zahodení vznikne pri ďalšom „Pripraviť odpoveď“ nový návrh (zahodený sa neoživuje)
        g2 = actions.gen_reply(self.m, 1)
        self.assertNotEqual(g2["draft_id"], g["draft_id"])
        self.assertEqual(self._draft(g["draft_id"])["status"], "dismissed")

    # ── S17 ──
    def test_s17_preposlanie_nie_je_vybavenie(self):
        g = actions.gen_reply(self.m, 1)
        res = actions.forward_mail(self.m, 1, "kolega@inde.test", "Pozri prosím.")
        self.assertTrue(res["ok"])
        self.assertEqual((len(self.sent), self.sent[0]["to"], self.sent[0]["subj"]), (1, "kolega@inde.test", "Fwd: Dopyt"))
        self.assertEqual(self._dec(self.mid), ["forward"])
        cnt, ml = _stav(self.conn)
        m = ml[str(self.m)]
        self.assertEqual((cnt["respond"], m["replied"], m["handled"], m["unread"], m["draft"]), (2, False, False, True, g["draft_id"]))
        self.assertEqual(self._draft(g["draft_id"])["status"], "draft")

    # ── S25 ──
    def test_s25_vlastnictvo(self):
        self.assertEqual(actions.gen_reply(self.x, 1), {"ok": False, "error": "správa nenájdená"})
        self.assertEqual(self.ai, [])
        self.assertFalse(actions.send_reply(self.x, 1, "text")["ok"])
        self.assertFalse(actions.save_reply_draft(1, self.x, "text")["ok"])
        cudzi = actions.gen_reply(self.x, 2)["draft_id"]                        # návrh používateľa 2
        for r in (actions.send_reply_draft(1, cudzi), actions.update_reply_draft(1, cudzi, body="x"),
                  actions.dismiss_reply_draft(1, cudzi), actions.get_reply_draft(1, cudzi)):
            self.assertEqual(r, {"ok": False, "error": "draft nenájdený"})
        self.assertEqual((self._draft(cudzi)["status"], self._draft(cudzi)["body"]), ("draft", "Návrh odpovede č. 1"))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0], 0)
        self.assertTrue(all(m["draft"] is None for m in _stav(self.conn, 1)[1].values()))   # cudzí návrh sa mi neukáže
        self.assertEqual(_stav(self.conn, 2)[1][str(self.x)]["draft"], cudzi)
        self.assertIsNone(serialize.mail_detail(self.conn, self.x, 1))
        # rovnaký Message-ID u dvoch používateľov: návrh patrí len svojmu používateľovi
        self.conn.execute("INSERT INTO reply_drafts(id, user_id, email_id, to_addr, subject, body, source, status, created_ts) "
                          "VALUES ('d-cudzi', 2, ?, 'a@b.test', 's', 'b', 'assistant', 'draft', 1)", (self.mid,)); self.conn.commit()
        self.assertIsNone(_stav(self.conn, 1)[1][str(self.m)]["draft"])
        with helpers.patched_imap(self.fake):
            self.assertTrue(actions.send_reply(self.m, 1, "Odpoveď")["ok"])
        self.assertEqual(self._draft("d-cudzi")["status"], "draft")             # odpoveď používateľa 1 nezatvára návrh používateľa 2

    # ── S26 + S27 (node) ──
    def test_s26_s27_js(self):
        if not shutil.which("node"):
            self.skipTest("chýba program node (kontrola JavaScriptu)")
        ui = os.path.join(ROOT, "ui")
        for f in ("app.js", "app_mail.js", "app_start.js", "app_asistent.js", "app_pohlady.js", os.path.join("m", "m_posta.js"), os.path.join("m", "m_odpovede.js")):
            r = subprocess.run(["node", "--check", os.path.join(ui, f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        stub = r"""
const fs = require('fs'), path = require('path');
const ui = process.env.UI_DIR;
const appjs = fs.readFileSync(path.join(ui, 'app.js'), 'utf8');
const a = appjs.indexOf('function mailStateChips'), b = appjs.indexOf('function mailCard');
eval(appjs.slice(a, b));                                   // len funkcia štítkov (app.js ako celok potrebuje prehliadač)
const calls = [];
const MAILS = [{id:'7', ai_kind:'do', priority:'high', unread:true, handled:false, replied:false, draft:'d1'}, {id:'8', unread:true, handled:false, replied:false, draft:null}];
const DRAFTS = [{id:'d1', email_rowid:7}, {id:'d0', email_rowid:7}, {id:'d2', email_rowid:8}];
let currentMail = {id:'7', from:'Partner', subj:'Dopyt'};
let apiRes = {ok:true, message_id:'<x>'};
const $ = sel => (sel === '#draftText' ? {value:' Text odpovede '} : null);
const api = async (type, payload) => { calls.push(['api', type, payload]); return apiRes; };
const toast = (t) => calls.push(['toast', t]);
const addSaved = () => {};
const closeMail = () => { currentMail = null; calls.push(['close']); };
const refreshAfterMailAction = () => calls.push(['refresh']);
eval(fs.readFileSync(path.join(ui, 'app_asistent.js'), 'utf8'));
(async () => {
  const out = {};
  out.c_none = mailStateChips({});
  out.c_replied = mailStateChips({replied:true, handled:true});
  out.c_handled = mailStateChips({handled:true});
  out.c_draft = mailStateChips({draft:'d1'});
  out.c_both = mailStateChips({handled:true, draft:'d1'});
  await sendReply();
  out.m7 = MAILS[0]; out.m8 = MAILS[1]; out.drafts = DRAFTS.map(d => d.id);
  out.calls = calls.map(c => c[0] + (c[1] ? ':' + (typeof c[1] === 'string' ? c[1] : '') : ''));
  out.payload = calls.find(c => c[0] === 'api')[2];
  // zlyhanie odoslania: stav v pamäti sa nemení, okno ostáva
  calls.length = 0; currentMail = {id:'8'}; apiRes = {ok:false, error:'SMTP'};
  await sendReply();
  out.m8_po_chybe = MAILS[1]; out.calls2 = calls.map(c => c[0]); out.drafts2 = DRAFTS.map(d => d.id);
  console.log(JSON.stringify(out));
})();
"""
        r = subprocess.run(["node", "-e", s_vrstvou(ui) + stub], capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, UI_DIR=ui))
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(o["c_none"], "")
        self.assertIn("✓ zodpovedané", o["c_replied"]); self.assertNotIn("vybavené", o["c_replied"])
        self.assertIn("✔ vybavené", o["c_handled"]); self.assertIn("stav-ok", o["c_handled"])
        self.assertIn("✍ návrh – neodoslaný", o["c_draft"]); self.assertIn("stav-navrh", o["c_draft"])
        self.assertTrue("✔ vybavené" in o["c_both"] and "✍ návrh – neodoslaný" in o["c_both"])
        m7 = o["m7"]
        self.assertEqual((m7["replied"], m7["handled"], m7["unread"], m7["draft"]), (True, True, False, None))
        self.assertEqual((o["m8"]["replied"], o["m8"]["handled"]), (False, False))
        self.assertEqual(o["drafts"], ["d2"])                                   # návrhy k odoslanému mailu zmizli zo zoznamu
        self.assertEqual(o["payload"], {"id": "7", "body": "Text odpovede"})
        self.assertEqual(o["calls"][-2:], ["close", "refresh"])                 # po úspechu zavrieť okno a prekresliť menu + zoznam
        self.assertEqual((o["m8_po_chybe"]["replied"], o["m8_po_chybe"]["unread"]), (False, True))
        self.assertNotIn("refresh", o["calls2"]); self.assertNotIn("close", o["calls2"])
        self.assertEqual(o["drafts2"], ["d2"])
        with open(os.path.join(ui, "styles.css"), encoding="utf-8") as fh:
            css = fh.read()
        self.assertIn(".vchip.stav-ok", css); self.assertIn(".vchip.stav-navrh", css)
        for f in ("m_posta.js", "m_odpovede.js"):                               # mobil: žiadne štýly zapísané v kóde
            with open(os.path.join(ui, "m", f), encoding="utf-8") as fh:
                self.assertNotIn(".style", fh.read())


if __name__ == "__main__":
    unittest.main()
