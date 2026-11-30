"""API endpoints pre imprints — list (paginated, filtered), single, filter options."""
from web.lib import db, filters as flt, stats


def list_imprints(handler):
    params = handler.parse_query()
    data_sql, data_params, count_sql, count_params, page, per_page = flt.build_imprint_query(params)

    rows = db.query(data_sql, data_params)
    total = db.query_scalar(count_sql, count_params) or 0

    handler.send_json({
        "data": rows,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": (total + per_page - 1) // per_page,
        },
        "columns": db.IMPRINTS_V3_COLUMNS,
        "default_visible": db.DEFAULT_VISIBLE_COLUMNS,
    })


def get_imprint(handler, id):
    try:
        id_int = int(id)
    except ValueError:
        return handler.send_json({"error": "invalid id"}, 400)

    cols = ", ".join(db.IMPRINTS_V3_COLUMNS)
    row = db.query_one(f"SELECT {cols} FROM imprints_v3 WHERE id = ?", (id_int,))
    if not row:
        return handler.send_json({"error": "not found"}, 404)

    prev = db.query_one(
        "SELECT id FROM imprints_v3 WHERE id < ? ORDER BY id DESC LIMIT 1", (id_int,)
    )
    nxt = db.query_one(
        "SELECT id FROM imprints_v3 WHERE id > ? ORDER BY id ASC LIMIT 1", (id_int,)
    )

    handler.send_json({
        "data": row,
        "prev_id": prev["id"] if prev else None,
        "next_id": nxt["id"] if nxt else None,
    })


def filter_options(handler):
    handler.send_json(stats.filter_options())
