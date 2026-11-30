"""Prílohy pre odpoveď – zoznam príloh mailu, súbory pre SMTP, identifikátory príloh návrhu (krok 12b, 16. 11. 2026: vyčlenené z actions.py bez zmeny logiky; volajúci ďalej používajú actions.* – spätný import v actions.py)."""
import os

from src.store import db
from src.modules.actions_common import BASE_DIR
from src.modules.actions_flags import _row
from src.i18n import Tx


def list_attachments(rowid, user_id):
    """Metadata príloh daného mailu (AI orchestrátor READ). Owner-scoped (_row)."""
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        atts = [{"att_id": a["id"], "filename": a["filename"], "mime_type": a["mime_type"],
                 "size_bytes": a["size_bytes"], "downloaded": bool(a["file_path"])}
                for a in db.get_attachments(conn, r["id"], user_id)]
        return {"ok": True, "rowid": rowid, "subject": r["subject"], "attachments": atts}
    finally:
        conn.close()


def _collect_attach_files(conn, user_id, attach, errors=None):
    """attach = [{"rowid": N} (všetky prílohy mailu N) | {"att_id": id} | {"dok": id, "n": 1} | {"hlas": názov}] → (files pre SMTP, missing, mená).
    Owner-scoped, path-safe (len data/attachments — vzor forward_mail), dedup podľa reálnej cesty.
    {"dok"} (menu Komunikácia M4, 16. 11. 2026) = súbor dokladu z archívu Ekonomiky (src/modules/archiv_prilohy.py: len aktívne doklady,
    cesta overená voči koreňu archívu); dôvod nepriloženia sa pridá do zoznamu `errors` (ak je zadaný)."""
    allowed = os.path.realpath(os.path.join(BASE_DIR, "data", "attachments"))
    metas, files, names, seen, missing = [], [], [], set(), 0
    for spec in (attach or []):
        if not isinstance(spec, dict):
            missing += 1
        elif spec.get("dok"):
            from src.modules import archiv_prilohy
            try:
                f = archiv_prilohy.subor(conn, user_id, spec["dok"], spec.get("n") or 1)
            except ValueError as e:
                missing += 1
                if errors is not None:
                    errors.append(str(e))
                continue
            if f["path"] not in seen:
                seen.add(f["path"])
                files.append(f)
                names.append(f["filename"])
        elif spec.get("hlas"):   # K3 (19. 11. 2026): hlasová verzia odpovede vyrobená službou (cesta overená voči priečinku hlasu)
            from src.modules import hlas_odpoved
            cesta = hlas_odpoved.subor(spec["hlas"])
            if not cesta:
                missing += 1
            elif cesta not in seen:
                seen.add(cesta)
                files.append({"path": cesta, "filename": hlas_odpoved.NAZOV_PRILOHY, "mime_type": "audio/ogg"})
                names.append(hlas_odpoved.NAZOV_PRILOHY)
        elif spec.get("att_id"):
            a = db.get_attachment(conn, spec["att_id"])
            if a and a["user_id"] == user_id:
                metas.append(a)
            else:
                missing += 1
        elif spec.get("rowid") is not None:
            try:
                r = _row(conn, int(spec["rowid"]), user_id)
            except (TypeError, ValueError):
                r = None
            if r:
                metas.extend(db.get_attachments(conn, r["id"], user_id))
            else:
                missing += 1
        else:
            missing += 1
    for a in metas:
        fp = a["file_path"] or ""
        if not fp:
            missing += 1
            continue
        if not os.path.isabs(fp):
            fp = os.path.join(BASE_DIR, fp)
        real = os.path.realpath(fp)
        if real in seen:
            continue
        if real.startswith(allowed + os.sep) and os.path.isfile(real):
            seen.add(real)
            files.append({"path": real, "filename": a["filename"], "mime_type": a["mime_type"]})
            names.append(a["filename"])
        else:
            missing += 1
    return files, missing, names


def _normalize_attach_ids(conn, user_id, attach):
    """[{att_id}|{rowid}] → (zoznam att_id stiahnutých príloh, mená, missing). Owner-scoped, dedup."""
    ids, names, missing, seen = [], [], 0, set()
    for spec in (attach or []):
        metas = []
        if not isinstance(spec, dict):
            missing += 1
        elif spec.get("att_id"):
            a = db.get_attachment(conn, spec["att_id"])
            if a and a["user_id"] == user_id:
                metas = [a]
            else:
                missing += 1
        elif spec.get("rowid") is not None:
            try:
                r = _row(conn, int(spec["rowid"]), user_id)
            except (TypeError, ValueError):
                r = None
            if r:
                metas = db.get_attachments(conn, r["id"], user_id)
            else:
                missing += 1
        else:
            missing += 1
        for a in metas:
            if not (a["file_path"] or ""):
                missing += 1
            elif a["id"] not in seen:
                seen.add(a["id"])
                ids.append(a["id"])
                names.append(a["filename"])
    return ids, names, missing
