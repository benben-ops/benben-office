"""Pravidlo pre Google recenzie (F6, 2026-09-23, pokyn usera TG) — docs/REVIEWS-RULE.md.

Upozornenie z Firemného profilu („Používateľ X napísal recenziu na firmu …“, businessprofile-noreply@google.com)
→ parsovanie (meno, hviezdičky, text, odkaz) → návrh odpovede (šablóna podľa hviezdičiek; pri texte voliteľne AI motor)
→ e-mail na reviews.to_addr (user_660bd@example-trade.example) S KÓPIOU na adresu účtu, kam upozornenie prišlo (kontrola usera)
→ akcia prípadu (case_actions kind=reply) → done, Telegram správa, audit, dedup v settings (reviews.sent.<rowid>).
Režim reviews.mode: auto = odoslať hneď | propose = neodosielať, len Telegram návrh. Volané z pipeline po fetch/sync.
Odosielanie ide cez actions.send_reply (decisions + IMAP-first pravidlá služby); fail-open: chyba jedného mailu
nezastaví ostatné a zapíše sa do auditu ok=0.
"""
import json
import re
import time

from src.store import db
from src.modules import spravca
from src.modules import audit, notify
from src.i18n import Txi

SENDER = "businessprofile-noreply@google.com"
SUBJECT_RE = re.compile(r"napísal[a]?\s+recenziu|wrote a review", re.I)
DEFAULTS = {"reviews.enabled": "1", "reviews.mode": "auto", "reviews.to_addr": db.APP_DEFAULTS.get("reviews.to_addr") or "",
            "reviews.cc_self": "1", "reviews.max_age_days": "30", "reviews.ai": "1"}
SIGN = db.APP_DEFAULTS.get("reviews.sign") or ""          # podpis je údaj inštalácie (config/local-defaults.json)
CONTACT = db.APP_DEFAULTS.get("reviews.contact") or ""
ACTOR = "rule"
NEOVERENE = "reviews.neoverene."   # B1 (1. 12. 2026): <predpona><rowid> = čas, keď upozornenie bez overeného odosielateľa dostal správca (automat neodpovedal)


def setting(conn, key, user_id=1):
    v = db.get_setting(conn, key, user_id)
    return v if v not in (None, "") else DEFAULTS.get(key, "")


def enabled(conn, user_id=1):
    return setting(conn, "reviews.enabled", user_id) == "1"


def is_review(from_addr, subject):
    return (from_addr or "").strip().lower() == SENDER and bool(SUBJECT_RE.search(subject or ""))


def parse(subject, body):
    """→ {name, stars, text|None, url|None}. Text: riadky pod menom po „Odpovedzte na recenziu“;
    „(Translated by Google) …“ → berie sa časť „(Original)“; „odoslal len hodnotenie“ → None."""
    m = re.search(r"Používateľ\s+(.+?)\s+napísal[a]?\s+recenziu", subject or "", re.I)
    name = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    body = body or ""
    ms = re.search(r"(\d)\s*[‑\-–]\s*hviezdičkov", body)
    stars = int(ms.group(1)) if ms else None
    text = None
    lines = [ln.rstrip() for ln in body.splitlines()]
    start = None
    for i, ln in enumerate(lines):
        if ln.strip() == "Prečítať recenziu":
            start = i + 1
            break
    if start is not None:
        block = []
        for ln in lines[start:]:
            s = ln.strip()
            if s.startswith("Odpovedzte na recenziu"):
                break
            if s.startswith("<") or s == "":
                continue
            block.append(s)
        if block:
            # prvý riadok pod „Prečítať recenziu“ = celé meno recenzenta (predmet má často len krstné meno)
            if not name or block[0].lower().startswith(name.lower()) or name.lower() in block[0].lower():
                name = block[0]
                full = " ".join(block[1:])
            else:
                full = " ".join(block)
            if "odoslal len hodnotenie" in full.lower() or "only left a rating" in full.lower():
                text = None
            else:
                mo = re.search(r"\(Original\)\s*(.*)$", full, re.S)
                if mo:
                    full = mo.group(1)
                full = re.sub(r"\(Translated by Google\).*?(?=\(Original\)|$)", "", full, flags=re.S).strip()
                text = re.sub(r"\s+", " ", full).strip() or None
                if text and not text.endswith((".", "!", "?", "…")):
                    text += "."
    mu = re.search(r"<?(https://business\.google\.com/[^\s>]*?/reviews/[^\s>]*)>?", body)
    url = mu.group(1) if mu else None
    return {"name": name, "stars": stars, "text": text, "url": url}


