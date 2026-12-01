"""Akcie nad správami — human-in-the-loop. AI/úlohy/udalosti/odpovede + DB.
Mutácie IMAP flagov/priečinkov: src/modules/actions_flags.py (V6 F0 IMAP-first).

Žiadne Google API. SMTP send sa volá LEN po explicitnom user potvrdení v UI.
"""
import json
import os
import re
import unicodedata
import uuid
from datetime import datetime, timezone, timedelta

from src.store import db
from src.connectors import imap_client, smtp_client
from src.ai import engine
from src.ai import prescan
from src.ai import promptlib
from src.ai import sanitize
from src.ai import jazyk_vystupov
from src.modules import autoproc
from src.modules import mail_state
from src.modules import actions_flags
from src.modules import vysledky_ai, vysledky_zapis   # Výsledky krok 1 (19. 11. 2026): vlastník volaní AI, udalosti návrhu a odoslania
# V6 F0: mutácie schránky sú IMAP-first v actions_flags — tu re-export (app.py / orchestrátor volajú actions.*)
from src.modules.actions_flags import (  # noqa: F401
    _accounts, _row, _imap_locations, _GROUP_SQL, _select_inbox, _batch_exec,
    mark_read, mark_unread, flag, unflag, archive, delete_mail,
    batch_delete, batch_action, batch_proposals, batch_approve, mark_all_read, empty_trash,
)
# krok 12b (16. 11. 2026): súbor rozdelený bez zmeny logiky – presunuté časti sú v actions_common / _mailchat / _tasks / _events /
# _attach / _drafts / _learning; tu spätný import, aby volajúci ďalej používali actions.*
from src.modules.actions_common import _record, BASE_DIR, _now, _epoch  # noqa: F401
from src.modules.actions_mailchat import (  # noqa: F401
    _MAILCHAT_TOOLS, _mailchat_tools, _MAILCHAT_STOP, _noacc, _ai_search_terms, _search_by_terms, mail_chat_history,
)
from src.modules.actions_tasks import create_task, create_task_manual, set_task_status, update_task  # noqa: F401
from src.modules.actions_events import EVENT_PROMPT, gen_event, create_event, update_event, delete_event  # noqa: F401
from src.modules.actions_attach import list_attachments, _collect_attach_files, _normalize_attach_ids  # noqa: F401
from src.modules.actions_drafts import _draft_row, _draft_dict, list_reply_drafts, get_reply_draft, dismiss_reply_draft  # noqa: F401
from src.modules import actions_drafts   # 17. 11. 2026: open_draft_id / close_open_drafts (jeden mail = najviac jeden otvorený návrh)
from src.modules.actions_learning import update_learning, get_learning_context, briefing  # noqa: F401
from src.i18n import Tx, Txi

DRAFT_PROMPT = os.path.join(BASE_DIR, "src", "ai", "prompts", "draft.md")


def fetch_full_with_heal(conn, user_id, r, settings=None):
    """Lazy IMAP fetch tela+príloh: skúsi všetky fyzické kópie mailu (locations, primárna prvá);
    ak žiadna nevydá obsah, self-heal cez UID SEARCH Message-ID (nájdené uid zapíše do
    email_locations + opraví emails.raw_uid primárneho účtu). r potrebuje kľúče
    id, account_id, raw_uid. Vracia dict {body, snippet, attachments} alebo None."""
    settings = settings or db.load_settings()
    for acc, uid in _imap_locations(conn, user_id, r):
        try:
            res = imap_client.fetch_full_one(acc, uid, settings)
        except Exception:
            res = None
        if res:
            return res
    # self-heal — hľadaj podľa Message-ID, účet riadku prvý; O4 (30. 11. 2026): len v účtoch volajúceho (nie v schránkach iných používateľov)
    accs = {a["id"]: a for a in db.list_accounts(conn, user_id)}
    order = sorted(accs.values(), key=lambda a: 0 if a["id"] == r["account_id"] else 1)
    for acc in order:
        uid = imap_client.find_uid_by_message_id(acc, r["id"])
        if not uid:
            continue
        try:
            res = imap_client.fetch_full_one(acc, uid, settings)
        except Exception:
            res = None
        if res:
            db.upsert_location(conn, user_id, r["id"], acc["id"], uid)
            if acc["id"] == r["account_id"]:
                conn.execute("UPDATE emails SET raw_uid=? WHERE id=? AND user_id=?",
                             (uid, r["id"], user_id))
            conn.commit()
            return res
    return None


