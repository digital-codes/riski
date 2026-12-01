# Proposal

> **DECISION 2026-12-01 (owner):** NOT applied — filenames are taken as-is,
> no masking. Retained as a validated design reference only; the residual
> stays documented in `docs/ai-transparency.md` §6 (Risikoregister).
> Superseded decision recorded in `pii-person-erasure-mirrors` task 5.5.

## Why

Even with `pii-person-erasure-mirrors` in place, person names still reach the
generative surfaces through document titles: `File.name` flows into
summarizer payloads (`src/search/pgResultSummarizer.py` carries `f["name"]`
into summary results) and `File_name_vecs` are embeddings of the raw name
column used by hybrid retrieval. Titles regularly contain people
(e.g. "Gutachten Dr Jopen", sid 16833; "Antrag der Stadträtin Bettina
Lisbach" in `name` samples), so the wrong-context fabrication risk the text
mirrors address survives verbatim in titles.

## What Changes

- **New mirror column `name_pii` on `File`**: title content masked with the
  erasure pipeline (same guard chain, NER + context anchors + LLM recall +
  given-name vocabulary), 1:1 length. Raw `name` stays read-only.
- **Title erasure policy**: titles are single short strings, so unresolved
  candidates lead to X-filling the remaining candidate span (no
  sentence-drop variant — a dropped title would break result links;
  `oparlKey` remains the stable link for citations).
- **Consumer switch**: LLM-facing paths use `name_pii` when
  `pii.use_pii_text` is on (result summarizer payloads); retrieval and
  name-vector embeddings deliberately keep raw `name` so users can still
  search by person names ("Antrag Müller").
- `File.filename` is NOT mirrored: it is an opaque numeric PDF id
  (e.g. `00609346.pdf`) and the chunk pipeline matches files by filename
  stem (`pgChunks.file_id_by_stem`) — masking there would break ingestion.
- Depends on `pii-person-erasure-mirrors` (engine + decisions cache shared).

## Capabilities

### New Capabilities

- `pii-filetitles`: the `name_pii` mirror semantics — same length as `name`,
  erasure-pipeline masking of titles, full-erase policy for unresolved
  candidates, consumer wiring for LLM-facing payloads, and the
  retrieval-keeps-raw boundary.

### Modified Capabilities

- (none — this change adds a sibling mirror; `pii-text-masking` and
  `pii-person-erasure` behaviour is untouched)
