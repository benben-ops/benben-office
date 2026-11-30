"""Roly schránky (V6 F2) — mail_roles + user_roles. Spec docs/V6-SPEC.md §3/F2 bod 1 (Q2).

Seed: 3 roly (obchodnik, spravca_shopu, admin) + user 1 = všetky. Popisy sú editovateľné v UI (admin).
Funkcie NEcommitujú (commit robí volajúci) — okrem seed(), ktorý volá db_schema_v6.ensure().
"""
import re
import time
from src.i18n import Tx, Txi, Tx_

SEED_ROLES = (
    ("obchodnik", Tx_("Obchodník"),
     Tx_("Obchodník: dopyty zákazníkov, cenové ponuky, objednávky, reklamácie, partneri")),
    ("spravca_shopu", Tx_("Správca e-shopu"),
     Tx_("Správca e-shopu: platobné brány, dopravcovia, Heureka/porovnávače, faktúry dodávateľov, systémové notifikácie e-shopu")),
    ("admin", Tx_("Správca IT"),   # v3.1 (16. 11. 2026): názov, aby sa neplietol s typom účtu „správca“ (id ostáva admin)
     Tx_("Admin: hosting, domény, DNS, certifikáty, Google/Cloud účty, bezpečnostné upozornenia, faktúry za služby")),
)
SEED_USER_ID = 1          # spec Q2: user 1 = všetky roly
ROLE_ID_RE = re.compile(r"^[a-z0-9_]{2,40}$")


def _now():
    return int(time.time())


def seed(conn):
    """Idempotentný seed: chýbajúce roly + user_roles(1, všetky seed roly). Vracia počet vložených riadkov."""
    n = 0
    for rid, name, desc in SEED_ROLES:
        n += conn.execute(
            "INSERT OR IGNORE INTO mail_roles(id, name, description, examples, created_at) VALUES (?,?,?,NULL,?)",
            (rid, Txi(name), Txi(desc), _now())).rowcount       # prvotné naplnenie v jazyku inštalácie (krok 4a)
    # user 1 dostane seed roly len raz — ak už má aspoň jednu rolu, nezasahuj (admin mohol priradenie zmeniť).
    # Riadok users(1) vytvára db.init_db() AŽ PO db_schema_v6.ensure() → jeho existencia sa tu nekontroluje.
    has = conn.execute("SELECT 1 FROM user_roles WHERE user_id=? LIMIT 1", (SEED_USER_ID,)).fetchone()
    if not has:
        for rid, _, _ in SEED_ROLES:
            n += conn.execute("INSERT OR IGNORE INTO user_roles(user_id, role_id) VALUES (?,?)", (SEED_USER_ID, rid)).rowcount
    return n


# ── čítanie ──────────────────────────────────────────────────────────────────
def list_roles(conn):
    return [dict(r) for r in conn.execute(
        "SELECT id, name, description, examples, created_at FROM mail_roles ORDER BY rowid")]   # poradie vloženia (seed)


def get_role(conn, role_id):
    r = conn.execute("SELECT id, name, description, examples, created_at FROM mail_roles WHERE id=?", (role_id,)).fetchone()
    return dict(r) if r else None


def roles_for_user(conn, user_id):
    """Roly usera ako zoznam dictov (id, name, description) — do triage promptu / UI."""
    return [dict(r) for r in conn.execute(
        """SELECT m.id, m.name, m.description, m.examples FROM user_roles u JOIN mail_roles m ON m.id = u.role_id
           WHERE u.user_id=? ORDER BY m.rowid""", (user_id,))]


def role_ids_for_user(conn, user_id):
    return tuple(r["id"] for r in roles_for_user(conn, user_id))


def assignments(conn):
    """{user_id: [role_id, ...]} pre všetkých userov (len admin UI)."""
    out = {}
    for r in conn.execute("SELECT user_id, role_id FROM user_roles ORDER BY user_id, role_id"):
        out.setdefault(int(r["user_id"]), []).append(r["role_id"])
    return out


def users_with_roles(conn):
    """[(user_id, role_id)] — pre notifikačnú maticu."""
    return [(int(r["user_id"]), r["role_id"]) for r in conn.execute("SELECT user_id, role_id FROM user_roles")]


# ── CRUD (admin) ─────────────────────────────────────────────────────────────
def save_role(conn, role_id, name=None, description=None, examples=None):
    """Upsert roly. ValueError pri neplatnom id/prázdnom popise. Vracia riadok."""
    rid = (role_id or "").strip().lower()
    if not ROLE_ID_RE.match(rid):
        raise ValueError(Tx("neplatné id roly (a-z, 0-9, _; 2–40 znakov)"))
    desc = (description or "").strip()
    if not desc:
        raise ValueError(Tx("popis roly nesmie byť prázdny (AI podľa neho určuje relevanciu)"))
    name = (name or "").strip() or rid
    conn.execute(
        """INSERT INTO mail_roles(id, name, description, examples, created_at) VALUES (?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET name=excluded.name, description=excluded.description, examples=excluded.examples""",
        (rid, name[:80], desc[:600], (examples or None), _now()))
    return get_role(conn, rid)


def delete_role(conn, role_id):
    """Zmaže rolu + priradenia + notify pravidlá. mail_relevance (história) ostáva. Vracia počet zmazaných rolí."""
    rid = (role_id or "").strip().lower()
    conn.execute("DELETE FROM user_roles WHERE role_id=?", (rid,))
    conn.execute("DELETE FROM notify_rules WHERE role_id=?", (rid,))
    return conn.execute("DELETE FROM mail_roles WHERE id=?", (rid,)).rowcount


def assign(conn, user_id, role_ids):
    """Nastaví presnú množinu rolí usera (neznáme role_id → ValueError). Vracia (added, removed)."""
    known = {r["id"] for r in list_roles(conn)}
    want = {str(r).strip().lower() for r in (role_ids or []) if str(r).strip()}
    bad = want - known
    if bad:
        raise ValueError(Tx("neznáma rola: {1}", **{"1": ', '.join(sorted(bad))}))
    if not conn.execute("SELECT 1 FROM users WHERE id=?", (int(user_id),)).fetchone():
        raise ValueError(Tx("user neexistuje"))
    have = set(role_ids_for_user(conn, user_id))
    for rid in want - have:
        conn.execute("INSERT OR IGNORE INTO user_roles(user_id, role_id) VALUES (?,?)", (int(user_id), rid))
    for rid in have - want:
        conn.execute("DELETE FROM user_roles WHERE user_id=? AND role_id=?", (int(user_id), rid))
    return sorted(want - have), sorted(have - want)


def prompt_section(role_rows):
    """Text sekcie `## Roly` do triage promptu: „- `id` — popis"."""
    if not role_rows:
        return "(user nemá priradené roly — pole `relevance` nechaj prázdne {})"
    return "\n".join(f"- `{r['id']}` — {r.get('description') or r.get('name') or r['id']}" for r in role_rows)
