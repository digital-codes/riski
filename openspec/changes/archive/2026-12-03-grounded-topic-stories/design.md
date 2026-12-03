# Design

## Context

kg groundings and statements live in PostgreSQL (readonly access via
`src.db.get_engine(readonly=True)`); free-text hits come from the text-cast
ILIKE semantics already proven in `scripts/kgJsonbSearch.py`. German spelling
splits candidates: `kaiserstrasse` (ASCII) and `kaiserstraße` (Umlaut) are
orthogonal token-wise — every term needs all orthographic variants by
default, in both kg tables and the newsletter corpus. The summary LLM is
reached through `src.remote.chat()` (its default model resolves to the
configurable `SUMMARY_MDL`), which enforces strict prompt identification:
every call needs a `prompt_id` registered in `config/instruction_prompts.json`
(with a `source` file pointer) and a `call_id` `<script>.<function>.<index>`;
unidentified calls are refused under `REMOTE_PROMPT_ENFORCE=strict`. The
newsletter corpus lives outside the repo (`/mnt_ai/data/ka_data/
ka_aktuelles/output/`: `YYYY-MM-DD/<slug>.md`, title in the filename, date in
the directory) and is explicitly non-authoritative, its location and format
may change. Prompts and answers stay German (project design; council domain
language).

## Goals / Non-Goals

**Goals:**

- One manual command per (default or custom) term list that ends with
  reviewable story files + source JSONs under `stories/`.
- All orthographic term variants searched by default, both directions, for
  groundings, statements-join and newsletter matching.
- Evidence discipline: story grounded only in collected facts/excerpts;
  JSON lists exactly the meetings/documents fed to the prompt.
- Read-only DB; local writes confined to the output directory.

**Non-Goals:**

- No writes to the kg layer, tag assignment store or prompt behaviour of the
  product; guessed tags are operator evidence, not published assignments.
- No performance engineering (sequential scans, full-corpus newsletter scan
  per term are acceptable).
- No stable-standing service/cron integration — manual invocation only.
- No vector/semantic search; substring + LLM relevance verdicts suffice.

## Decisions

- **D1 — Placement and reuse**: `scripts/kgTopicStory.py` imports the search
  helpers from `scripts/kgJsonbSearch.py` (loaded via `importlib` since
  `scripts/` is not a package) for escape/pattern/query construction, then
  adds: variant expansion, statements join, newsletter scan, LLM stages, and
  output writers. Alternative (new src/kg module) rejected: manual operator
  tool like the other scripts/ utilities.

- **D2 — Orthographic variant expansion** (`build_term_variants`): pure
  function returning, for a term: the term itself, ASCII ↔ Umlaut mappings
  in both directions (ae↔ä, oe↔ö, ue↔ü, ss↔ß — with `ue`/`oe` handling that
  avoids double-mapping controversies by replacing single characters only),
  and Unicode composed-decomposed variants (NFKC/NFKD of the original).
  Deduplicated, order-stable list; every SQL/newsletter match uses
  `ILIKE` across all variants (OR of per-variant predicates; escape rules
  unchanged). The run report and the JSON name which variants contributed
  matches. `--no-variants` opts out. Rationale: the user's live evidence
  (`kaiserstrasse` → 0 rows, `kaiserstraße` → rows) makes silent misses
  unacceptable; direction-independent expansion also covers a future
  operator typing `kaiserstraße` while payloads store `strasse`.

- **D3 — Grounding + statements collection**: per term, grounding rows via
  the OR-combined text-cast ILIKE (identity columns selected as in
  kgJsonbSearch); then one statements query
  `WHERE pair_id = ANY(...) ORDER BY pair_id, stage` over the RO engine.
  Statement fields (`meeting_date`, `topic`, `author`, `actor`,
  `source_refs`, `document_id`, requested action, cost fields) plus the
  grounding facts form the per-meeting candidate. Candidates dedupe by
  `pair_id` (one meeting = one candidate; multiple grounding rows for the
  same pair collapse). Anonymous big-IN lists are parameterised
  (`:ids` per psycopg `ANY`).

- **D4 — Newsletter scan** (`collect_newsletter`): glob
  `<newsletter-dir>/YYYY-MM-DD/*.md`, read each file (UTF-8, tolerant
  `errors=replace`), match any variant case-insensitively, group by
  directory date; timespan filters `--from/--to` (ISO date) apply to the
  directory date and meeting dates alike. Each article enters the LLM stage
  as a trimmed excerpt (title from filename slug, path, date, first ~600
  chars around the first match). Missing directory → warning + empty
  contribution list, run continues. `--newsletter-dir` override; the glob
  pattern is a module constant so future layout changes are a one-line fix.

