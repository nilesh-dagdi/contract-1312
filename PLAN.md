# Contract Attribute Extraction — Execution Plan (Revised)

**Status:** Approved for build
**Derived from:** `C:\Users\niles\Downloads\contract_extraction_plan_v2 (1).md`
**New codebase:** `D:\contractzee1308` → deployed to `~/contractzee1308` on vaultstackai
**Existing codebase:** `~/contract-ocr` is **not touched** (no edits, restarts, shared Redis, or port use).

---

## 0. Decisions locked

| Decision | Value |
|---|---|
| Codebase | Brand-new repo in `D:\contractzee1308`; deployed to `~/contractzee1308` |
| Isolation | API **:8096**, data **`~/contractzee1308-data`**, units `contractzee-*` |
| Existing services | Untouched: `~/contract-ocr`, its data, Redis `:6380`, API `:8095` |
| Corpus | **All 15 provided files**; dedupe by SHA-256 → **12 unique PDFs**, 232 pages |
| Model serving | Ollama on vaultstackai (`127.0.0.1:11434`); no vLLM in this pass |
| Retrieval | **BM25 + lexicons + structure only**; no semantic search, no reranker |
| R3 + verification | **One single text model** for both roles |
| Storage | Isolated job folders + SQLite + hash-chained audit; Postgres/MinIO/Celery adapters reserved |
| UI access | `ssh -N -L 8096:127.0.0.1:8096 nilesh@vaultstackai` |

### Model policy (no hardcoding)

1. Only **two LLMs** exist in the system: one vision model (`VLM_MODEL`) and one text model (`LLM_MODEL`).
2. `LLM_MODEL` is used for **both R3 text extraction and the verification/judge stage**. There is no separate judge model and no second model family.
3. **No `bge-m3`** and **no `bge-reranker-v2-m3`**; semantic/dense retrieval and reranking are disabled in this pass.
4. Every model name is read from environment/settings. Code references `settings.vlm_model`, `settings.llm_model`, `settings.ocr_*`; a test rejects literal model IDs in `backend/app`.
5. `.env.example` is the only place default model names are written down.

---

## 1. Changes in this revision (from review)

1. **Context size:** explicit `VLM_NUM_CTX` / `LLM_NUM_CTX`; never rely on Ollama defaults; startup verifies context and runs a schema-constrained smoke call per model.
2. **Judge:** same model, but a narrow prompt that sees only the attribute definition, the extracted value and the quote(s) — never the reader's reasoning, other fields or R2 output. Independence comes from R1 and the VLM cross-check; correlated-wrong is measured.
3. **VRAM:** `OLLAMA_MAX_LOADED_MODELS` / `OLLAMA_NUM_PARALLEL` are set, then **measured** with a real 3-page image-heavy call; a sequential fallback is used only if measurement requires it.
4. **OCR names:** verified against the pinned PaddleOCR/PaddleX versions; exact model IDs and the Hindi pack are specified.
5. **TTL vs audit:** two-tier retention; originals, canonical JSON, results and audit are kept; only rendered page images/thumbs expire.
6. **Corpus count:** corrected to **15 files = 14 PDFs + 1 `List of attributes.docx`**; 2 duplicate PDFs → **12 unique PDFs**, 232 pages.
7. **Gold labels:** 25% of contracts are labelled **blind** (drafts hidden) to measure an unbiased false-green rate.
8. **Scope:** P5 explicitly includes accept/edit, export JSON/CSV and delete; signing, escalation and maker-checker are deferred. Playwright E2E matches this scope.

---

## 2. Verified environment facts

- **Ollama 0.16.1.** `qwen2.5vl:7b`: Q4_K_M, context length 128000, vision. `qwen2.5:14b`: Q4_K_M, context length 32768, completion/tools. JSON-schema `format` is supported; a smoke test is still required at startup.
- **PaddleOCR 3.4.1 / PaddleX 3.4.3.** Cached models: `PP-OCRv5_server_det`, `PP-OCRv6_medium_det`, `PP-OCRv6_medium_rec`, `en_PP-OCRv5_mobile_rec`, plus orientation models. Devanagari `devanagari_PP-OCRv5_mobile_rec` exists in the registry but is **not cached**; fetch it during setup.
- GPU: RTX 5090 Laptop, 23.4 GB VRAM. NVML driver mismatch is known; do not add NVML-based health checks.

---

## 3. Environment-driven model configuration (single source of truth)

