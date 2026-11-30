"""Query builder pre /api/imprints — bezpečný parameter binding, žiadne SQL injection."""
from .db import IMPRINTS_V3_COLUMNS

ALLOWED_FILTERS = {
    "ctx", "forma", "zamer", "ai_model", "pred_hit",
    "error_status", "lida_session_id", "cc_session_id", "device_id",
}

SEARCH_COLUMNS = ["kontext", "nove", "user_input", "agent_summary", "pred", "ctx"]

ALLOWED_SORT = {"id", "ts_utc", "ctx", "istota", "pred_hit", "forma", "zamer"}


def build_imprint_query(params: dict) -> tuple[str, tuple, str, tuple]:
    """Returns (data_sql, data_params, count_sql, count_params)."""
    where = []
    args: list = []

    include_archived = params.get("include_archived") in ("1", "true", "True", True)
    if not include_archived:
        where.append("(ctx IS NULL OR ctx NOT LIKE 'archive:%')")

    for f in ALLOWED_FILTERS:
        v = params.get(f)
        if v:
            if isinstance(v, list):
                placeholders = ",".join("?" * len(v))
                where.append(f"{f} IN ({placeholders})")
                args.extend(v)
            else:
                where.append(f"{f} = ?")
                args.append(v)

    if params.get("istota_min"):
        where.append("istota >= ?")
        args.append(float(params["istota_min"]))
    if params.get("istota_max"):
        where.append("istota <= ?")
        args.append(float(params["istota_max"]))

    if params.get("ts_from"):
        where.append("ts_utc >= ?")
        args.append(params["ts_from"])
    if params.get("ts_to"):
        where.append("ts_utc <= ?")
        args.append(params["ts_to"])

    q = (params.get("q") or "").strip()
    if q:
        like = f"%{q}%"
        or_parts = " OR ".join(f"COALESCE({c}, '') LIKE ?" for c in SEARCH_COLUMNS)
        where.append(f"({or_parts})")
        args.extend([like] * len(SEARCH_COLUMNS))

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    sort_col = params.get("sort", "id")
    if sort_col not in ALLOWED_SORT:
        sort_col = "id"
    sort_dir = "ASC" if params.get("dir") == "asc" else "DESC"

    try:
        page = max(1, int(params.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        per_page = int(params.get("per_page", 50))
    except (TypeError, ValueError):
        per_page = 50
    per_page = max(1, min(1000, per_page))

    offset = (page - 1) * per_page

    cols_sql = ", ".join(IMPRINTS_V3_COLUMNS)

    data_sql = f"""SELECT {cols_sql} FROM imprints_v3
                   {where_sql}
                   ORDER BY {sort_col} {sort_dir}
                   LIMIT ? OFFSET ?"""
    data_params = tuple(args) + (per_page, offset)

    count_sql = f"SELECT COUNT(*) FROM imprints_v3 {where_sql}"
    count_params = tuple(args)

    return data_sql, data_params, count_sql, count_params, page, per_page
