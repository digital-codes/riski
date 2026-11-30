# Design

## Context

See proposal.md for motivation. Relevant current state:

- `File_chunks` (DDL in `src/update/pgChunks.py:39-48`) holds all document text
  in `text` with `char_start`/`char_end` offsets; rows are DELETE+re-INSERTed
  when a file is re-chunked. `File.teaser` (added at runtime by
  `src/update/pgTeasers.py:176-181`) holds the generated teaser.
- `Person` (OParl schema) has the name fields `name` (full display name),
  `givenname`, `familyname`, `affix`, `formofaddress`.
- The result summarizer assembles LLM context in exactly three places —
  `_file_text`, `_chunk_text`, `_document_text`
  (`src/search/pgResultSummarizer.py:378-435`).
- Existing request-path PII control: `person_names()` vocabulary (cached, word
  boundaries, title-cased surnames ≥ 4 chars), `scrub_names()` before
  generation, `pii_guard()` after generation. A test-enforced purity contract
  (`src/tests/test_unit_pii_guard.py:231-254`) forbids those function names in
  `src/update/*.py` and keeps the update path raw.
- Config pattern: nested `DEFAULTS` in `src/instanceConfig.py` mirrored in
  `config/instance.yaml`, env overrides `RISKI_<SECTION>__<KEY>`, consumed via
  small try/except accessors (e.g. `_listwise_settings()` in
  `src/search/pgTimeline.py:305-322`).

## Goals / Non-Goals

**Goals:**

- Pre-masked mirrors of chunk text and teaser with valid offsets, so the
  summarizer can be fed text that never contains a raw person name.
- One config flag switches consumption; instant rollback by setting it false.
- Idempotent, resumable backfill with a small incremental delta per update run.

**Non-Goals:**

- No masking of other PII classes (organizations, addresses, phone numbers) —
  persons only, per this change's scope.
- No change to teaser generation, chunking, embeddings, or geo phases; they
  stay raw-text consumers/producers.
- No new LLM prompts; prompt registry untouched.
- No replacement of the request-path scrub/redact layers (they remain as
  defense-in-depth, e.g. for hallucinated names).

## Decisions

**D1 — Length-preserving "X" replacement (per proposal).** Every matched name
occurrence becomes `"X" * len(match)`. `LENGTH(text_pii) = LENGTH(text)` makes
`char_start`/`char_end` stay valid and enables a cheap length-based staleness
check. Alternative considered: pseudonym placeholders (`[PERSON_1]`) —
rejected: they shift offsets and leak name counts/lengths differently.

**D2 — Vocabulary built from `Person`, filtered to discriminating parts.**
Base vocabulary: full `name`, plus `givenname`, `familyname` parts, plus the
concatenation `givenname + familyname` (in case `name` deviates from
the parts). A part enters the vocabulary only if title-cased and ≥ 4
characters (same conventions as the existing `person_names()` detector).
Only these three name columns are read from `Person`. `formofaddress`,
`affix` and `gender` are NEVER consumed: `formofaddress` values ("Herr",
"Frau") are generic German address words, the OParl `affix` field carries
ROLE TITLES in this dataset ("Oberbürgermeister", "Erste Bürgermeisterin" —
discovered in the live smoke test), and `gender` is a non-name demographic
attribute — none identify a person, masking them would replace ordinary
role words thousands of times without privacy gain. Titles ("Dr.", "Prof.",
"Oberbürgermeister") are stripped per the existing title regex
(`pgResultSummarizer.py:211-216`). Names are matched longest-first so
`"Hans Müller"` is masked as one run before the `"Müller"` rule can touch
part of it. This narrows "all name fields" deliberately; the filter set is
one small function and easy to widen later.

**D3 — Case-sensitive, word-boundary matching in the mirror.** Python-side
masking (not SQL `replace()`): needs Unicode word boundaries, longest-first
ordering, and per-occurrence replacement. Case-sensitive matching keeps
common-word collisions ("Mann", "Bauer" as nouns) low; ALL-CAPS occurrences
("MÜLLER") are a documented residual risk, covered by the request-path
scrub/redact layers. Alternative considered: case-insensitive matching
(safer privacy, worse precision) — rejected for the stored mirror because the
request-path detector still runs.

**D4 — New update-side script `src/update/pgPiiMask.py`.** Follows the
established additive-DDL patterns: inspect-and-`ADD COLUMN IF NOT EXISTS` for
`File_chunks.text_pii` and `File.teaser_pii` (style of `geoGate.ensure_columns`
/ `pgTeasers.py:176-181`). CLI `python -m src.update.pgPiiMask [--force]
[--limit N]`. The file/function names deliberately avoid the purity-test
forbidden tokens (`pii_guard`, `scrub_names`, `find_pii_violations`);
`TestPipelinePurity` stays green because the update path still never calls the
request-path guard, and geo phases keep reading raw `text`.

**D5 — Write-time masking in the producers; backfill as catch-up.** The
text producers maintain the mirrors at write time: `pgChunks` adds
`text_pii` to `FILE_CHUNKS_DDL` (new installs) plus an inspect-guard ALTER
(existing DBs) and writes the masked mirror with every chunk INSERT —
`store_chunks` and the fix-small rewrite path; `pgTeasers` extends its
schema guard with `teaser_pii` and writes the mirror alongside every
teaser UPDATE. Both load the vocabulary through a fail-open helper
(`safe_vocabulary`: missing/unreadable `Person` table → empty vocabulary →
verbatim mirrors, never a write failure) and cache it per process (one
load per run; tests reset the module global). Consequence: mirrors are
never stale for pipeline-written rows, and the `pii_masks` phase becomes a
catch-up net — rows written before this change, skipped rows, and the
documented `--force` rebuild after `Person` imports (length checks cannot
detect same-length staleness). Because DELETE+re-INSERT in `pgChunks` now
writes `text_pii`, re-chunked files are masked immediately. Alternatives
(vocabulary fingerprint column, triggers) rejected as complexity not
justified yet.

