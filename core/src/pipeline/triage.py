"""AI triage pipeline — dávkovo klasifikuje e-maily bez AI (ai_done=0).

V6 F2 (spec §3/F2 body 2–3):
  - spracúva VŠETKO v okne (`WHERE ai_done=0`, nie len unread) po dávkach do stropu triage.cap_per_run,
  - maily s policy noise|block (policy.resolve) AI NEvidí: ai_category=noise, ai_done=1,
    ai_analysis='policy:<verdict>', policy_verdict + policy.apply_verdict podľa režimu (list/label/auto),
  - prompt dostane roly usera (## Roly) a AI vráti `relevance` {role_id: {level, reason}} → mail_relevance;
    ai_category = max(level cez roly usera) (crit>high>act>info>noise), ostatné polia ostávajú;
    25. 11. 2026: výsledok „noise“ sa zdvihne na „info“ pri chránenej správe alebo pri ai_kind do|wait (src/modules/ochrana.py),
  - neznámy odosielateľ (resolve → None) → policy.propose_policy (verdikt z max relevancie), len ak návrh neexistuje.

Usage:
  python3 -m src.pipeline.triage             # všetky netriagované
  python3 -m src.pipeline.triage --limit 8   # len prvých 8
"""
import argparse
import json
import os

from src.store import db
from src.ai import engine
from src.connectors import imap_client
from src.modules import ochrana, policy, relevance, roles as roles_mod
from src.i18n import Tx, Txi, Tx_

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROMPT_FILE = os.path.join(BASE_DIR, "src", "ai", "prompts", "triage.md")

VALID_PRIORITY = {"crit", "high", "act", "info", "noise"}
VALID_KIND = {"do", "wait", "info"}
POLICY_SKIP = ("noise", "block")                    # verdikty, ktoré AI nespracúva
POLICY_VERDICT_LABEL = {"noise": Tx_("Šum (policy)"), "block": Tx_("Blokované (policy)")}
# návrh policy pre neznámeho odosielateľa podľa max relevancie (spec F1.3 / zadanie F2)
LEVEL_TO_PROPOSAL = {"noise": "noise", "info": "normal", "act": "watch", "high": "watch", "crit": "watch"}
ROW_COLS = "rowid, id, user_id, account_id, raw_uid, from_name, from_addr, domain, subject, snippet, body"


def _chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def build_prompt(template, batch, learning="", roles=None):
    """roles = [{id, description}, ...] usera účtu (F2). Ak šablóna (napr. admin override) nemá {{ROLES}},
    sekcia Roly sa doplní pred „## Vstup" (alebo na koniec)."""
    from src.ai import sanitize
    template = template.replace("{{LEARNING}}", learning or "(zatiaľ žiadne naučené vzory)")
    roles_txt = roles_mod.prompt_section(roles or [])
    if "{{ROLES}}" in template:
        template = template.replace("{{ROLES}}", roles_txt)
    else:
        sec = ("## Roly\nPre KAŽDÝ e-mail a KAŽDÚ rolu vráť `relevance` = {role_id: {level, reason}} "
               "(level ∈ crit|high|act|info|noise).\n" + roles_txt + "\n\n")
        i = template.find("## Vstup")
        template = (template[:i] + sec + template[i:]) if i >= 0 else (template + "\n\n" + sec)
    template = sanitize.HARDENING + "\n\n" + template
    items = []
    for ref, row in enumerate(batch):
        items.append({
            "ref": ref,
            "from": sanitize.field(row["from_name"] or row["from_addr"] or "", 120),
            "domain": sanitize.field(row["domain"] or "", 80),
            "subject": sanitize.field(row["subject"] or "", 200),
            "snippet": sanitize.clean((row["body"] or row["snippet"] or "")[:600]).replace(sanitize.OPEN, "(").replace(sanitize.CLOSE, ")"),
        })
    return template.replace("{{EMAILS}}", json.dumps(items, ensure_ascii=False, indent=2))


