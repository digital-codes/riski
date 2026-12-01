# Design — pii-filetitle-mirrors

## Context

Text mirrors are masked (`pii-person-erasure`), but titles still carry
person names into LLM-facing payloads: `pgResultSummarizer.py` includes
`f["name"]` per summarized document, and hybrid retrieval embeds raw
`name` (`File_name_vecs`). Masking the `name` column itself is not an
option — retrieval-by-name and the displayed title are user-facing
features feeding on public metadata. See proposal.md; the erasure engine
is specified in the `pii-person-erasure` capability and shared.

## Goals / Non-Goals

- Goals: `name_pii` mirror (1:1 length, same guards), masked titles for
  summarizer/LLM payloads, unchanged retrieval, `oparlKey` stays the link.
- Non-Goals: masking `filename` (opaque numeric ids; also the chunk
  pipeline's stem key); masking display output; touching name vectors.

## Decisions

1. **Mirror, not source masking** — mirrors are the established pattern
   (`teaser_pii`/`text_pii`); production stays authoritative and re-derivable.
2. **Retrieval keeps raw titles** — name-vector embeddings stay built from
   `name` so "Antrag Müller" keeps finding documents. Only model-visible
   text paths swap to `name_pii` under `use_pii_text`. Alternative
   considered (mask embeddings) rejected: it breaks person-name search
   without reducing LLM reattribution (embeddings are not LLM text).
3. **Full-mask title policy instead of drop/blank** — a title must never be
   empty or misaligned with the raw string; candidates left unresolved
   after LLM review are X-filled in place (`pii-person-erasure` engine
   invoked with `--title` semantics: erasure = mask, not blank).
4. **Filename out of scope** — `filename` values are numeric PDF ids
   (`00609346.pdf`) and `pgChunks.file_id_by_stem` matches by stem;
   any masking there breaks ingestion for zero privacy gain.
5. **Shared decisions cache** — title windows are digested with the same
   mechanism as chunk windows, so LLM verdicts amortize across updates.

## Risks / Trade-offs

- Titles lack sentence context → NER is weaker; the given-name pass and
  context anchors carry the load; the full-mask policy bounds the residual.
- Embedding-based recall surfaces documents by raw names while the answer
  text is institutional — acceptable: citations still resolve, and the
  mirror prevents name *generation*, not name *retrieval*.

## Migration Plan

1. Add `name_pii` column + backfill stage (mirrors teaser build order).
2. Switch summarizer payload fields to masked titles behind
   `use_pii_text`.
3. Verify: `Dr Jopen` family probes, length parity, summarizer contract
   tests (`src/tests/test_unit_*Summarizer*`).

## Open Questions

- Should `Paper.name` and `Meeting.name` (consultation titles) get the
  same mirror? Same mechanism applies; defer to a follow-up once `File`
  proves stable in production.
