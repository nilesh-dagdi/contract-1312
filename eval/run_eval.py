from __future__ import annotations

import argparse
import json
import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any


def norm(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").lower()
    text = re.sub(r"\bnon[- ]+exclusive\b", "non-exclusive", text)
    text = re.sub(r"[^a-z0-9\u0900-\u097F]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def iou(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) < 4 or len(b) < 4:
        return 0.0
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    area_a = max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-9, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / max(1e-9, area_a + area_b - inter)


def load_annotations(path: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for file in sorted(path.glob("*.json")):
        payload = json.loads(file.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            docs = payload.get("documents", payload)
        else:
            docs = payload
        if isinstance(docs, dict):
            docs = [docs]
        for doc in docs or []:
            doc_id = str(doc.get("doc_id") or "").strip()
            if doc_id:
                out[doc_id] = doc
    return out


def load_blind(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return set()
    docs = payload.get("documents") if isinstance(payload, dict) else payload
    out: set[str] = set()
    for d in docs or []:
        if isinstance(d, dict) and d.get("doc_id"):
            out.add(str(d["doc_id"]))
    return out


def load_results(db_path: Path) -> dict[str, dict[str, Any]]:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT doc_id, json FROM results").fetchall()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            out[row["doc_id"]] = json.loads(row["json"])
        except json.JSONDecodeError:
            continue
    return out


def _read_values(cands: list[dict], source: str) -> list[str]:
    return [str(c.get("value") or "").strip() for c in cands
            if c.get("source") == source and c.get("status") == "present" and c.get("value")]


def hybrid_metrics(results: dict[str, dict[str, Any]],
                   gold: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Phase 2 (v3) metrics that need the pass_f / pass_t candidate streams.

    These are 0/na on legacy rule-only results; they populate once the v3
    pipeline has been run against the corpus."""
    ft_pairs = 0
    ft_disagree = 0
    disagree_caught = 0
    correlated_error = 0
    out_of_window = 0
    reconciled = 0
    reconcile_correct = 0
    reads_seen: set[str] = set()
    for doc_id, result in results.items():
        annotation = gold.get(doc_id)
        if not annotation:
            continue
        targets = annotation.get("fields") or {}
        for current in result.get("fields", []):
            field_id = current.get("field_id")
            target = targets.get(field_id) or {}
            cands = current.get("candidates") or []
            checks = current.get("checks") or {}
            reads_seen.update({c.get("source", "") for c in cands if c.get("source")})
            if checks.get("out_of_window"):
                out_of_window += 1
            if any(c.get("source") == "reconcile" for c in cands):
                reconciled += 1
                if target.get("value") and norm(current.get("value")) == norm(target.get("value")):
                    reconcile_correct += 1
            fv = _read_values(cands, "pass_f")
            tv = _read_values(cands, "pass_t")
            if not fv or not tv:
                continue
            ft_pairs += 1
            fmatch = {norm(x) for x in fv}
            tmatch = {norm(x) for x in tv}
            if not (fmatch & tmatch):
                ft_disagree += 1
                gt = norm(target.get("value")) if target.get("value") else ""
                if gt and ((gt in fmatch) ^ (gt in tmatch)):
                    disagree_caught += 1
            else:
                gt = norm(target.get("value")) if target.get("value") else ""
                shared = fmatch & tmatch
                if gt and shared and gt not in shared:
                    correlated_error += 1
    n_pairs = max(1, ft_pairs)
    return {
        "v3_reads_present": sorted(r for r in reads_seen if r),
        "ft_pairs": ft_pairs,
        "ft_disagreement_rate": round(ft_disagree / n_pairs, 4),
        "ft_disagreement_caught_error": disagree_caught,
        "correlated_error_rate": round(correlated_error / n_pairs, 4),
        "out_of_window_flags": out_of_window,
        "reconciled_fields": reconciled,
        "reconcile_correct_rate": round(reconcile_correct / max(1, reconciled), 4),
    }


def evaluate(gold: dict[str, dict[str, Any]], results: dict[str, dict[str, Any]],
             blind: set[str] | None = None) -> dict[str, Any]:
    per_field: dict[str, dict[str, Any]] = {}
    total = correct = false_green = silent = located = evidence_checked = evidence_ok = 0
    missing = 0
    blind_total = blind_correct = blind_false_green = 0
    for doc_id, annotation in gold.items():
        result = results.get(doc_id)
        if not result:
            missing += 1
            continue
        is_blind = bool(blind and doc_id in blind)
        fields = {f.get("field_id"): f for f in result.get("fields", [])}
        targets = annotation.get("fields") or {}
        for field_id, target in targets.items():
            current = fields.get(field_id) or {}
            bucket = per_field.setdefault(
                field_id,
                {"n": 0, "correct": 0, "false_green": 0, "silent": 0, "located": 0, "evidence_iou_ok": 0},
            )
            bucket["n"] += 1
            total += 1
            gold_status = str(target.get("status") or "present")
            got_status = str(current.get("status") or "error")
            got_value = current.get("value")
            target_value = target.get("value")
            same_value = norm(got_value) == norm(target_value) if target_value else not got_value
            ok = (got_status == "present") == (gold_status == "present") and same_value
            if ok:
                bucket["correct"] += 1
                correct += 1
            if got_status == "present" and not ok:
                bucket["false_green"] += 1
                false_green += 1
            if is_blind:
                blind_total += 1
                if ok:
                    blind_correct += 1
                if got_status == "present" and not ok:
                    blind_false_green += 1
            if gold_status == "present" and got_status != "present":
                bucket["silent"] += 1
                silent += 1
            evs = current.get("evidence") or []
            if evs:
                bucket["located"] += 1
                located += 1
            target_evs = target.get("evidence") or []
            if target_evs and evs:
                evidence_checked += 1
                a = evs[0]
                b = target_evs[0]
                if a.get("page") == b.get("page") and iou(a.get("bbox"), b.get("bbox")) >= 0.5:
                    bucket["evidence_iou_ok"] += 1
                    evidence_ok += 1
    for bucket in per_field.values():
        n = max(1, bucket["n"])
        bucket["accuracy"] = round(bucket["correct"] / n, 4)
        bucket["false_green_rate"] = round(bucket["false_green"] / n, 4)
        bucket["silent_rate"] = round(bucket["silent"] / n, 4)
        bucket["evidence_iou_0_5"] = round(bucket["evidence_iou_ok"] / max(1, bucket["located"]), 4)
    n = max(1, total)
    report = {
        "documents": len([d for d in gold if d in results]),
        "documents_missing_results": missing,
        "fields": total,
        "accuracy": round(correct / n, 4),
        "false_green_rate": round(false_green / n, 4),
        "silent_error_rate": round(silent / n, 4),
        "located_rate": round(located / n, 4),
        "evidence_iou_0_5": round(evidence_ok / max(1, evidence_checked), 4),
        "per_field": per_field,
    }
    if blind:
        bn = max(1, blind_total)
        report["blind"] = {
            "documents": len([d for d in gold if d in blind and d in results]),
            "fields": blind_total,
            "accuracy": round(blind_correct / bn, 4),
            "false_green_rate": round(blind_false_green / bn, 4),
        }
    return report


def markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Contractzee 1308 evaluation",
        "",
        f"- documents: {report['documents']}",
        f"- documents missing results: {report.get('documents_missing_results', 0)}",
        f"- fields: {report['fields']}",
        f"- accuracy: {report['accuracy']}",
        f"- false-green rate: {report['false_green_rate']}",
        f"- silent-error rate: {report['silent_error_rate']}",
        f"- located rate: {report['located_rate']}",
        f"- evidence IoU >= 0.5: {report['evidence_iou_0_5']}",
        "",
    ]
    if report.get("blind"):
        b = report["blind"]
        lines += [
            "## Blind subset",
            "",
            f"- documents: {b['documents']}",
            f"- fields: {b['fields']}",
            f"- accuracy: {b['accuracy']}",
            f"- false-green rate: {b['false_green_rate']}",
            "",
        ]
    lines += [
        "| field | n | accuracy | false-green | silent | evidence IoU |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for field_id, row in sorted(report["per_field"].items()):
        lines.append(
            f"| {field_id} | {row['n']} | {row['accuracy']} | {row['false_green_rate']} | "
            f"{row['silent_rate']} | {row['evidence_iou_0_5']} |"
        )
    v3 = report.get("v3") or {}
    lines += [
        "",
        "## v3 hybrid metrics",
        "",
        f"- reads present in results: {', '.join(v3.get('v3_reads_present', [])) or 'none (legacy rule-only run)'}",
        f"- F/T pairs: {v3.get('ft_pairs', 0)}",
        f"- F/T disagreement rate: {v3.get('ft_disagreement_rate', 0)}",
        f"- disagreements that exposed a real error: {v3.get('ft_disagreement_caught_error', 0)}",
        f"- correlated-error rate (F and T both wrong): {v3.get('correlated_error_rate', 0)}",
        f"- out-of-window quote flags: {v3.get('out_of_window_flags', 0)}",
        f"- reconciled fields: {v3.get('reconciled_fields', 0)} "
        f"(correct rate {v3.get('reconcile_correct_rate', 0)})",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="~/contractzee1308-data/contractzee.db")
    parser.add_argument("--annotations", default="eval/annotations")
    parser.add_argument("--blind", default="eval/blind")
    parser.add_argument("--out", default="eval/reports/latest")
    args = parser.parse_args()
    gold = load_annotations(Path(args.annotations).expanduser())
    results = load_results(Path(args.db).expanduser())
    blind = load_blind(Path(args.blind).expanduser())
    report = evaluate(gold, results, blind)
    report["v3"] = hybrid_metrics(results, gold)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    out.with_suffix(".md").write_text(markdown(report), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "per_field"}, indent=2))


if __name__ == "__main__":
    main()
