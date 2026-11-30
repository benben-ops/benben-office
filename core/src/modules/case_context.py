"""Kontext prípadu (F7, docs/plans/case-context-v2.md): inštrukcie, tón, ciele, stratégia, taktika, fakty, poznámky
per prípad + globálny profil užívateľa ('*'), vrstvenie pri čítaní, história zmien s prepojením na LIDA session,
vzťahy prípadov (same_person / child_of) a účastníci prípadu s cieľmi (identified / assumed).

Vrstvy pri čítaní (nižšia dopĺňa, konkrétnejšia má prednosť = je uvedená posledná):
    '*' (globálny profil) → doména (pre e-mailový prípad; aj child_of rodičia) → peers (same_person) → samotný prípad.
Zápis: set_section(mode replace|append) → case_context + riadok v case_context_log. Nič sa nemaže.
"""
import json
from datetime import datetime, timezone

from src.store import db
from src.store.db_schema_ctx import SECTIONS, RELATIONS, GOAL_STATUSES, GLOBAL_CASE
from src.i18n import Tx, Tx_

MAX_SECTION_CHARS = 8000
MAX_LAYER_TEXT = 2000          # limit na sekciu pri skladaní do promptu AI (F2) — tu len export


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_case(case_id):
    c = (case_id or "").strip().lower()
    if not c:
        raise ValueError(Tx("case_id je povinné"))
    if len(c) > 200:
        raise ValueError(Tx("case_id je pridlhé"))
    return c


def _ensure_case_row(conn, uid, cid):
    """Kontext môže vzniknúť skôr než sledovanie; riadok v cases zaistí, aby ho UI/list_cases videli (watched ostáva 0)."""
    if cid == GLOBAL_CASE or db.get_case(conn, cid, uid):
        return
    db.upsert_case(conn, cid, {"kind": "email" if "@" in cid else "domain", "title": cid}, user_id=uid)


# ── vrstvy ───────────────────────────────────────────────────────────────────
def get_links(conn, uid, cid):
    rows = conn.execute(
        "SELECT case_id, related_case_id, relation, created_at, created_by FROM case_links "
        "WHERE user_id=? AND (case_id=? OR related_case_id=?) ORDER BY relation, case_id", (uid, cid, cid)).fetchall()
    return [dict(r) for r in rows]


def layers(conn, uid, cid):
    """Poradie vrstiev pre prípad: '*', rodičovské domény, peers (same_person), prípad. Bez duplicít."""
    chain = [GLOBAL_CASE]
    if "@" in cid:
        chain.append(cid.split("@", 1)[1])
    peers = []
    for l in get_links(conn, uid, cid):
        other = l["related_case_id"] if l["case_id"] == cid else l["case_id"]
        if l["relation"] == "child_of" and l["case_id"] == cid:
            chain.append(other)                       # rodič (doména / nadradený prípad)
        elif l["relation"] == "same_person":
            peers.append(other)
    chain += peers + [cid]
    out = []
    for c in chain:
        if c not in out:
            out.append(c)
    return out


def get_sections(conn, uid, case_ids):
    q = ",".join("?" * len(case_ids))
    rows = conn.execute(
        f"SELECT * FROM case_context WHERE user_id=? AND case_id IN ({q})", [uid, *case_ids]).fetchall()
    return [dict(r) for r in rows]


def get_context(conn, uid, case_id):
    """Zložený kontext prípadu: pre každú sekciu zoznam vrstiev (v poradí vrstvenia) s obsahom + účastníci + vzťahy."""
    cid = norm_case(case_id)
    lay = layers(conn, uid, cid)
    rows = get_sections(conn, uid, lay)
    by = {(r["case_id"], r["section"]): r for r in rows}
    sections = {}
    for s in SECTIONS:
        items = []
        for l in lay:
            r = by.get((l, s))
            if r and (r["content"] or "").strip():
                items.append({"layer": l, "content": r["content"], "version": r["version"], "updated_at": r["updated_at"],
                              "updated_by": r["updated_by"], "lida_session_id": r["lida_session_id"],
                              "lida_imprint_id": r["lida_imprint_id"]})
        sections[s] = items
    return {"case_id": cid, "layers": lay, "sections": sections,
            "parties": get_parties(conn, uid, lay), "links": get_links(conn, uid, cid)}