def mail_chat(rowid, user_id, question):
    """AI chat nad KONKRÉTNYM mailom. Kontext = e-mail (+prílohy ak Read) + história (per email_id).
    Nástroje konfigurovateľné v Nastaveniach (untrusted e-mail → default len Read, confined na prílohy)."""
    question = (question or "").strip()
    if not question:
        return {"ok": False, "error": Tx("prázdna otázka")}
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        email_id = r["id"]
        tools = _mailchat_tools(conn, user_id)
        atts = db.get_attachments(conn, email_id, user_id)
        # Komunikácia v2 krok 4 (16. 11. 2026): prílohy typu, ktorý odosielateľ-osoba nemá povolený, sa AI nepredložia (ostávajú uložené; zásah v Štíte)
        from src.modules import prilohy_typy
        atts, att_zadrzane = prilohy_typy.pre_ai(conn, user_id, r, atts)
        att_dir = os.path.join(db.BASE_DIR, "data", "attachments", str(user_id), str(rowid))
        # D0/S2: pre-scan — textové prílohy extrahované+sanitizované do blokov (model ich nečíta
        # Read-om), obrazové idú na Read (vision) so správnym DISK menom (S1 fix mien).
        scan = (prescan.scan_attachments(atts, db.BASE_DIR) if atts
                else {"blocks": [], "vision": [], "listing": [], "suspicious": []})
        if scan["suspicious"]:   # Komunikácia v2 krok 2 (16. 11. 2026): nález v prílohe sa zapíše aj do prehľadu Štítu vstupu
            from src.modules import stit
            stit.zaznam_prilohy(conn, user_id, r, scan["suspicious"])
        # krok 4: pri zadržanej prílohe sa priečinok príloh AI neotvára vôbec (obsahuje aj zadržané súbory)
        read_dir = att_dir if ("Read" in tools and scan["vision"] and not att_zadrzane) else None
        listing = "\n".join(scan["listing"] + [f"- ({p} — obsah nie je k dispozícii)" for p in att_zadrzane]) if (atts or att_zadrzane) else "(žiadne prílohy)"
        att_blocks = ("\n".join(scan["blocks"]) + "\n\n") if scan["blocks"] else ""
        # detektor aj na telo mailu — „všetko čo ide do AI sa najprv skontroluje"
        body_hits = prescan.detect_injection(r["body"] or r["snippet"] or "")
        suspicious = scan["suspicious"] + ([Tx("telo e-mailu: {1}", **{"1": '; '.join(body_hits)})] if body_hits else [])
        hist = list(reversed(conn.execute(
            "SELECT role, text FROM mail_chats WHERE user_id=? AND email_id=? ORDER BY ts DESC, rowid DESC LIMIT 8",
            (user_id, email_id)).fetchall()))
        hist_txt = "\n".join(f"{h['role']}: {h['text']}" for h in hist)
        sysp = jazyk_vystupov.pokyn("mail_chat", promptlib.get_prompt("mail_chat"))   # krok 7: jazyk výstupov AI (slovensky bez zmeny)
        settings = db.load_settings()
        # Riešenie 2: AI vyberie hľadané výrazy (#1) → server bezpečne dohľadá v lokálnej DB (diakritika-insensit.)
        terms = vysledky_ai.pre(user_id, _ai_search_terms, settings, r, question)   # vlastník volania AI pre počítadlo
        related = _search_by_terms(conn, user_id, terms, email_id)
        def _d(ts):
            try:
                return datetime.fromtimestamp(ts).strftime('%Y-%m-%d') if ts else '?'
            except (ValueError, OSError, TypeError):
                return '?'
        related_txt = "\n".join(
            f"- [{_d(x['ts'])}] {sanitize.field(x['from_name'] or x['from_addr'] or '?', 80)}: "
            f"{sanitize.field(x['subject'] or '(bez predmetu)', 120)} — {sanitize.field(x['snippet'] or '', 160)}"
            for x in related)
        prompt = (
            f"{sysp}\n\n{sanitize.HARDENING}\n\n"
            f"## Aktuálny e-mail\nOd: {sanitize.field(r['from_name'] or r['from_addr'] or '')}\n"
            f"Predmet: {sanitize.field(r['subject'] or '')}\n{sanitize.wrap('EMAIL_BODY', r['body'] or r['snippet'] or '', 6000)}\n\n"
            f"## Prílohy{' (obrazové súbory sú v pracovnom adresári — čítaj Read-om presne podľa mena súboru)' if read_dir else ''}\n{listing}\n\n"
            + att_blocks +
            f"## Výsledky hľadania v schránke (hľadané výrazy: {', '.join(sanitize.field(t, 40) for t in terms) or '—'})\n"
            f"{related_txt or '(k týmto výrazom sa v schránke nenašli žiadne e-maily)'}\n\n"
            f"## Doterajšia konverzácia\n{sanitize.wrap('HISTORIA', hist_txt) if hist_txt else '(žiadna)'}\n\n"
            f"## Otázka\n{sanitize.field(question, 2000)}\n\n"
            + jazyk_vystupov.pokyn("mail_chat_otazka", "Odpovedz po slovensky, vecne a na základe aktuálneho e-mailu, "
                                   "príloh a nájdených e-mailov vyššie. Ak hľadanie nič nevrátilo, povedz to a nevymýšľaj.")
        )
        answer = engine.run_claude(prompt, settings, tools=tools, read_dir=read_dir, ucel="rozhovor_mail", user_id=user_id).strip()
        answer = _apply_mailchat_draft(answer, rowid, user_id)  # D3: ```draft blok → Navrhnuté odpovede
        if suspicious:
            # D0/S3: banner — heuristický nález injekcie v untrusted obsahu
            answer = (Tx("⚠️ BEZPEČNOSTNÉ UPOZORNENIE: obsah tejto správy/príloh obsahuje podozrivé "
                      "inštrukcie pre AI (") + "; ".join(sanitize.field(s, 160) for s in suspicious[:3])
                      + Tx("). Analýzu ber s rezervou.\n\n") + answer)
        now = _now()
        conn.execute("INSERT INTO mail_chats(id,user_id,email_id,role,text,ts) VALUES (?,?,?,?,?,?)",
                     (str(uuid.uuid4()), user_id, email_id, "user", question, now))
        conn.execute("INSERT INTO mail_chats(id,user_id,email_id,role,text,ts) VALUES (?,?,?,?,?,?)",
                     (str(uuid.uuid4()), user_id, email_id, "assistant", answer, now))
        conn.commit()
        return {"ok": True, "answer": answer}
    finally:
        conn.close()


