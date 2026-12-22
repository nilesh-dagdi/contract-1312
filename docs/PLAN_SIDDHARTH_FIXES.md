# Plan: Siddharth fixes (Phase 1) + v3 Hybrid Extraction (Phase 2)

**Status:** Phase 1 done and deployed. Phase 2 (v3 hybrid) code + unit tests complete locally (91 passing); remote deploy, model A/B and evaluation pending.
**Document under test:** `e0d472782f354fb5` (Siddharth Broadcasting, 5 pages, native PDF)
**Related reference doc:** `331d47e53991480b` (Alpha Pictures, 24 pages) - must not regress
**Phase 1:** Fix 7 extraction fields for `e0d472782f354fb5` on the current Qwen models (sections 1-7)
**Phase 2:** v3 hybrid architecture (`C:\Users\niles\Downloads\contract_plan_v3_hybrid.md`), starting only after Phase 1 acceptance (sections 8+)
**Locked sequencing:** Phase 1 on Qwen first; Phase 2 then switches `LLM_MODEL` to `gpt-oss:20b` immediately (not A/B-gated), retaining `qwen2.5:14b` as `LLM_FALLBACK_MODEL`
**Mode:** Build (execution starts only after sign-off on this file)

---

## 1. Objective

Correct attribute extraction for the newly uploaded contract so these 7 fields are accurate, grounded in evidence, and not flagged `needs_review` for the wrong reason:

| # | Field | Current state | Root cause (diagnosed) |
|---|---|---|---|
| 1 | `term` | Wrong: raw table cell, confidence 0.85 | Rule returns the raw `License Term and Licensed Runs` cell only; misses start date, execution date, Annexure-B end-date absence, runs/platforms |
| 2 | `holdback` | `not_found` | No composer for the daypart/competing-channel clause on page 3 |
| 3 | `specific_restrictions` | Truncated: `"The Licensee shall not assign, transfer, or sub"` | Cross-page continuation not joined; paragraph split mid-sentence |
| 4 | `kind_of_licensed_rights` | Giant definition cell | Rule returns the full rights-definition cell instead of a concise composed summary |
| 5 | `permitted_languages` | `needs_review` | Conflict: R3 candidate `[Hindi Language, Odiya Language]` vs rule `Odiya Language` |
| 6 | `license_fees_payment_tranches` | `needs_review` | `rule_conflict` between Payment Terms and License Fee amount sets |
| 7 | `excluded_rights` | `not_found` | Umbrella regex misses `"All rights in and to the Licensed Content, not expressly granted..."` |

**Model policy in Phase 1 is unchanged:** exactly two LLMs (vision `VLM_MODEL`, text `LLM_MODEL`), names read from env only; retrieval stays BM25 + lexicons + docmap. Phase 2 keeps the env-only rule and the one-text/one-vision split, but changes the default text model to `gpt-oss:20b` per the approved v3 plan (section 8).

---

## 2. Canonical facts for `e0d472782f354fb5`

### Page 1, table `p1t1` (14 rows x 3 cols)
- R0: `['Dates','Execution Date','Effective Date']`
- R1: `['','9th October,2026','9th October,2026']`
- `Content Type | Cinematographic series`
- `Licensed Platform | Original Run: Siddharth TV  Natural Repeat: Sidharth Utsav`
- `Licensed Rights and its Definition | (i) ... non-exclusive Satellite Pay TV Rights ...`
- `Territory | India only`
- `Exclusive/Non-Exclusive | ???Non-Exclusive ...`
- No. of Content: `Licensed Content(s) shall mean 01 (one) cinematographic series comprising of 215 (Two Hundred and Fifteen) episodes of 30 (thirty) minutes each.`

### Page 2
- `License Term and Licensed Runs | (i) The Term ... 1.5 (one and half) years starting from the Start Date ... Annexure - B ... (ii) The Licensee may exploit ... single run along with 02 (two) natural repeats`
- `Start Date of Licensed Content(s) | On signing of the Agreement`
- `Licensed Language(s) | Odiya Language`
- `Title of the Licensed Content | Baal Shiv`
- `Live Date | ... 15 (fifteen) days prior ...`
- `Delivery of the series ...` row with 50% / 7 days / tranche wording
- `Other Terms` row ends `...or sub-` (continues on page 3)

### Page 3, malformed 1x2 table `p3t1` (`p3t1r1`)
- Continues: `license the Licensed Content ... without prior written consent of the Licensor. The Licensee shall not dub, translate, or subtitle ...`
- Daypart clause: `Notwithstanding anything contained elsewhere ... it shall not license, authorize or permit the telecast ... in the Licensed Language (Odia) on any other competing Odia-language satellite television channel within the Territory during the time bands of 7:00 PM to 8:00 PM (IST) (Original Run) and 11 AM to 12 PM (IST) (Natural Repeat 1) and 1 PM to 2 PM (IST)(Natural Repeat 2)...`
- Reservation: `All rights in and to the Licensed Content, not expressly granted under this Agreement, shall at all times remain vested in and be retained by the Licensor.`

