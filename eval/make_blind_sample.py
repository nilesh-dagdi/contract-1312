from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="~/contractzee1308-data/contractzee.db")
    parser.add_argument("--annotations", default="eval/annotations")
    parser.add_argument("--out", default="eval/annotations/blind.json")
    parser.add_argument("--fraction", type=float, default=0.25)
    args = parser.parse_args()

    con = sqlite3.connect(Path(args.db).expanduser())
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id, sha256, filename FROM documents ORDER BY sha256"
    ).fetchall()
    keyed = sorted(rows, key=lambda r: hashlib.sha256((r["sha256"] or r["id"]).encode()).hexdigest())
    n = max(1, round(len(keyed) * args.fraction))
    chosen = [
        {"doc_id": r["id"], "sha256": r["sha256"], "filename": r["filename"]}
        for r in keyed[:n]
    ]
    payload = {
        "policy": "blind drafts hidden until frozen",
        "documents": chosen,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"selected {len(chosen)} blind documents")


if __name__ == "__main__":
    main()
