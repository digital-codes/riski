# Tasks

## 1. Config: kind vocabulary + trigram source

- [x] 1.1 `config/intents.yaml` — replace the gremium slot's two `db`
  sources with a single `hard` source of kinds `["Gemeinderat",
  "Ortschaftsrat", "Ausschuss", "Beirat"]`; add the `trigram` body-resolution
  source (`tables: ["Organization"]`, `column: name`, `alt_column:
  shortname`, `threshold: 0.4`, `ambiguity_delta: 0.1`, `top_k: 5`,
  `kind_scopes` mapping kind → `(?i)` name regex) following the `location`
  slot source shape, with a comment block explaining kinds vs query-named
  bodies. Verify: `python -c` loads `load_intents_config()` and
  `build_slot_vocab` returns exactly the 4 kinds (deduped vs DB remnants).
- [x] 1.2 `config/instruction_prompts.json` — update the
  `intent-gremium-slot-question` text: the choice names a gremium KIND
  (Rat/Ortschaftsrat/Ausschuss/Beirat) and the concrete body/district is
  taken from the user query. Verify: catalog JSON parses
  (`src/tests/test_unit_prompt_registry.py` green) and the new text loads
  via `get_prompt`.

## 2. Trigram body resolution (`src/pgIntentRouter.py`)

- [x] 2.1 `resolve_gremium(session, term, groups, month, year, query=None)`:
  add the query-driven body-extraction step per design D2 (kind-stripped
  residual query → `word_similarity` against kind-scoped organization
  names + `alt_column` shortname; best row + same-name rows = orgs;
  alternates within `ambiguity_delta` + "mehrere Gremien passend zu …"
  note; below threshold → broad-kind orgs, existing several-orgs note).
  Keep steps 1–2 (groups / exact name) and all meeting-selection semantics
  unchanged; a kind without a config scope or an absent trigram source
  skips the step. Verify: unit tests from 2.3 pass.
- [x] 2.2 `IntentRouter.resolve`: pass the raw query into
  `resolve_gremium` when the gremium slot is present. Verify: unit
  `TestResolve` stays green and the resolve flow builds gremium scope as
  before.
- [x] 2.3 Unit tests (`src/tests/test_unit_pgIntentRouter.py`): body
  selection logic with fake session/rows — bare kind → broad-kind scope,
  district residual → correct body, alternates-within-delta note,
  below-threshold fallback, shortname-only match, absent trigram source =
  old behavior. Verify: `python -m pytest src/tests/test_unit_pgIntentRouter.py -m unit`.
- [x] 2.4 Compound tolerance: `_apply_gremium_date_override` and
  `is_gremium_session_query` match vocabulary terms with a leading
  word-boundary substring (`\b<term>` instead of `\b<term>\b` — German
  compounds like "gemeinderatssitzung"), keeping the date-frame guard.
  Unit tests pin the previously-missed queries ("themen der
  gemeinderatssitzung im april 2026" → override fires with the kind slot;
  "sitzung umweltausschuss im april" → kind "ausschuss"). Verify: new
  tests green, existing override/session tests green.

## 3. Vocabulary/question adaptation tests

- [x] 3.1 `test_unit_pgIntentRouter.py::TestQuestions`: assert the
  production config yields a single un-chunked `slot_gremium` question with
  the 4 kinds as criteria; keep the >26 chunking tests with synthetic
  vocabularies (chunking stays as a guard). Verify:
  `python -m pytest src/tests/test_unit_pgIntentRouter.py -m unit`.

## 4. Live acceptance + calibration

- [x] 4.1 Live-DB integration tests (`TestLiveDb`): trigram body
  resolution against the real `Organization` rows — "ortschaftsrat
  neureut" → OR-Neureut, "ortschaftsrat durlach" → OR-Durlach,
  "umweltausschuss" → Ausschuss für Umwelt und Gesundheit,
  "bauausschuss" → Bauausschuss, shortname "hfa" → Haupt- und
  Finanzausschuss, bare "letzter ortschaftsrat" → all 7 OR orgs. Verify:
  `python -m pytest src/tests/test_unit_pgIntentRouter.py -m integration`.
- [x] 4.2 Threshold calibration: run the extracted-vs-expected pair set
  (all 29 live bodies × their realistic query phrasings incl. compounds
  and one typo each) against real `pg_trgm`; record the result and set the
  final `threshold`/`ambiguity_delta` values + a config comment with the
  calibration evidence. Verify: calibration table reproduced in the task
  summary, config comments carry the checked values.
- [x] 4.3 Decoder parity: through the real SystemOne decoder, the golden
  queries ("was wurde im letzten ortschaftsrat neureut beschlossen",
  "themen der letzten sitzung des bauausschusses",
  "ergebnis der letzten gemeinderatssitzung", "letzte sitzung
  umweltausschuss") decode to `ask_gremium_recent` and resolve the correct
  body + meeting. Verify: live probe run documented (decode JSON + resolved
  orgs/meeting) — statuses of eval rows need no reset (read-only decode).

## 5. Docs + full verification

- [x] 5.1 Update the /ask routing docs (README `/ask` section and any
  gremium-routing prose in `docs/*.md` that states the per-body
  vocabulary/26-option chunking as the current behavior) to describe the
  kind-level vocabulary + trigram body resolution. Verify: no doc still
  states that the gremium choice question enumerates all bodies (grep for
  "31 options"/"slot_gremium" across docs + module docstrings).
- [x] 5.2 Full test suite: `python -m pytest src/tests -m unit` green;
  `python -m pytest src/tests/test_unit_pgIntentRouter.py -m integration`
  green. Verify: exit 0.

## Workflow follow-up (reference, outside tracked progress)

- Archive-time: OpenSpec docs-consistency crosscheck (grep for stale
  statements about the gremium vocabulary/chunking in docs + prompts +
  module docstrings); sync `docs/todo.md` — §15's chunking evidence
  wording ("31 options") gets a follow-up line pointing at this change;
  archive via `openspec-archive-change`.
