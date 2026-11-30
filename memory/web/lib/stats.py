"""KPI + chart data calculations — read-only aggregates."""
from datetime import datetime, timedelta, timezone
from .db import query, query_one, query_scalar, db_size_mb


def kpi_dashboard() -> dict:
    total_v3 = query_scalar("SELECT COUNT(*) FROM imprints_v3") or 0
    total_legacy_only = query_scalar(
        "SELECT COUNT(*) FROM imprints WHERE id NOT IN (SELECT legacy_imprint_id FROM imprints_v3 WHERE legacy_imprint_id IS NOT NULL)"
    ) or 0
    total = total_v3 + total_legacy_only

    sessions_count = query_scalar("SELECT COUNT(*) FROM sessions") or 0
    devices_count = query_scalar("SELECT COUNT(*) FROM devices") or 0
    patterns_count = query_scalar("SELECT COUNT(*) FROM patterns") or 0

    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    today_count = query_scalar(
        "SELECT COUNT(*) FROM imprints_v3 WHERE ts_utc >= ?", (yesterday,)
    ) or 0

    two_days_ago = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    yest_count = query_scalar(
        "SELECT COUNT(*) FROM imprints_v3 WHERE ts_utc >= ? AND ts_utc < ?",
        (two_days_ago, yesterday),
    ) or 0

    acc_rows = query("""
        SELECT pred_hit, COUNT(*) as c FROM imprints_v3
        WHERE pred_hit IS NOT NULL AND (ctx IS NULL OR ctx NOT LIKE 'archive:%')
        GROUP BY pred_hit
    """)
    acc_dict = {r["pred_hit"]: r["c"] for r in acc_rows}
    verified = sum(v for k, v in acc_dict.items() if k != "context_switch")
    accuracy = (
        (acc_dict.get("hit", 0) + acc_dict.get("partial", 0) * 0.5) / verified * 100
        if verified > 0 else None
    )

    errors_unresolved = query_scalar(
        "SELECT COUNT(*) FROM errors_log WHERE resolved = 0"
    ) or 0

    return {
        "total": total,
        "total_v3": total_v3,
        "total_legacy_only": total_legacy_only,
        "today": today_count,
        "yesterday": yest_count,
        "today_delta": today_count - yest_count,
        "accuracy": accuracy,
        "verified": verified,
        "hit": acc_dict.get("hit", 0),
        "partial": acc_dict.get("partial", 0),
        "miss": acc_dict.get("miss", 0),
        "context_switch": acc_dict.get("context_switch", 0),
        "sessions": sessions_count,
        "devices": devices_count,
        "patterns": patterns_count,
        "errors_unresolved": errors_unresolved,
        "db_size_mb": round(db_size_mb(), 2),
    }


def daily_activity(days: int = 30) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = query(
        """SELECT substr(ts_utc, 1, 10) as day, COUNT(*) as count
           FROM imprints_v3 WHERE ts_utc >= ?
           GROUP BY day ORDER BY day""",
        (since,),
    )
    return rows


def hourly_heatmap() -> list[dict]:
    """Returns 7×24 grid of activity counts (UTC hours, 0=Mon)."""
    rows = query("""
        SELECT
          CAST(strftime('%w', ts_utc) AS INTEGER) as dow,
          CAST(strftime('%H', ts_utc) AS INTEGER) as hour,
          COUNT(*) as count
        FROM imprints_v3
        WHERE ts_utc >= date('now', '-90 days')
        GROUP BY dow, hour
    """)
    return rows


def top_contexts(limit: int = 10) -> list[dict]:
    rows = query(
        """SELECT ctx, COUNT(*) as count,
                  SUM(CASE WHEN pred_hit='hit' THEN 1 ELSE 0 END) as hits,
                  SUM(CASE WHEN pred_hit='partial' THEN 1 ELSE 0 END) as partials,
                  SUM(CASE WHEN pred_hit IN ('hit','partial','miss') THEN 1 ELSE 0 END) as verified
           FROM imprints_v3
           WHERE ctx IS NOT NULL AND ctx NOT LIKE 'archive:%'
           GROUP BY ctx ORDER BY count DESC LIMIT ?""",
        (limit,),
    )
    for r in rows:
        if r["verified"] > 0:
            r["accuracy"] = round(
                (r["hits"] + r["partials"] * 0.5) / r["verified"] * 100, 1
            )
        else:
            r["accuracy"] = None
    return rows


def forma_distribution() -> list[dict]:
    return query("""
        SELECT forma, COUNT(*) as count FROM imprints_v3
        WHERE forma IS NOT NULL AND (ctx IS NULL OR ctx NOT LIKE 'archive:%')
        GROUP BY forma ORDER BY count DESC
    """)


def zamer_distribution() -> list[dict]:
    return query("""
        SELECT zamer, COUNT(*) as count FROM imprints_v3
        WHERE zamer IS NOT NULL AND (ctx IS NULL OR ctx NOT LIKE 'archive:%')
        GROUP BY zamer ORDER BY count DESC
    """)


def recent_imprints(limit: int = 10) -> list[dict]:
    return query(
        """SELECT id, ts_utc, ctx, forma, zamer, kontext, istota, pred_hit
           FROM imprints_v3
           WHERE ctx IS NULL OR ctx NOT LIKE 'archive:%'
           ORDER BY id DESC LIMIT ?""",
        (limit,),
    )


def filter_options() -> dict:
    """Returns distinct values for filter dropdowns."""
    return {
        "ctx": [r["ctx"] for r in query(
            "SELECT DISTINCT ctx FROM imprints_v3 WHERE ctx IS NOT NULL ORDER BY ctx"
        )],
        "forma": [r["forma"] for r in query(
            "SELECT DISTINCT forma FROM imprints_v3 WHERE forma IS NOT NULL ORDER BY forma"
        )],
        "zamer": [r["zamer"] for r in query(
            "SELECT DISTINCT zamer FROM imprints_v3 WHERE zamer IS NOT NULL ORDER BY zamer"
        )],
        "ai_model": [r["ai_model"] for r in query(
            "SELECT DISTINCT ai_model FROM imprints_v3 WHERE ai_model IS NOT NULL ORDER BY ai_model"
        )],
        "pred_hit": ["hit", "partial", "miss", "context_switch"],
        "error_status": ["OK", "WARN", "ERROR", "CRITICAL"],
    }
