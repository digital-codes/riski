# Proposal

## Why

Generated answers can contradict the verified kg statement layer: the
grounding instruction today is a weak "prefer these" note, and the model
may assert a full-text reading (e.g. "accepted with one vote against")
that the statement layer disproves (protocol: "accepted with no
objections"). Additionally, large informative documents (300-page PDFs
without authoritative facts) can currently feed the statement records —
they must stay informative add-ons, never authoritative fact sources.

## What Changes

- **Grounding priority rule prompt section (split from inline text)** —
  replace the weak inline `grounding_note` in
  `src/search/pgResultSummarizer.py` with a shared, cataloged prompt id
  (`kg-grounding-priority-rule` in `config/instruction_prompts.json`)
  appended to BOTH call paths (`result-summary` initial and
  `result-summary-refine` refined) whenever grounding blocks are
  present. The rule: kg statements are the authoritative factual
  baseline; the generated answer MUST NOT contradict a recorded outcome
  (vote results, costs, dates); when the document text seems to differ,
  follow the statement and describe the discrepancy as source
  divergence instead of asserting the full-text version. Call
  identification gains a call-id suffix (`+grounding-rule`) mirroring
  the existing `+protocol` pattern.
- **Informative-document guard for statement grounding** — documents
  from pairs whose request paper is an informative template
  (`informationsvorlage`, 68 pairs / ~257 response-side files) stop
  feeding grounding blocks and statement extraction:
  - `kgQueries.statements_for_papers` (the app read path) excludes
    statement records of informative pairs (derived filter on
    `kg_pairs.request_type`, no data rewrite);
  - `kgStatements` (extraction) skips informative-side source text —
    new extractions never harvest facts from informative documents.
  Existing statement records stay untouched (evidence rows are never
  deleted — store philosophy); they simply become non-authoritative.

- **Grounding facts are response-stage only** — prompt insertion
  (summarizer grounding blocks, follow-up grounding) uses only the
  pair's `response` statements (the verified decision side: outcome,
  result, cost, dates); request-stage statements stay in the records
  but never enter prompts. This keeps the factual baseline on the
  protocol/decision layer, not the application narrative.

- **Grounding data exposed to clients** — `/summarize` file entries and
  `/expand` File nodes gain a `grounding` field (`{pair_id, fields}`)
  when response-stage statements exist for the file's pair; clients can
  render the facts without a separate fetch.

- **Frontend "Facts" button with popover** — the summary document list
  shows a "Fakten" button per file when grounding metadata is present;
  clicking opens a popover with the extracted fields (formatted in
  German, read-only). Files without grounding show no button.
- **Statement records stay in PostgreSQL** — no migration work needed:
  `kg_statements` already lives in `riski_agentic` (jsonb, synced from
  the SQLite prototype store by `kgMigrate`; app reads PG only).
  The SQLite producer keeps appending (write source until
  `unified-update-pipeline` wires the update cycle).
- **Per-field null-safety stays and gets regression-tested** — the
  grounding block builder already emits only non-empty field values
  (statements have heterogeneous non-null keys); the change adds unit
  tests pinning this behavior, including flagged-blanked fields.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `kg-grounded-summary`: response-stage-only grounding for prompts and
  client payloads; the summary prompt rule becomes a shared, cataloged
  grounding-priority section used by both the initial and the refined
  prompt path (not a per-path inline note), with the no-contradiction
  guarantee and informative-pair skips; per-field null-safety becomes
  pinned behavior; /summarize file entries gain the `grounding` field.
- `kg-statement-extraction`: statement extraction excludes informative
  documents as source text — informative documents remain informative
  add-ons, never statement sources.
- `search-api`: `/expand` File nodes carry the `grounding` field
  (`{pair_id, fields}`) when response-stage statements exist.
- `summary-refine`: per-file "Fakten" button with popover on the
  document list when grounding metadata is present.

## Impact

- `src/kg/kgQueries.py` — grounding read path: informative-pair filter
  and response-stage selection.
- `src/kg/kgStatements.py` — extraction source selection skips
  informative documents.
- `src/search/pgResultSummarizer.py` — grounding blocks built from
  response statements only; grounding note replaced by the cataloged
  `kg-grounding-priority-rule` section on both call paths;
  `_summary_files` entries gain `grounding` (`pair_id` + fields).
- `src/search/graphModel.py` — `/expand` File nodes gain `grounding`.
- `app/src/components/SummaryCard.vue` (+ new popover component) —
  "Fakten" button and popover on the document list.
- `config/instruction_prompts.json` + `docs/prompt-registry.md` — new
  prompt id, registry entry.
- `src/tests/test_unit_pgResultSummarizer.py`,
  `src/tests/test_unit_kg_queries.py`, `src/tests/test_unit_graphModel.py`
  — new unit tests; app build check `npm run build`.
- No DDL changes; no new endpoints (fields added to existing payloads).