### Page 5
- `ANNEXURE - B` / `LIST OF LICENSED CONTENT`
- Row: `Baal Shiv | 215 episodes | 30 minutes per episode`
- No end date listed.

---

## 3. Target values (acceptance criteria)

### 3.1 `term`
```
1.5 years (18 months) starting from the Start Date (on signing of the Agreement; Execution/Effective Date: October 9, 2026) and ending on the date specified in Annexure - B (Annexure - B in the extract does not list an end date) or until earlier termination. Runs allowed: 1 single run + 2 natural repeats (Original Run: Siddharth TV; Repeat: Sidharth Utsav).
```

### 3.2 `holdback`
```
Time-band / competing-channel protection (daypart holdback): During the Term, the Licensor shall not license/authorize/permit telecast in Odia on any competing Odia-language satellite TV channel in India during: 7:00 PM - 8:00 PM (IST) (Original Run); 11:00 AM - 12:00 PM (IST) (Natural Repeat 1); 1:00 PM - 2:00 PM (IST) (Natural Repeat 2).
```

### 3.3 `specific_restrictions` (4 items, joined with `"; "`)
```
No assignment, transfer, or sub-licensing without prior written consent of the Licensor; No dubbing, translating, or subtitling into any other language except as expressly permitted; Licensee must confirm the Live Date in writing at least 15 days prior to going live, and confirm Start/End Dates prior to exploitation; Delivery is staged: 50% of episodes within 7 days of Tranche 1 receipt; 50% within 7 days of Tranche 2 receipt
```

### 3.4 `kind_of_licensed_rights`
```
Non-exclusive Satellite Pay TV Rights for 1 cinematographic series (Baal Shiv, 215 episodes of 30 minutes each).
```

### 3.5 `permitted_languages`
- Prefer the explicit `Licensed Language(s)` row: `Odiya Language`.
- Do not merge the R3 `[Hindi Language, Odiya Language]` candidate; treat it as a lower-priority conflict resolved by the explicit language row.

### 3.6 `license_fees_payment_tranches`
- Compose from the `Delivery of the series` / Payment rows:
  - `50% of episodes within 7 days of Tranche 1 receipt`
  - `50% within 7 days of Tranche 2 receipt`
- Exact license-fee amounts are finalized during implementation by reading the canonical Payment Terms / License Fee rows; the composed value must not trigger `rule_conflict`.

### 3.7 `excluded_rights`
- Must capture the reservation/umbrella sentence:
  - `All rights in and to the Licensed Content, not expressly granted under this Agreement, shall at all times remain vested in and be retained by the Licensor.`
- Keep existing Alpha Pictures behavior intact (regression: `excluded_rights` present, confidence ~0.849, 8 evidence boxes).

---

## 4. Implementation plan

### Step 0 - Git cleanup and first push (do this before code changes)

Remote `origin` = `https://github.com/nilesh-dagdi/contract-1312.git` is **empty (0 refs)**. Local `main` has 2 commits containing 2,571 files, of which 2,465 are `frontend/node_modules`, plus `frontend/dist`, `backend/.env`, `backend/data/*` (SQLite DB + 7.9 MB PDF), 28 `__pycache__` files, and `cz-deploy.tgz`.

1. Create `.gitignore`:
   ```
   # Python
   __pycache__/
   *.py[cod]
   .pytest_cache/
   .venv/
   venv/

   # Env / secrets
   .env
   backend/.env

   # Data and generated artifacts
   backend/data/
   *.db
   *.sqlite*
   *.pdf
   cz-deploy.tgz

   # Node / build output
   frontend/node_modules/
   frontend/dist/
   node_modules/

   # OS / editor
   .DS_Store
   Thumbs.db
   ```
2. Rewrite to a single clean initial commit (safe because remote has no refs):
   - `git switch --orphan clean-main`
   - `git add .`
   - `git commit -m "Initial commit: Contractzee 1308"`
   - `git branch -M clean-main main`
3. Push: `git push -u origin main`
4. Verify:
   - ~68 tracked source files (no `node_modules`, `.env`, `backend/data`, PDF, tgz)
   - `git ls-remote origin` shows `refs/heads/main`
   - working tree clean; ignored files still exist on disk

**Do not proceed to Step 1 until Step 0 verification passes.**

### Step 1 - `backend/app/rules.py`: shared helpers

Add small deterministic helpers (names illustrative; keep style consistent with existing module):

- `_pretty_date(text)`: `9th October,2026` -> `October 9, 2026`.
- `_fmt_time(text)`: `7:00 PM` -> `7:00 PM`; normalize `11 AM` -> `11:00 AM`; keep `(IST)` labels.
- `_parse_count(text)`: `01 (one)` -> `1`; `215 (Two Hundred and Fifteen)` -> `215`.
- `_row_lookup(table, label_patterns)`: case/space-insensitive row lookup over `p1t1` / page-2 rows.
- `_page_continuation(table, start_row)`: join malformed `p3t1r1` text after `...or sub-` and across page break.

