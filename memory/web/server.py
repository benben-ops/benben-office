"""LIDA Web Console — stdlib HTTP server, read-only DB access.

Spustenie:
    python3 web/server.py [--port 8765] [--host 127.0.0.1]

Žiadne externé deps. Žiadne zmeny v existujúcich štruktúrach.
"""
import argparse
import html
import json
import re
import sys
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, str(Path(__file__).parent.parent))

from web.lib import db, stats, mcp_status, filters, templating
from web.routes import api_imprints, api_stats, api_mcp, api_export, pages


ROUTES = []


def route(pattern: str, method: str = "GET"):
    """Decorator to register a route. Pattern uses :name for path params."""
    regex = re.sub(r":(\w+)", r"(?P<\1>[^/]+)", pattern)
    compiled = re.compile(f"^{regex}$")

    def deco(fn):
        ROUTES.append((method, compiled, fn))
        return fn
    return deco


# ===== HTML pages =====
@route("/")
def r_dashboard(handler, **kw):
    return pages.dashboard(handler)


@route("/imprints")
def r_imprints(handler, **kw):
    return pages.imprints(handler)


@route("/imprints/:id")
def r_imprint_detail(handler, id, **kw):
    return pages.imprint_detail(handler, id)


@route("/sessions")
def r_sessions(handler, **kw):
    return pages.sessions(handler)


@route("/patterns")
def r_patterns(handler, **kw):
    return pages.patterns(handler)


@route("/errors")
def r_errors(handler, **kw):
    return pages.errors(handler)


@route("/contexts")
def r_contexts(handler, **kw):
    return pages.contexts(handler)


@route("/mcp")
def r_mcp(handler, **kw):
    return pages.mcp_console(handler)


# ===== JSON API =====
@route("/api/imprints")
def a_imprints(handler, **kw):
    return api_imprints.list_imprints(handler)


@route("/api/imprints/:id")
def a_imprint(handler, id, **kw):
    return api_imprints.get_imprint(handler, id)


@route("/api/filter-options")
def a_filter_opts(handler, **kw):
    return api_imprints.filter_options(handler)


@route("/api/stats/dashboard")
def a_dashboard(handler, **kw):
    return api_stats.dashboard(handler)


@route("/api/stats/activity")
def a_activity(handler, **kw):
    return api_stats.activity(handler)


@route("/api/stats/heatmap")
def a_heatmap(handler, **kw):
    return api_stats.heatmap(handler)


@route("/api/stats/contexts")
def a_contexts(handler, **kw):
    return api_stats.contexts(handler)


@route("/api/stats/forma")
def a_forma(handler, **kw):
    return api_stats.forma(handler)


@route("/api/stats/zamer")
def a_zamer(handler, **kw):
    return api_stats.zamer(handler)


@route("/api/stats/recent")
def a_recent(handler, **kw):
    return api_stats.recent(handler)


@route("/api/sessions")
def a_sessions(handler, **kw):
    return api_stats.sessions_list(handler)


@route("/api/patterns")
def a_patterns(handler, **kw):
    return api_stats.patterns_list(handler)


@route("/api/errors")
def a_errors(handler, **kw):
    return api_stats.errors_list(handler)


@route("/api/mcp/status")
def a_mcp_status(handler, **kw):
    return api_mcp.status(handler)


@route("/api/mcp/identity")
def a_mcp_identity(handler, **kw):
    return api_mcp.identity(handler)


@route("/api/mcp/health")
def a_mcp_health(handler, **kw):
    return api_mcp.health(handler)


@route("/api/mcp/schema")
def a_mcp_schema(handler, **kw):
    return api_mcp.schema(handler)


@route("/api/export/csv")
def a_export_csv(handler, **kw):
    return api_export.csv_export(handler)


@route("/api/export/json")
def a_export_json(handler, **kw):
    return api_export.json_export(handler)


# ===== Static files =====
STATIC_ROOT = Path(__file__).parent / "static"