def gen_reply(rowid, user_id):
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        settings = db.load_settings()
        tmpl = jazyk_vystupov.pokyn("draft", promptlib.get_prompt("draft"))   # krok 7: návrh odpovede v jazyku došlej správy (slovensky bez zmeny)
        prompt = (sanitize.HARDENING + "\n\n" + tmpl
                  .replace("{{FROM}}", sanitize.field(r["from_name"] or ""))
                  .replace("{{FROM_ADDR}}", sanitize.field(r["from_addr"] or ""))
                  .replace("{{SUBJECT}}", sanitize.field(r["subject"] or ""))
                  .replace("{{BODY}}", sanitize.wrap("EMAIL_BODY", r["body"] or r["snippet"] or "", 1500)))
        draft = engine.run_claude(prompt, settings, ucel="navrh_odpovede", user_id=user_id).strip()
        subj = r["subject"] or ""
        if not subj.lower().startswith("re:"):
            subj = "Re: " + subj
    finally:
        conn.close()
    # D3: dual-write — draft sa zároveň uloží do Navrhnutých odpovedí (odošle sa len tam, 1 klikom)
    # 17. 11. 2026: opakované „Pripraviť odpoveď“ prepíše otvorený návrh k tomu istému mailu (ten istý draft_id), nezakladá ďalší
    saved = save_reply_draft(user_id, rowid, draft, subject=subj,
                             source="button", reason=Txi("tlačidlo Pripraviť odpoveď (AI)"), replace_open=True)
    return {"ok": True, "draft": draft, "to": r["from_addr"], "subject": subj,
            "draft_id": saved.get("draft_id"), "saved_to_drafts": bool(saved.get("ok"))}


