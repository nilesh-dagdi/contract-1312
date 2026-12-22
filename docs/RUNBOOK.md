# Contractzee 1308 Runbook

## Start

From Windows:

```powershell
python start_contractzee.py
```

The launcher verifies the remote `contractzee1308.service`, checks the two configured Ollama models, warms them, opens an SSH tunnel, and prints the local UI URL. Use `--restart` after deploying backend changes. Use `--no-warm` for a fast start.

Manual equivalent:

```powershell
ssh -N -L 18096:127.0.0.1:8096 nilesh@vaultstackai
```

Then open `http://localhost:18096`.

## Remote deployment

```powershell
ssh nilesh@vaultstackai "systemctl --user status contractzee1308.service --no-pager"
ssh nilesh@vaultstackai "systemctl --user restart contractzee1308.service"
```

Deploy from Windows without `rsync`:

```powershell
tar -czf cz-deploy.tgz backend frontend
scp cz-deploy.tgz nilesh@vaultstackai:/tmp/
ssh nilesh@vaultstackai "cd ~/contractzee1308 && tar -xzf /tmp/cz-deploy.tgz && systemctl --user restart contractzee1308.service"
```

Do not restart or modify `~/contract-ocr` and do not use port 8095 or Redis 6380.

## Health and models

```powershell
curl http://localhost:18096/api/health
ssh nilesh@vaultstackai "curl -s http://127.0.0.1:11434/api/tags"
```

The API is degraded when Ollama is unreachable or a model name is embedded in source. Models come only from `.env` / `.env.example`.

## OCR and layout

OCR runs on vaultstackai. The Paddle extras are installed in the backend virtualenv:

```bash
cd ~/contractzee1308/backend
.venv/bin/pip install -r requirements-ocr.txt
```

`PP-StructureV3` downloads layout/table models on first use and may take several minutes. If it is unavailable, ingestion falls back to OCR text lines and PyMuPDF table detection. Set `LAYOUT_ENGINE=none` to disable the structure pass.

## Evaluation

Export silver drafts, review them, then run the metrics:

```bash
cd ~/contractzee1308
.venv/bin/python eval/export_silver.py --db ~/contractzee1308-data/contractzee.db
.venv/bin/python eval/run_eval.py --db ~/contractzee1308-data/contractzee.db
```

Silver labels are not gold. Human verification and blind-label sign-off are required before reporting the false-green rate as final.

## Retention

Originals, canonical JSON, results, and audits are retained. Rendered pages and thumbs expire after `RENDER_CACHE_TTL_HOURS` and are regenerated on demand. The disk guard requires at least `DISK_GUARD_GB` free.

## Troubleshooting

- Tunnel will not start: confirm `ssh -o BatchMode=yes nilesh@vaultstackai true` succeeds and the local port is free.
- API unhealthy: inspect `journalctl --user -u contractzee1308.service -n 100 --no-pager`.
- Ollama unreachable: start the system Ollama service on vaultstackai manually; the app never uses `sudo`.
- PP-Structure errors: check the venv extras and free disk; fallback ingestion keeps working.
- Document result missing: check the job event stream and `/api/jobs/<id>/events`.