Constraints: no new dependencies; no hardcoded model names; no changes to unrelated composers.

### Step 2 - `backend/app/rules.py`: composers (all 7 fields)

1. `_term_compose(doc)`:
   - Source `License Term and Licensed Runs` row -> `1.5 (one and half) years`.
   - Convert to `1.5 years (18 months)`.
   - Start date from `Start Date of Licensed Content(s)` -> `on signing of the Agreement`.
   - Execution/Effective dates from `p1t1` R1 -> `October 9, 2026`.
   - Annexure-B: detect `ANNEXURE - B` / `LIST OF LICENSED CONTENT`; confirm no end date; append `(Annexure - B in the extract does not list an end date)`.
   - Runs: `1 single run + 2 natural repeats`; platforms from `Licensed Platform` -> `Siddharth TV` / `Sidharth Utsav`.
   - Produce exact target string in 3.1.
   - Return `Candidate(source="rule", value=..., quotes=[...], confidence=...)` with quotes covering term row, start-date row, execution row, Annexure-B page.

2. `_holdback_block(doc)`:
   - Locate daypart clause on page 3 (keywords: `time bands`, `competing`, `Odia-language`, `Original Run`, `Natural Repeat`).
   - Extract 3 bands; normalize times via `_fmt_time`.
   - Compose exact target string in 3.2.
   - Evidence quotes: daypart clause segment(s).

3. `_restrictions_block(doc)`:
   - Item 1: `assign, transfer, or sub-` + continuation `licensing without prior written consent of the Licensor` -> `No assignment, transfer, or sub-licensing without prior written consent of the Licensor`.
   - Item 2: `dub, translate, or subtitle` -> `No dubbing, translating, or subtitling into any other language except as expressly permitted`.
   - Item 3: Live Date clause (`15 (fifteen) days prior`) + Start/End confirmation -> exact wording.
   - Item 4: Delivery staged clause -> `Delivery is staged: 50% of episodes within 7 days of Tranche 1 receipt; 50% within 7 days of Tranche 2 receipt`.
   - Join with `"; "` (confirmed by user).
   - Evidence quotes for each item.

4. `_kind_compose(doc)`:
   - Rights type from `Licensed Rights and its Definition` -> `Non-exclusive Satellite Pay TV Rights`.
   - Count/title from `No. of Content` + `Title of the Licensed Content` + Annexure-B row -> `1 cinematographic series (Baal Shiv, 215 episodes of 30 minutes each)`.
   - Produce exact target string in 3.4.

5. `permitted_languages` fix:
   - Prioritize explicit `Licensed Language(s)` row (`Odiya Language`) over R3 multi-language candidate.
   - Suppress the conflict rather than merging `Hindi Language`.

6. `license_fees_payment_tranches` fix:
   - Compose tranche schedule from Delivery/Payment rows (3.6).
   - Resolve Payment Terms vs License Fee amount `rule_conflict` by preferring the grounded composed tranche schedule; keep amounts only if explicitly in the fee row.

7. `_excluded_rights_block` extension:
   - Extend umbrella regex to match `All rights in and to the Licensed Content, not expressly granted under this Agreement...`.
   - Preserve existing reservation/carve-out composition and Alpha Pictures output.

### Step 3 - `backend/app/verify.py`

- `_is_composed(candidate)` / `_composed_supported(result)`: recognize composer output as grounded when quotes align to canonical text.
- Suppress `rule_conflict` when a grounded composed primary exists (fields 6 and 5).
- `_shape_ok`: allow multi-item `specific_restrictions` (`"; "`-joined) and sentence-style `holdback`/`term`.
- Skip `_fragment_evidence` for composed values so evidence stays as full-clause boxes.
- Strong-absent exemption for `holdback` / `excluded_rights` when composer found grounded text.
- Do not weaken thresholds for non-composed fields; Alpha Pictures must not regress.

### Step 4 - Tests

Add regression tests (prefer `backend/tests/test_verification_fixes.py`, or a new `test_siddharth_composers.py`):

- `term` exact string + evidence covers term/start/execution/Annexure-B.
- `holdback` exact string + 3 time bands.
- `specific_restrictions` 4 items joined with `"; "` (no truncation at `sub`).
- `kind_of_licensed_rights` exact string.
- `permitted_languages` = `Odiya Language`, no `Hindi` merge.
- `license_fees_payment_tranches` composed, no `rule_conflict`.
- `excluded_rights` captures reservation sentence.
- Regression: Alpha Pictures `excluded_rights` still present/confident.

Run: `python -m pytest backend/tests -q` (confirm exact command from repo before running).

### Step 5 - Deploy and verify on remote