def send_reply(rowid, user_id, body, subject=None, attach=None, to_addr=None, cc=None, vybavene=True, actor=None, navrh=None, hlas=False):
    """Odpoveď odosielateľovi; voliteľne s prílohami z iných mailov (`attach` — viď _collect_attach_files)
    a s presmerovaním príjemcu (`to_addr` — napr. „pošli najprv mne na kontrolu").
    Odchodzí mail → volá sa LEN po user potvrdení.
    Výsledky krok 1 (19. 11. 2026): po odoslaní udalosť odoslanie_priznak (src/modules/vysledky_zapis.py) – actor = kto odosiela
    (None = neuvedený), navrh = {"id", "text"} keď volajúci vzťah k návrhu pozná (odoslanie z Navrhnutých, automatická odpoveď),
    hlas = hlasová verzia už odoslanej odpovede."""
    if not (body or "").strip():
        return {"ok": False, "error": Tx("prázdne telo odpovede")}
    to_addr = (to_addr or "").strip()
    if to_addr and not _EMAIL_RE.match(to_addr):
        return {"ok": False, "error": Tx("neplatná e-mailová adresa príjemcu (to_addr)")}
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        acc = _accounts().get(r["account_id"])
        subj = subject or ("Re: " + (r["subject"] or ""))
        att_err = []
        files, missing, names = _collect_attach_files(conn, user_id, attach, att_err) if attach else ([], 0, [])
        if attach and not files:
            return {"ok": False, "error": Tx("žiadnu z požadovaných príloh sa nepodarilo nájsť na disku (nie sú stiahnuté?)")
                    + (" — " + "; ".join(att_err[:3]) if att_err else "")}
        recipient = to_addr or r["from_addr"]
        cc = (cc or "").strip() or None
        if cc and not _EMAIL_RE.match(cc):
            return {"ok": False, "error": Tx("neplatná e-mailová adresa kópie (cc)")}
        # príznak textu sa zisťuje pred odoslaním (porovnanie v pamäti), zapisuje po ňom; návrhy mailu sa uzatvárajú až nižšie
        p_text, p_navrh = vysledky_zapis.z_navrhu(navrh) if navrh else vysledky_zapis.text_odpovede(conn, user_id, r["id"], body, actor)
        mid = smtp_client.send_mail(acc, recipient, subj, body,
                                    attachments=files or None, in_reply_to=r["id"], cc=cc,   # cc: 2026-09-23 pravidlo recenzie
                                    **({"auto": True} if actor in AUTO_AKTERI else {}))   # A11 (1. 12. 2026): odpoveď režimu Auto nesie Auto-Submitted
        _sent_po_odoslani(acc)
        vysledky_zapis.odoslanie(conn, user_id, actor, "email", vysledky_zapis.ODPOVED, p_text, rowid, navrh=p_navrh, hlas=hlas)
        conn.execute("UPDATE emails SET unread=0 WHERE rowid=? AND user_id=?", (rowid, user_id))
        actions_flags.seen_after_reply(conn, user_id, r)   # 17. 11. 2026: prečítané aj na serveri, inak to synchronizácia vráti
        conn.execute(
            """INSERT INTO decisions(id, user_id, email_id, type, state, payload, recorded_at, executed_at)
               VALUES (?, ?, ?, 'reply', 'executed', ?, ?, ?)""",
            (str(uuid.uuid4()), user_id, r["id"],
             json.dumps({"to": recipient, "cc": cc, "subject": subj, "attached": len(files), "files": names[:10]}),
             _now(), _now()),
        )
        autoproc.on_decision(conn, user_id, r["id"], "reply")
        if vybavene:   # 17. 11. 2026 (Bohuslav TG): zodpovedaný mail = vybavený; nie pri odpovedi „odovzdal som správcovi“ (vybavene=False)
            from src.modules import actions_done
            actions_done.set_done(rowid, user_id, "done", actor="reply", conn=conn)
            # 17. 11. 2026: odpoveď odišla → otvorené návrhy k tomuto mailu sa uzavrú (inak ostali v Navrhnutých a dali sa odoslať znova).
            # Len pri vybavujúcej odpovedi – po „odovzdal som správcovi“ (vybavene=False) návrh správcu ostáva otvorený.
            actions_drafts.close_open_drafts(conn, user_id, r["id"], mid)
        conn.commit()
        res = {"ok": True, "message_id": mid, "to": recipient, "attached": len(files), "files": names}
        if missing:
            res["warning"] = Tx("{missing} príloh sa nepodarilo priložiť (chýbajú na disku)", missing=missing) + (" — " + "; ".join(att_err[:3]) if att_err else "")
        return res
    finally:
        conn.close()


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
AUTO_AKTERI = ("claude-auto", "sluzba-auto", "automation")   # A11 (1. 12. 2026): aktéri, ktorých odpoveď nesie Auto-Submitted – režim Auto (= case_auto.ACTORS; tu doslova, case_auto tento modul načíta) a automat recenzií (reviews._send)