| Env var | Value for this build | Used by | Purpose |
|---|---|---|---|
| `MODEL_PROVIDER` | `ollama` | all LLM calls | provider switch (vLLM adapter reserved) |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | all LLM calls | endpoint |
| `VLM_MODEL` | `qwen2.5vl:7b` | R2, crop re-read, vision cross-check | page images → JSON |
| `VLM_NUM_CTX` | `20000` | R2 / vision | prevents silent input truncation |
| `LLM_MODEL` | `qwen2.5:14b` | **R3 + verification** | excerpts → JSON; entailment verdict |
| `LLM_NUM_CTX` | `16384` | R3 / judge | prevents silent input truncation |
| `LLM_FALLBACK_MODEL` | `qwen2.5:14b` | retry | same model |
| `OLLAMA_MAX_LOADED_MODELS` | `2` | runtime | allow vision + text resident; measure first |
| `OLLAMA_NUM_PARALLEL` | `1` | runtime | predictable VRAM |
| `OCR_ENGINE` | `paddle` | OCR | engine |
| `OCR_DET_MODEL` | `PP-OCRv5_server_det` | OCR | detection |
| `OCR_REC_MODEL` | `PP-OCRv6_medium_rec` | OCR | Latin recognition |
| `OCR_REC_MODEL_HI` | `devanagari_PP-OCRv5_mobile_rec` | OCR | Hindi/Devanagari recognition |
| `OCR_LANGS` | `en,hi` | OCR | allowed language packs |
| `EMBEDDING_PROVIDER` | `none` | retrieval | dense embeddings disabled (no `bge-m3`) |
| `RERANK_ENABLED` | `false` | retrieval | reranker disabled (no `bge-reranker-v2-m3`) |
| `RETRIEVAL_MODE` | `bm25` | retrieval | lexical-only retrieval |
| `KEEP_ORIGINALS` | `true` | retention | audit/reproducibility |
| `KEEP_CANONICAL` | `true` | retention | keep canonical JSON/results |
| `RENDER_CACHE_TTL_HOURS` | `24` | retention | expire rendered page images/thumbs only |

**Rules enforced in code and CI:**
- Settings validation fails fast if `LLM_MODEL` or `VLM_MODEL` is missing.
- Startup checks that configured models exist in Ollama and records weight digests per run.
- A unit test greps `backend/app` for forbidden literal model IDs and fails if found.
- `.env.example` is the only place defaults appear.

**Deliberately not used:** `bge-m3`, `bge-reranker-v2-m3`, `qwen3:8b` (as judge), `llama3.1:8b`, `gemma2:9b`, `nemotron-*`, `qwen3.6-27b-64k`. (Still-excluded dense/rerank adapters; embeddings stay off in Phase 2.)

**Phase 2 model policy (updated):** the single text model is now `LLM_MODEL=gpt-oss:20b` for Pass F, Pass T, reconcile and judge, with `LLM_FALLBACK_MODEL=qwen2.5:14b` as the retry target and A/B baseline, and `LLM_MODEL_HI=qwen2.5:14b` for Hindi/Devanagari documents until a gpt-oss Hindi evaluation clears it. There is still exactly one text LLM and one vision LLM (`VLM_MODEL=qwen2.5vl:7b`); all identifiers are env-only and never hardcoded in `backend/app` (enforced by `test_no_model_literals.py`). This replaces the earlier Qwen-only choice; reverting is a one-line env change.

---

## 4. Model usage by stage

| Stage | Component | Model / Engine | Context |
|---|---|---|---|
| Ingest / triage | PyMuPDF | none | — |
| OCR / layout | PaddleOCR PP-StructureV3 + PP-OCRv5/v6 + Devanagari | `OCR_*` env | — |
| Scanned fallback / crop re-read | vision reader | `VLM_MODEL` | `VLM_NUM_CTX` |
| Retrieval | BM25 + field lexicons + structure | none | — |
| R1 rules reader | deterministic code | none | — |
| R2 vision reader | vision LLM | `VLM_MODEL` | `VLM_NUM_CTX` |
| R3 text reader (legacy control) | text LLM | `LLM_MODEL` | `LLM_NUM_CTX` |
| Pass F full-coverage read (v3) | text LLM | `LLM_MODEL` / `LLM_MODEL_HI` | `LLM_NUM_CTX` |
| Pass T targeted read (v3) | text LLM | `LLM_MODEL` / `LLM_MODEL_HI` | `LLM_NUM_CTX` |
| Reconcile (v3, quotes-only) | text LLM | `LLM_MODEL` | `LLM_NUM_CTX` |
| Vision verify / OCR repair (v3) | vision LLM | `VLM_MODEL` | `VLM_NUM_CTX` |
| Evidence aligner | deterministic | none | — |
| Verification gate | deterministic + text judge | `LLM_MODEL` | `LLM_NUM_CTX` |
| Vision cross-check | vision LLM | `VLM_MODEL` | `VLM_NUM_CTX` |
| UI | React | none | — |