**D6 — Single config flag `pii.use_pii_text` (default `true`), consumption
only; maintenance unconditional.** New `pii` section in
`src/instanceConfig.py` `DEFAULTS` + `config/instance.yaml`; env
`RISKI_PII__USE_PII_TEXT`. The flag gates ONLY the summarizer's consumption
of the mirrors (user amendment): the trailing `pii_masks` update phase
ensures the columns and incrementally refreshes mirrors on EVERY update
regardless of the flag, so mirrors are always present and current and the
kill switch is instantly safe even after being off for a while (a disabled
flag that also stopped maintenance would let mirrors go stale — the length
check cannot detect same-length staleness, so re-enabling could serve
outdated masks). A separate "build" flag was considered and rejected:
one flag, two clearly separated concerns (maintenance unconditional /
consumption gated), is simpler and safer.

**D7 — Flag switches at the correct layer, per-row fallback via COALESCE.**
The switch points follow the context-layer semantics: in teaser mode
(`full=False`) `_file_text` selects `COALESCE("teaser_pii", teaser)`; in
full-content mode (`full=True`) the chunk layer (`_chunk_text`) selects
`COALESCE(fc.text_pii, fc.text)`. `_document_text` inherits the switch
automatically because it assembles from chunk rows through the same chunk
column selection (D8). COALESCE gives per-row fallback for unbackfilled rows
with zero extra round-trips; when the flag is off, the queries stay literally
unchanged (cached-SQL-shape friendliness, easy diffing). Flag read via a small
`_use_pii_text()` accessor following `_listwise_settings()`
(`pgTimeline.py:305-322`): import `section()` inside the function, try/except
→ `True`. Read once per `summarize()` call, not per file.

**D8 — `_document_text` rewritten as offset-aware stitching (bug fix).**
Today it joins chunks blind with `string_agg(fc.text, chr(10) ORDER BY
fc.chunk_index)` (`pgResultSummarizer.py:423-435`), duplicating text when
chunk ranges overlap. New behavior: fetch all chunk rows of the file
(`chunk_index`, `char_start`, `char_end`, text) in one query ordered by
`char_start`, then stitch in Python — track the covered end, slice off each
chunk's already-covered prefix (`text[max(0, covered - char_start):]`), join
remaining pieces with `chr(10)` separators (preserving today's readability).
The current `chunk_text()` producer documents gapless, overlap-free ranges
(`pgChunks.py:55-64`), but other write paths exist (e.g. the single-chunk
`UPDATE ... SET text, char_end` path, `pgChunks.py:533`) and legacy rows may
overlap — assembly must be robust regardless of the producer. Offsets are
valid on `text_pii` because masking is length-preserving (D1), so the stitch
works identically in both flag modes. Alternative considered: keep SQL
`string_agg` with window-function dedup — rejected: unreadable SQL, and the
stitch must anyway happen per layer for the column switch.

**D9 — Scrub/redact layers stay enabled in both modes.** With mirrors on, the
prompt context contains no raw names, so `scrub_names()` becomes a near-no-op —
kept anyway (hallucinated names, unbackfilled fallback rows, ALL-CAPS misses);
`pii_guard()` on output unchanged.

## Risks / Trade-offs

- [Over-redaction: legitimate common-word collisions with surname
  vocabulary] → case-sensitive + word-boundary + ≥4-char filter (D2/D3);
  flag is an instant kill switch; frequency-based exclusions future work.
- [Under-redaction: ALL-CAPS or <4-char names survive in the mirror] →
  residual, accepted; request-path scrub/redact still catches them before
  anything is displayed.
- [Stale mirrors: same-length teaser rewrites or grown Person vocabulary not
  detected by length check] → documented `--force` maintenance run (D5);
  optional periodic `--force` run.
- [Backfill cost over ~10k+ files] → incremental-by-default, batched,
  resumable; only changed/missing rows per update run.
- [Readonly role access to new columns] → table-level SELECT grants cover
  added columns; verify `wiski` can read both columns after the first run.

## Migration Plan

1. Run `python -m src.update.pgPiiMask` once on the live DB BEFORE deploying
   the code: it creates both columns and builds the mirrors. The old code
   ignores the new columns, so this is safe on the running instance.
   (With the flag defaulting to `true`, deployed summarizer queries reference
   `teaser_pii`/`text_pii` in COALESCE — against a DB without the columns
   that would be a SQL error, hence columns first.)
2. Deploy code — flag default `true` takes effect; per-row COALESCE fallback
   serves raw text for any still-unbackfilled rows while the mirrors finish
   building.
3. Verify summaries via `/summarize` (masked context, no raw person names).
4. Rollback / kill switch: set `pii.use_pii_text: false` (config or env
   `RISKI_PII__USE_PII_TEXT=false`) — consumption switches to raw columns
   while every update run keeps maintaining the mirrors.
5. Maintenance: the `pii_masks` phase refreshes mirrors incrementally on
   every update; re-run the script with `--force` after Person imports.

## Open Questions

None — the judgment calls (formofaddress/affix exclusion, ≥4-char/title-case
filter, D2) are documented and trivially adjustable in one vocabulary-builder
function if the user prefers wider masking.