# ── zápis sekcií ─────────────────────────────────────────────────────────────
def set_section(conn, uid, case_id, section, content, actor="user", mode="replace", reason=None,
                lida_session_id=None, lida_imprint_id=None):
    cid = norm_case(case_id)
    if section not in SECTIONS:
        raise ValueError(Tx("section musí byť jedna z {SECTIONS}", SECTIONS=SECTIONS))
    if mode not in ("replace", "append"):
        raise ValueError(Tx("mode musí byť replace|append"))
    content = (content or "").strip()
    if not content:
        raise ValueError(Tx("content je povinný"))
    _ensure_case_row(conn, uid, cid)
    cur = conn.execute("SELECT content, version FROM case_context WHERE user_id=? AND case_id=? AND section=?",
                       (uid, cid, section)).fetchone()
    if mode == "append" and cur and (cur["content"] or "").strip():
        new = cur["content"].rstrip() + "\n" + content
    else:
        new = content
    if len(new) > MAX_SECTION_CHARS:
        raise ValueError(Tx("sekcia {section} by presiahla {MAX_SECTION_CHARS} znakov — najprv zhrnúť", section=section, MAX_SECTION_CHARS=MAX_SECTION_CHARS))
    ver = (cur["version"] + 1) if cur else 1
    now = _now()
    conn.execute(
        "INSERT INTO case_context(user_id, case_id, section, content, version, updated_at, updated_by, lida_session_id, lida_imprint_id) "
        "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id, case_id, section) DO UPDATE SET content=excluded.content, "
        "version=excluded.version, updated_at=excluded.updated_at, updated_by=excluded.updated_by, "
        "lida_session_id=excluded.lida_session_id, lida_imprint_id=excluded.lida_imprint_id",
        (uid, cid, section, new, ver, now, actor, lida_session_id, lida_imprint_id))
    conn.execute(
        "INSERT INTO case_context_log(user_id, case_id, section, content, version, mode, reason, changed_at, changed_by, lida_session_id, lida_imprint_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (uid, cid, section, content, ver, mode, reason, now, actor, lida_session_id, lida_imprint_id))
    conn.commit()
    return {"case_id": cid, "section": section, "version": ver, "chars": len(new), "mode": mode, "updated_by": actor}


def history(conn, uid, case_id, limit=50):
    cid = norm_case(case_id)
    rows = conn.execute("SELECT * FROM case_context_log WHERE user_id=? AND case_id=? ORDER BY id DESC LIMIT ?",
                        (uid, cid, int(limit))).fetchall()
    return [dict(r) for r in rows]


# ── vzťahy ───────────────────────────────────────────────────────────────────
def add_link(conn, uid, case_id, related_case_id, relation, actor="user"):
    cid, rid = norm_case(case_id), norm_case(related_case_id)
    if relation not in RELATIONS:
        raise ValueError(Tx("relation musí byť jedna z {RELATIONS}", RELATIONS=RELATIONS))
    if cid == rid:
        raise ValueError(Tx("prípad nemôže byť prepojený sám so sebou"))
    conn.execute("INSERT OR IGNORE INTO case_links(user_id, case_id, related_case_id, relation, created_at, created_by) VALUES (?,?,?,?,?,?)",
                 (uid, cid, rid, relation, _now(), actor))
    conn.commit()
    return {"case_id": cid, "related_case_id": rid, "relation": relation}


# ── účastníci ────────────────────────────────────────────────────────────────
def _parse_goals(goals):
    if goals is None or goals == "":
        return None
    if isinstance(goals, str):
        goals = json.loads(goals)
    if not isinstance(goals, list):
        raise ValueError(Tx("goals musí byť JSON zoznam"))
    out = []
    for g in goals:
        if not isinstance(g, dict) or not (g.get("goal") or "").strip():
            raise ValueError(Tx("každý cieľ musí byť objekt s poľom goal"))
        st = g.get("status") or "assumed"
        if st not in GOAL_STATUSES:
            raise ValueError(Tx("status cieľa musí byť {GOAL_STATUSES}", GOAL_STATUSES=GOAL_STATUSES))
        out.append({"goal": g["goal"].strip(), "status": st, "evidence": (g.get("evidence") or "")[:300],
                    "date": (g.get("date") or "")[:10]})
    return out


def set_party(conn, uid, case_id, name, addresses=None, role=None, style=None, goals=None, notes=None,
              actor="user", lida_session_id=None, lida_imprint_id=None):
    cid = norm_case(case_id)
    name = (name or "").strip()
    if not name:
        raise ValueError(Tx("name je povinné"))
    if isinstance(addresses, str):
        addresses = [a.strip().lower() for a in addresses.split(",") if a.strip()]
    gl = _parse_goals(goals)
    _ensure_case_row(conn, uid, cid)
    cur = conn.execute("SELECT * FROM case_parties WHERE user_id=? AND case_id=? AND name=?", (uid, cid, name)).fetchone()
    now = _now()
    vals = {
        "addresses": json.dumps(addresses, ensure_ascii=False) if addresses is not None else (cur["addresses"] if cur else None),
        "role": role if role is not None else (cur["role"] if cur else None),
        "style": style if style is not None else (cur["style"] if cur else None),
        "goals": json.dumps(gl, ensure_ascii=False) if gl is not None else (cur["goals"] if cur else None),
        "notes": notes if notes is not None else (cur["notes"] if cur else None),
    }
    if cur:
        conn.execute("UPDATE case_parties SET addresses=?, role=?, style=?, goals=?, notes=?, updated_at=?, updated_by=?, "
                     "lida_session_id=?, lida_imprint_id=? WHERE id=?",
                     (vals["addresses"], vals["role"], vals["style"], vals["goals"], vals["notes"], now, actor,
                      lida_session_id, lida_imprint_id, cur["id"]))
    else:
        conn.execute("INSERT INTO case_parties(user_id, case_id, name, addresses, role, style, goals, notes, updated_at, updated_by, "
                     "lida_session_id, lida_imprint_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (uid, cid, name, vals["addresses"], vals["role"], vals["style"], vals["goals"], vals["notes"], now, actor,
                      lida_session_id, lida_imprint_id))
    conn.commit()
    return get_parties(conn, uid, [cid], name=name)[0]


