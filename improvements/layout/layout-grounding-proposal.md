# Layout-Grounded Document Type Identification for RIS Knowledge Graphs
## (importable proposal — seed for an OpenSpec change)

- **Status**: PROPOSAL (evidence-backed, not yet implemented)
- **Date**: 2026-12-06
- **Scope**: file-type identification in RIS council-doc corpora
  (Karlsruhe RIS-KI as reference implementation)
- **Evidence base**: `tmp/layout_eval/` (this repo) — 209 documents / 362
  first-two pages, three evaluation rounds (rounds 1+2 on
  LightOnOCR-2-1B via IONOS, round 3 = the same 209 docs on
  LightOnOCR-3-1B in *grounding* mode via HF Jobs). All artifacts on
  STRATO HiDrive: `/users/agent02/riski/layout_eval/` (checksum-verified).

---

## 1. Problem

File records in RIS knowledge graphs inherit the *paper-level* type
(Antrag / Beschlussvorlage / Protokoll / …), but files are not papers:
a "Beschlussvorlage" paper contains request texts, Anlagen, plan images;
a "Protokoll" file may be a per-TOP excerpt or a whole-session protocol
(multi-TOP, especially COVID-era and Ortschaftsrat sessions). Filename
and papertype heuristics disagree with the actual document layout in a
measured ~1/3 of files, and true decision records are indistinguishable
from minutes by their first pages. Downstream consequences: wrong file
typing feeds wrong protocol classification, hallucinated KG statements
and unreliable RAG answers.

## 2. Ground truth produced by this evaluation (n = 209 docs, 362 pages)

### 2.1 Label agreement (Mistral stage-2 vs stored papertype)

| class | r1 v2 | r2 v2 | v3 (n=209) | verdict |
|---|---|---|---|---|
| Protokoll | 1.00 | 1.00 | 1.00 | minutes family: layout-separable, stable |
| Niederschrift | 0.93 | 1.00 | 0.97 | ditto |
| Informationsvorlage | 0.80 | 0.75 | 0.78 | stable |
| Anfrage | 0.75 | 0.75 | 0.69 | stable |
| Aenderungs-/Ergaenzungsantrag | 0.75 | 0.25 | 0.56 | fragile: shared Vorlage form + name variants |
| Antrag | 0.28 | 0.33 | 0.30 | low AND stable → structural divergence |
| Beschlussvorlage | 0.28 | 0.13 | 0.30 | ditto (packet-embedded files) |
| Beschluss (name-based) | 0.17 | 0.12 | 0.35 | mostly proposals (operator rule) |
| BeschlussLink (decision records) | — | 0.00 | 0.00 | per-TOP excerpts layout as minutes |

- v2-vs-v3 verdicts identical on 188/209 docs (90%): **the agreement
  bottleneck is the label semantics, not the OCR model**.
- Suspect lists (label divergences): 81 (v2) vs 78 (v3), overlap 70.

### 2.2 What grounding adds (v3-only signals, 362 pages)

| signal | v2 (plain text regex) | v3 (grounded blocks) |
|---|---|---|
| explicit `<table>` blocks | 0 | **135** |
| located logo/stamp/image regions | 0 | **130** |
| ANTRAG form-box as table | 11 | **16** |
| BESCHLUSSVORLAGE marker | 20 | 20 |
| "TOP \d+" markers | 47 | 47 |
| "gez." signature marker | 18 | 18 |

Textual fidelity is unchanged; the *structural* layer is new and
deterministic (bboxes in 0–1000 coords, labels: title / text / list /
table / header / header_image / footer / image / caption / chart …).

### 2.3 Per-class block fingerprints (v3, totals across 362 pages)

- Minutes (Niederschrift): headers 36+9 header_image, titles 152, tables 17,
  lists 69 — form-free letterhead + TOP narratives.
