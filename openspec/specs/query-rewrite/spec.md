# query-rewrite Specification

## Purpose

Rewrites person-addressing German queries to broader institutional targets
before retrieval and answer composition, so the generative pipeline answers
questions about Gremien, Ämter, Fraktionen and Parteien instead of
individuals. Complements the masked text mirrors: the mirrors remove names
from LLM context, the rewrite removes the *intent* to ask for an
individual.

## Requirements

### Requirement: Static rewrite registry
The system SHALL maintain a static registry of German person-addressing
query patterns in `config/queryRewrites.yaml`, each mapping to the
institutional target phrase `welches Gremium, Amt, Fraktion oder Partei`,
and SHALL apply it at the pipeline entry before any other processing.

#### Scenario: Person-addressing query is broadened
- **WHEN** a query contains a person-addressing pattern from the registry
  (e.g. `"Wer ist in den Umweltausschuss berufen?"`)
- **THEN** retrieval and answer composition receive the rewritten query
  `"welches Gremium, Amt, Fraktion oder Partei ist in den Umweltausschuss
  berufen?"` and the response echoes the original question unchanged

#### Scenario: Rewritten in every entry path
- **WHEN** a query enters via `POST /ask`, the unscoped search fallback, or
  the `/followup` turn (whose question and generated followups also feed
  retrieval)
- **THEN** all entry paths run the rewrite directly after their
  `validate_user_query` sanitation step

### Requirement: Sealed context carries only rewritten queries
Thread chains, effective (concatenated) queries and every sealed state
payload (`q0`, chain entries) SHALL contain only rewritten queries. The
response MAY echo the original question in a display-only field of a
response-local copy; any dict that is stored, sealed, reprocessed or shown
to an LLM SHALL keep the rewritten form. Sealing trace logs SHALL contain
token prefixes only.

#### Scenario: Stored state excludes the original
- **WHEN** a stage-2 endpoint (e.g. `/timeline` or `/summarize`) reads a
  session whose request contained a person-addressing question
- **THEN** the query it acts on (and any LLM prompt built from it) contains
  the rewritten target, never the original question

### Requirement: Initial person-pattern registry
The initial registry SHALL contain, matched case-insensitively and
word-bounded with whitespace-tolerant `\s+` glue between pattern parts, the
families: `wer`; `welche Person|Personen`; `welche Frau|Frauen`;
`welcher/welche/welches Herr|Herrn|Herren`; and
`welcher/welche/welches Mann|Männer`.

#### Scenario: Plural and case variants rewritten
- **WHEN** a query addresses persons in singular or plural form, with
  arbitrary internal whitespace (e.g. `"welche  Personen"`, `"Welcher
  Herr"`, `"welche Frauen"`)
- **THEN** every variant is rewritten to same institutional target

#### Scenario: Non-person queries pass through
- **WHEN** the query contains none of the patterns (e.g. `"Welches Gremium
  beschloss den Haushalt?"`)
- **THEN** the query is returned unchanged (no transformation, no
  metadata)

### Requirement: Single-pass, no cascade
The rewrite SHALL be applied exactly once per query (patterns never
re-match on the rewritten output; `"wer"` and `"welche Person …"` never
chain into a double rewrite), and re-re-running the rewrite on an already
rewritten query SHALL produce the identical string.

#### Scenario: Idempotent re-entry
- **WHEN** a thread-concatenated effective query already contains the
  target phrase (`welches Gremium, Amt, Fraktion oder Partei`)
- **THEN** a second rewrite pass returns the string unchanged

### Requirement: Fail-open and quiet logging
A missing or malformed registry file SHALL disable the rewrite silently
(queries pass through unchanged; no request fails), and the rewrite SHALL
log only pattern IDs and span offsets — never the query text, which may
carry person names.

#### Scenario: Registry broken at startup
- **WHEN** `config/queryRewrites.yaml` is absent or unparsable
- **THEN** the API continues operating with pass-through behaviour and
  logs the defect without failing any request

#### Scenario: Log keeps no payload
- **WHEN** a request with a person-addressing query is answered
- **THEN** persistent log/trace lines capture only pattern id and byte
  offsets (e.g. `wer@0-3`), never the query or its person wording