def get_parties(conn, uid, case_ids, name=None):
    q = ",".join("?" * len(case_ids))
    sql = f"SELECT * FROM case_parties WHERE user_id=? AND case_id IN ({q})"
    args = [uid, *case_ids]
    if name:
        sql += " AND name=?"; args.append(name)
    out = []
    for r in conn.execute(sql + " ORDER BY case_id, name", args):
        d = dict(r)
        for k in ("addresses", "goals"):
            try:
                d[k] = json.loads(d[k]) if d[k] else []
            except (TypeError, ValueError):
                d[k] = []
        out.append(d)
    return out


# ── export ───────────────────────────────────────────────────────────────────
SECTION_TITLES = {"instructions": Tx_("Inštrukcie (ako prípad spracúvať)"), "tone": Tx_("Tón a komunikácia"), "goals": Tx_("Ciele užívateľa"),
                  "strategy": Tx_("Stratégia"), "tactics": Tx_("Taktika"), "facts": Tx_("Fakty a otvorené otázky"), "notes": Tx_("Poznámky (denník)")}


def export_md(ctx):
    """Markdown v tvare centrala/helka/poznamky.md — pre handoff a čítanie mimo služby."""
    lines = [Tx("# Kontext prípadu {1}", **{"1": ctx['case_id']}), Tx("Vrstvy: {1}", **{"1": ' → '.join(ctx['layers'])}), ""]
    for s in SECTIONS:
        items = ctx["sections"].get(s) or []
        if not items:
            continue
        lines.append(f"## {Tx(SECTION_TITLES[s])}")
        for it in items:
            who = f"{it['updated_by']} {it['updated_at']}" + (f", LIDA {it['lida_session_id']}" if it.get("lida_session_id") else "")
            lines.append(f"_[{it['layer']} · v{it['version']} · {who}]_")
            lines.append(it["content"]); lines.append("")
    if ctx.get("parties"):
        lines.append(Tx("## Účastníci a ich ciele"))
        for p in ctx["parties"]:
            lines.append(Tx("- **{1}** ({2}; {3}) — vrstva {4}", **{"1": p['name'], "2": p.get('role') or '–', "3": ', '.join(p.get('addresses') or []), "4": p['case_id']}))
            if p.get("style"):
                lines.append(Tx("  - štýl: {1}", **{"1": p['style']}))
            for g in p.get("goals") or []:
                lines.append(Tx("  - cieľ [{1}] {2}", **{"1": g['status'], "2": g['goal']}) + (f" — {g['evidence']}" if g.get("evidence") else ""))
            if p.get("notes"):
                lines.append(Tx("  - poznámka: {1}", **{"1": p['notes']}))
        lines.append("")
    if ctx.get("links"):
        lines.append(Tx("## Vzťahy"))
        for l in ctx["links"]:
            lines.append(f"- {l['case_id']} —{l['relation']}→ {l['related_case_id']}")
    return "\n".join(lines).rstrip() + "\n"
