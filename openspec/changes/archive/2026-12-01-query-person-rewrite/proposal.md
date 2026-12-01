# Proposal

## Why

With the text mirrors masked, queries that address an individual
("Wer ist …?", "welche Person …") retrieve almost nothing useful from
person-free mirrors and push the answer channel toward individual-level
attribution — exactly what the privacy design avoids. Broadening such
queries to institutional targets (Gremium, Amt, Fraktion, Partei) at query
time produces useful answers and keeps the pipeline person-neutral end to
end. The rewrite must cover German addressing patterns including plurals
("welche Personen", "welche Frauen") and whitespace variants (newlines,
multiple spaces) so casing and formatting cannot defeat it.

## What Changes

- **Pre-retrieval query rewrite**: before intent decoding and retrieval,
  person-addressing query patterns are rewritten to a broader target
  phrase. Initial pattern pairs (case-insensitive, word-boundary, whitespace
  tolerant):
  - `Wer` → `welches Gremium, Amt, Fraktion oder Partei`
  - `welche Person` / `welche Personen` →
    `welches Gremium, Amt, Fraktion oder Partei`
  - `welche Frau` / `welche Frauen`, `welcher Herr`, `welcher Mann` /
    `welche Männer` → same broad target
- **Applies at the query entry points** (`POST /ask` first stage and the
  search fallback path) before decision-model decoding and recall.
- **Transparent behavior**: non-matching queries pass through unchanged;
  the rewritten query string is used for retrieval and answer composition,
  while the response can still echo the original question.
- **Log discipline**: pattern rewrites are logged as pattern ids and span
  positions only — raw queries are never logged (queries may contain
  person names, which must not persist outside the session).

## Capabilities

### New Capabilities

- `query-rewrite`: the pre-retrieval rewriting contract — pattern registry
  for person-addressing German patterns (singular/plural, whitespace
  tolerant), rewrite-before-recall ordering, pass-through for
  non-matching queries, and the no-raw-query logging rule.
