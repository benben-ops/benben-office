#!/usr/bin/env python3
"""MCP server (stdio, JSON-RPC 2.0, len stdlib) pre Claude Code → V6 orchestrátor cez HTTP API s Bearer tokenom.

Registrácia (Claude Code, user scope; token vytvor v UI Settings › API tokeny):
  claude mcp add -s user emails-v6 -e V6_API_TOKEN=<token> -- python3 /opt/office/office-core/scripts/v6_mcp.py
Env: V6_API_TOKEN (povinný pre volania), V6_API_URL (default http://127.0.0.1:<server.port z config/settings.json>).
Framing: newline-delimited JSON (MCP stdio) AJ `Content-Length:` rámce — odpoveď ide v rovnakom rámci ako požiadavka.
Metódy: initialize (echo protocolVersion, capabilities.tools), notifications/initialized, ping, tools/list
(1:1 orchestrátor akcie z GET /api/chat/actions + `confirm`), tools/call → POST /api/chat/action; WRITE akcie vracajú
návrh s tokenom → nástroj `confirm {proposal_token}` → POST /api/chat/confirm. Žiadne priame DB/IMAP — všetko cez server
(owner-scoping + audit actor=mcp). Log len na stderr.
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PROTOCOL = "2025-06-18"
HTTP_TIMEOUT = 120
CONFIRM_TOOL = {
    "name": "confirm",
    "description": "Potvrdí a VYKONÁ skôr navrhnutú WRITE akciu (token z odpovede WRITE nástroja; platí 30 min). "
                   "Pred potvrdením deštruktívnej akcie (delete, mailbox_cleanup, send_reply, empty_trash…) sa vždy opýtaj používateľa.",
    "inputSchema": {"type": "object", "properties": {"proposal_token": {"type": "string", "description": "token návrhu"}},
                    "required": ["proposal_token"], "additionalProperties": False},
}


def _log(msg):
    sys.stderr.write(f"v6_mcp: {msg}\n")
    sys.stderr.flush()


def _base_url():
    url = (os.environ.get("V6_API_URL") or "").strip().rstrip("/")
    if url:
        return url
    port = 8770
    try:
        with open(os.path.join(BASE_DIR, "config", "settings.json"), encoding="utf-8") as f:
            port = int((json.load(f).get("server") or {}).get("port") or port)
    except (OSError, ValueError):
        pass
    return f"http://127.0.0.1:{port}"


def _http(method, path, body=None):
    """→ (status, json|dict). Chyby siete → (0, {ok:false,error})."""
    token = (os.environ.get("V6_API_TOKEN") or "").strip()
    if not token:
        return 0, {"ok": False, "error": "chýba env V6_API_TOKEN (vytvor v UI Settings › API tokeny)"}
    req = urllib.request.Request(_base_url() + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read() or b"{}")
        except ValueError:
            data = {}
        data.setdefault("ok", False)
        data.setdefault("error", f"HTTP {e.code}")
        data["status"] = e.code
        return e.code, data
    except Exception as e:
        return 0, {"ok": False, "error": f"server nedostupný ({_base_url()}): {type(e).__name__}: {str(e)[:120]}"}


def _tools():
    st, data = _http("GET", "/api/chat/actions")
    if st != 200 or not data.get("ok"):
        raise RuntimeError(data.get("error") or f"HTTP {st}")
    tools = [{"name": t["name"], "description": t["description"], "inputSchema": t["inputSchema"]} for t in data["items"]]
    return tools + [CONFIRM_TOOL]


def _call_tool(name, args):
    if name == "confirm":
        st, res = _http("POST", "/api/chat/confirm", {"token": str((args or {}).get("proposal_token") or "")})
    else:
        st, res = _http("POST", "/api/chat/action", {"name": name, "args": args or {}})
    ok = bool(isinstance(res, dict) and res.get("ok"))
    return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "isError": not ok}


def handle(msg):
    """→ response dict alebo None (notifikácia)."""
    mid, method, params = msg.get("id"), msg.get("method") or "", msg.get("params") or {}
    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "office-core", "version": "6.0"},
            "instructions": "Nástroje = akcie orchestrátora Email-Tasks V6. READ sa vykonajú hneď; WRITE vracajú návrh "
                            "s tokenom — vykonaj až nástrojom confirm po súhlase používateľa."}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        try:
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": _tools()}}
        except Exception as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": f"tools/list zlyhalo: {e}"}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not name:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "chýba params.name"}}
        return {"jsonrpc": "2.0", "id": mid, "result": _call_tool(name, args)}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"neznáma metóda: {method}"}}


# ── stdio framing ────────────────────────────────────────────────────────────
def _read_message(inp):
    """→ (msg dict | None, framed bool) ; (None, False) pri EOF. Preskočí prázdne/neparsovateľné riadky."""
    while True:
        line = inp.readline()
        if not line:
            return None, False
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1].strip() or 0)
            while True:                     # zvyšné hlavičky až po prázdny riadok
                h = inp.readline()
                if not h or h in (b"\r\n", b"\n"):
                    break
            raw = inp.read(length)
            try:
                return json.loads(raw.decode("utf-8")), True
            except ValueError:
                _log("neplatný JSON v Content-Length rámci")
                continue
        s = line.strip()
        if not s:
            continue
        try:
            return json.loads(s.decode("utf-8")), False
        except ValueError:
            _log(f"preskakujem riadok: {s[:60]!r}")


def _write_message(out, msg, framed):
    data = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    if framed:
        out.write(b"Content-Length: %d\r\n\r\n" % len(data) + data)
    else:
        out.write(data + b"\n")
    out.flush()


def main():
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    _log(f"štart (API {_base_url()}, token {'nastavený' if os.environ.get('V6_API_TOKEN') else 'CHÝBA'})")
    while True:
        msg, framed = _read_message(inp)
        if msg is None:
            return 0
        if isinstance(msg, list):          # batch
            resps = [r for r in (handle(m) for m in msg if isinstance(m, dict)) if r]
            if resps:
                _write_message(out, resps, framed)
            continue
        if not isinstance(msg, dict):
            continue
        try:
            resp = handle(msg)
        except Exception as e:
            resp = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": f"{type(e).__name__}: {str(e)[:160]}"}}
        if resp is not None:
            _write_message(out, resp, framed)


if __name__ == "__main__":
    sys.exit(main())
