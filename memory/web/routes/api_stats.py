"""API endpoints pre dashboard stats + sessions/patterns/errors lists."""
from web.lib import stats, db, mcp_status


def dashboard(handler):
    data = stats.kpi_dashboard()
    data["mcp"] = mcp_status.server_info()
    handler.send_json(data)


def activity(handler):
    days = int(handler.parse_query().get("days", 30))
    handler.send_json(stats.daily_activity(days=days))


def heatmap(handler):
    handler.send_json(stats.hourly_heatmap())


def contexts(handler):
    limit = int(handler.parse_query().get("limit", 20))
    handler.send_json(stats.top_contexts(limit=limit))


def forma(handler):
    handler.send_json(stats.forma_distribution())


def zamer(handler):
    handler.send_json(stats.zamer_distribution())


def recent(handler):
    limit = int(handler.parse_query().get("limit", 10))
    handler.send_json(stats.recent_imprints(limit=limit))


def sessions_list(handler):
    rows = db.query("""
        SELECT s.id, s.ts_start, s.ts_end, s.device_id, s.user_id,
               s.ai_model, s.ai_account, s.imprint_count, s.session_summary, s.cwd,
               (SELECT COUNT(*) FROM imprints_v3 WHERE lida_session_id = s.id) as v3_count
        FROM sessions s
        ORDER BY s.ts_start DESC
        LIMIT 200
    """)
    handler.send_json({"data": rows})


def patterns_list(handler):
    rows = db.query("""
        SELECT id, ts, key, val, source, confidence, hit_count
        FROM patterns ORDER BY hit_count DESC, key
    """)
    handler.send_json({"data": rows})


def errors_list(handler):
    errors = db.query("""
        SELECT id, ts, device_id, cwd, cc_session_id, error_code, error_status,
               error_detail, error_context, error_action, related_imprint_id,
               resolved, resolved_ts, resolved_by, resolution_note
        FROM errors_log ORDER BY id DESC LIMIT 500
    """)
    warnings = db.query("""
        SELECT id, ts, level, code, message, detail, related_imprint_id,
               device_id, resolved, resolved_ts
        FROM warnings ORDER BY id DESC LIMIT 500
    """)
    handler.send_json({"errors": errors, "warnings": warnings})