Sequential stage execution, concurrency 1. The judge prompt contains only the attribute definition, the extracted value and the quote(s).

---

## 5. Verified corpus

**15 files = 14 PDFs + 1 `List of attributes.docx`.** Two duplicate PDFs (Dubuzz, Etisalat) → **12 unique PDFs, 232 pages**.

| Contract | Pages | Type | Notes |
|---|---:|---|---|
| Adwise Media – 160 Hindi dubbed movies | 21 | scanned | Hindi; dubbing |
| Alpha Pictures – Final | 24 | mixed | image-heavy digital |
| Dubuzz Event – REV_Executed | 22 | scanned | duplicate hash `0109d5…` |
| Etisalat – Final (compressed) | 32 | scanned | duplicate hash `f58a8b…` |
| Executed Contract – Parimala & Co | 23 | digital | clean text layer |
| First Addendum – Saina Play | 6 | mixed | amendment/precedence |
| FWD / FilmKaravan Master Sales | 12 | mixed | Docusign |
| Lionsgate x ZIPR License | 25 | mixed | 15 movies |
| Mediacorp – Housemates | 23 | digital | rich digital terms |
| RDC Media KOO KOO tv | 20 | mixed | YouTube deal |
| Syndication – Kable One x ZI-IPR | 19 | mixed | |
| Siddharth Broadcasting x ZIPR – Baal Shiv | 5 | mixed | deal-terms **table** |

Reports show file-level (15) and unique-document (12) metrics; duplicates are hashed and skipped, not re-labelled.

---

## 6. Architecture

```
Browser → SSH tunnel :8096 → FastAPI (API + built React SPA)   [new instance]
   │
   ├─ Jobs  ~/contractzee1308-data/jobs/<uuid>/  original, pages/*.webp, document.json, result.json
   ├─ SQLite  metadata, runs, reader_outputs, field_results, reviews, audit chain
   └─ Worker  inline / single-concurrency queue (Celery-compatible interface)
         ├─ PaddleOCR (CPU; en + Devanagari; cached models)
         ├─ Ollama VLM_MODEL  → R2, crop re-read, vision cross-check
         ├─ Ollama LLM_MODEL  → R3, verification judge
         └─ BM25 + lexicons + structure → retrieval (no embeddings, no reranker)
```

Pipeline: `ingest → triage → OCR → mismatch gate → document map → BM25 retrieval → R1/R2/R3 → table-aware aligner → verification gate → merge → UI`.

---

## 7. Retrieval without semantic search (explicit requirement)

- Text acquisition (PyMuPDF text layer + PaddleOCR) is independent of embeddings.
- Retrieval = **BM25 + field lexicons/synonyms + clause/definition/override/schedule structure**. No vector index, no embedding service, no reranker process.
- Per field: top 4–6 clauses + neighbours + defined terms + overrides; if retrieval is empty, a **fallback window** (first/last 3 pages + schedules) is still sent to the readers so that "not found" is a verified answer, not a retrieval failure.
- **Acceptance test:** a full 15-file run with `EMBEDDING_PROVIDER=none` and `RERANK_ENABLED=false` must produce values + evidence for every field; startup health asserts there is no embedding dependency.

---

## 8. Table-aware grounding (critical)

Real contracts in this corpus (e.g. Siddharth, Mediacorp) keep deal terms inside **table blocks**. The aligner must:

1. Build one evidence stream per page from **lines + table cells + table rows** in reading order, with a char-offset → word/line/cell box map.
2. Match quotes with `rapidfuzz.partial_ratio_alignment` on NFKC-normalized text; search the claimed page, neighbours, then all pages.
3. For table quotes, match against **flattened row text**, then return the union of that row's **cell boxes**.
4. **Derive per-cell boxes** by locating cell text in the page's word/line coordinates (some PDF cells share the whole-table bbox). Fall back to the row box if a cell cannot be resolved.
5. Split quotes at page breaks; trim first/last boxes by character offsets for sharper highlights.
6. Mark `located=false` and cap the field below green when no match reaches the threshold.
7. Unit tests: cell quote, multi-row quote, table across a page break, Hindi text, curly quotes, forged text layer.

---

## 9. Rules engine (R1) — deterministic, no LLM