1. Build bundle excluding caches/artifacts:
   - Exclude `__pycache__`, `.pytest_cache`, `*.pyc`, `backend/data`, `frontend/node_modules`, `frontend/dist`, `.env`, `*.pdf`.
2. `scp` bundle to `vaultstackai:/tmp/`.
3. On remote: extract to `~/contractzee1308`, restart `contractzee1308.service`.
4. `POST http://127.0.0.1:8096/api/documents/e0d472782f354fb5/retry`.
5. Verify all 7 values + statuses + evidence via API/result endpoint.
6. Regression check `331d47e53991480b` (`excluded_rights` still present, confidence ~0.849, 8 evidence boxes).
7. Refresh local `cz-deploy.tgz` and update `PROJECT_WORKING.txt`.
8. Commit implementation changes and push to `origin main`.

---

## 5. Acceptance checklist

- [x] Git: remote `main` has one clean commit, ~68 source files, no `node_modules`/`.env`/data/PDF/tgz (initial push `023fd47`; Phase 1 follow-up commit covers code/tests/plan).
- [x] `term` equals 3.1, status `present`, evidence covers term/start/execution/Annexure-B.
- [x] `holdback` equals 3.2, status `present`, evidence covers daypart clause.
- [x] `specific_restrictions` equals 3.3 (4 items, `"; "`), status `present`.
- [x] `kind_of_licensed_rights` equals 3.4, status `present`.
- [x] `permitted_languages` = `Odiya Language`, not `needs_review` from `[Hindi, Odiya]`.
- [x] `license_fees_payment_tranches` composed, no `rule_conflict`.
- [x] `excluded_rights` captures reservation sentence, status `present`.
- [x] Alpha Pictures `excluded_rights` unchanged (present, ~0.849, 8 boxes).
- [x] Local test suite passes (51 passed); remote retry job `3b3cbc334f9e4863` verified 7/7 targets.
- [x] `cz-deploy.tgz` refreshed; `PROJECT_WORKING.txt` updated; implementation committed and pushed.

---

## 6. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Composer overfits to this one document | Build helpers from row labels/keywords, not fixed page indices; keep Alpha Pictures regression test |
| `rule_conflict` suppression hides real conflicts | Suppress only when composed primary is grounded in canonical quotes; add unit test for a genuine conflict |
| Evidence boxes drift after composition | Skip `_fragment_evidence` for composed fields; assert quote-to-bbox coverage in tests |
| Git history rewrite mistakes | Remote is empty; verify with `git ls-remote` and `git status` before and after push; ignored files remain on disk |
| Deployment clobbers remote data | Bundle excludes `backend/data`; data dir is `~/contractzee1308-data`; service restart only |

## 7. Rollback

- Git: remote was empty before push; if needed, delete/recreate `main` and re-push from local backup (artifacts remain on disk, untouched).
- Code: keep the pre-change bundle; redeploy previous `cz-deploy.tgz`, restart service, retry document.
- Data: retry is idempotent; canonical/original files are not modified by extraction changes.

---
---

# Phase 2 - v3 Hybrid Extraction

**Source plan:** `C:\Users\niles\Downloads\contract_plan_v3_hybrid.md` (Coverage-First, Retrieval-Assisted, Reasoning Text Model)
**Status:** Planned; implementation starts only after the Phase 1 acceptance checklist (section 5) passes.
**Scope:** Replace the current page-level, single-read extraction flow with the v3 hybrid: Pass F (full coverage) + Pass T (clause-level targeted), R1 rules, agreement/reconcile, typed values, keyword audit, and vision verification. Ingestion, docmap, prompts, config and evaluation are included because every reader depends on them.

### Decisions locked for Phase 2

| Decision | Value |
|---|---|
| Text model | `LLM_MODEL=gpt-oss:20b` immediately at Phase 2 start; no A/B gate before default |
| Fallback | `LLM_FALLBACK_MODEL=qwen2.5:14b` (retry target and A/B baseline) |
| Hindi routing | `LLM_MODEL_HI=qwen2.5:14b` initially (gpt-oss is weaker on Indic text); revisit after Hindi evaluation |
| Model policy | Still exactly one text LLM + one vision LLM; all names env-only; no literal model IDs in `backend/app` |
| Retrieval | BM25 stays, but as Pass T (second reader/prioritiser), never as a gatekeeper for Pass F |
| Dense retrieval / rerank | Off (`EMBEDDING_PROVIDER=none`, `RERANK_ENABLED=false`) |
| Rollout | Every step behind env flags and deployable independently; Phase 1 behavior reproducible by env revert |

### Verified prerequisites (read-only checks)