# ── v7 D1: Navrhnuté odpovede (reply_drafts) — AI pripraví, odošle VÝHRADNE user klikom ──

_DRAFT_BLOCK_RE = re.compile(r"```draft\s*\n(.*?)\n?```\s*$", re.DOTALL)


def _apply_mailchat_draft(answer, rowid, user_id):
    """D3: ak odpoveď detail-chatu končí ```draft blokom, uloží ho do Navrhnutých odpovedí
    (source=mailchat) a v texte ho nahradí potvrdením. Nič neodosiela. Tolerantné: bez bloku
    vráti odpoveď nezmenenú; nevalidný blok → poznámka o chybe."""
    m = _DRAFT_BLOCK_RE.search(answer or "")
    if not m:
        return answer
    stripped = answer[:m.start()].rstrip()
    try:
        spec = json.loads(m.group(1))
        if not isinstance(spec, dict):
            raise ValueError(Tx("draft blok nie je objekt"))
    except (ValueError, TypeError) as e:
        return stripped + Tx("\n\n⚠️ Návrh odpovede sa nepodarilo spracovať ({str(e)[:80]}).", **{"str(e)[:80]": str(e)[:80]})
    res = save_reply_draft(user_id, rowid, spec.get("body", ""), spec.get("to_addr"),
                           spec.get("subject"), spec.get("attach"),
                           source="mailchat", reason=Txi("návrh z chatu nad správou"))
    if res.get("ok"):
        note = (Tx("✉️ Návrh odpovede uložený do priečinka „Navrhnuté odpovede“ (komu: {1}", **{"1": res['to']}) + (Tx(", prílohy: {1}", **{"1": res['attached']}) if res.get("attached") else "")
                + Tx(") — skontroluj a odošli 1 klikom tam."))
        if res.get("recipient_changed"):
            note += Tx(" ⚠️ Príjemca sa líši od odosielateľa pôvodnej správy!")
        if res.get("warning"):
            note += f" ({res['warning']})"
    else:
        note = Tx("⚠️ Návrh odpovede sa nepodarilo uložiť: {1}", **{"1": res.get('error')})
    return stripped + "\n\n" + note