- **Dates/durations:** `dateparser` strict + "X years/months from", effective/commencement/expiry/renewal patterns.
- **Territories:** ISO 3166 gazetteer (names, short names, aliases, demonyms) + region table (SAARC, ASEAN, EU, MENA, APAC, Worldwide); longest match; excluded-territory subset check.
- **Languages:** ISO 639 names/aliases; "all languages".
- **Fees:** currency symbols/codes, lakh/crore/separators, amounts, percentages, "within N days of"; table parser maps headers (`Tranche/Amount/%/Due/Instalment`) row-by-row; tranche sum vs total with 0.5% tolerance.
- **YouTube:** URL/handle/channel-ID grammar (`UC` + 22 chars), `youtu.be`, `/channel/`, `/@`, `/c/`, `/user/`; PDF link annotations + Annexure C pairing; never invent URLs.
- **Parties:** legal-name entities from the parties block; explicit Sub-Licensee rule (not the licensee unless labelled).
- **Amendments/overrides:** `notwithstanding`, `deleted`, `replaced`, `amended to read`, `in lieu of`, `supersedes`, `subject to` → override edges; effective value + evidence for base and overriding clause.
- **Abstention:** if no clear local match, return `found=false, abstained=true`; excluded from the agreement vote.

All lexicons, region/language tables and thresholds live in `config/` and are hashed into each run.

---

## 10. Verification gate

For each reader answer:

1. **Quote exists:** aligner score at/above threshold.
2. **Entailment:** the text-model judge checks that the quote entails the value; contradiction fails; weak support is amber.
3. **Business rules:** dates/durations, ISO territories, fee sums/percentages, YouTube URL grammar, excluded-territory subset.
4. **Agreement:** compare normalized values across R1/R2/R3 (sets for territories/languages, numeric equality for fees/dates, token-set similarity or mutual entailment for free text).

Statuses `green / amber / red / not_stated` exactly as v2 §4.9. No model sets status; deterministic code does. All reader outputs are persisted. Metrics include **false-green**, **silent error** and **correlated-wrong (R3 and judge both wrong)**.

---

## 11. Retention, audit and WORM posture

- **Kept long-term:** `original.pdf` (write-once), `document.json` (canonical), `result.json`, run/provenance records, audit chain, annotations.
- **Expired after 24 h:** `pages/*.webp`, `thumbs/*`, `tmp/`; re-render on demand from the original.
- Write-once permissions + SHA-256 + hash-chained audit now; MinIO object-lock adapter reserved. This removes the TTL-vs-audit conflict.

---

## 12. Repository layout

```
contractzee1308/
├─ PLAN.md
├─ .env.example
├─ docker-compose.yml            # optional adapters only (pg/minio/redis profiles)
├─ backend/
│  ├─ pyproject.toml
│  └─ app/
│     ├─ main.py  config.py  db.py  storage.py  audit.py  schemas.py  fields.py
│     ├─ pipeline/  triage.py ocr.py gate.py docmap.py retrieve.py align.py verify.py merge.py
│     ├─ readers/   rules.py vlm.py prompts.py
│     ├─ workers/   queue.py tasks.py
│     └─ tests/     unit, integration, table-grounding, adversarial
│  └─ eval/         golden/ run_eval.py
├─ frontend/        Vite React TS: Upload, Progress(SSE), AttributePanel, PdfPane
├─ config/          attributes.yaml regions.yaml languages.yaml calibration.json
├─ ops/             systemd units, tunnel.ps1
└─ docs/            ADRs, annotation guide, runbook
```

---

## 13. Phases and exit criteria

| Phase | Work | Exit criterion |
|---|---|---|
| **P0 Scaffold** | New repo, `.env.example`, settings, logging, health, isolated port/dir, systemd, tunnel script | `:8096` healthy; old `:8095` still healthy; model-name test + context/schema smoke pass |
| **P1 Ingest + triage** | SHA-256 dedupe, magic/MIME/size checks, 300 DPI WebP + thumbs, native/scanned/mixed, hidden-text scan | All 12 unique PDFs ingest; duplicates detected |
| **P2 OCR + canonical + gate** | PaddleOCR `en`/`hi`, PP-StructureV3 tables, normalized boxes, text-layer vs OCR mismatch gate | Canonical JSON for all; Hindi pages OCR'd; forged PDF blocked |
| **P3 Map + retrieval** | Clause tree, definitions, overrides, schedules; BM25 + lexical scoring; per-field top clauses + neighbours; fallback window | Retrieval recall measured; tables/schedules retrieved |
| **P4 Readers + aligner + gate** | R1 rules, R2 `VLM_MODEL`, R3 `LLM_MODEL`, verification with the same `LLM_MODEL`, table-aware aligner, merge | Every FOUND value has located evidence; table fields green |
| **P5 Frontend** | Upload, SSE progress, 14 fixed-order cards, status dots, page chips, PDF pane with percentage highlights, click-to-source + reverse select, zoom, keyboard, **accept/edit, export JSON/CSV, delete** | Click each attribute → correct page/box highlighted; E2E matches scope |
| **P6 Evaluation** | Blind + verified labels, run all 15/12, per-field report | Metrics report committed; blind false-green measured |
| **P7 Hardening** | Adversarial variants, logs-without-text test, retention/re-render, runbook, Playwright e2e | `make check`, `make eval`, `make e2e` green |

