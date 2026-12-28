# Proposal

## Why

The gremium slot of the `ask_gremium_recent` intent option-fills every
meeting body verbatim from the database: today the decoder's
`slot_gremium` choice question carries **31 options** (7 Ortschaftsräte,
~20 Ausschüsse/Beiräte, Gemeinderat entries, plus the generic hard
values "ortschaftsrat"/"ausschuss"). That is at the SystemOne EU
26-option choice limit (it only survived the 2026-12-27 episode via
chunking; todo §15), it bloats every `/ask` round-trip, and it encodes a
fixed body taxonomy in the decision-model protocol where only a handful
of *kinds* semantically differ. The specific body is almost always
already named in the query ("sitzung ortschaftsrat durlach",
"sitzung umweltausschuss") — the project already resolves free-text
locations against DB tables with `pg_trgm word_similarity`
(`add-location-intent`), and that mechanism is a natural fit for
meeting bodies.

## What Changes

- **Gremium kind vocabulary**: the `gremium` slot sources shrink to the generic
  kinds — "Gemeinderat", "Ortschaftsrat", "Ausschuss", "Beirat"
  (4-5 choice options instead of 31). "Gemeinderat" stays a unique
  first-class target (Gemeinderat + its DHH sub-organisation keep the
  existing group semantics). The 26-option chunking machinery
  (`SYSONE_CHOICE_OPTION_MAX`) stays as a safety net but is no longer
  exercised by the production vocabulary.
- **Trigram body resolution**: when the decoded value is a generic kind,
  the concrete body (district for Ortschaftsrat, topical committee for
  Ausschuss/Beirat) is resolved from the raw query via
  `pg_trgm word_similarity` against `Organization` names (and shortnames)
  restricted to that kind — typo-tolerant ("durlach", "umweltausschuss",
  "bauausschuss"), with an ambiguity note and runner-up alternates, mirroring
  the location-slot resolution. No org match above threshold falls back to the
  broad kind scope (all organisations of the kind), as today.
- **Decode-path consistency**: the gremium-date override
  (`_apply_gremium_date_override`) and head-of-chain pre-check
  (`is_gremium_session_query`) keep working against the kind-level
  vocabulary; the body extraction happens at resolve time, not decode time.
- **Slot-filling options unchanged in role**: underspecified requests
  ("letzte sitzung" without a body) still surface the bounded
  `gremium_slot_options` payload; a trigram-resolved explicit body never
  triggers it.
- **Prompt update**: the `intent-gremium-slot-question` registry prompt and
  the intent descriptions describe kinds + query-named bodies instead of
  enumerating bodies.

## Capabilities

### New Capabilities

- (none)

### Modified Capabilities

- `intent-routing`: the "Database-backed slot vocabularies" requirement
  changes for the gremium slot (kind-level choice vocabulary instead of
  per-body values; new trigram body-resolution requirement for meeting
  bodies, kind-scoped, with ambiguity alternates and broad-kind
  fallback); the session-scope related requirements keep semantics.

## Impact

- `src/pgIntentRouter.py`: `resolve_gremium` (query-aware body extraction),
  `IntentRouter.resolve` (passes the query), possibly a new
  `resolve_gremium_body` helper alongside `resolve_location`; no decoder
  protocol change (`build_questions`/`parse_answers` keep working, just with
  a smaller vocabulary).
- `config/intents.yaml`: `gremium` slot sources (kinds) + a `trigram` source
  block (organisation table/columns/threshold/among-kind regex) following the
  `location` slot shape.
- Prompt registry (`intent-gremium-slot-question`): wording update.
- Specs: delta on `openspec/specs/intent-routing/spec.md` (3 requirements).
- Tests: `src/tests/test_unit_pgIntentRouter.py` (vocabulary, chunking tests
  adapt to the small vocab; new body-resolution tests, live-DB gates).
- No DB migration: `pg_trgm` + `word_similarity` are already used; the
  `Organization` table is small (no index needed). No API contract change
  (response shape unchanged; resolved bodies surface in the same
  `gremium`/notes fields).