- `gpt-oss:20b` is already installed on `vaultstackai` (13 GB); `qwen2.5:14b` (9.0 GB) and `qwen2.5vl:7b` (6.0 GB) are present.
- GPU: NVIDIA GeForce RTX 5090 Laptop, 24,463 MiB total, 5,647 MiB in use at check time.
- Current env: `LLM_MODEL=qwen2.5:14b`, `LLM_NUM_CTX=16384`, `LLM_FALLBACK_MODEL=qwen2.5:14b`, `OLLAMA_MAX_LOADED_MODELS=2`, `OLLAMA_NUM_PARALLEL=1`, `RETRIEVAL_MODE=bm25`, `RERANK_ENABLED=false`, `JUDGE_ENABLED=true`, `VISION_CROSSCHECK_ENABLED=true`.
- Current code gaps: `retrieve.py` ranks pages; `readers.py` performs one text read plus `judge_field`; `docmap.py` has a minimal clause model. There is no Pass F/T, windowing, reconcile, typed-value comparison, cross-reference follow, keyword audit, or agreement matrix.

---

## 8. Model and configuration switch

### 8.1 Environment variables

Add to `backend/.env` and `backend/.env.example` (names env-only; `.env.example` holds the defaults):

| Variable | Phase 2 default | Purpose |
|---|---|---|
| `LLM_MODEL` | `gpt-oss:20b` | Text reader, reconcile, judge |
| `LLM_FALLBACK_MODEL` | `qwen2.5:14b` | Retry target and A/B baseline |
| `LLM_MODEL_HI` | `qwen2.5:14b` | Hindi document routing until gpt-oss Hindi eval passes |
| `VLM_MODEL` | `qwen2.5vl:7b` | Vision verification and OCR repair |
| `LLM_NUM_CTX` | `40960` | Must hold input + reasoning + output |
| `LLM_NUM_PREDICT` | `6000` | Includes reasoning tokens |
| `LLM_THINK_LEVEL` | `medium` | Default effort (`low`/`medium`/`high`) |
| `LLM_TEMPERATURE` | low, tested | Run-to-run stability |
| `LLM_SEED` | fixed value | Reproducibility |
| `SINGLE_PASS_MAX_TOKENS` | `24000` | Whole-contract single pass below this |
| `WINDOW_TOKENS` | `8000` | Window size for long contracts (test 6k/8k/12k) |
| `WINDOW_OVERLAP_BLOCKS` | `2` | Blocks carried across window edges |
| `SECOND_WINDOW_PASS` | `true` | Shifted windows for long contracts |
| `TARGETED_PASS_ENABLED` | `true` | Pass T |
| `TARGETED_TOP_CLAUSES` | `6` | Clauses before expansion |
| `TARGETED_MAX_TOKENS` | `6000` | Excerpt cap per call |
| `FOCUS_HINTS_ENABLED` | `false` | Off until A/B tested |
| `RECONCILE_ENABLED` | `true` | Effective-value call on conflicts |
| `KEYWORD_AUDIT_ENABLED` | `true` | Amber flag on suspicious not_found |
| `VISION_VERIFY_ENABLED` | `true` | Evidence-crop verification |
| `FULL_VISION_PASS` | `false` | Independent vision read for poor scans |
| `EMBEDDING_PROVIDER` | `none` | Dense retrieval stays off |
| `RERANK_ENABLED` | `false` | Off |

Budget rule: `LLM_NUM_CTX` must cover input + reasoning + answer (about 24k input + 3k prompt + 6k output = ~34k-40k). With a 13 GB text model and a 6 GB vision model on a 24 GB GPU, run them sequentially (`keep_alive`, `OLLAMA_MAX_LOADED_MODELS=1` or verified concurrency) and confirm no OOM before enabling both.

### 8.2 Code changes

- `backend/app/config.py`: add the settings above; validate `num_ctx`/`num_predict`; add `model_for(doc_languages)` (routes Hindi to `llm_model_hi`); add per-group think levels; add `keep_alive` and `seed`.
- `backend/app/llm.py`: send `think`, `format` (schema), `keep_alive`, `options.num_ctx`, `options.num_predict`, `options.temperature`, `options.seed`. If a response has an empty answer and a non-empty reasoning trace, retry once with a larger `num_predict` and log it. Keep the parse-and-repair fallback for constrained JSON.
- `backend/app/readers.py`: drop the `reasoning` field from the schema; keep `notes` capped at 200 characters; do not gate on self-reported confidence.
- `PLAN.md`: replace the "gpt-oss deliberately not used" note with the approved Phase 2 policy (default gpt-oss, Qwen fallback, env-only names, one text + one vision model). Keep `backend/tests/test_no_model_literals.py` passing.
- `docs/RUNBOOK.md`, `PROJECT_WORKING.txt`, `.env.example`: document the new variables, memory budget and sequential residency.

---

## 9. Ingestion fixes (required: every reader depends on this text)

Files: `backend/app/ingest.py`, `backend/app/ocr.py`, `backend/app/layout.py`.

