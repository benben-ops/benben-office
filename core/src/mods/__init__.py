"""Registry modulov — discovery balíkov src/mods/<key>/manifest.py.

Každý modul = adresár s manifest.py, ktorý definuje:
  MANIFEST = {key, name, description, version, nav?, mail_actions?, default_config?}
  def init_schema(conn): ...          # idempotentné CREATE TABLE IF NOT EXISTS
  def handle(action, payload, ctx):   # ctx = {user_id, conn, settings}; vracia dict

Princíp: každý modul je plne izolovaný (user-scoped dáta), kompatibilný s jadrom v5
(a budúcimi verziami) a poloautonómny — predpokladá existenciu základného modulu.
"""
import importlib
import json
import os

_MODS = None


def discover():
    """Lazy načítanie všetkých modulov (cache). Vracia {key: modul_objekt}."""
    global _MODS
    if _MODS is not None:
        return _MODS
    _MODS = {}
    base = os.path.dirname(__file__)
    for name in sorted(os.listdir(base)):
        d = os.path.join(base, name)
        if not os.path.isdir(d) or not os.path.exists(os.path.join(d, "manifest.py")):
            continue
        try:
            mod = importlib.import_module(f"src.mods.{name}.manifest")
        except Exception as e:
            print(f"⚠️ modul '{name}' sa nenačítal: {type(e).__name__}: {e}")
            continue
        man = getattr(mod, "MANIFEST", None)
        if not man or not man.get("key"):
            continue
        _MODS[man["key"]] = mod
    return _MODS


def get(key):
    return discover().get(key)


def manifest(key):
    m = get(key)
    return getattr(m, "MANIFEST", None) if m else None


def all_manifests():
    return {k: m.MANIFEST for k, m in discover().items()}


def pre_obrazovku(key, man):
    """Položka modulu pre obrazovku (GET /api/modules): názov modulu a položky menu v jazyku požiadavky. V manifeste je slovenský text
    (kľúč prekladu, označený Tx_); preklad až tu pri výstupe (krok 4c, 23. 11. 2026) – kľúč modulu sa neprekladá."""
    from src.i18n import Tx
    nav = man.get("nav")
    if isinstance(nav, dict) and nav.get("label"):
        nav = dict(nav, label=Tx(nav["label"]))
    return {"key": key, "name": Tx(man["name"]) if "name" in man else key, "nav": nav, "mail_actions": man.get("mail_actions", [])}


def pre_spravu(riadok):
    """Riadok tabuľky modules pre kartu Moduly (GET /api/admin/modules): názov a popis, ktoré sedia s manifestom, v jazyku požiadavky.
    Do tabuľky zapisuje sync_registry slovenský text manifestu (kľúč prekladu); text, ktorý s manifestom nesedí, je údaj a ostáva."""
    from src.i18n import Tx
    man = manifest(riadok.get("key")) or {}
    if riadok.get("key") == "core":      # základný modul nemá manifest – jeho slovenský názov a popis drží db (krok 7)
        from src.store import db
        man = {"name": db.CORE_NAZOV, "description": db.CORE_POPIS}
    for stlpec, kluc in (("name", "name"), ("description", "description")):
        if riadok.get(stlpec) and riadok[stlpec] == man.get(kluc):
            riadok[stlpec] = Tx(riadok[stlpec])
    return riadok


def init_all_schemas(conn):
    """Zavolá init_schema(conn) každého modulu (idempotentné)."""
    for k, m in discover().items():
        fn = getattr(m, "init_schema", None)
        if fn:
            try:
                fn(conn)
            except Exception as e:
                print(f"⚠️ init_schema '{k}': {type(e).__name__}: {e}")


def sync_registry(conn):
    """Upsert manifestov do tabuľky `modules` — zachová enabled/config nastavené adminom
    (aktualizuje len name/description/version/updated_at)."""
    from src.store import db
    for k, m in discover().items():
        man = m.MANIFEST
        conn.execute(
            """INSERT INTO modules(key, name, description, version, enabled, config, created_at, updated_at)
               VALUES (?, ?, ?, ?, 0, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET
                 name=excluded.name, description=excluded.description,
                 version=excluded.version, updated_at=excluded.updated_at""",
            (k, man.get("name", k), man.get("description", ""), str(man.get("version", "1")),
             json.dumps(man.get("default_config", {}), ensure_ascii=False), db._now(), db._now()))
    conn.commit()