def _maybe_propose(conn, row, level, reason, confidence):
    """Neznámy odosielateľ: návrh policy (kind=policy) — len ak pre mail ešte žiadny návrh neexistuje
    (PK mail_proposals(user_id, email_id) → ticho preskoč). Chyba návrhu nikdy nezhodí triage."""
    verdict = LEVEL_TO_PROPOSAL.get(level or "info", "normal")
    ek, dk = policy.keys_for(row["from_addr"], row["domain"])
    key = ek or dk
    if not key:
        return None
    if conn.execute("SELECT 1 FROM mail_proposals WHERE user_id=? AND email_id=?", (row["user_id"], row["id"])).fetchone():
        return None
    try:
        return policy.propose_policy(conn, row["user_id"], row["id"], key, verdict,
                                     reason=(reason or Txi("AI triage: relevancia {level}", level=level))[:200], confidence=confidence)
    except Exception as e:   # ValueError / sqlite IntegrityError (súbeh) → preskoč
        print(f"  ⚠️ návrh policy pre {row['id']} preskočený: {type(e).__name__}: {str(e)[:80]}")
        return None


def apply_results(conn, batch, results, user_roles=(), unknown_ids=()):
    """Zapíše AI výsledok per mail. user_roles = role_id usera (relevancia sa berie len pre ne);
    unknown_ids = emails.id bez policy (→ návrh policy). Vracia počet zapísaných."""
    by_ref = {}
    for r in results:
        if isinstance(r, dict) and "ref" in r:
            try:
                by_ref[int(r["ref"])] = r
            except (TypeError, ValueError):
                continue
    applied = 0
    unknown = set(unknown_ids or ())
    for ref, row in enumerate(batch):
        r = by_ref.get(ref)
        if not r:
            continue
        priority = r.get("priority") if r.get("priority") in VALID_PRIORITY else "info"
        kind = r.get("kind") if r.get("kind") in VALID_KIND else "info"
        try:
            conf = max(0.0, min(1.0, float(r.get("confidence", 0.5))))
        except (TypeError, ValueError):
            conf = 0.5
        rel = relevance.parse_ai(r.get("relevance"), user_roles)
        if rel:
            relevance.set_many(conn, row["id"], row["user_id"], rel)
            priority = relevance.max_level([v["level"] for v in rel.values()], priority)
        # 25. 11. 2026: šum nie pri hviezdičke, prípade, sledovanom odosielateľovi, otvorenej akcii/úlohe ani pri konaní (do|wait) – src/modules/ochrana.py
        priority = ochrana.kategoria_mailu(conn, row["user_id"], row["rowid"], priority, kind)
        conn.execute(
            """UPDATE emails SET ai_category=?, ai_verdict=?, ai_kind=?,
                   ai_confidence=?, ai_analysis=?, ai_done=1 WHERE id=? AND user_id=?""",
            (priority, (r.get("verdict") or "")[:80], kind, conf,
             (r.get("analysis") or "")[:300], row["id"], row["user_id"]),
        )
        if row["id"] in unknown:
            _maybe_propose(conn, row, priority, r.get("analysis"), conf)
        applied += 1
    conn.commit()
    return applied


def apply_policy_skip(conn, row, verdict, source, key):
    """Mail s policy noise|block: kategória priamo z policy (bez AI) + apply_verdict podľa režimu.
    25. 11. 2026: chránená správa (hviezdička, prípad, otvorená akcia/úloha – ochrana.py) dostane kategóriu info namiesto noise."""
    kat = ochrana.kategoria_mailu(conn, row["user_id"], row["rowid"], "noise", "info")
    conn.execute(
        """UPDATE emails SET ai_category=?, ai_verdict=?, ai_kind='info', ai_confidence=1.0,
               ai_analysis=?, ai_done=1, policy_verdict=? WHERE id=? AND user_id=?""",
        (kat, Txi(POLICY_VERDICT_LABEL[verdict]) if verdict in POLICY_VERDICT_LABEL else verdict, f"policy:{verdict}", verdict, row["id"], row["user_id"]))
    conn.commit()
    try:
        return policy.apply_verdict(conn, row["user_id"], row, verdict, source=source, key=key, actor="policy")
    except Exception as e:
        print(f"  ⚠️ apply_verdict {verdict} pre {row['id']}: {type(e).__name__}: {str(e)[:100]}")
        return {"verdict": verdict, "ok": False, "error": str(e)[:100]}
    finally:
        conn.commit()


