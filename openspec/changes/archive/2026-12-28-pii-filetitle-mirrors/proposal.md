# Proposal

> **DECISION 2026-12-01 (owner):** NOT applied — filenames are taken as-is,
> no masking. Retained as a validated design reference only; the residual
> stays documented in `docs/ai-transparency.md` §6 (Risikoregister).
> Superseded decision recorded in `pii-person-erasure-mirrors` task 5.5.
>
> **DECISION 2026-12-28 (owner): change DROPPED** — archived unimplemented
> (0/10 tasks; delta spec intentionally NOT synced to main specs — the
> capability is rejected, not deferred). The 2026-12-01 rationale held up
> under a full exposure audit:
>
> 1. **Titles are verbatim public metadata.** `File.name` /
>    `Paper.name` / `Meeting.name` / `AgendaItem.name` / `fileName` are
>    OParl imports; no pipeline stage ever writes a name column (audit of
>    every `UPDATE "File"` writer: mirrors, teaser, protocol flags,
>    checksum only). The city's own OParl system publishes these titles
>    and the download URLs carrying the filenames.
> 2. **No model-generated name surface beyond that.** `protocolResult`
>    extracts from masked-first chunk text with a verbatim-match guard;
>    `stories/` artifacts are filesystem-only, never served; person
>    display names exist only ciphertext-side (`"Person_meta"`, keyless
>    public serving).
> 3. **Exposure units are clearly referenced.** Summarizer file entries
>    carry `oparlKey` + `downloadUrl`; graph/timeline/agenda payloads
>    carry OParl keys and source links; kg grounding fields list the
>    pair's documents.
> 4. **Known correction (audit 2026-12-28, `tmp/pii_redact/
>    audit_kg_fields.json`):** the kg statement/grounding stage fields
>    (`action_actor`/`actor`/`topic`/`impact`/`audience`, LLM-extracted
>    from raw document text) DO carry person names — verbatim quotes of
>    the publicly printed authorship lines ("Stadträtin Rita Fromm
>    (FDP)"), provenance-anchored (`source_refs`). This is a DIFFERENT
>    surface this change never targeted; it remains a registered residual
>    (`docs/ai-transparency.md` §6, `docs/todo.md` §11) under the same
>    owner assessment (public source, referenced unit, no guessing of
>    private data).
>
> Residual review entry in `docs/ai-transparency.md` §6 stands; review at
> the next data-protection review date.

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