def serve_static(handler, rel_path: str):
    safe = (STATIC_ROOT / rel_path).resolve()
    if not str(safe).startswith(str(STATIC_ROOT.resolve())) or not safe.exists() or not safe.is_file():
        return handler.send_404()

    ext = safe.suffix.lower()
    ct = {
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".ico": "image/x-icon",
        ".woff2": "font/woff2",
        ".json": "application/json",
    }.get(ext, "application/octet-stream")

    body = safe.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", ct)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "public, max-age=3600")
    handler.end_headers()
    handler.wfile.write(body)


# ===== Handler =====
class Handler(BaseHTTPRequestHandler):
    server_version = "LIDA-WebConsole/1.0"

    def log_message(self, fmt, *args):
        if "/api/" in self.path or self.path == "/":
            sys.stderr.write(f"[{self.log_date_time_string()}] {fmt % args}\n")

    def _ok(self, body: bytes, ct: str = "text/html; charset=utf-8", status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, html_str: str, status: int = 200):
        self._ok(html_str.encode("utf-8"), "text/html; charset=utf-8", status)

    def send_json(self, obj, status: int = 200):
        body = json.dumps(obj, default=str, ensure_ascii=False).encode("utf-8")
        self._ok(body, "application/json; charset=utf-8", status)

    def send_csv(self, csv_str: str, filename: str = "imprints.csv"):
        body = csv_str.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_404(self):
        self.send_html(
            "<html><body style='font-family:sans-serif;padding:2rem'>"
            "<h1>404</h1><p>Not found.</p>"
            "<a href='/'>← Dashboard</a></body></html>", 404
        )

    def send_500(self, msg: str):
        # výpis chyby môže niesť text z požiadavky alebo z databázy – do stránky ide ošetrený (1. 12. 2026)
        body = f"<html><body style='font-family:sans-serif;padding:2rem;background:#0b1220;color:#f8fafc'><h1>500</h1><pre>{html.escape(msg)}</pre></body></html>"
        self.send_html(body, 500)

    def parse_query(self) -> dict:
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query, keep_blank_values=False)
        out = {}
        for k, v in qs.items():
            out[k] = v if len(v) > 1 else v[0]
        return out

    @property
    def path_only(self) -> str:
        return urlparse(self.path).path.rstrip("/") or "/"

    def host_ok(self) -> bool:
        """Konzola nemá prihlásenie, preto odpovedá len na požiadavky adresované jej samej: hlavička Host musí byť miestne meno
        alebo adresa, na ktorej server počúva, s jeho portom. Cudzia hlavička (stránka v prehliadači, ktorá si prepne DNS
        na tento počítač) = odmietnutie (1. 12. 2026)."""
        adresa, port = self.server.server_address[:2]
        povolene = {f"{h}:{port}" for h in ("127.0.0.1", "localhost", "[::1]", str(adresa))}
        return (self.headers.get("Host") or "").strip().lower() in povolene

    def do_GET(self):
        if not self.host_ok():
            return self.send_html("<html><body><h1>403</h1><p>Request refused: the Host header does not name this console.</p></body></html>", 403)
        p = self.path_only
        if p.startswith("/static/"):
            return serve_static(self, p[len("/static/"):])

        for method, regex, fn in ROUTES:
            if method != "GET":
                continue
            m = regex.match(p)
            if m:
                try:
                    return fn(self, **m.groupdict())
                except Exception as e:
                    import traceback
                    return self.send_500(traceback.format_exc())
        return self.send_404()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    if not db.db_exists():
        sys.stderr.write(f"⚠ DB not found: {db.DB_PATH}\n")

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    sys.stderr.write(f"✓ LIDA Web Console — http://{args.host}:{args.port}\n")
    sys.stderr.write(f"  DB: {db.DB_PATH} (read-only)\n")
    sys.stderr.write(f"  Press Ctrl+C to stop.\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("\n✓ Stopped.\n")
        server.server_close()


if __name__ == "__main__":
    main()
