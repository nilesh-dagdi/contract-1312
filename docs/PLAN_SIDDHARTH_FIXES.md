# Plan: Fix 7 extraction fields for Siddharth Broadcasting (`e0d472782f354fb5`)

**Status:** Awaiting approval to execute
**Document under test:** `e0d472782f354fb5` (Siddharth Broadcasting, 5 pages, native PDF)
**Related reference doc:** `331d47e53991480b` (Alpha Pictures, 24 pages) - must not regress
**Mode:** Build (implementation approved in principle; execution starts only after sign-off on this file)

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

**Model policy is unchanged:** exactly two LLMs (vision `VLM_MODEL`, text `LLM_MODEL`), names read from env only; retrieval stays BM25 + lexicons + docmap.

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

- [ ] Git: remote `main` has one clean commit, ~68 source files, no `node_modules`/`.env`/data/PDF/tgz.
- [ ] `term` equals 3.1, status `present`, evidence covers term/start/execution/Annexure-B.
- [ ] `holdback` equals 3.2, status `present`, evidence covers daypart clause.
- [ ] `specific_restrictions` equals 3.3 (4 items, `"; "`), status `present`.
- [ ] `kind_of_licensed_rights` equals 3.4, status `present`.
- [ ] `permitted_languages` = `Odiya Language`, not `needs_review` from `[Hindi, Odiya]`.
- [ ] `license_fees_payment_tranches` composed, no `rule_conflict`.
- [ ] `excluded_rights` captures reservation sentence, status `present`.
- [ ] Alpha Pictures `excluded_rights` unchanged (present, ~0.849, 8 boxes).
- [ ] Local test suite passes; remote related tests pass.
- [ ] `cz-deploy.tgz` refreshed; `PROJECT_WORKING.txt` updated; implementation committed and pushed.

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
