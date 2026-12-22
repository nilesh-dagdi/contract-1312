# Annotation Guide

## Scope

Annotate all 14 fields for every unique contract. Preserve the contract's own wording; do not paraphrase dates, amounts, territories, party names, or channel links.

## Procedure

1. Generate a silver draft with `eval/export_silver.py`.
2. Hide the draft for the blind sample: 3 of the 12 unique contracts.
3. For each visible contract, verify every value against the page and evidence box. Correct the value, status, page, and box; then set `reviewed` to `true`.
4. For blind contracts, annotate from the PDF only; do not inspect drafts or extraction results.
5. Double-annotate 20% of fields. Resolve disagreements by checking the contract text and recording the final value.

## Statuses

- `present`: the contract states the attribute and the value is supported by a verbatim quote.
- `not_found`: the contract is silent after a reasonable search.
- `unclear`: the contract is ambiguous, internally inconsistent, or identifies a category without a usable value.

Use the contract's language for values. Keep table rows in `Label | Value` form when quoting. For a table, the evidence box should cover the label and value cells.

## Blind-sample integrity

Keep blind drafts hidden until all blind fields are frozen. Record the three blind `sha256` values in `eval/annotations/blind.json`. Report blind metrics separately from the verified set.

## File format

```json
{
  "doc_id": "…",
  "sha256": "…",
  "labels": "gold",
  "reviewed": true,
  "fields": {
    "territory": {
      "status": "present",
      "value": "India only",
      "evidence": [{"page": 1, "bbox": [0.1, 0.2, 0.5, 0.25], "quote": "Territory | India only"}]
    }
  }
}
```

Silver drafts use `"labels": "silver"` and `"reviewed": false`. Reports must not contain contract text.
