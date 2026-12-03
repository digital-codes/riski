# Tasks

## 1. Script skeleton and variant expansion

- [x] 1.1 Create `scripts/kgTopicStory.py` scaffold: module docstring with
  usage, script-mode bootstrap, argparse (positional terms optional — defaults
  to the seed list `turmbergbahn wildparkstadion kultur kaiserstrasse
  staatstheater haushalt`; `--table` always groundings, `--from/--to`,
  `--out stories/`, `--newsletter-dir`, `--no-variants`, `--limit 80`,
  `--areas 3`); verify `.venv/bin/python scripts/kgTopicStory.py --help`
  renders and default terms resolve.
- [x] 1.2 Implement `build_term_variants()` (pure): base term + bothdirection
  ae↔ä, oe↔ö, ue↔ü, ss↔ß expansions + NFKC/NFKD variants, deduplicated,
  order-stable; verify with a unit test (`src/tests/test_unit_kgTopicStory.py`)
  pinning `kaiserstrasse`→`{kaiserstrasse, kaiserstraße}`, reverse
  direction, ß↔ss, NFKC decomposition, dedupe and `--no-variants` passthrough.

## 2. Grounding, statements and newsletter collection

- [x] 2.1 Implement grounding collection: extend the imported `kgJsonbSearch`
  predicate helpers with OR-combined per-variant predicates (reuse the escape
  rules), fetch identity + facts rows per term, dedupe pairs, join
  `kg_statements` via `pair_id = ANY(:ids)`; verify with the unit test pinning
  the OR predicate construction and that the run report records per-variant
  match counts.
- [x] 2.2 Implement `collect_newsletter()`: `YYYY-MM-DD/*.md` glob, tolerant
  read, per-variant case-insensitive match, timespan filter, excerpt
  extraction (~600 chars around first match), missing-dir warning path;
  verify with the unit test using tmp_path fixtures (hits, no hits, missing
  directory).

## 3. LLM stages and prompt registry

- [x] 3.1 Add the three prompts to `config/instruction_prompts.json`
  (`story-relevance-filter`, `story-views`, `story-write` — German JSON-only
  instructions, grounding contract, story-write carrying the ~2-A4-page
  length budget) with `source` pointers into
  `scripts/kgTopicStory.py`; verify `json.load` parses the file and the
  registry resolves all three ids.
- [x] 3.2 Implement the LLM orchestration: registry-identified
  `remote.chat()` calls (`prompt_id` + `call_id kgTopicStory.<stage>.<n>`,
  temperature 0, JSON-only responses), relevance filter/grouping with area
  cap, per-area view selection from the seed palette, one-retry-then-skip
  failure handling; verify with the unit test mocking `remote.chat` returns
  (filter verdicts applied, area cap respected, malformed JSON retried once
  then counted skipped).

## 4. Story generation and outputs

- [x] 4.1 Implement story + JSON writers: `<term>-<topic-slug>.md` with
  fixed disclaimer header, story length gate (word count vs
  `STORY_MAX_WORDS` budget; one trim-and-regenerate pass, `length_trimmed`
  flag on persistent overrun), views, guessed topics/tags/
  qualifiers/aspects, used-sources list; sidecar `.json` with term, variants
  tried (+match counts), topic label, views, guesses, meetings (pair_id/
  sids/meeting_date/source_refs), newsletters (path/date), provenance block;
  slug sanitisation + collision suffix; verify with the unit test rendering a
  synthetic run to a tmp out dir (both files exist, JSON carries every
  prompt-grounded source, over-budget story triggers the regen path with a
  mocked chat).
- [x] 4.2 Implement the end-of-run summary report (per term: matched /
  filtered / kept / stories written / failures) and exit semantics (0 unless
  nothing succeeded); verify with the unit test asserting the summary table
  and exit codes from synthetic run results.

- [x] 4.3 Apply evidence-level addendum: story-write prompt distinguishes
  proposals (request stage) vs public arguments (newsletter) vs actual
  decisions (response/grounding + meeting docs) with inline provenance per
  claim; evidence digest labels statement lines with German stage roles;
  re-sync the `story-write` registry entry, verify with unit tests (prompt
  markers + registry drift guard), then re-run all 6 default terms fresh
  into `stories/`.

- [x] 4.4 OLC fallback: when the summary-model call fails (dummy/429/
  unparseable after retry), `call_llm` retries via `KgRemote("olc")`
  (registry-identified `.olc` call_id, effective model reported in
  provenance); env knobs `RISKI_STORY_LLM_SLEEP`/`_RETRY_SLEEP`/
  `RISKI_STORY_OLC_FALLBACK`; verify with mocked unit tests, then finish
  the outstanding terms.
- [x] 4.5 DeepInfra second fallback: after OLC, `call_llm` retries via
  `KgRemote("deepinfra", chat_model="openai/mistralai/
  Mistral-Small-3.2-24B-Instruct-2506")` (`.di` call_id suffix, model in
  provenance as `deepinfra:<id>`, key chain `DEEPINFRA_KEY`→`EMB_KEY`);
  live probe returned fenced JSON (handled by the parser); mocked chain
  tests added; env knobs `RISKI_STORY_DI_FALLBACK`/`RISKI_STORY_DI_MODEL`.

## 5. Live run, docs and suite

- [x] 5.1 Smoke-test against live data with `.venv/bin/python`:
  `kaiserstrasse` alone (Umlaut variants contribute matches — check per-
  variant counts), full default term list run; confirm `stories/*.md` +
  `stories/*.json` pairs, summaries listing actually used pairs/files, failed-
  term containment, and readonly-only DB access (readonly role, SELECTs).
- [x] 5.2 Add `docs/kgTopicStories.md` (pipeline, variant policy, output
  contract, cost posture) and crosscheck `docs/kgMigrateKnit.md` inspection
  section vs the new tool's docstring; verify the documented command runs as
  written; git-ignore `stories/` (repo `.gitignore` entry).
- [x] 5.3 Run `.venv/bin/python -m pytest src/tests -m unit -q` and the new
  test file specifically; confirm both green and no existing tests broken.