1. **Per-page OCR trigger** from image coverage versus text coverage, not `native_chars < 40`; a scanned page with a native footer or e-signature stamp must still be OCR'd.
2. **Reading order** from layout blocks, not `(y, x)` sorting; handle two columns and label/value layouts.
3. **Borderless tables:** run layout-based table detection on native pages too, not only scanned pages.
4. **OCR table cells:** derive boxes from word positions, not a regular grid.
5. **Per-line OCR confidence** stored; low-confidence regions marked for VLM repair.
6. **Hindi:** keep the Devanagari recognition retry and record the document language set for model routing.

Acceptance: re-run the existing evaluation after these fixes and record the baseline move before adding readers.

---

## 10. Document map

Files: `backend/app/docmap.py` (extend), `backend/app/models.py` (clause/definition/override models).

- **Clause tree** from numbering (`1.`, `1.1`, `(a)`, `Additional Term 5`, `Schedule 1`) and headings. Each node: id, heading, page, boxes, text, kind (`clause|table|schedule|definition|preamble`).
- **Remove the 300-clause cap** if it truncates long contracts; cap only pathological inputs and log it.
- **Definitions:** every `"Term" means ...` stored in full (no truncation).
- **Overrides:** sentences with `notwithstanding`, `supersedes`, `deleted`, `replaced by`, `amended to read`, `in lieu of`, `subject to`, linked to their clause and, where parsable, the target clause.
- **Cross-references:** parse `clause 5.2`, `Schedule 1`, `Annexure B`, `Additional Term 5` into target ids.
- **Family linker:** link a master agreement with addenda and side letters; later documents win on conflict (for example the Saina Play First Addendum).

---

## 11. Pass F - full coverage (never filtered)

New module: `backend/app/fullpass.py` (or a clearly separated section of `readers.py`).

- **Single pass** when the whole contract is at most `SINGLE_PASS_MAX_TOKENS`: one window equals the whole document; no header needed.
- **Windowed** otherwise:
  - Atomic blocks from the clause tree; never split a table (grow up to 1.5x, or split by rows and repeat the header row).
  - Pack to `WINDOW_TOKENS`, carry `WINDOW_OVERLAP_BLOCKS` blocks into the next window.
  - Second pass B with boundaries shifted by half a window when `SECOND_WINDOW_PASS`.
  - Every window gets a **global header** (~2,500 tokens): parties and date, outline with pages, override sentences, schedule index, and **full definitions** (not truncated) for terms occurring in the window, found by exact string match.
- **Every group runs on every window.** Do not skip a group because its keywords are absent; that is retrieval in disguise.
- Five groups per call: (1) term/territory/excluded territory; (2) languages/dubbing/subtitling; (3) fees/tranches; (4) rights/exclusivity/holdback/restrictions/excluded rights; (5) sub-licensee/YouTube.
- Optional `FOCUS_HINTS_ENABLED`: one line naming the highest-ranked clause ids for the group, with the instruction to read everything anyway; A/B test for bias.

Outputs are candidates with quotes, page and clause markers, and role (`value|override|unclear`).

---

## 12. Pass T - targeted, clause-level retrieval (second reader)

New module: `backend/app/targeted.py`; reuse `tokenize` from `retrieve.py`.

```python
from rank_bm25 import BM25Okapi

def rank_clauses(clauses, field, k):
    bm = BM25Okapi([tok(c.heading + " " + c.text) for c in clauses])
    q = tok(f"{field.label} {field.description} {' '.join(field.keywords)}")
    bm_s = normalize(bm.get_scores(q))
    lex_s = normalize([sum(kw in c.text.lower() for kw in field.keywords) for c in clauses])
    struct = [0.4 if c.kind in ("table", "schedule", "definition") else 0.0 for c in clauses]
    score = [b + 0.5 * l + s for b, l, s in zip(bm_s, lex_s, struct)]
    return sorted(range(len(clauses)), key=lambda i: -score[i])[:k]

def expand(clauses, picked, docmap):
    out = set(picked)
    for i in picked:
        out.update({i - 1, i + 1})
        out.update(docmap.clauses_overriding_or_overridden_by(clauses[i]))
        out.update(docmap.definitions_used_in(clauses[i]))
        out.update(docmap.crossref_targets(clauses[i]))
    return [clauses[i] for i in sorted(j for j in out if 0 <= j < len(clauses))]
```

- Build excerpts with the same `[[p4 | c3.2]]` markers, capped at `TARGETED_MAX_TOKENS`; if over budget, drop lowest-ranked expansions first, never the top-ranked clauses.
- One call per field group, focused prompt (section 16), different attribute order from Pass F.
- Pass T receives the full text of every defined term it uses.
- Keep the current page-level retrieval behind a flag for one release as the control.

---

## 13. Cross-reference follow

- If a value or quote references `Schedule 1`, `clause 9`, and so on, resolve the target by ID.
- If the target was not in the current input, run a short follow-up call with only that block; maximum 2 hops; log the chain.
- Unresolved targets become `unclear` with the target listed, never an invented value.

