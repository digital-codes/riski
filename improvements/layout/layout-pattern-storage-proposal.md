# Proposal: `File.layout` feature vector + retirement of the bulk PDF store

- **Status**: PROPOSAL — awaiting operator decisions on scope/policy
- **Date**: 2026-12-06
- **Suggested OpenSpec change id**: `add-file-layout-storage`
- **Evidence base**: `tmp/layout_eval/` (rounds 1–4, 209 docs / 362 pages,
  model comparison on identical sets, PDF-page sampling); summary in
  `improvements/layout/layout-grounding-proposal.md` (evidence + typing rules) — this
  document covers ONLY the storage-pattern modification and its
  implementation path.

---

## 1. Motivation

The RIS ingest keeps a full PDF store (~24.7 GB, 52.4k live files) next
to its text pipeline (markdown/chunks). Measured with a deterministic
390-file sample (`results_pdf_storage.json`):

- median file: 2 pages / 158 KB; 66% of files are 1–2 pages;
- 8% of files exceed 12 pages but carry **43% of the bytes**;
- 100% of sampled files already have chunk-store markdown — for every
  file with ≤12 pages the text layer is complete;
- document typing needs a small layout pattern (page-1/2 structure)
  plus name/link data, all of which is derivable and storable.

The PDF store is therefore pure bulk for the vast majority of files —
kept only out of habit, at real disk and backup cost — while the
typing signal it carries is nowhere persisted as data.

## 2. Change summary

1. **New attribute** `File.layout` (JSONB):
   the non-personal layout identification pattern (schema in §4).
2. **Extraction at ingest** (and as a one-off backfill):
   render page 1 (page 2 fallback if inconclusive) and run one
   vision-model call that returns the feature vector directly.
   Primary route: Qwen3-VL-30B-A3B via deepinfra — validated in round 4
   with 362/362 strict-JSON pages at ~1.3 s/page wall (4 workers).
   Fallback route: LightOnOCR-3 grounding via HF Jobs (~27.5 s/page).
   `text-only` source fills text-derivable fields from chunks when no
   page render is possible.
3. **Deep-OCR extension for >12-page documents** (8% of files): one-off
   pass beyond the current 12-page cap so their full text enters the
   chunk store before their PDFs leave the hot tier.
4. **Bulk retirement**: move `ko_pdf` contents to a cold archive tier
   (relocate, not delete). Reclaim ≈ 57% of the 24.7 GB immediately
   (all ≤12-page docs), with the remainder following step 3.
5. **Reversibility instruments**: 100-file verification sample stays in
   the hot tier; manifest of every archived file (key → archive path +
   checksum) written before each batch.

## 3. Non-goals

- No change to file typing semantics itself (rules stay in
  kgIdentify / protocol classification — see the layout-grounding
  proposal for those).
- No deletion path in v1; only archive-tier relocation.
- No storage of raw page texts or person-bearing OCR output — feature
  vector only (person-privacy alignment).

## 4. Feature vector schema (v1)

```
File.layout (JSONB) = {
  "form_box":        "antrag" | "beschlussvorlage" | null,
  "minutes_head":    bool,
  "title_keyword":   string,        -- space-collapsed heading match
  "table_blocks":    int,
  "image_regions":   int,
  "top_markers":     int,
  "decision_anchor": bool,
  "signature_line":  bool,
  "page_count":      int,           -- from pdfinfo at ingest
  "page_role_p1":    "form_sheet" | "letterhead_minutes" | "minutes_content"
                   | "informational" | "plan_or_image" | "table_sheet" | "other",
  "source":          "qwen3vl-p1" | "qwen3vl-p2" | "grounding-p12" | "text-only"
}
```

Design constraints:

- `source` is mandatory metadata: every value carries its provenance.
- All fields either derived from the page render (vision call) or from
  stored text/`pdfinfo` — no free-form model prose is persisted.
- The vision prompt returns exactly this JSON (round-4 prompt is the
  reference; strict-JSON gate, retry once on parse failure).

## 5. Tasks (OpenSpec seed)

- [ ] 1. DDL migration: add `File.layout` JSONB (nullable), index on
  `(source)`, DDL snapshot regeneration.
- [ ] 2. Vision extractor module (page render → feature JSON):
  Qwen-direct via deepinfra; grounding fallback; strict-JSON gate.
- [ ] 3. Ingest hook: write-time population in the update chain
  (after pdftoppm/pdfinfo step).
- [ ] 4. Backfill script for the 52.4k live files, resumable
  (checkpointed key list), ~19 h wall at the measured Qwen rate with 4
  workers; budget knob decided with the operator.
- [ ] 5. Deep-OCR pass for `page_count > 12` files (cap extension,
  one-off; chunk-store update).
- [ ] 6. Archive relocation job: batch manifest (checksums) → tier move
  → DB flag `File.pdfArchivedAt` → post-batch verification (spot
  restores + checksum).
- [ ] 7. Verification battery: backfill coverage ≥ 99% with `source`
  recorded; minutes-head cross-check (independent rule layer agreement
  ≥ 0.85, as measured in round 4); 100-file hot-sample drift probe.

## 6. Acceptance criteria

- `File.layout` populated for ≥ 99% of live files, provenance recorded,
  no person-bearing content inside the blob.
- Family-level typing reproducible from the stored vector alone within
  the round-4 margins (rules family agreement ≥ 0.50 or better after
  backfill; minutes-head cross-derivation ≥ 0.85).
- No hot-tier PDF removed without a matching archive-manifest entry
  (checksum-verified) and a DB flag.
- Cold tier restore of an arbitrary archived file succeeds (spot test).

## 7. Open questions for the operator

1. Archive tier target (same host secondary volume vs external/object
   storage)? Delete policy after N months in cold tier?
2. Backfill scheduling window (the ~19 h job competes with pipeline
   phases for concurrency).
3. Deep-OCR cap extension budget (how far beyond 12 pages).
4. Apply the change before or together with the typing-rule updates
   (dependency: rule updates consume `File.layout` only later).

---
Provenance: all measurements from `tmp/layout_eval/` (rounds 1–4);
sampling deterministic, model batches zero-failure, uploads
checksum-verified. Companion evidence doc:
`improvements/layout/layout-grounding-proposal.md`.
