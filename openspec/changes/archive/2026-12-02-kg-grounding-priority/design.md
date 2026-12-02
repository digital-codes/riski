# Design

## Context

Statement grounding already works end-to-end: `kg_statements` lives in
PG (jsonb, synced by `kgMigrate`), `kgQueries.statements_for_papers`
fetches request/response statements for a pair, `pgResultSummarizer`
builds per-document "Extrahierte Fakten (kg)" blocks into the shared
prompt of BOTH call paths (initial + refined) and appends a weak inline
note ("Nutze diese geprüften Angaben bevorzugt als Beleg") to the system
prompt. The block builder already emits only non-empty field values.
Extraction (`kgStatements`) reads the pair's request/modification/
response docs without any authority-of-source distinction: 68 pairs
(`request_type = 'informationsvorlage'`, ~257 response-side files) are
informative-request pairs whose potentially huge documents feed the
statement records like any other pair.

See proposal.md — Why — for the contradiction incident.

## Goals / Non-Goals

**Goals:**
- Grounding facts become an authoritative baseline: a generated answer
  may not contradict the statement layer (vote outcomes, costs, dates).
- The grounding-priority rule lives as ONE cataloged prompt section used
  by initial AND refined paths (split from the inline note), with call
  identification.
- Informative documents stop feeding statement extraction and stop
  grounding; they remain listed documents/related-doc add-ons.
- Per-field null-safety pinned by tests.

**Non-Goals:**
- No DDL/data rewrites: existing statement records stay untouched
  (evidence never deleted); the guard is derived, not stored.
- No SQLite→PG migration work (done, `kg-postgres-integration`).
- No extraction of NEW fact categories; no cross-check changes.
- No frontend/API shape changes.

## Decisions

### D1: Informative guard is a derived request_type filter (config-driven, no data writes)
Filter = pairs whose `request_type` does not map to a `papertypes`
entry of class `"request"` in `config/kg_vocabulary.yaml`
(informationsvorlage ≠ request ⇒ skipped; unknown types ⇒ extract as
today, defensive). Applied at two points sharing one helper in
`kgVocab`:
- `kgStatements` main loop: skip informative pairs before extraction
  (counter `skipped_informative` in stats; pairs stay paired and listed).
- `kgQueries.statements_for_papers`: SQL gains
  `kp.request_type = ANY(:extractable)` (list passed in from the vocab
  helper) so the app read path, `/search`+`/ask` grounding, `/followup`
  grounding and the summarizer all skip informative pairs at once.
Legacy records for the 68 pairs remain stored but zero consumers read
them as facts.
*Alternative considered*: mark records with a `_flags` entry — needs a
write pass and risks flag-format drift; the derived filter is
reversible and matches the "vocabulary evolution stays data-only"
principle of kg-tag-integration.

### D1b: Prompt grounding is response-stage only
`kgQueries.statements_for_papers` fetches both stages today; the
prompt-facing block builder and all prompt consumers use `response`
statements only (the verified decision side). Decision: keep the fetch
returning both stages but have `pgResultSummarizer._grounding_blocks`
and the `/followup` grounding builder select `entry["response"]`
exclusively — request narratives (what a party asked for) must not
masquerade as decided facts. The per-file `grounding` client field
(D4) carries the same response fields, keeping one selected shape.
*Alternative*: push the stage filter into the SQL — rejected, the
follow-up flow may later want the request stage for context; a
parameter beats a hard contract change.

### D4: One grounding payload shape shared by both routes
`pgResultSummarizer` assembles the per-response-stage field dict once
(same non-null, unflagged values as the prompt block) and stores it per
file; `_summary_files` entries carry it as `grounding: {pair_id,
fields}` and the `/summarize` payload forwards it untouched.
`graphModel.expand_neighbors` enriches returned File nodes with the
same shape (pair looked up via the node's paper sid → `kg_pairs`).
Files/nodes without grounding simply omit the key — clients feature-
detect. No new endpoint.

### D5: Frontend facts control is a data-driven popover
`SummaryCard.vue` renders a "Fakten" button per list row when the
entry has `grounding`; a new small popover component shows the
`fields` label/value list in German (read-only). No extra fetch,
the list stays single (popover floats above). Consistent with the
existing UI conventions (German labels, accessible toggle, no
routing).

### D2: Prompt section split — one cataloged grounding-priority rule, both paths
New catalog id `kg-grounding-priority-rule` in
`config/instruction_prompts.json` (catalog-authored, `source` omitted
like the pii-repair ids; description references this change). Text:
statement facts are the authoritative baseline; the answer MUST NOT
contradict a recorded outcome (acceptance, votes, costs, dates); when
full text seems to differ, prefer the statement and describe the
divergence as text-vs-record divergence, never as a contradicting
result. In `pgResultSummarizer.summarize()` the inline
`grounding_note` string is REPLACED by appending
`remote.get_prompt("kg-grounding-priority-rule")` to the system prompt
whenever any grounding block is present (same condition as today);
`call_id` gains the suffix `+grounding-rule` (mirrors `+protocol`).
Because both call paths build the same message list, the split section
covers initial and refined prompts with one id — no text duplication.
*Alternative*: two path-specific sections — rejected; a single rule
keeps wording consistent and the registry lean.

### D3: Null-safety pinned, not rebuilt
The existing per-field bit builder (`bits` / non-empty checks / empty
bits ⇒ empty block ⇒ no grounding) stays. Add regression tests for
heterogeneous non-null shapes and for `n_grounded`/provenance counting
only documents that received a non-empty block.

## Risks / Trade-offs

- **Model adherence is probabilistic** — the rule section reduces, not
  eliminates, contradictions; the footer provenance and negative test
  scenarios in `test_unit_pgResultSummarizer.py` pin the structural
  parts; long-term an automated verdict check could verify the outcome
  wording (deferred, not in this change).
- **Skipping informative pairs leaves 68 pairs ungrounded** — they were
  noise-prone anyway (300-page non-authoritative sources); related-doc
  and tag surfaces keep them visible as add-ons.
- **Vocab coupling** — the guard now depends on `papertypes` classes;
  a wrong class entry silently widens the skip. Mitigation: the helper
  logs the resolved skip set once at load (debug) and the dry-run
  migrate plan lists the affected pairs.