def _stars_word(n):
    return {1: Txi("jednu hviezdičku"), 2: Txi("dve hviezdičky"), 3: Txi("tri hviezdičky"), 4: Txi("štyri hviezdičky"), 5: Txi("päť hviezdičiek")}.get(n, Txi("hodnotenie"))


def compose(parsed, conn=None, user_id=1):
    """Návrh odpovede: šablóna podľa hviezdičiek; pri texte a reviews.ai=1 skúsi AI motor služby (bez nástrojov), inak šablóna.
    → (text, source) kde source ∈ template|ai."""
    name, stars, text = parsed.get("name") or "", parsed.get("stars"), parsed.get("text")
    who = f", {name}" if name else ""
    if stars is not None and stars <= 3:
        base = (Txi("Ďakujeme za spätnú väzbu{who}. Mrzí nás, že vaša skúsenosť nebola podľa predstáv. Prosíme, ozvite sa nám na {CONTACT}, radi to preveríme a napravíme. {SIGN}", who=who, CONTACT=CONTACT, SIGN=SIGN))
    elif text:
        base = Txi("Ďakujeme za {_stars_word(stars)} aj za milé slová{who}! Teší nás, že ste boli spokojní. Radi pomôžeme aj nabudúce. {SIGN}", who=who, SIGN=SIGN, **{"_stars_word(stars)": _stars_word(stars)})
    else:
        base = Txi("Ďakujeme za {_stars_word(stars)}{who}! Vážime si to. Ak budete nabudúce potrebovať batériu alebo poradiť s výberom, sme tu pre vás. {SIGN}", who=who, SIGN=SIGN, **{"_stars_word(stars)": _stars_word(stars)})
    if text and conn is not None and setting(conn, "reviews.ai", user_id) == "1":
        try:
            from src.ai import engine, jazyk_vystupov
            settings = db.load_settings()
            prompt = ("Si zákaznícka podpora " + (db.APP_DEFAULTS.get("reviews.shop_desc") or "e-shopu") + jazyk_vystupov.pokyn("recenzia", ". Napíš krátku (2–3 vety) slovenskú verejnú odpoveď na recenziu ") +   # krok 7
                      "na Google. Reaguj na obsah recenzie, poďakuj, nesľubuj zľavy, nepíš nič nepravdivé, podpis presne: " + SIGN +
                      ". Pri 1–3 hviezdičkách sa ospravedlň a ponúkni kontakt " + CONTACT + ". Vráť len JSON {\"reply\": \"...\"}.\n"
                      + json.dumps({"meno": name, "hviezdicky": stars, "text": text}, ensure_ascii=False))
            out = engine.run_claude(prompt, settings, ucel="recenzia", user_id=user_id)
            j = engine.extract_json(out)
            reply = (j or {}).get("reply") if isinstance(j, dict) else None
            if reply and 20 <= len(reply) <= 700 and SIGN in reply:
                return reply.strip(), "ai"
        except Exception as e:   # AI je len vylepšenie — šablóna vždy funguje
            print(f"⚠️ reviews: AI odpoveď zlyhala, použitá šablóna: {type(e).__name__}: {str(e)[:120]}")
    return base, "template"


def build_mail(parsed, reply, source, cc, zdroj=None):
    """E-mail s návrhom odpovede. zdroj = None → recenzia na Googli; zdroj = názov miesta (Heureka, Shoptet…) → znenia pre recenziu z obchodu.
    Krok 4c (23. 11. 2026): modul recenzie predtým tieto kusy nahrádzal v hotovom slovenskom texte – v inom jazyku by sa nenašli, preto ide zdroj parametrom."""
    stars = parsed.get("stars")
    hviezdy = stars if stars is not None else '?'
    if zdroj is None:
        subj = Txi("Recenzia Google: {1} ({2}★) – návrh odpovede", **{"1": parsed.get('name') or Txi('neznámy'), "2": hviezdy})
        prisla = Txi("na Google prišla nová recenzia od {1}", **{"1": parsed.get('name') or Txi('neznámeho používateľa')})
        text = Txi("Text recenzie: ")
        kam = Txi("NAVRHOVANÁ ODPOVEĎ (skopírujte do Firemného profilu → Odpovedať na recenziu):")
    else:
        subj = Txi("Recenzia {zdroj}: {meno} ({hviezdy}★) – návrh odpovede", zdroj=zdroj, meno=parsed.get('name') or Txi('zákazník'), hviezdy=hviezdy)
        prisla = (Txi("na {zdroj} prišla nová recenzia (hodnotenie) od {meno}", zdroj=zdroj, meno=parsed['name']) if parsed.get('name')
                  else Txi("na {zdroj} prišla nová recenzia (hodnotenie) od zákazníka ({zdroj})", zdroj=zdroj))
        text = (Txi("Objednávka: {objednavka}\nText recenzie:", objednavka=parsed['order_id']) + " ") if parsed.get("order_id") else Txi("Text recenzie: ")
        kam = Txi("NAVRHOVANÁ ODPOVEĎ (skopírujte do administrácie {zdroj} → reakcia na hodnotenie):", zdroj=zdroj)
    lines = [Txi("Dobrý deň,"), "",
             prisla + (Txi(" ({stars} hviezdičiek)", stars=stars) if stars is not None else "") + ".",
             text + (parsed.get("text") or Txi("(len hodnotenie, bez textu)")), "",
             kam, "", reply, ""]
    if parsed.get("url"):
        lines += [Txi("Odkaz na odpoveď: ") + parsed["url"], ""]
    lines += [Txi("Návrh vytvoril automat služby pošty ({1}); kópia pre kontrolu: {2}.", **{"1": 'AI' if source == 'ai' else Txi('šablóna'), "2": cc or '—'})]
    return subj, "\n".join(lines)