- **D5 — LLM stages, all registry-identified and temperature 0**:
  1. `story-relevance-filter` (user msg: term + candidate digest list →
     JSON array of verdicts `{pair_or_doc_key, related: true|false, area:
     "<10 words>"}`; unrelated dropped; areas with >cap candidates merged by
     the same call, default cap 3 areas/term),
  2. `story-views` (per area: facts digest → JSON `{"views": ["Kosten",
     ...]}`; seed palette offered in the prompt, 2–3 selected as an educated
     best guess),
  3. `story-write` (per term+area: full evidence digest + views → German
     story markdown + `{"topics": [...], "tags": [...], "qualifiers":
     [...], "aspects": [...]}` guesses; prompt demands grounding-only
     statements, an evidence-level separation rule — proposals vs public
     arguments vs actual decisions, each with inline provenance tags — a
     hard length budget of ~2 A4 pages (≈1000 words / ≈1300–1500 tokens
     German), AI-generiert + newsletter disclaimer block). The evidence
     digest feeds this contract by labelling every statement line with its
     stage role in German (request → „Antrag/Vorschlag", response →
     „Verwaltungsantwort", grounding → „verifizierte Sachdaten") and every
     newsletter line as „ungenutzer/öffentliche Kommunikation
     (nicht-authoritativ)".
  All responses are JSON-only per prompt; parse via `json.loads` with
  fence-stripping fallback, one bounded retry, else counted skip (D8).
  `call_id` = `kgTopicStory.<stage>.<n>`; llm_debug logging comes for free.
  **Primary-endpoint fallback chain:** when the summary-model calls fail
  (rate limit/dummy response/unusable output after the retry), `call_llm`
  retries the same prompt via `KgRemote("olc")` (OLC_SUMMARY_*), then via
  `KgRemote("deepinfra", chat_model="openai/mistralai/
  Mistral-Small-3.2-24B-Instruct-2506")` (key chain `DEEPINFRA_KEY` env →
  `private.EMB_KEY`, live-probed 2026-12-03) — each registry-identified
  with a call_id suffix (`.olc`/`.di`) and llm-debug logged; the effective
  model is reported per story in the provenance block (`olc:<model>` /
  `deepinfra:<model>` when a fallback answered). Env-tunable sleeps
  (`RISKI_STORY_LLM_SLEEP`, `RISKI_STORY_LLM_RETRY_SLEEP`) absorb provider
  quotas; `RISKI_STORY_OLC_FALLBACK=0`/`RISKI_STORY_DI_FALLBACK=0`
  disable the respective fallbacks, `RISKI_STORY_DI_MODEL` overrides the
  DeepInfra model id.

- **D6 — Story grounding contract**: the `story-write` prompt receives only
  material this tool collected (statement field bags, grounding facts,
  trimmed newsletter excerpts); it is instructed to mention pairs/documents
  inline and to avoid inventing numbers. A length gate sits between the LLM
  and the writer: generated stories are measured against a budget constant
  (`STORY_MAX_WORDS = 1000`, the ~2-A4-page token equivalent — no `max_tokens`
  field is added to the shared `remote.chat()` payload); over-budget stories
  get one trim-and-regenerate pass, after which the shorter version is
  written with a `length_trimmed` provenance flag. The generated markdown
  carries a fixed disclaimer header: AI-generated narrative, kg layer
  authoritative, newsletter excerpts non-authoritative community reporting,
  plus the used-sources list (pair ids, sids, meeting dates, newsletter
  paths).

- **D7 — Output layout**: `<out>/<term>-<topic-slug>.md` + `.json`
  (slugified, ASCII-safe via the variant-normalised label; collisions get a
  counter suffix). JSON content: term, variants tried (+ per-variant match
  counts), topic label, views, guessed topics/tags/qualifiers/aspects,
  meetings list (pair_id, sids, meeting_date, source_refs), newsletters
  list (path, date, excerpt-ref), provenance (model, endpoint, prompt_ids,
  timestamp, candidate counts: matched/filtered/kept). Default
  `--out stories/`; directory created on demand; nothing else written.

- **D8 — Failure containment**: every LLM step tolerated; per-term failure
  (parse/empty/network) → one retry, then skip with counted reason; end of
  run prints a summary table (terms processed, candidates kept/filtered,
  stories written, failures) and exits 0 unless *nothing* succeeded
  (exit 1). DB errors abort only if the RO connection itself fails.

- **D9 — Cost/latency posture**: manual tool; worst case ≈ 6 terms × (1
  filter + ≤3 areas × (1 views + 1 story)) ≈ 30-40 small summary-model
  calls at temperature 0 — same order as one update-pipeline run, no
  indexing/caching needed. `--limit` caps candidates entering the LLM stage
  per term (default 80, deterministic order by pair_id).

## Risks / Trade-offs

- [LLM hallucination into the "story"] → Grounding-only prompt contract,
  disclaimer header, source JSON for every kept fact; operator reviews
  before any further use. Stories are files, never shipped product data.
- [Umlaut variant expansion misses exotic spellings (e.g. `ue` inside
  compound words) or over-matches] → Bounded, documented expansion set;
  per-variant match counts in the report make surprises visible;
  `--no-variants` escape hatch.
- [Newsletter corpus layout drift] → Pattern + directory as constants/
  flags; missing corpus degrades to kg-only stories with explicit marker.
- [Token bloat on many candidates] → Trimmed excerpts, candidate cap,
  one verdict per candidate line; cap exceedances noted in the JSON.
- [Prompt-registry strictness] → Registry entries added in the same change
  as the script that calls them (source pointers reviewed in review gates).

## Migration Plan

Additive: script + 3 registry prompt entries + docs page; delete to roll
back. No DB or pipeline involvement.

## Open Questions

None — variant policy, palette, caps and layout are fixed above and
adjustable via flags/one-line constants.