def _user_addresses(conn, user_id):
    """Adresy patriace userovi (users.email + e-maily jeho účtov) — pre S4 recipient guard."""
    out = set()
    u = conn.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
    if u and u["email"]:
        out.add(u["email"].strip().lower())
    for acc in _accounts().values():
        if acc.get("email"):
            out.add(acc["email"].strip().lower())
    return out


def save_reply_draft(user_id, rowid, body, to_addr=None, subject=None, attach=None,
                     source="assistant", reason=None, replace_open=False, actor=None):
    """Uloží KOMPLETNÚ pripravenú odpoveď do Navrhnutých odpovedí. NIČ neodosiela.
    S4: príjemca iný než odosielateľ originálu a než adresy usera → recipient_changed=1.
    replace_open (17. 11. 2026): ak k mailu už je otvorený návrh, prepíše sa (ten istý draft_id) – používa gen_reply."""
    if not (body or "").strip():
        return {"ok": False, "error": Tx("prázdne telo odpovede")}
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        to_addr = (to_addr or r["from_addr"] or "").strip()
        if not _EMAIL_RE.match(to_addr):
            return {"ok": False, "error": Tx("neplatná e-mailová adresa príjemcu")}
        subj = (subject or "").strip() or ("Re: " + (r["subject"] or ""))
        ids, names, missing = _normalize_attach_ids(conn, user_id, attach)
        if attach and not ids:
            return {"ok": False, "error": Tx("žiadna z požadovaných príloh neexistuje/nie je stiahnutá")}
        changed = int(to_addr.lower() != (r["from_addr"] or "").strip().lower()
                      and to_addr.lower() not in _user_addresses(conn, user_id))
        did = actions_drafts.open_draft_id(conn, user_id, r["id"]) if replace_open else None
        prepis = bool(did)
        if did:   # 17. 11. 2026: prepísanie otvoreného návrhu (staršie duplicitné návrhy sa nemenia)
            conn.execute(
                """UPDATE reply_drafts SET to_addr=?, subject=?, body=?, attach=?, source=?, reason=?,
                          recipient_changed=?, created_ts=? WHERE id=? AND user_id=? AND status='draft'""",
                (to_addr, subj, body, json.dumps(ids, ensure_ascii=False) if ids else None,
                 source, reason, changed, _epoch(), did, user_id))
        else:
            did = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO reply_drafts(id, user_id, email_id, to_addr, subject, body, attach,
                                            source, reason, recipient_changed, status, created_ts)
                   VALUES (?,?,?,?,?,?,?,?,?,?, 'draft', ?)""",
                (did, user_id, r["id"], to_addr, subj, body,
                 json.dumps(ids, ensure_ascii=False) if ids else None,
                 source, reason, changed, _epoch()))
        vysledky_zapis.navrh_vznik(conn, user_id, did, source, actor, prepis)   # Výsledky krok 1: udalosť vzniku návrhu (bez textu)
        conn.commit()
        res = {"ok": True, "draft_id": did, "to": to_addr, "subject": subj,
               "attached": len(ids), "files": names, "recipient_changed": bool(changed)}
        if missing:
            res["warning"] = Tx("{missing} príloh sa nepodarilo zaradiť (chýbajú na disku)", missing=missing)
        return res
    finally:
        conn.close()


def _sent_po_odoslani(acc):
    """Po odoslaní načítať priečinok Odoslané účtu na pozadí (src/pipeline/sync_sent.po_odoslani); chyba nesmie pokaziť odoslanie."""
    try:
        from src.pipeline import sync_sent
        sync_sent.po_odoslani(acc)
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ Sent po odoslaní: {type(e).__name__}: {e}")


def update_reply_draft(user_id, draft_id, to_addr=None, subject=None, body=None, attach=None):
    """attach (18. 11. 2026) = zoznam čísel príloh, ktoré majú pri návrhu ostať; None = prílohy sa nemenia."""
    conn = db.get_conn()
    try:
        d = _draft_row(conn, draft_id, user_id)
        if not d:
            return {"ok": False, "error": Tx("draft nenájdený")}
        if d["status"] != "draft":
            return {"ok": False, "error": Tx("draft je v stave {1} — nedá sa upraviť", **{"1": d['status']})}
        new_to = (to_addr or d["to_addr"]).strip()
        if not _EMAIL_RE.match(new_to):
            return {"ok": False, "error": Tx("neplatná e-mailová adresa príjemcu")}
        e = conn.execute("SELECT from_addr FROM emails WHERE id=? AND user_id=?",
                         (d["email_id"], user_id)).fetchone()
        changed = int(new_to.lower() != ((e["from_addr"] or "").strip().lower() if e else "")
                      and new_to.lower() not in _user_addresses(conn, user_id))
        conn.execute("UPDATE reply_drafts SET to_addr=?, subject=?, body=?, recipient_changed=? "
                     "WHERE id=? AND user_id=?",
                     (new_to, (subject or d["subject"]).strip(), body or d["body"], changed,
                      draft_id, user_id))
        vysledky_zapis.navrh_uprava(conn, user_id, draft_id, (d["to_addr"], d["subject"], d["body"]),
                                    (new_to, (subject or d["subject"]), body or d["body"]))   # Výsledky krok 1: len keď sa niečo zmenilo
        if attach is not None:
            from src.modules import draft_prilohy
            conn.execute("UPDATE reply_drafts SET attach=? WHERE id=? AND user_id=?",
                         (json.dumps(draft_prilohy.over(conn, user_id, attach)), draft_id, user_id))
        conn.commit()
        return {"ok": True, "draft_id": draft_id, "recipient_changed": bool(changed)}
    finally:
        conn.close()


def send_reply_draft(user_id, draft_id, actor="ui", cc=None):
    """Odošle draft — volá sa VÝHRADNE po user kliku v priečinku Navrhnuté odpovede (preto actor ui).
    Idempotentné: už odoslaný/zahodený draft sa znova neodošle.
    O5 (30. 11. 2026): pri prístupe kľúčom API ho volá routes_v6b.koncept_klucom až po kontrole poistkou (actor mcp, cc = povinná kópia)."""
    conn = db.get_conn()
    try:
        d = _draft_row(conn, draft_id, user_id)
        if not d:
            return {"ok": False, "error": Tx("draft nenájdený")}
        if d["status"] != "draft":
            return {"ok": False, "error": Tx("draft už je v stave {1}", **{"1": d['status']})}
        e = conn.execute("SELECT rowid, from_addr FROM emails WHERE id=? AND user_id=?",
                         (d["email_id"], user_id)).fetchone()
        if not e:
            return {"ok": False, "error": Tx("pôvodná správa už neexistuje")}
        try:
            ids = json.loads(d["attach"]) if d["attach"] else []
        except (ValueError, TypeError):
            ids = []
        to_override = d["to_addr"] if d["to_addr"].lower() != (e["from_addr"] or "").lower() else None
        priznak = {"id": draft_id, "text": vysledky_zapis.stav_navrhu(conn, user_id, draft_id)}   # Výsledky krok 1: bez úpravy / upravené / neznáme
    finally:
        conn.close()
    res = send_reply(e["rowid"], user_id, d["body"], subject=d["subject"],
                     attach=[{"att_id": i} for i in ids] or None, to_addr=to_override, cc=cc, actor=actor, navrh=priznak)
    if res.get("ok"):
        conn = db.get_conn()
        try:
            conn.execute("UPDATE reply_drafts SET status='sent', sent_ts=?, sent_message_id=? "
                         "WHERE id=? AND user_id=?", (_epoch(), res.get("message_id"), draft_id, user_id))
            conn.commit()
        finally:
            conn.close()
    return res


def forward_mail(rowid, user_id, to_addr, note="", include_attachments=True, cc=None, actor=None):
    """Prepošle mail inému príjemcovi s pôvodnými prílohami (z disku) + citovaným originálom.
    Owner-scoped (_row). Odchodzí mail → volá sa LEN po user potvrdení (chat návrh / UI klik)."""
    to_addr = (to_addr or "").strip()
    if not _EMAIL_RE.match(to_addr):
        return {"ok": False, "error": Tx("neplatná e-mailová adresa príjemcu")}
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        acc = _accounts().get(r["account_id"])
        if not acc:
            return {"ok": False, "error": Tx("odosielací účet nenájdený")}
        subj = r["subject"] or Txi("(bez predmetu)")
        if not subj.lower().startswith("fwd:"):
            subj = "Fwd: " + subj
        body = (
            ((note or "").strip() + "\n\n" if (note or "").strip() else "")
            + Txi("---------- Preposlaná správa ----------\n")
            + Txi("Od: {1} <{2}>\n", **{"1": r['from_name'] or '', "2": r['from_addr'] or ''})
            + Txi("Dátum: {1}\n", **{"1": r['date'] or ''})
            + Txi("Predmet: {1}\n", **{"1": r['subject'] or ''})
            + Txi("Komu: {1}\n\n", **{"1": r['to_addr'] or ''})
            + (r["body"] or r["snippet"] or "")
        )
        attachments, missing = [], 0
        if include_attachments:
            allowed = os.path.realpath(os.path.join(BASE_DIR, "data", "attachments"))
            for a in db.get_attachments(conn, r["id"], user_id):
                fp = a["file_path"] or ""
                if not os.path.isabs(fp):
                    fp = os.path.join(BASE_DIR, fp)
                real = os.path.realpath(fp)
                if real.startswith(allowed + os.sep) and os.path.isfile(real):
                    attachments.append({"path": real, "filename": a["filename"], "mime_type": a["mime_type"]})
                else:
                    missing += 1
        mid = smtp_client.send_mail(acc, to_addr, subj, body, attachments=attachments, cc=((cc or "").strip() or None))
        _sent_po_odoslani(acc)
        vysledky_zapis.odoslanie(conn, user_id, actor, "email", vysledky_zapis.PREPOSLANIE, vysledky_zapis.VLASTNE, rowid)   # Výsledky krok 1
        conn.execute(
            """INSERT INTO decisions(id, user_id, email_id, type, state, payload, recorded_at, executed_at)
               VALUES (?, ?, ?, 'forward', 'executed', ?, ?, ?)""",
            (str(uuid.uuid4()), user_id, r["id"],
             json.dumps({"to": to_addr, "attached": len(attachments), "missing": missing}), _now(), _now()),
        )
        autoproc.on_decision(conn, user_id, r["id"], "forward")
        conn.commit()
        res = {"ok": True, "message_id": mid, "to": to_addr, "attached": len(attachments)}
        if missing:
            res["warning"] = Tx("{missing} príloh sa nepodarilo priložiť (nie sú stiahnuté)", missing=missing)
        elif r["has_attachment"] and not attachments:
            res["warning"] = Tx("originál má prílohy, ale nie sú stiahnuté — preposlané bez nich")
        return res
    finally:
        conn.close()