def predmet_navrhu_re():
    """Regulárny výraz presného tvaru predmetu, ktorý skladá build_mail pre recenziu na Googli (v jazyku inštalácie).
    27. 11. 2026: podľa neho kontrola_vykonaneho.py spozná kontrolnú kópiu návrhu vo vlastnej schránke."""
    vzor = Txi("Recenzia Google: {1} ({2}★) – návrh odpovede", **{"1": "\x00", "2": "\x01"})
    return re.compile("^" + re.escape(vzor).replace(re.escape("\x00"), ".+").replace(re.escape("\x01"), r"[0-9?]") + "$")


def _send(rowid, user_id, body, subject, to_addr, cc):
    """Oddelené kvôli testom (monkeypatch)."""
    from src.modules import actions
    return actions.send_reply(rowid, user_id, body, subject=subject, to_addr=to_addr, cc=cc, actor="automation")


def candidates(conn, user_id=1):
    max_age = int(setting(conn, "reviews.max_age_days", user_id) or 30)
    since = int(time.time()) - max_age * 86400
    rows = conn.execute(
        "SELECT rowid, id, account_id, from_addr, subject, body FROM emails WHERE user_id=? AND from_addr=? AND ts>=? "
        "AND COALESCE(folder,'') NOT IN ('archived','trash') ORDER BY ts", (user_id, SENDER, since)).fetchall()
    out = []
    for r in rows:
        if not is_review(r["from_addr"], r["subject"]):
            continue
        if db.get_setting(conn, f"reviews.sent.{r['rowid']}", user_id):
            continue
        if db.get_setting(conn, f"{NEOVERENE}{r['rowid']}", user_id):   # B1: upozornenie bez overeného odosielateľa už išlo správcovi
            continue
        out.append(r)
    return out


