from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="~/contractzee1308-data/contractzee.db")
    parser.add_argument("--out", default="eval/annotations")
    args = parser.parse_args()
    con = sqlite3.connect(Path(args.db).expanduser())
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT r.doc_id, r.json, d.filename, d.sha256 FROM results r "
        "JOIN documents d ON d.id = r.doc_id"
    ).fetchall()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for row in rows:
        result = json.loads(row["json"])
        fields = {}
        for field in result.get("fields", []):
            evidence = field.get("evidence") or []
            fields[field.get("field_id")] = {
                "status": field.get("status"),
                "value": field.get("value"),
                "evidence": [
                    {"page": ev.get("page"), "bbox": ev.get("bbox"), "quote": ev.get("quote")}
                    for ev in evidence[:2]
                ],
            }
        payload = {
            "doc_id": row["doc_id"],
            "filename": row["filename"],
            "sha256": row["sha256"],
            "labels": "silver",
            "reviewed": False,
            "fields": fields,
        }
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", row["filename"] or row["doc_id"])[:80]
        (out / f"{name}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(f"exported {len(rows)} silver annotations to {out}")


if __name__ == "__main__":
    main()
