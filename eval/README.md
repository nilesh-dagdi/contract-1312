# Evaluation

`export_silver.py` reads the production SQLite results and writes annotation drafts. `run_eval.py` compares annotations with results and reports value/status accuracy, false-green, silent-error, located rate, and evidence IoU.

```bash
python eval/export_silver.py --db ~/contractzee1308-data/contractzee.db --out eval/annotations
python eval/run_eval.py --db ~/contractzee1308-data/contractzee.db --annotations eval/annotations --out eval/reports/latest
```

Silver drafts are starting points only. Human review is required. Blind labels must be produced without seeing drafts or results. Reports contain no contract text.