- Protokoll: headers 9, header_image 15, titles 59, lists 32, tables 4.
- Antrag (paper): tables 57 (form boxes), headers 24, header_image 28.
- Beschlussvorlage: tables 47, headers 28, images 12.
- BeschlussLink (decision records): headers 15 + header_image 14 + tables 18 —
  indistinguishable from minutes at first 2 pages; the decision block
  ("Beschluss:", o/n-o, Abstimmung) is the anchor, not the page frame.

### 2.4 Protocol coverage structure (DB, 2026-12-06)

Of 11,128 protocol-named files: 508 meeting-linked (whole-session; 70 in
COVID window 2020–2022), 5,351 explicit per-TOP names ("Protokoll TOP n"),
328 session-style names, only 26 direct 'Ortschaftsrat' name matches
(abbreviated forms e.g. "Niederschrift 36.ORatSitzung" carry the rest).
Ortschaftsrat / COVID-era protocols cover a multitude of TOPs (user-
confirmed; sample shows 5.9 MB Ortschaftsrat protocols vs 20–500 KB
per-TOP excerpts). `AgendaItem__consultation__Consultation` link table is
EMPTY — use FK columns `consultationSid`/`meetingSid`.

### 2.5 Corpus charset ground truth

`Beschluss*` lexemes occur **exclusively** in plain 'ss' ASCII
(0 umlaut/old-orthography variants verified 2026-12-06).

## 3. Operational evidence (transferable to any project)

- **Model A**: LightOnOCR-2-1B via IONOS AI Model Hub
  (`…/v1/chat/completions`, image_url data URLs, prompt ≈ transcription):
  ~4.3 s/page, ~700 completion tokens/page. No layout structure.
- **Model B**: LightOnOCR-3-1B via HF Jobs (uv-script,
  `hf jobs uv run --flavor a10g-small`, prompt exactly `grounding`):
  ~27.5 s/page on a10g-small, same textual markers, plus per-block
  labels + bboxes. 362 pages cost ≈ 2.8 GPU-core-hours (~$3).
  Full-corpus estimate (100k pages): ≈ 765 GPU-h (~$800) single pass —
  therefore **sample-based rule development, model-free application**
  (see §4). In-distribution prompts for v3: "" (transcribe) or
  "grounding" only.
- **HF Jobs mechanics**: fine-grained token needs `job.write` +
  bucket/write scopes (jobs-artifacts staging); page inputs via local-dir
  volume mount (`-v LOCAL:/pages`); results retrieve via `hf jobs logs`.
  4 parallel a10g-small jobs ≈ 40–60 min for 362 pages. Resumable by
  key-chunking.
- **Verification pattern**: deterministic sampling (md5(salt‖key)),
  0-failure batches, checksum dry-runs for uploads, merged manifests.

## 4. Proposed changes to the riski project

### 4.1 kgIdentify rule corrections (implementable now, LLM-free)

- `Protokoll*`/`Niederschrift*` = minutes family → typed by the
  letterhead+TOP structure (header + title blocks, no form boxes).
  Split by coverage: per-TOP excerpt (aux-linked to AgendaItem) vs
  whole-session protocol (meeting-linked via FK `meetingSid`); whole-
  session docs may cover many TOPs (COVID/Ortschaftsrat effect).
- `Beschlussvorlage*` (any spelling, incl. old orthography) = PROPOSAL
  family; never a decision. Detection anchors: ANTRAG/BESCHLUSSVORLAGE
  form-box table + Vorlage-Nr. field, at file level mostly packet
  members (Anlagen, Anfragen, Stellungnahmen).
- Decision records (`BeschlussLink` chain: aux files of Consultations
  with role 'Entscheidung') = keep linking to the consultation; do not
  re-type by name stem. The decision *content* anchor is the
  decision-block pattern ("Beschluss: …", o/n-o tally), which lives on
  any page — NOT in the first two.
- New class candidate: 'Stellungnahme zum Antrag' (evidence: repeatedly
  guessed distinct in r1 suspects; e.g. oparlKey 617994).

### 4.2 File attribute extension (new column family)