def _load_accounts_map():
    """Účty z DB (zdroj pravdy) ako {id: nested_dict}."""
    conn = db.get_conn()
    try:
        return {a["id"]: a for a in db.list_accounts(conn)}
    finally:
        conn.close()


def _ensure_bodies(conn, rows, settings):
    """Lazy: stiahne telá pre vybrané riadky bez tela (zoskupené per účet). Triage potrebuje text.
    Volá sa LEN pre maily, ktoré idú do AI (policy noise|block telo nepotrebujú — spec Q1)."""
    need = [r for r in rows if not (r["body"] or "").strip() and r["raw_uid"] is not None]
    if not need:
        return 0
    accounts = _load_accounts_map()
    by_acc = {}
    for r in need:
        by_acc.setdefault(r["account_id"], []).append(r)
    fetched = 0
    for acc_id, items in by_acc.items():
        acc = accounts.get(acc_id)
        if not acc:
            continue
        uid2id = {r["raw_uid"]: r["id"] for r in items}
        try:
            imapc = imap_client.open_inbox(acc)
        except Exception as e:
            print(f"  ⚠️ telá {acc_id}: {type(e).__name__}: {str(e)[:100]}")
            continue
        try:
            bodies = imap_client.fetch_bodies(imapc, list(uid2id.keys()), acc, settings)
        finally:
            imap_client._safe_logout(imapc)
        for uid, (body, snippet) in bodies.items():
            db.set_body(conn, uid2id[uid], body, snippet, acc_id)
            fetched += 1
    return fetched


def _split_by_policy(conn, rows):
    """→ (ai_rows, skipped, unknown_ids). skipped = [(row, verdict, source, key)] pre noise|block."""
    ai_rows, skipped, unknown = [], [], set()
    roles_cache = {}
    for r in rows:
        uid = r["user_id"]
        if uid not in roles_cache:
            roles_cache[uid] = roles_mod.role_ids_for_user(conn, uid)
        verdict, source, key = policy.resolve(conn, uid, r["from_addr"], r["domain"], roles_cache[uid])
        if verdict in POLICY_SKIP:
            skipped.append((r, verdict, source, key))
        else:
            ai_rows.append(r)
            if verdict is None:
                unknown.add(r["id"])
    return ai_rows, skipped, unknown


