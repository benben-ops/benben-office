"""V6 — Odoslaná pošta (23. 10. 2026) HTTP routy. Len čítanie, owner-scoped (user_id z prihlásenej session / tokenu).
Existujúce endpointy (/api/mails, /api/mail/<rowid>, data.js) sa NEMENIA — odoslané maily žijú v tabuľke sent_emails.

  GET  /api/sent?account=<id>&q=<text>&limit=500        zoznam za okno sent.window_days + počty {items, counts, window_days, states}
  GET  /api/sent/<id>                                     detail (telo + metadáta príloh lazy z IMAP Sent, BODY.PEEK — read-only)
  GET  /api/sent/<id>/attachment/<n>                      n-tá príloha (stream z IMAP, na disk sa neukladá)
  POST /api/sent/sync                                     ručný sync Sent priečinkov účtov volajúceho (len čítanie IMAP)
"""
import json
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.store import db_schema_sent as sent_db
from src.connectors import imap_client
from src.i18n import Tx

_ATT_RE = re.compile(r"^/api/sent/(\d+)/attachment/(\d+)$")
_DET_RE = re.compile(r"^/api/sent/(\d+)$")


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _query(h):
    return {k: v[0] for k, v in parse_qs(urlparse(h.path).query).items()}


def _window_start(conn):
    from src.pipeline import sync_sent
    days = sync_sent.window_days(conn)
    return days, int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())


def _short_time(ts):
    from src.api import serialize
    return serialize._short_time(ts)


def _case_of(cases, to_addr, cc_addr):
    """Sledovaný prípad podľa adresáta (email → adresa, domain → doména) — rovnaká logika ako serialize.mails, len nad Komu/Cc."""
    addrs = [a.strip() for a in f"{to_addr or ''},{cc_addr or ''}".split(",") if a.strip()]
    for a in addrs:
        if a in cases["emails"]:
            return a
    for a in addrs:
        d = a.split("@")[-1]
        if d in cases["domains"]:
            return d
    return None


def _watched(conn, user_id):
    cw = db.all_cases(conn, user_id)
    return {"emails": {c for c, r in cw.items() if r["watched"] and not r["blocked"] and (r["kind"] or "domain") == "email"},
            "domains": {c for c, r in cw.items() if r["watched"] and not r["blocked"] and (r["kind"] or "domain") == "domain"}}


def _item(r, accts_color, cases, inbox_rowid=None):
    return {
        "id": str(r["id"]), "msg_id": r["message_id"], "acct": r["account_id"], "acct_color": accts_color.get(r["account_id"], "#9A93A8"),
        "from_addr": r["from_addr"] or "", "to": r["to_addr"] or "", "cc": r["cc_addr"] or "",
        "subj": r["subject"] or Tx("(bez predmetu)"), "snip": r["snippet"] or "", "date": r["date"] or "",
        "time": _short_time(r["ts"]), "ts": r["ts"] or 0,
        "origin": r["origin"], "source": r["source"], "in_imap": r["raw_uid"] is not None, "folder": r["folder"],
        "has_attachment": bool(r["has_attachment"]), "body_fetched": bool(r["body_fetched"]),
        "case": _case_of(cases, r["to_addr"], r["cc_addr"]), "inbox_rowid": inbox_rowid,
    }


def _inbox_rowid(conn, user_id, message_id):
    r = conn.execute("SELECT rowid FROM emails WHERE id=? AND user_id=?", (message_id, user_id)).fetchone()
    return str(r["rowid"]) if r else None