`File.layout` / `File.layout_confidence` (or JSONB
`File.layoutEvidence`): derived, NON-personal signals only —

```
form_box_seen          bool      (ANTRAG/BESCHLUSSVORLAGE table on page 1)
minutes_head           bool      (letterhead + attendance/sitzung table)
table_blocks           int
image_regions          int
top_markers_p1p2       int
decision_anchor        bool      ("Beschluss:" pattern, any page scanned)
source                 enum(v3-grounding | v2-text | kgIdentify-v1)
```

Raw transcriptions (personal data — names, signatures) stay OUT of the
KG store; store evidence counters only, in line with the person-privacy
design (gated access, encrypted person data, keyless public serving).

### 4.3 Hybrid inference strategy (cost-controlled)

1. Rule extraction (one-off, per layout fingerprint class): v3 grounding
   on small targeted samples (~5–10 pages/class ≈ cents).
2. Corpus-wide typing: deterministic regex/structural rules over cheap
   v2-style text (or existing kgChunks text) — no additional GPU.
3. Escalation to v3 grounding only where rules disagree with stored
   papertype (routing on disagreement flags).

### 4.4 Re-evaluation cadence

Deterministic resample (--salt) per quarter; agreement table regenerated;
suspect CSV as the human-review queue for label corrections.

## 5. OpenSpec seeding

Suggested change id: `add-file-layout-grounding` (or split:
`correct-protocol-coverage-rules`, `add-file-layout-evidence`).

- `proposal.md` = this file's §1, §4.
- `design.md` = §3 (ops evidence + hybrid strategy), §4.2 data model,
  PII stance.
- `tasks.md` = (1) add File.layout columns + backfill script (kgIdentify
  v2 with grounding-derived rules), (2) protocol coverage partition
  (per-TOP vs whole-session via FK links), (3) decision-anchor rule,
  (4) eval harness wiring (pick/render/jobs/compare), (5) docs + DDL
  snapshot, (6) suspects-review workflow.
- Acceptance criteria: agreement table reproduced within ±0.05 on new
  salted rounds; minutes-family ≥ 0.95; decision-anchor precision ≥ 0.9
  on sampled decision records; zero plaintext person data in evidence.

## 6. Import into another project

- The eval harness (`tmp/layout_eval/*.py`) is repo-generic: it needs
  only a PostgreSQL with a File/AgendaItem/Consultation-like schema and
  the HF/IONOS keys. Adjust table/column names in `pick.py` DB queries.
- The DB gate (privilege levels) can run without PII columns; layout
  signals are derived aggregates.
- Skill pointers: `strato-hidrive` (artifact storage), `riski-oparl`
  (schema vocab, ASCII-Beschluss rule).

## 7. Open questions

1. Whole-session protocol detection without meeting links (orphans,
   9.8k files): anchor via invitation/agenda TOP list matching?
2. Should `File.layout` live as DDL columns or a JSONB column
   (schema evolution trade-off)?
3. Escalation routing: pure disagreement-based or confidence-weighted?
4. 'Stellungnahme zum Antrag' as new type: needs a name-marker pool
   with more samples before a rule commitment.

## 8. Layout-pattern storage instead of the PDF bulk (round-4 analysis)

> Implementation proposal, tasks and acceptance criteria for this
> modification now live in **`improvements/layout/layout-pattern-storage-proposal.md`**
> (`add-file-layout-storage`); this section keeps the analysis and the
> evidence.

Question (operator, 2026-12-06): can we eliminate the bulk of the stored
24.7 GB PDF store (52.4k live files, `/mnt_ai/data/odd26/ris/ko_pdf`)
and keep, per file, a layout-identification pattern on top of the
already-stored full-text chunks?

### 8.1 What carries the typing

Everything the classifier needs is ALREADY non-render data once
features are stored:

- text: `File_chunks` / `ko_extracted` markdown (12-page OCR cap), full
  document coverage for ≤12-page docs (100% of a 390-file sample);