def run_triage(limit=None, batch=None, user_id=None):
    """Spracuje maily s ai_done=0 (prečítané aj neprečítané), najnovšie prvé, do stropu cap_per_run.
    Policy noise|block → bez AI. Ostatným lazy-fetchne telá a klasifikuje AI. Zvyšok NAD strop sa ODLOŽÍ
    (ostáva ai_done=0) na ďalší beh."""
    settings = db.load_settings()
    conn = db.init_db()
    cap = int(limit or db.get_setting(conn, "triage.cap_per_run"))
    batch_size = batch or settings["ai"]["batch_size"]
    from src.ai import promptlib
    from src.ai import jazyk_vystupov
    template = jazyk_vystupov.pokyn("triage", promptlib.get_prompt("triage"))   # krok 7: jazyk výstupov AI (slovensky bez zmeny)

    rows = conn.execute(   # V6 F5b: user_id → len maily daného usera (ne-admin fetch/sync)
        f"SELECT {ROW_COLS} FROM emails WHERE ai_done=0 AND (? IS NULL OR user_id=?) ORDER BY ts DESC LIMIT ?",
        (user_id, user_id, cap)).fetchall()
    if not rows:
        print("✓ Nič na triage (žiadne nespracované maily).")
        return 0

    ai_rows, skipped, unknown = _split_by_policy(conn, rows)
    for r, verdict, source, key in skipped:
        apply_policy_skip(conn, r, verdict, source, key)
    if skipped:
        print(f"▸ Policy bez AI: {len(skipped)} mailov (noise/block)")
    # F13 (14. 10. 2026): vydávanie sa za vlastníka (naše meno z cudzej adresy) → podvod bez AI (+ Kôš, ak je pravidlo zapnuté)
    from src.modules import triage_examples
    imp = [r for r in ai_rows if triage_examples.is_impersonation(conn, r["user_id"], r["from_name"], r["from_addr"])]
    if imp:
        ai_rows = [r for r in ai_rows if r["id"] not in {x["id"] for x in imp}]
        unknown -= {r["id"] for r in imp}
        trashed = sum(1 for r in imp if triage_examples.apply_impersonation(conn, r)["trashed"])
        skipped = list(skipped) + [(r, "impersonation", "rule", None) for r in imp]
        print(f"▸ Podvod (vydávanie sa za vlastníka) bez AI: {len(imp)} mailov, do Koša {trashed}")
    if not ai_rows:
        print(f"--- Triage hotový: 0 cez AI, {len(skipped)} podľa policy ---")
        return len(skipped)

    bodies_n = _ensure_bodies(conn, ai_rows, settings)
    if bodies_n:
        print(f"▸ Stiahnuté telá pred triage: {bodies_n}")
        ids = [r["id"] for r in ai_rows]
        qmarks = ",".join("?" * len(ids))
        ai_rows = conn.execute(
            f"SELECT {ROW_COLS} FROM emails WHERE id IN ({qmarks}) ORDER BY ts DESC", ids).fetchall()

    from src.modules import actions
    # Spracovanie PER USER — learning kontext + roly + personalizácia sú izolované medzi užívateľmi.
    by_user = {}
    for r in ai_rows:
        by_user.setdefault(r["user_id"], []).append(r)

    print(f"▸ Triage {len(ai_rows)} mailov pre {len(by_user)} užívateľov v dávkach po {batch_size} (model {settings['ai']['model']}, strop {cap})")
    total = len(skipped)
    for uid, urows in by_user.items():
        actions.update_learning(uid)
        learning = actions.get_learning_context(uid)
        if learning:
            print(f"▸ Personalizácia (user {uid}): {len(learning.splitlines())} naučených vzorov")
        examples = triage_examples.prompt_section(conn, uid)   # F13: potvrdené verdikty ako vzory
        if examples:
            learning = (learning + "\n\n" if learning else "") + examples
            print(f"▸ Potvrdené vzory (user {uid}): {len(examples.splitlines()) - 1}")
        roles = roles_mod.roles_for_user(conn, uid)
        role_ids = tuple(r["id"] for r in roles)
        for n, b in enumerate(_chunks(urows, batch_size), 1):
            prompt = build_prompt(template, b, learning, roles)
            try:
                results = engine.extract_json(engine.run_claude(prompt, settings, ucel="triedenie", user_id=uid))
                if isinstance(results, dict):
                    results = [results]
                applied = apply_results(conn, b, results, role_ids, unknown)
                total += applied
                print(f"  user {uid} dávka {n}: {applied}/{len(b)} klasifikovaných")
            except Exception as e:
                print(f"  ⚠️ user {uid} dávka {n} zlyhala: {type(e).__name__}: {str(e)[:120]}")

    deferred = conn.execute("SELECT COUNT(*) FROM emails WHERE ai_done=0").fetchone()[0]
    tail = Tx(" · ODLOŽENÝCH {deferred} (strop {cap}, spracujú sa ďalším behom)", deferred=deferred, cap=cap) if deferred else ""
    print(f"--- Triage hotový: {total} e-mailov ({len(skipped)} podľa policy){tail} ---")
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help=Tx("max e-mailov na triage (override cap_per_run)"))
    ap.add_argument("--batch", type=int, help="override batch_size")
    args = ap.parse_args()
    run_triage(limit=args.limit, batch=args.batch)


if __name__ == "__main__":
    main()
