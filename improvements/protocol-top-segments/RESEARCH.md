# Research: one-chunk-per-agenda-item for multi-TOP protocols

- **Date**: 2026-12-06 · Status: RESEARCH (design input, not implemented)
- Trigger (operator): protocols/Niederschriften covering many agenda items
  over >2 pages should end up as one chunk per agenda item; the pipeline
  was expected to capture that but likely merged instead. Goal: make up
  for it. COVID-era and Ortschaftsrat sessions are the heavy multi-TOP
  cases (corpus-confirmed 2026-12-06).

## 1. What the current chunker does (src/update/pgChunks.py)

`chunk_markdown()` — heading-preferred boundaries, `CHUNK_TARGET = 7000`
chars (+ `CHUNK_HARD = 8000` hard split), blocks merged until the target
fills; char-exact ranges stored in `File_chunks` (chunk_index 1..n,
char_start/char_end, text, text_pii).

Consequence for whole-session protocols: a chunk is a ~7k-char window —
agenda items (typically 300–3000 chars each) merge 2–5 per chunk,
independent of agenda structure.

## 2. Measured evidence (deterministic 60-doc sample + case probes,
`results_topchunk_research.json`)

| md (chars) | session | agenda structure in md | chunks | TOPs per chunk |
|---|---|---|---|---|
| 20,263 | Ortschaftsrat Durlach Niederschrift Nr. 9/2024 (659918) | plain `TOP n:` lines (NOT headings) + `TOP 4 bis 8` TOC line | 4 | ~2.5–5, items 5–9 merged into chunk 3 |
| 11,596 | Bäderausschuss öffentliche Sitzung (663181) | proper `# / ## TOP n` headings | 3 | TOPs 1–3 share chunk 2; TOPs 4–5 + attendance chunk 3 |
| 43,944 | Ortschaftsrat (648309) | numbered `## 1. …` sections, almost no 'TOP' token | 4+ | numbered items merged ~3 per chunk |
| 20,414 | Niederschrift Bebauungsplan (664075) | no 'TOP' token at all; `# Beschluss:`, `# Satzung`, `# Bebauungsplan …` | 4 | agenda structure invisible to TOP patterns |

Sample-wide: 3 of 60 large protocol docs even matched a strict
`# TOP n` heading pattern — agenda markup varies widely (plain lines,
TOC compression, numbered sections, no marker).

**Conclusion: one-chunk-per-agenda-item does not exist today, and the
7k-window chunker cannot deliver it.** Neither does any persisted
mapping chunk ↔ agenda item exist (`File_chunks` has no agenda link),
although `pgProtocolClassify` already flags 1,912 files as
`MultiResult` scope.

## 3. Remediation design

### 3.1 Ground truth: the agenda item list is in the DB

For meeting-linked protocols: `Meeting → AgendaItem` (FK `meetingSid`)
gives number + name of EVERY expected agenda item. This is the
completion criterion for "all topics captured" — not a model guess.
For non-linked protocols (9.8k orphans): agenda list reconstructible
from the markdown's own TOC/section markers only.

### 3.2 Segment, don't re-chunk (make up for it offline, no re-OCR)

New derived table `File_agenda_segments` (or JSONB on chunks):

```
File_agenda_segments = {
  file_sid, seg_index,
  agenda_item_no     text,     -- '1', '3.1', '4 bis 8' → expand TOC lines
  agenda_item_name   text,     -- section title as printed
  char_start, char_end,        -- offsets into the SAME md text as chunks
  agenda_item_sid    int|null  -- FK when matchable via meeting link
}
```

- Split points: heading variants (`# TOP n …`, `TOP n:`, `## n. Title`,
  roman numerals, `TOP x bis y` TOC expansion), each variant gated by
  the measured corpus patterns; every open item closed at
  attendance-list/document end.
- `char_start/char_end` reuse the chunk offsets 1:1 → one segment may
  span several existing chunks; retrieval keeps the 7k chunks, the
  segments add agenda-level pointers. No re-embedding required
  (embedding per segment becomes an OPTIONAL later step).
- Validation: per file, matched segment count vs `AgendaItem` count for
  the meeting; report mismatches as the review queue.
- Scope estimate (measured): all `protocolResultScope = MultiResult`
  files (1,912) + meeting-linked protocols — a bounded backfill.

### 3.3 Iterative page analysis (only where the md is incomplete)

The 12-page OCR cap truncates long protocols (8% of files, 43% of PDF
bytes — see `results_pdf_storage.json`), so the md may miss the LATER
agenda items entirely. For those (and future ingest):

1. Render page k+1 (k = last OCR'd page).
2. Extract TOP/item markers (Qwen3-VL direct JSON — round-4 probe
   already returns `top_markers`; extend with `top_titles` list).
3. Continue until: captured item set ⊇ DB agenda-item list for the
   meeting (ground-truth closure), OR no new item found + document end
   marker (attendance list), OR `page_count` reached.
4. Emit the missing text into the chunk/segment store with the same
   offsets convention.

This is the "iteratively analyse subsequent pages" mechanic requested
by the operator; the agenda-list closure criterion prevents it from
growing unbounded and from stopping early.

### 3.4 Protocol-result extraction gains

Per-item segments directly serve `pgProtocolClassify`'s result scope
(SingleResult/MultiResult files) and the result-only summarizer: the
`Abstimmung`/`Beschluss:` block for item n is addressable as segment n
instead of a window heuristic over merged chunks — removing the
measured failure mode "decision block past the prompt-window slice".

## 4. Open questions for the operator

1. Materialize `File_agenda_segments` as a table vs JSONB column on
   `File_chunks`?
2. Segmentation-only (offsets) now, per-segment embeddings later?
3. Deep-OCR completion for truncated protocols before segmenting those
   files (segment-then-complete vs complete-then-segment)?
4. Backfill scope: all protocols or the 1,912 MultiResult files first?