---

## 14. Agreement, reconcile, and status

File: `backend/app/verify.py` (extend), `backend/app/models.py` (typed values).

### 14.1 Agreement matrix (per attribute)

| F | T | R1 | Outcome |
|---|---|---|---|
| value | same value | same or abstain | Strong agreement |
| value | not found | any | Flag F-only; verify F's quote lies inside its input; reconcile with both outputs |
| not found | value | any | Flag T-only; the long pass overlooked it; reconcile; locate the targeted quote |
| value A | value B | any | Conflict; reconcile |
| not found | not found | none | Not found, then keyword audit |
| any | any | table-anchored rule disagrees | Conflict; reconcile |

Compare values in **typed normalized form** (sets of ISO territories/languages, amounts as numbers, durations in months, exclusive vs non-exclusive), not free-text similarity.

### 14.2 Reconcile (small, quote-only call)

- Input is only candidate quotes with page, clause and role; return effective value, supporting quote ids, reason, or `unclear`.
- The model never sees the whole document, so it cannot invent evidence.
- Later or more specific clauses and later documents win; ties are never resolved silently.

### 14.3 Status (deterministic; models never set status)

| Condition | Status |
|---|---|
| Quote located, value supported by quote, at least two independent reads agree (F, T, R1, vision verify), no unresolved conflict | Green |
| Located and supported but one read only, partial overlap, or resolved only by reconcile | Amber |
| Quote not located, unsupported value, or unresolved conflict | Red |
| All reads not found and keyword audit finds nothing | Not stated |
| All reads not found but keyword audit finds related terms | Amber: "related text on pages X, Y, no value extracted" |

- A quote must be found inside the text the read produced it from; a quote matching only elsewhere is `out_of_window` and capped at amber.
- LLM self-reported confidence is logged, never used for gating.
- Calibrate thresholds on the held-out set, not on contracts used to write rules.

---

## 15. Vision model role

Files: `backend/app/readers.py` (`read_vision`), `backend/app/render.py`.

1. **Evidence verification (default):** after the aligner locates evidence, crop at 200-300 DPI and ask the VLM to transcribe it and state whether it supports the value. Catches OCR errors in amounts, dates and URLs.
2. **OCR repair:** low-confidence regions are transcribed from crops and replace OCR text before any reading pass.
3. **Optional full vision pass** (`FULL_VISION_PASS`): for poor scans, read all pages in groups of two at full resolution as an independent reader.

---

## 16. Prompts and per-field configuration

- New `config/attributes.yaml`: per-field `keywords`, synonyms, `not_found_note`, and typed value schema for all 14 fields (term, territory, excluded territory, languages, dubbing, subtitling, fees/tranches, exclusivity, holdback, excluded rights, restrictions, kind of rights, sub-licensee, YouTube).
- Pass F system prompt: read the given part only; header is context, not evidence; deferrals return `unclear` with `references`; overrides get `role=override`; mid-sentence fragments return `unclear`; quotes copied character for character.
- Pass T prompt: focused wording that concludes "not stated in these clauses", never "not stated in the contract"; check definitions and overrides first; quote with `[[pN | cX]]`.
- Drop the `reasoning` schema field; keep `notes` (max 200 characters) for reviewers; never treat model reasoning as evidence.
- Suggested think effort: `high` for term/territory and fees, `medium` for rights/restrictions, `low` for languages/party/YouTube; tune on the held-out set.

---

## 17. Evaluation (decides whether each v3 piece stays)

1. **Baseline:** capture Phase 1 outputs (Qwen) on the evaluation corpus before the switch.
2. **Held-out set:** 30-50 contracts never used to write rules/prompts, mixed templates, languages and scan quality; independent labels including a blind sample.
3. **Model A/B:** gpt-oss default versus Qwen baseline on the same pipeline; report per field and separately for Hindi.
4. **Ablations:** F only; T only; F+T; F+T+R1; single-pass vs windowed; window size 6k/8k/12k; focus hints on/off; think level low/medium/high.
5. **Failure taxonomy per miss:** OCR wrong, window cut a clause, cross-reference not followed, F missed it, T missed it, reconcile chose wrong, aligner failed, merge rejected.
6. **Metrics:** per-field accuracy, evidence located rate, false-green rate, silent-error rate, F/T disagreement rate (and how often it exposed a real error), correlated-error rate, calls and latency per document, run-to-run stability.
7. **Regression gate:** any change to prompt, model digest, window size, thresholds or lexicons re-runs the report.

---

## 18. Migration order (repo-mapped)

