"""Minimal templating layer — file load + Python str.format style + html escape helpers."""
import html
import json as _json
from pathlib import Path

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"


def render(template_name: str, **ctx) -> str:
    path = TEMPLATES_DIR / template_name
    return path.read_text(encoding="utf-8")


def render_with_layout(content_template: str, *, title: str, active: str, **ctx) -> str:
    """Inject content into base layout. Active = sidebar key."""
    base = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")
    content = (TEMPLATES_DIR / content_template).read_text(encoding="utf-8")
    return (
        base
        .replace("{{TITLE}}", html.escape(title))
        .replace("{{ACTIVE}}", html.escape(active))
        .replace("{{CONTENT}}", content)
    )


def esc(value) -> str:
    if value is None:
        return ""
    return html.escape(str(value))


def js_safe(obj) -> str:
    """JSON for inline <script> embedding — escapes </script>."""
    return _json.dumps(obj, default=str).replace("</", "<\\/")
