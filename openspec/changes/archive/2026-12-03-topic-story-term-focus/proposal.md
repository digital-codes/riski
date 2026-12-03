# Proposal

## Why

`kgTopicStory.py` treats each argument as one literal topic, and multiple
words inside a quoted argument are ILIKE-matched as one string. A wider
term can therefore not be narrowed by a focus term: `"sanierung"` floods the
candidate stage with 348 scattered matches (the filter LLM then rejected all
160, `stories=0`), while `"sanierung kaiserstrasse"` matches literally nothing
(`/kaiserstrasse%/`+`/kaiserstraße%/` = 14 groundings exist for the AND
combination). Operators need focused topics: umbrella word + focus word.

## What Changes

- **Multi-word quoted argument = one AND-combined topic**: a topic argument
  may contain several words; a grounding counts as matched only when *every*
  token matches (each token independently across its orthographic variants).
  Example: `"sanierung kaiserstrasse"` keeps only groundings mentioning both
  Sanierung and Kaiserstraße (measured 14 of 8314 rows today).
- **Newsletter selection follows the same AND semantics**: an article is
  selected only when it contains every token (any variant per token).
- **Run reporting gains per-token counts**: the summary line and JSON
  provenance report matches per token (replaces per-variant counts).
- **Prompt context shows the combined topic**: the filter stage receives the
  multi-word term as typed, so the LLM knows the umbrella+focus pairing.
- Separate plain arguments remain separate topics (unchanged), and single-
  word topics behave exactly as before.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `kg-topic-stories`: term syntax and matching change — grounding collection
  per token (AND across tokens, variant-OR within a token), newsletter
  selection per token, per-token run reporting, and multi-token provenance in
  the story JSON metadata.

## Impact

- `scripts/kgTopicStory.py`: `collect_groundings`/`collect_newsletter`
  signatures and predicates, `run_term` term handling, `summarize_run`
  report line, module docstring usage.
- `src/tests/test_unit_kgTopicStory.py`: predicate/SQL-parameter, newsletter
  matching and summarize tests adapt to token-based API.
- `docs/kgTopicStories.md`: usage examples for focused topics.
- No database, schema, prompt-registry or LLM-call changes; story costs stay
  identical per stage (filter constraint `max_areas` unchanged).
