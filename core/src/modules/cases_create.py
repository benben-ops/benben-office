"""Založenie prípadu ručne – tlačidlo „＋ Založiť prípad“ v Prípadoch (25. 11. 2026), aj pre adresu alebo doménu, od ktorej ešte nič neprišlo.

Výsledok je ten istý ako akcia centrály watch_sender (src/ai/orchestrator_v6_core.py `_exec_watch`): pravidlo odosielateľa `watch`
pre vlastníka (sender_policy, scope me) + sledovaný prípad (cases.watched=1). Vstup: `meno@firma.sk` → prípad odosielateľa (kind email),
`@firma.sk` alebo `firma.sk` → prípad domény (kind domain); verejná doména (cases.FREEMAIL + nastavenie cases.freemail_domains) ako doména nie.
Členstvo správ je odvodené (emails.from_addr / emails.domain = id prípadu), existujúce správy vo všetkých priečinkoch patria k prípadu hneď;
ich šum sa prepočíta (policy.set_policy → ochrana.zdvihni_kluc, ochrana.zdvihni_pripad). Existujúci prípad sa nezdvojí – zapne sa sledovanie.
"""
import re

from src.store import db
from src.modules import audit, ochrana, policy
from src.i18n import Tx, Txi

NAZOV_MAX = 120
_DOMENA = re.compile(r"^(?=.{3,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")
_LOKAL = re.compile(r"^[a-z0-9._%+'=-]{1,64}$")


def rozober(vstup):
    """'meno@firma.sk' → ('email', adresa); '@firma.sk' / 'firma.sk' → ('domain', doména); inak ValueError (text pre človeka)."""
    v = (vstup or "").strip().lower().strip("<>").strip()
    if not v:
        raise ValueError(Tx("Zadaj adresu alebo doménu"))
    zle = ValueError(Tx("Neplatná adresa alebo doména: {vstup}", vstup=(vstup or "").strip()[:80]))
    if len(v) > 254 or any(ch.isspace() for ch in v) or v.count("@") > 1:
        raise zle
    if v.startswith("@"):
        v = v[1:]
    if "@" in v:
        lokal, _, dom = v.partition("@")
        if not _LOKAL.match(lokal) or lokal.startswith(".") or lokal.endswith(".") or ".." in lokal or not _DOMENA.match(dom):
            raise zle
        return "email", v
    if not _DOMENA.match(v):
        raise zle
    return "domain", v


def zaloz(user_id, vstup, nazov=None, actor="ui"):
    """Založí (alebo zapne) sledovaný prípad prihláseného používateľa. → {ok, id, kind, existed, title, mails, sprava} / {ok: False, error}."""
    try:
        kind, cid = rozober(vstup)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    nazov = re.sub(r"\s+", " ", str(nazov or "")).strip()
    if len(nazov) > NAZOV_MAX:
        return {"ok": False, "error": Tx("Názov je pridlhý (najviac {n} znakov)", n=NAZOV_MAX)}
    conn = db.get_conn()
    try:
        from src.modules import cases as cases_mod
        if kind == "domain" and cid in cases_mod._freemail_set(conn):
            return {"ok": False, "error": Tx("Verejná doména {domena} nemôže byť prípad – zadaj celú adresu (napr. meno@{domena})", domena=cid)}
        cur = db.get_case(conn, cid, user_id)
        existed = cur is not None
        kluc = f"{kind}:{cid}"
        pol = policy.get_policy(conn, user_id, kluc)
        if not pol or pol["verdict"] not in ("watch", "case"):   # silnejšie pravidlo (case) sa neoslabí
            policy.set_policy(conn, user_id, kluc, "watch", source="user", scope="me", reason=Txi("založené v Prípadoch"))
        polia = {"watched": 1, "blocked": 0, "kind": kind}
        if nazov:
            polia["title"] = nazov
        db.upsert_case(conn, cid, polia, user_id=user_id)
        zdvihnute = ochrana.zdvihni_pripad(conn, user_id, cid, kind)
        mails = conn.execute(f"SELECT COUNT(*) FROM emails WHERE {cases_mod._case_match(kind)} AND user_id=?",
                             (cid, user_id)).fetchone()[0]
        audit.log(conn, user_id, actor, "case_create", cid, None, ok=True,
                  detail=f"kind={kind} existed={int(existed)} mails={mails} noise_up={zdvihnute}")
        conn.commit()
        row = db.get_case(conn, cid, user_id)
        sprava = (Tx("Prípad už existuje – sledovanie zapnuté") if existed
                  else Tx("Prípad {cid} založený · správ: {n}", cid=cid, n=mails))
        return {"ok": True, "id": cid, "kind": kind, "existed": existed, "title": row["title"] or cid,
                "mails": mails, "sprava": sprava}
    finally:
        conn.close()
