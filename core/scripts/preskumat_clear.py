#!/usr/bin/env python3
"""F11 (12. 10. 2026): centrála po spracovaní signálu „🔎 Preskúmať" z office.local vymaže cases.preskumat_pending.<prípad>.
Použitie: python3 scripts/preskumat_clear.py <prípad> [<prípad> …]"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.store import db
from src.i18n import Tx

conn = db.get_conn()
try:
    for cid in sys.argv[1:]:
        kluc = "cases.preskumat_pending." + cid.strip().lower()
        r = conn.execute("SELECT value FROM settings WHERE user_id=1 AND key=?", (kluc,)).fetchone()   # nález N11 (0.18.6): čakalo niečo?
        caka = bool(r and (r["value"] or "").strip())
        db.set_settings(conn, {kluc: ""}, 1)
        print(Tx("vymazané:") if caka else Tx("nič nečakalo:"), cid.strip().lower())
    conn.commit()
finally:
    conn.close()
