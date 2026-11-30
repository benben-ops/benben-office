"""Export endpoints — CSV / JSON podľa rovnakých filtrov ako /api/imprints."""
import csv
import io
import json
from web.lib import db, filters as flt


def csv_export(handler):
    params = handler.parse_query()
    params["per_page"] = "10000"
    params["page"] = "1"
    data_sql, data_params, _, _, _, _ = flt.build_imprint_query(params)
    rows = db.query(data_sql, data_params)

    buf = io.StringIO()
    if rows:
        writer = csv.DictWriter(buf, fieldnames=db.IMPRINTS_V3_COLUMNS)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in db.IMPRINTS_V3_COLUMNS})
    handler.send_csv(buf.getvalue())


def json_export(handler):
    params = handler.parse_query()
    params["per_page"] = "10000"
    params["page"] = "1"
    data_sql, data_params, _, _, _, _ = flt.build_imprint_query(params)
    rows = db.query(data_sql, data_params)

    body = json.dumps({"data": rows, "count": len(rows)},
                      ensure_ascii=False, default=str, indent=2).encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Disposition", 'attachment; filename="imprints.json"')
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
