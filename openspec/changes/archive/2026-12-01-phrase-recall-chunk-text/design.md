# Design: phrase-recall-chunk-text

## Context

`quoted-phrase-search` implemented phrase recall over name columns only
(verified live: `"die Anstoß"` → Paper 49484 entity hit at score 1.0, zero
File hits). The phrase occurs in `File_chunks.text` of 19 files whose names
don't contain it; the content-vector signal is a cosine nearest-neighbor
query (~0.5 distance for protocol chunks — never reaches the candidate set).
This change extends the existing phrase path to body text.

## Goals / Non-Goals

- Goals: quoting an exact term surfaces the documents whose stored text
  contains it verbatim; the matched chunk feeds the refine step; ILIKE
  stays index-accelerated.
- Non-Goals: entity→file bridging for Paper hits (separate change); fuzzy
  body matching (containment only); changing vector-signal semantics.

## Decisions

### D1 — One `phrase_candidates` SQL arm per surface, joined at the File level

The File-table phrase probe runs as a SECOND statement beside the
name-column probe and the two result sets merge per `oparlKey` (best score
wins, name-hit phrase preferred as `phrase_match` label on equal score).
A single query joining `File`/`File_chunks` on containment would work, but
per-table result assembly in `_table_recall` keys off `tbl` reflection only
— a second statement keeps the name path untouched for Paper/AgendaItem/
Meeting and lets tests assert statement shapes separately.

### D2 — Scoring: containment normalizes at 1.0

A verbatim body hit is a maximally-relevant guarantee: `word_similarity`
against a long chunk saturates ~1.0 for ALL containing chunks (extent-based
metric) and cannot discriminate — so phrase-text candidates take the
lexical calibration value directly (norm_lex(1.0)), riding the lexical slot
at weight 1.5 in the current config. Ordering WITHIN the phrase-text set:
newest attached-meeting date first (Paper/AgendaItem `date` via the
existing date-column map, File `date`), then `oparlKey` — consistent with
the location-intent broad-location truncation. Deep corpora with thousands
of containing documents will need the per-signal limit + the existing
broad-hit truncation UX (location intent precedent).

### D3 — Best-chunk selection = shortest containing chunk

`phrase_chunk` = the containing chunk with the smallest
(`char_end - char_start`) — the shortest window that contains the phrase is
the best refine context (minutes chunk 48 vs head chunk 0). Tie → lowest
`chunk_index`. `signals_hit["phrase_chunk"]` rides the match metadata the
same way `content_chunk` does.

### D4 — Index create: pgGen + API-startup self-heal

`pgGen.ensure_*_schema` adds `idx_file_chunks_text_trgm` (GIN
`gin_trgm_ops` on `text`) idempotently (`IF NOT EXISTS`); the API server's
existing startup heal site re-creates it when missing (pattern precedent:
`contentEmbeddings` unique-constraint self-heal). Index size: chunk texts
total ~2-3 GB live — GIN build is a one-off background cost, acceptable;
the update pipeline never rewrites existing chunk text (append-only rows),
so no index maintenance concerns.

## Risks / Trade-offs

- **Broad-phrase floods** (e.g. a quoted "Haushalt") → per-signal limit
  applies; newest-first truncation with hit-count note is established UX.
- **ILIKE cost when unindexed** → degraded but functional (mapped into the
  per-task failure degradation); startup heal removes the main risk window.
- **Stop-term exempt phrases can match stop-term-only bodies** → quota
  bounded by the per-signal limit; acceptable (a verbatim user decision).
- **Ranking interleaving** — a verbatim hit at lexical 1.0 displaces
  mediocre vector answers from top_k by design (that is the requested
  behaviour).

## Migration Plan

Additive: second SQL arm + index. Deploy = API restart; index creation is
idempotent and self-heals. Rollback: `RISKI_PHRASE_RECALL=0` (kills name +
body phrase recall together) or revert.

## Open Questions

None.
