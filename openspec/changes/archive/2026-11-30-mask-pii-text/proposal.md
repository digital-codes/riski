# Proposal

## Why

The existing PII controls for person names are prompt rules plus a request-path
scrub/redact in the result summarizer. This is not sufficient: raw document text
(`File_chunks.text`, `File.teaser`) still enters the LLM context on the
summarize/refine path, and protection depends entirely on the runtime
vocabulary detector catching every name. To make PII protection robust, the text
that feeds the result summarizer should be pre-masked at the storage level:
person names are replaced by same-length runs of "X" so character offsets stay
valid and the masked mirror can serve as a drop-in replacement text.

## What Changes

- Add column `text_pii` to `File_chunks`: mirror of `text` where every literal
  occurrence of a `Person` name is replaced by a run of "X" characters of the
  same length (chunk offsets `char_start`/`char_end` keep valid).
- Add column `teaser_pii` to `File`: same masking applied to the `teaser`
  column.
- Add an idempotent backfill script (update-side) that ensures both columns and
  (re)builds the masked mirrors from the Person name columns `name`,
  `givenname`, `familyname` — only these three are read; `affix` (role-title
  strings in this dataset, e.g. "Oberbürgermeister"), `formofaddress`
  ("Herr"/"Frau") and `gender` (non-name demographic attribute) are never
  consumed.
- Add configuration setting `pii.use_pii_text` (boolean, default `true`; env
  override `RISKI_PII__USE_PII_TEXT`) controlling whether the result
  summarizer READS the masked mirrors (consumption switch only — mirror
  maintenance is unconditional).
- Integrate with the update pipeline so the mirrors are maintained on EVERY
  update: the text producers write the mirror at write time — `pgChunks`
  stores `text_pii` with every chunk INSERT (incl. the fix-small path and the
  new-table DDL), `pgTeasers` stores `teaser_pii` alongside every `teaser`
  write — and a trailing `pii_masks` phase ensures the columns exist and
  catches up any rows written without a mirror, independent of the flag.
  Mirrors are therefore always present and current, making the consumption
  kill switch instantly safe.
- Change the result summarizer context assembly to switch at the right
  layer: in teaser mode the context comes from `File.teaser_pii` instead of
  `File.teaser`; in full-content mode the chunk layer (`_chunk_text`) comes
  from `File_chunks.text_pii` instead of `text`, which automatically covers
  the whole-document assembly because it is built from the chunk layer. A
  masked mirror that is `NULL` (not yet backfilled) falls back per row to
  the raw column.
- Fix whole-document assembly (`_document_text`): concatenate chunks
  respecting their recorded `char_start`/`char_end` offsets instead of
  joining them in order, so overlapping chunk segments are included only
  once. This is a correctness fix independent of the flag — it applies in
  both modes (offset arithmetic stays valid on masked mirrors because
  masking preserves text length).
- The update pipeline keeps consuming and writing raw text (existing pipeline
  purity contract unchanged); masked mirrors are derived copies maintained by
  the unconditional `pii_masks` phase of every update run.

## Capabilities

### New Capabilities

- `pii-text-masking`: storage-level PII masking of document text — masked
  mirrors of `File_chunks.text` (`text_pii`) and `File.teaser` (`teaser_pii`)
  built from the `Person` name vocabulary, with length-preserving "X"
  replacement, idempotent backfill, and the `use_pii_text` configuration flag.

### Modified Capabilities

- `result-summarizer`: the "PII-free context and summaries" behavior changes —
  the teaser layer sources `teaser_pii` and the full-content chunk layer
  sources `text_pii` when `use_pii_text` is enabled, with raw-column fallback
  for unmasked rows; the existing scrub/redact layers remain in place as
  defense-in-depth. Additionally, whole-document context assembly becomes
  offset-aware (`char_start`/`char_end`), never duplicating overlapping chunk
  segments.

## Impact

- **Database** (riski_agentic): two additive nullable columns —
  `File_chunks.text_pii`, `File.teaser_pii`. No changes to existing columns, no
  data migration of raw text.
- **Code**: new `src/update/pgPiiMask.py` (ensure columns + backfill);
  `src/search/pgResultSummarizer.py` (per-layer column switch + offset-aware
  document assembly);
  `src/instanceConfig.py` + `config/instance.yaml` (new `pii` section).
- **Contracts preserved**: update pipeline stays raw (`TestPipelinePurity`
  unchanged), geo phases still consume raw `File_chunks.text`, prompts and the
  prompt registry are untouched, `/summarize` API contract unchanged.
- **Tests**: new unit tests for masking (length/boundary preservation),
  column ensure, config flag resolution, and summarizer column selection
  (FakeSession pattern in `test_unit_pgResultSummarizer.py`).