1. Ingestion fixes (section 9); re-run evaluation to record the baseline move.
2. Build the held-out set and failure taxonomy.
3. Switch `LLM_MODEL` to `gpt-oss:20b` in env, run a schema-constrained smoke call, then the model A/B against the Phase 1 Qwen baseline (the switch is immediate; the A/B measures it, it does not gate it).
4. Add typed schemas and the new prompts; keep page-level retrieval behind a flag as the control.
5. Implement Pass F (single pass first, then windows with header and full definitions).
6. Replace page-level retrieval with clause-level Pass T and expansion.
7. Add the agreement matrix, reconcile, cross-reference follow and keyword audit; swap the scoring.
8. Add vision crop verification and OCR repair.
9. Run the ablations; keep only what pays for its latency; update `PLAN.md` and `PROJECT_WORKING.txt`.

---

## 19. Phase 2 acceptance checklist

- [ ] `LLM_MODEL=gpt-oss:20b` is used for text reads; `qwen2.5:14b` fallback works; Hindi routes to `LLM_MODEL_HI`; no literal model names in `backend/app`; no OOM with sequential residency. (Env set locally; `test_no_model_literals` passes; remote/pull pending.)
- [x] Empty answer with non-empty reasoning triggers a larger-`num_predict` retry and is logged. (`llm.py` `_chat_once`.)
- [x] Ingestion: per-page OCR trigger, layout reading order, borderless tables, word-derived OCR boxes, per-line confidence, Hindi routing. (`test_phase2_ingest.py`.)
- [x] Docmap: clause tree, no truncation cap, full definitions, overrides, cross-reference targets, family linker. (`test_phase2_docmap.py`.)
- [x] Pass F: single-pass threshold honored; windowed path covers every group on every window; global header includes full definitions; token budget respected. (`test_phase2_fullpass.py`.)
- [x] Pass T: clause-level ranking and expansion unit-tested; excerpt budget drops only low-ranked expansions. (`test_phase2_fullpass.py`.)
- [x] Agreement matrix and typed normalization unit-tested; quote-in-source enforced; `out_of_window` capped at amber. (`test_phase2_verify.py`, `app/typed.py`.)
- [x] Reconcile uses quotes only and returns `unclear` on ties; keyword audit flags suspicious `not_found`. (`test_phase2_verify.py`.)
- [x] Status is deterministic (green/amber/red/not stated); LLM confidence never gates. (`merge_field`.)
- [x] Vision crop verification and OCR repair run behind `VISION_VERIFY_ENABLED`; optional full pass behind `FULL_VISION_PASS`. (`test_phase2_vision.py`.)
- [x] `config/attributes.yaml` covers all 14 fields with keywords, synonyms, notes and typed schemas.
- [ ] Evaluation report produced: per-field and Hindi accuracy, false-green, silent errors, F/T disagreement, correlated errors, latency, stability; regression gate passes.
- [x] Phase 1 outputs for `e0d472782f354fb5` and `331d47e53991480b` do not regress (locally: `test_siddharth_composers.py` green; remote re-verification pending).
- [ ] `PLAN.md`, `docs/RUNBOOK.md`, `PROJECT_WORKING.txt`, `.env.example` updated; changes committed and pushed.

---

## 20. Phase 2 risks and rollback

| Risk | Mitigation |
|---|---|
| gpt-oss weaker on Hindi | Separate evaluation; `LLM_MODEL_HI` routing; Qwen fallback |
| Reasoning tokens exhaust `num_predict` | Larger limit, empty-answer retry, monitoring |
| Constrained JSON misbehaves with reasoning models | Parse-and-repair fallback, Pydantic validation, one retry |
| Slower processing (reasoning, F+T) | Single pass for most contracts, `low` effort for easy groups, cache by (input hash, group, prompt version, model digest) |
| F and T share one model, so errors correlate | R1 and vision verification as independent votes; measure correlated errors |
| BM25 misses paraphrases in Pass T | Acceptable: T is a second reader, F covers everything; add dense embeddings only if F/T mismatch analysis shows recall gaps |
| Focus hints bias Pass F | Off by default; enable only if A/B shows gain |
| Memory pressure with two models | Sequential loading with `keep_alive`; verify before concurrent residency |
| Garbage in from OCR | Section 9 fixes, VLM repair, low-confidence caps |
| v3 rollout regresses Phase 1 fields | Keep Phase 1 composers and regression tests; run both suites before deploy; feature flags allow reverting readers |

Rollback:
- **Model:** revert `LLM_MODEL`/`LLM_MODEL_HI` in env and restart; no code change needed.
- **Readers:** disable `TARGETED_PASS_ENABLED`, `SECOND_WINDOW_PASS`, `RECONCILE_ENABLED`, `FULL_VISION_PASS`; the page-level control path remains for one release.
- **Code:** redeploy the previous bundle; Phase 1 bundle remains the known-good baseline.
- **Data:** extraction changes do not modify originals/canonical; retry is idempotent.

---

## 21. Definition of done

Phase 1 checklist (section 5) passes and is deployed, then Phase 2 checklist (section 19) passes and is deployed. All changes are committed and pushed to `origin main`, `cz-deploy.tgz` is refreshed, and `PROJECT_WORKING.txt` reflects both phases.
