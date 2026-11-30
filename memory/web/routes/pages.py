"""HTML page handlers — render templates with injected layout."""
from web.lib.templating import render_with_layout


def _serve(handler, content_template: str, *, title: str, active: str):
    html = render_with_layout(content_template, title=title, active=active)
    handler.send_html(html)


def dashboard(handler):
    _serve(handler, "dashboard.html", title="Dashboard", active="dashboard")


def imprints(handler):
    _serve(handler, "imprints.html", title="Imprints", active="imprints")


def imprint_detail(handler, id):
    html = render_with_layout("imprint_detail.html", title=f"Imprint #{id}", active="imprints")
    html = html.replace("{{IMPRINT_ID}}", str(id))
    handler.send_html(html)


def sessions(handler):
    _serve(handler, "sessions.html", title="Sessions", active="sessions")


def patterns(handler):
    _serve(handler, "patterns.html", title="Patterns", active="patterns")


def errors(handler):
    _serve(handler, "errors.html", title="Errors", active="errors")


def contexts(handler):
    _serve(handler, "contexts.html", title="Contexts", active="contexts")


def mcp_console(handler):
    _serve(handler, "mcp.html", title="MCP Console", active="mcp")
