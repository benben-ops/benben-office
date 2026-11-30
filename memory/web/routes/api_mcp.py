"""API endpoints pre MCP Console — status, identity, health, schema."""
from web.lib import mcp_status


def status(handler):
    handler.send_json({
        "server": mcp_status.server_info(),
        "processes": mcp_status.list_mcp_processes(),
    })


def identity(handler):
    handler.send_json({
        "identity": mcp_status.load_identity(),
    })


def health(handler):
    handler.send_json(mcp_status.health_check())


def schema(handler):
    handler.send_json(mcp_status.schema_info())
