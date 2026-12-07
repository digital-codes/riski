# Dataset note — pdf-layout file-type identification eval (2026-12-06)

This note documents the CSV/JSON artifacts of the layout evaluation for
the RIS-KI file-type labels. For the full pipeline/commands see `PIPELINE-README.md`
one directory up; for the generated analysis read `layout_eval_report.md`.

Round status: round1 n=104 (8 pools) and round2 n=105 (9 pools, adds the
link-based decision pool 'BeschlussLink', disjoint keys) both COMPLETE —
0 failures in all four batch runs; comparison in `compare_rounds.md`
(r2 results dir).

Round 3 (model comparison) 2026-12-06: the same 209 docs re-transcribed
with LightOnOCR-3-1B in GROUNDING mode via HF Jobs (4x a10g-small,
362/362 pages, 0 failures; 27.5 s/page incl. per-block labels + bboxes).
Classification agreement on identical docs: 188/209 verdicts identical vs
v2; minutes-family 0.97-1.00 both models; Beschluss 0.15->0.35,
Beschlussvorlage 0.21->0.30. New deterministic signals: 135 explicit
table blocks, 130 located logo/stamp regions (v2 regex has no
equivalent). See `v3/results/v3_comparison.md`; the improvement
proposal with evidence: `improvements/layout/layout-grounding-proposal.md`.

Round 4 (2026-12-06, same 209 docs / 362 pages):
- Qwen3-VL-30B-A3B (deepinfra, EMB_KEY) DIRECT strict-JSON layout
  features (`results_qwen_layout.jsonl`): 362/362, 0 failures, 7.6 min
  (4 workers ~1.3 s/page wall), 100% schema compliance.
- Deterministic rule layer over v3 grounding
  (`v3/results/layout_features_rules.csv`, derive_rules.py).
- Comparison `v3/results/results_v4_model_comparison.md`:
  Mistral-on-v3 0.57 micro / 0.73 family; Qwen direct 0.27 / 0.63;
  rules 0.24 / 0.50; minutes_head robustness Qwen-vs-rules 86%.
- PDF bulk storage analysis (`results_pdf_storage.json`,
  390-file sample): median 2 pages/158 KB; 66% of files are 1-2 pages;
  8% exceed 12 pages and hold 43% of the 24.7 GB; 100% of sampled files
  have chunk-store markdown. Verdict in the proposal §8.

## Question the dataset answers

Can the visible layout of the first (up to) 2 pages identify a document's
type, and how much do the stored labels (Paper.papertype / name markers)
disagree with what the document actually looks like?

## Artifacts (this directory)

| file | shape | content |
|---|---|---|
| `manifest.csv` | 1 row per document | sample: `class`, `oparlKey`, `pdf_name`, `name`, `filename`, `papertype`, `file_date`, `identification` (papertype=… / name-marker), `pdf_bytes`, `name_family` |
| `pool_counts.tsv` | 1 row per class | pool sizes vs quotas for reproducibility |
| `ocr_transcriptions.jsonl` | 1 line per page | faithful VLM transcription of the page image: `oparlKey, class, page, status, text, usage{prompt,completion}, seconds, model` |
| `layout_features.csv` | 1 row per document | LLM-free regex signals over merged transcriptions: `antrag_box, vorlage_nr_field, gremium_row, termin_row, oen_oene_cols, top_count, attendance, decision_words, beantragt_words, signature_lines, stamps, …` + `pages, chars` |
| `classification.jsonl` | 1 row per document | Mistral verdict from transcriptions only: `guess, layout_form (form/letter/minutes/list/decision_block/other), confidence, evidence[], mislabeled, agrees (guess==class), raw` |
| `analysis.json` | aggregate | per-class agreement/mean confidence/layout_form distribution, label×guess confusion, feature pivot, suspect count |
| `mislabeled_suspects.csv` | 1 row per flagged doc | strong disagreement (conf ≥ 0.6 and guess ≠ label) and/or LLM `mislabeled=true`; `evidence` quotes the layout signals |
| `layout_eval_report.md` | human report | agreement table, feature pivot, suspect list with rationale |
| `compare_rounds.md` | human note | round1 (n=104) vs round2 (n=105) agreement stability |

## How to read verdicts — semantics

- `class` is the label under test (what the DB currently believes). For
  papertype classes the label follows the PAPER; per-TOP excerpts, Anlagen
  and Stellungnahme files attached to that paper inherit it — legitimate
  but file-layout-divergent.
- `guess` is what the page layout suggests. `agrees` is the exact string
  match (strict; 'Stellungnahme zum Antrag' never matches 'Antrag').
- Proposal-vs-decision rule (operator 2026-12-06): Beschlussvorlage* =
  PROPOSAL, never a decision; decisions are Wortlaut-series/protocol
  decision blocks. The 'Beschluss' name-pool therefore mostly holds
  proposals — layout re-assigning them to the proposal family is correct,
  not an error.
- `confidence`/`mislabeled` are LLM judgments from text only: verify
  against the PDF before acting on a single row.

## Caveats

- OCR is capped at the first 2 pages (25/104 + 31/105 docs single-page);
  long packets may only reveal their head. The model transcribes reliably
  but ignores formatting instructions — the `text` field IS the layout
  capture (headings, tables, stamps preserved).
- Person names occur in transcriptions (PII): internal use only, never
  into git or public locations.
- Sampling: deterministic md5(salt‖oparlKey) order, ≤4 per name-family,
  only PDFs present in `/mnt_ai/data/odd26/ris/ko_pdf`; round2 keys are
  disjoint from round1 (`--exclude-keys`).

## Provenance & verification status

- Vision: IONOS hub `lightonai/LightOnOCR-2-1B`, base64 data-URLs, temp 0.2,
  max_tokens 4096 per page — 183/183 + (round2) 179 pages ok, 0 failures.
- Classification: `mistralai/Mistral-Small-24B-Instruct`, temp 0, JSON-only
  verdict — 104 + 105 documents ok, 0 failures.
- Uploads to HiDrive verified by `rsync -c` (checksum) dry-runs:
  zero differing files both rounds.