- layout structure: the derived feature vector (§8.3), obtainable from
  a single page render (page 1, optionally page 2);
- names/links: `File.name`, papertype, meeting/consultation FKs,
  `Consultation.role`, `AgendaItem.result` — the coverage structure of
  protocols (per-TOP vs whole-session) comes from links, not pixels.

### 8.2 Evidence: where the bytes and the coverage sit

`results_pdf_storage.json` (deterministic 390-file sample of live files,
pdfinfo page counts):

| bucket | files | bytes (sample share) |
|---|---|---|
| 1–2 pages | 66% | 40% |
| 3–12 pages | 26% | 17% |
| >12 pages | 8% | **43%** (≈10.6 GB of 24.7 GB projected) |

All sampled files have chunk-store markdown. The >12-page tail is
exactly the set the 12-page OCR cap truncates — the only text the
chunk store does NOT hold.

### 8.3 Derived layout feature vector (store per `File`)

Deterministic, non-personal, LLM-free to re-derive from stored chunks
where possible; visual booleans come from the ingest-time page analysis
(Qwen3-VL direct JSON or HF-Jobs grounding on ONE page):

```
File.layout = {
  "form_box":        "antrag" | "beschlussvorlage" | null,   (page-1 form table)
  "minutes_head":    bool,        (letterhead + Sitzung/attendance title)
  "title_keyword":   "niederschrift" | "protokoll" | ... (space-collapsed match),
  "table_blocks":    int,
  "image_regions":   int,         (photos/maps/stamps/logos)
  "top_markers":     int,         ("TOP n" occurrences, pages 1-2)
  "decision_anchor": bool,
  "signature_line":  bool,        ("gez.")
  "page_count":      int,         (pdfinfo at ingest)
  "page_role_p1":    "form_sheet" | "letterhead_minutes" | "minutes_content"
                   | "informational" | "plan_or_image" | "table_sheet" | "other",
  "source":          "qwen3vl-p1" | "grounding-p12" | "text-only"
}
```

Cost to backfill across the corpus (104k pages at 2 files/page worst
case, page 1 only ≈ 52k pages): Qwen-direct ≈ 1.3 s/page wall with 4
workers → ~19 h one-off, deepinfra cost in the tens of €; HF-Jobs
grounding ≈ 27.5 s/page → ~190 GPU-h single-node, ~$100–200 with 8×
a10g parallelism. Qwen-direct is the cheaper and schema-typed route.

### 8.4 Elimination policy (recommendation)

1. Backfill `File.layout` for all live files (Qwen-direct on page 1,
   page 2 where page 1 is inconclusive).
2. One-off deep OCR pass for the 8% >12-page docs (extend the 12-page
   cap on those) so their full text lands in chunks.
3. Then move the bulk PDFs to a COLD archive tier (do not delete:
   re-OCR/re-embedding and visual-evidence reversibility); hot store
   keeps nothing but DB + chunk store + feature vector.
   Byte reclaim: ≈ 57% immediately (all ≤12-page docs), ≈ 100% after
   step 2 — subject to the operator's reversal policy.
4. Keep a tiny verification sample (e.g. 100 files) IN the hot tier
   permanently to probe re-OCR drift against the stored features.

### 8.5 What is NOT covered

- Visual-only evidence beyond page 1–2 (charts/maps deep inside long
  Anlagen) becomes cold-storage-only; the feature vector records that
  pages exist (`page_count`, `image_regions` p1/p2) but their content
  stays in the archived PDF.
- Personal data in transcriptions: raw page texts stay OUT of the KG;
  only the non-personal feature vector is stored per file (person-
  privacy aligned).

---
Provenance: sampled deterministically (md5(salt‖oparlKey), disjoint
rounds), OCR zero-failure on all rounds, all remote artifacts
checksum-verified. Numbers reproducible from `tmp/layout_eval/`
scripts; drive mirror at HiDrive `/users/agent02/riski/layout_eval/`.
