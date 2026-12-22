# Contractzee 1308 evaluation

- documents: 12
- fields: 168
- accuracy: 1.0
- false-green rate: 0.0
- silent-error rate: 0.0
- located rate: 0.6726
- evidence IoU >= 0.5: 1.0

| field | n | accuracy | false-green | silent | evidence IoU |
|---|---:|---:|---:|---:|---:|
| dubbing_rights | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| excluded_rights | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| excluded_territory | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| exclusivity | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| holdback | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| kind_of_licensed_rights | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| license_fees_payment_tranches | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| permitted_languages | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| specific_restrictions | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| sub_licensee_name | 12 | 1.0 | 0.0 | 0.0 | 0.0 |
| subtitling_rights | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| term | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| territory | 12 | 1.0 | 0.0 | 0.0 | 1.0 |
| youtube_channels | 12 | 1.0 | 0.0 | 0.0 | 1.0 |

## v3 hybrid metrics

These are produced by `eval/run_eval.py` once the `V3_HYBRID_ENABLED` pipeline
has run against the corpus with `gpt-oss:20b`. The figures below are the Phase 1
rule-only baseline (no `pass_f`/`pass_t` streams yet).

- reads present in results: none (legacy rule-only run)
- F/T pairs: 0
- F/T disagreement rate: 0
- disagreements that exposed a real error: 0
- correlated-error rate (F and T both wrong): 0
- out-of-window quote flags: 0
- reconciled fields: 0 (correct rate 0)

**Pending (Phase 2 remote):** pull `gpt-oss:20b`, run both the v3 path and the
legacy control (`V3_HYBRID_ENABLED=false`) over the corpus, then A/B per field and
separately for Hindi; build the 30-50 contract held-out set; record the stage-wise
failure taxonomy (OCR wrong, window cut a clause, cross-reference not followed, F
missed, T missed, reconcile wrong, aligner failed, merge rejected). Regression gate:
Phase 1 outputs for `e0d472782f354fb5` and `331d47e53991480b` must not regress.
