"""MCP server status introspekcia — process detect, identity, schema, health (read-only)."""
import json
import os
import subprocess
from pathlib import Path
from .db import query, query_one, query_scalar, db_size_mb, DB_PATH

PROJECT_ROOT = Path(__file__).parent.parent.parent
IDENTITY_PATH = PROJECT_ROOT / "config" / "identity.json"
MCP_SERVER_SCRIPT = PROJECT_ROOT / "scripts" / "imprint_mcp_server.py"


def list_mcp_processes() -> list[dict]:
    """Find all running imprint_mcp_server.py instances via ps."""
    try:
        out = subprocess.check_output(
            ["ps", "-eo", "pid,etime,rss,vsz,start,cmd"],
            text=True, timeout=2
        )
    except Exception:
        return []

    procs = []
    for line in out.splitlines()[1:]:
        if "imprint_mcp_server.py" not in line or "grep" in line:
            continue
        parts = line.split(None, 5)
        if len(parts) < 6:
            continue
        try:
            procs.append({
                "pid": int(parts[0]),
                "etime": parts[1],
                "rss_kb": int(parts[2]),
                "vsz_kb": int(parts[3]),
                "start": parts[4],
                "cmd": parts[5],
            })
        except (ValueError, IndexError):
            continue
    return procs


def load_identity() -> dict:
    if IDENTITY_PATH.exists():
        try:
            return json.loads(IDENTITY_PATH.read_text())
        except Exception as e:
            return {"_error": str(e)}
    return {"_error": "identity.json not found"}


def schema_info() -> dict:
    user_version = query_scalar("PRAGMA user_version")
    tables = query("""
        SELECT name FROM sqlite_master
        WHERE type='table' AND name NOT LIKE 'sqlite_%'
        ORDER BY name
    """)

    table_details = []
    for t in tables:
        name = t["name"]
        cols = query(f"PRAGMA table_info({name})")
        count = query_scalar(f"SELECT COUNT(*) FROM {name}") or 0
        table_details.append({
            "name": name,
            "row_count": count,
            "columns": [
                {
                    "name": c["name"],
                    "type": c["type"],
                    "notnull": bool(c["notnull"]),
                    "pk": bool(c["pk"]),
                    "default": c["dflt_value"],
                }
                for c in cols
            ],
        })

    indexes = query("""
        SELECT name, tbl_name, sql FROM sqlite_master
        WHERE type='index' AND name NOT LIKE 'sqlite_%'
        ORDER BY tbl_name, name
    """)

    return {
        "user_version": user_version,
        "tables": table_details,
        "indexes": indexes,
        "db_path": str(DB_PATH),
        "db_size_mb": round(db_size_mb(), 3),
    }


def health_check() -> dict:
    """Lokálna replika MCP health_check_v3 — bez stdio MCP klienta."""
    result = {"tables": {}, "actionable": [], "warnings": []}

    for t in ["imprints_v3", "imprints", "sessions", "patterns",
              "errors_log", "warnings", "devices"]:
        try:
            result["tables"][t] = {
                "total": query_scalar(f"SELECT COUNT(*) FROM {t}") or 0
            }
        except Exception as e:
            result["tables"][t] = {"error": str(e)}

    if result["tables"].get("errors_log", {}).get("total", 0) > 0:
        unresolved = query_scalar(
            "SELECT COUNT(*) FROM errors_log WHERE resolved = 0"
        ) or 0
        critical_unresolved = query_scalar(
            "SELECT COUNT(*) FROM errors_log WHERE error_status = 'CRITICAL' AND resolved = 0"
        ) or 0
        result["tables"]["errors_log"]["unresolved"] = unresolved
        result["tables"]["errors_log"]["critical_unresolved"] = critical_unresolved
        if critical_unresolved > 0:
            result["actionable"].append(
                f"{critical_unresolved} CRITICAL errors unresolved — review v /errors"
            )

    last_imprint = query_one("SELECT ts_utc, ctx FROM imprints_v3 ORDER BY id DESC LIMIT 1")
    if last_imprint:
        result["last_imprint"] = last_imprint
    else:
        result["warnings"].append("No imprints in DB")

    procs = list_mcp_processes()
    result["mcp_processes"] = procs
    result["mcp_process_count"] = len(procs)
    if len(procs) > 1:
        result["warnings"].append(
            f"{len(procs)} MCP server instances running — normal for multiple Claude Code windows"
        )

    schema_v = query_scalar("PRAGMA user_version")
    result["schema_version"] = schema_v

    return result


def server_info() -> dict:
    """Aggregated MCP server info pre dashboard widget."""
    procs = list_mcp_processes()
    last = query_one(
        "SELECT ts_utc, ctx FROM imprints_v3 ORDER BY id DESC LIMIT 1"
    )
    errors_unresolved = query_scalar(
        "SELECT COUNT(*) FROM errors_log WHERE resolved = 0"
    ) or 0
    return {
        "running": len(procs) > 0,
        "instance_count": len(procs),
        "schema_version": query_scalar("PRAGMA user_version"),
        "db_size_mb": round(db_size_mb(), 2),
        "last_imprint": last,
        "errors_unresolved": errors_unresolved,
        "server_version": "4.0",
    }