# ── GET ──────────────────────────────────────────────────────────────────────
def handle_get(h, path):
    if path != "/api/sent" and not path.startswith("/api/sent/"):
        return False
    uid = h._auth_user()["id"]
    conn = db.get_conn()
    try:
        from src.api import serialize
        accts = serialize.accounts(conn, uid)
        colors = {a["id"]: a["color"] for a in accts}
        if path == "/api/sent":
            q = _query(h)
            days, since = _window_start(conn)
            acc = q.get("account") or None
            if acc and acc not in colors:
                return _json(h, {"ok": False, "error": Tx("účet nepatrí prihlásenému používateľovi")}, 403)
            limit = max(0, min(int(q.get("limit") or 500), 2000))
            cases = _watched(conn, uid)
            rows = sent_db.list_sent(conn, uid, acc, q.get("q") or None, since, limit) if limit else []
            items = [_item(r, colors, cases) for r in rows]
            return _json(h, {"ok": True, "items": items, "counts": sent_db.count_sent(conn, uid, since),
                             "window_days": days, "states": sent_db.states(conn, list(colors)),
                             "truncated": len(items) >= limit and limit > 0})
        m = _ATT_RE.match(path)
        if m:
            return _attachment(h, conn, uid, int(m.group(1)), int(m.group(2)))
        m = _DET_RE.match(path)
        if m:
            return _detail(h, conn, uid, int(m.group(1)), colors)
        return _json(h, {"ok": False, "error": "not found"}, 404)
    finally:
        conn.close()


def _fetch_full(conn, uid, r):
    """Lazy BODY.PEEK[] z IMAP Sent (vlastné spojenie, read-only). None = bez IMAP kópie / zlyhalo."""
    if r["raw_uid"] is None or not r["folder"]:
        return None
    acc = db.get_account(conn, r["account_id"], uid)
    if not acc:
        return None
    try:
        return imap_client.fetch_full_one(acc, r["raw_uid"], db.load_settings(), folder='"%s"' % r["folder"])
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ sent detail fetch {r['account_id']}/{r['raw_uid']}: {type(e).__name__}: {e}")
        return None


def _detail(h, conn, uid, sent_id, colors):
    r = sent_db.get_sent(conn, uid, sent_id)
    if not r:
        return _json(h, {"error": "not found"}, 404)
    if not r["body_fetched"] and r["raw_uid"] is not None:
        res = _fetch_full(conn, uid, r)
        if res:
            atts = [{"idx": i, "filename": a["filename"], "mime_type": a["mime_type"], "size_bytes": a["size_bytes"],
                     "is_inline": bool(a["is_inline"]), "is_image": (a["mime_type"] or "").startswith("image/")}
                    for i, a in enumerate(res.get("attachments") or [])]
            sent_db.set_body(conn, r["id"], res["body"], res["snippet"], atts)
            r = sent_db.get_sent(conn, uid, sent_id)
    cases = _watched(conn, uid)
    d = _item(r, colors, cases, _inbox_rowid(conn, uid, r["message_id"]))
    try:
        atts = json.loads(r["attachments_json"] or "[]")
    except ValueError:
        atts = []
    for a in atts:
        a["url"] = f"/api/sent/{r['id']}/attachment/{a['idx']}"
    d["attachments"] = atts
    d["body"] = r["body"] or r["snippet"] or (Tx("(telo nie je k dispozícii — mail nie je v IMAP priečinku Sent)") if r["raw_uid"] is None else Tx("(prázdne telo)"))
    d["thread_ref"] = r["thread_ref"]
    return _json(h, d)


def _attachment(h, conn, uid, sent_id, idx):
    r = sent_db.get_sent(conn, uid, sent_id)
    if not r:
        h._send("404", code=404); return True
    res = _fetch_full(conn, uid, r)
    atts = (res or {}).get("attachments") or []
    if idx < 0 or idx >= len(atts):
        h._send("404", code=404); return True
    a = atts[idx]
    safe = "".join(c if (c.isalnum() or c in "._- ") else "_" for c in (a["filename"] or Tx("priloha")))[:120] or "priloha"
    disp = "inline" if (a["mime_type"] or "").startswith("image/") else "attachment"
    h._send(a["payload"], a["mime_type"] or "application/octet-stream",
            extra_headers=[("Content-Disposition", f'{disp}; filename="{safe}"'), ("X-Content-Type-Options", "nosniff")])
    return True


# ── POST ─────────────────────────────────────────────────────────────────────
def handle_post(h, path, payload):
    if path != "/api/sent/sync":
        return False
    uid = h._auth_user()["id"]
    from src.pipeline import sync_sent
    conn = db.get_conn()
    try:
        accounts = db.list_accounts(conn, uid)
        res = sync_sent.sync_all(conn, accounts)
        days, since = _window_start(conn)
        return _json(h, {"ok": True, "result": res, "counts": sent_db.count_sent(conn, uid, since)})
    finally:
        conn.close()