def process(user_id=1, only_rowids=None):
    """Spracuje nové upozornenia na recenzie. Vracia zoznam výsledkov [{rowid, name, stars, mode, ok, to, cc, error}]."""
    results = []
    conn = db.get_conn()
    try:
        if not enabled(conn, user_id):
            return results
        mode = setting(conn, "reviews.mode", user_id)
        to_addr = setting(conn, "reviews.to_addr", user_id).strip()
        if not to_addr:      # 22. 11. 2026: inštalácia bez adresy pre recenzie – pravidlo nemá komu písať, preto nerobí nič (žiadna správa,
            return results   # žiadne zadanie pre AI). Predtým sa to isté upozornenie spracovalo pri každom behu pošty znova. Po doplnení adresy sa spracuje.
        cc_self = setting(conn, "reviews.cc_self", user_id) == "1"
        from src.modules import actions
        accounts = actions._accounts()
        rows = [r for r in candidates(conn, user_id) if not only_rowids or r["rowid"] in only_rowids]
    finally:
        conn.close()
    for r in rows:
        parsed = parse(r["subject"], r["body"])
        conn = db.get_conn()
        try:
            # B1 (1. 12. 2026, src/modules/overenie_odosielatela.py): adresa odosielateľa sa dá podvrhnúť – pri „vynucovat“ automat odpovedá
            # len na upozornenie s overeným odosielateľom; inak ho dostane správca (raz) a AI motor sa nad textom nespúšťa
            from src.modules import overenie_odosielatela
            neovereny = overenie_odosielatela.posud(conn, user_id, "reviews", [r["id"]], "recenzie")
            if neovereny:
                db.set_settings(conn, {f"{NEOVERENE}{r['rowid']}": str(int(time.time()))}, user_id)
                audit.log(conn, user_id, ACTOR, "review_neovereny", str(r["rowid"]), r["account_id"], ok=False, detail=neovereny, commit=True)
                notify.send_telegram(Txi("⚠️ Upozornenie na recenziu (správa č. {1}) automat nevybavil: {2}. Pozrite si správu v pošte.", **{"1": r['rowid'], "2": neovereny}), user_id, conn)
                results.append({"rowid": r["rowid"], "name": parsed["name"], "stars": parsed["stars"], "mode": mode, "to": to_addr, "cc": None, "ok": False, "error": neovereny})
                continue
            reply, source = compose(parsed, conn, user_id)
            self_addr = (accounts.get(r["account_id"]) or {}).get("email") or ""
            cc = self_addr if cc_self and self_addr and self_addr.lower() != to_addr.lower() else None
            subj, body = build_mail(parsed, reply, source, cc)
            res = {"rowid": r["rowid"], "name": parsed["name"], "stars": parsed["stars"], "mode": mode, "to": to_addr, "cc": cc, "ok": False, "reply": reply}
            if mode == "propose" or not to_addr:
                notify.send_telegram(Txi("📝 Recenzia od {1} ({2}★) — návrh odpovede (režim návrh, neodoslané):\n{reply}\nOdoslať na {3}: napíš „ok recenzia {4}“.", reply=reply, **{"1": parsed['name'], "2": parsed['stars'], "3": to_addr or '—', "4": r['rowid']}), user_id, conn)
                res["ok"] = True
                audit.log(conn, user_id, ACTOR, "review_reply_proposed", str(r["rowid"]), r["account_id"], ok=True, detail=f"{parsed['name']} {parsed['stars']}★ {source}", commit=True)
                results.append(res)
                continue
            from src.modules import comm_firewall   # F1 firewall (11. 11. 2026): recenzie = skupina SYSTEM (akcia reviews)
            fw = comm_firewall.check(conn, "reviews", "email", to_addr, cc=cc, account=r["account_id"], action="reviews")
            if not fw["allowed"]:
                res["error"] = comm_firewall.error_text(fw)
                audit.log(conn, user_id, ACTOR, "review_reply_sent", str(r["rowid"]), r["account_id"], ok=False, detail=res["error"], commit=True)
                results.append(res)
                continue
        finally:
            conn.close()
        try:
            sent = _send(r["rowid"], user_id, body, subj, to_addr, cc)
        except Exception as e:
            sent = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}
        conn = db.get_conn()
        try:
            if sent.get("ok"):
                db.set_settings(conn, {f"reviews.sent.{r['rowid']}": str(int(time.time()))}, user_id)
                for a in conn.execute("SELECT id FROM case_actions WHERE user_id=? AND email_id=? AND kind='reply' AND status='pending'", (user_id, r["id"])).fetchall():
                    db.set_case_action(conn, a["id"], user_id, "done", note=Txi("návrh odpovede poslaný na {to_addr} (pravidlo recenzie, {source})", to_addr=to_addr, source=source))
                audit.log(conn, user_id, ACTOR, "review_reply_sent", str(r["rowid"]), r["account_id"], ok=True, detail=f"{parsed['name']} {parsed['stars']}★ → {to_addr} cc {cc or '-'} ({source})", commit=True)
                try:   # 27. 11. 2026: priamy zápis „vybavené – auto“ na upozornení, ktoré automat práve vybavil (kontrola_vykonaneho.py); fail-open
                    from src.modules import kontrola_vykonaneho
                    kontrola_vykonaneho.oznac(conn, user_id, r["rowid"], Txi("automat recenzií odoslal návrh odpovede na {to_addr}", to_addr=to_addr))
                except Exception as e:
                    print(f"⚠️ kontrola vykonaného (recenzia {r['rowid']}): {type(e).__name__}: {e}")
                notify.send_telegram(Txi("⭐ Recenzia od {1} ({2}★) → návrh odpovede poslaný na {to_addr}", to_addr=to_addr, **{"1": parsed['name'], "2": parsed['stars']}) + (Txi(" (kópia {cc})", cc=cc) if cc else "") + Txi(".\nOdpoveď: {reply}", reply=reply), user_id, conn)
                res["ok"] = True
            else:
                res["error"] = sent.get("error", Txi("odoslanie zlyhalo"))
                audit.log(conn, user_id, ACTOR, "review_reply_sent", str(r["rowid"]), r["account_id"], ok=False, detail=res["error"], commit=True)
            conn.commit()
        finally:
            conn.close()
        results.append(res)
    return results