Deferred: signing, maker-checker, escalation, HSM/YubiKey.

---

## 14. Evaluation and annotation (all 15 contracts)

- **Dedupe:** 15 files → 12 unique; duplicates reported but not re-labelled.
- **Blind sample:** **25% of contracts (3 of 12)** labelled **blind** with drafts hidden, to measure an unbiased false-green rate.
- **Remaining contracts:** auto-draft from R1 + readers → mandatory human verification of every field's value and evidence box → freeze `eval/datasets/annotations/<sha256>.json`.
- **Double annotation:** 20% of fields.
- **Metrics per attribute:** value precision/recall/exact-match (type-aware), status accuracy, evidence IoU ≥ 0.5, located rate, **false-green rate**, **silent error rate**, **correlated-wrong**, agreement, latency. Reports contain no contract text. Blind-subset metrics reported separately; labels remain *silver* until human sign-off.

---

## 15. Deployment and access (isolation guaranteed)

- Working tree deployed to **`~/contractzee1308`**; data in **`~/contractzee1308-data`**; API on **`:8096`**.
- Systemd user units `contractzee-api`, `contractzee-worker`; no state shared with `contract-ocr-*`.
- Windows access: `ssh -N -L 8096:127.0.0.1:8096 nilesh@vaultstackai` → `http://localhost:8096`.
- Local-dev alternative: also forward `-L 11434:127.0.0.1:11434` so a Windows-run backend reaches vaultstack Ollama.
- Runtime offline: local Ollama, cached Paddle models (Devanagari pack fetched during setup), bundled PDF.js worker/fonts, no CDN.
- Disk guard + two-tier retention; 300 DPI WebP pages; no NVML health checks.

---

## 16. Testing

- **P0:** literal-model grep test; startup context check; structured-output smoke call per model; health endpoints.
- **Unit:** table/row/page-break/Hindi grounding, validators (ISO territories, fee sums, URL grammar), doc map/overrides, bbox math, retention/re-render.
- **Integration:** full pipeline on 3 fixtures with live Ollama/Paddle; recorded fixtures for CI.
- **Adversarial:** rotated/skewed/downscaled, stamped text, two-column, cross-page tables, prompt injection, forged text layer, corrupt/encrypted PDFs.
- **E2E (Playwright):** upload → 14 cards → click → highlight visible → accept/edit → export → delete.
- **Quality gate:** ruff + mypy --strict + pytest (domain coverage ≥ 85%) + eslint + tsc + vitest.

---

## 17. Key risks

| Risk | Mitigation |
|---|---|
| Ollama default context truncates images/prompts | explicit `NUM_CTX` + startup smoke |
| Same model judges its own output | narrow judge prompt; R1 + VLM cross-check; correlated-wrong metric |
| 6 GB vision + 9 GB text + KV exceeds VRAM | measure 3 pages at 20k; `MAX_LOADED_MODELS`; sequential fallback |
| Table cell bboxes inaccurate in source PDF | derive boxes from words/lines; row-box fallback; test Siddharth/Mediacorp |
| Hindi/Devanagari OCR errors | `devanagari_PP-OCRv5_mobile_rec`, 300 DPI, VLM crop re-read, confidence-capped amber |
| BM25-only retrieval misses paraphrases | lexicons, synonyms, defined terms, schedule/fallback windows; reranker deferred |
| AI-drafted labels anchor reviewers | blind 25% sample; human verification; blind metrics |
| 93% disk full | two-tier retention; re-render on demand; disk guard |

---

## 18. Immediate execution order

1. Write this revised `PLAN.md` and `.env.example`.
2. Scaffold repo + settings + model-name test + Ollama context/schema smoke tests.
3. Deploy the isolated skeleton to `~/contractzee1308` on `:8096`; confirm `~/contract-ocr` is unaffected.
4. Ingest and triage all 12 unique contracts; verify dedupe and page classification.
5. Implement table-aware canonicalisation + aligner; prove evidence on the Siddharth deal-terms table.
6. Add R1, then R2/R3 with the single shared text model.
7. Build the review UI with click-to-source; run the full 15-file evaluation and publish the metrics report.
