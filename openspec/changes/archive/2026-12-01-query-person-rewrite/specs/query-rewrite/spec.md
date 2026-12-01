# Spec Delta — query-rewrite

## Purpose

Rewrites person-addressing German queries to broader institutional targets
before retrieval and answer composition, so the generative pipeline answers
questions about Gremien, Ämter, Fraktionen and Parteien instead of
individuals. Complements the masked text mirrors: the mirrors remove names
from LLM context, the rewrite removes the *intent* to ask for an
individual.

## ADDED Requirements

### Requirement: Person-pattern rewrite before retrieval
The system SHALL rewrite person-addressing patterns in user queries to a
broader institutional target directly after input sanitation, as the first
transformation of the sanitized query. The rewritten query SHALL be what
all downstream stages receive: intent decoding, slot resolution and recall.
Each matching span SHALL be replaced by the registered broader target
phrase for that pattern's grammatical number.

#### Scenario: Single-word pattern
- **WHEN** the query "Wer ist für Klimaschutz zuständig?" is posted
- **THEN** retrieval sees
  "welches Gremium, Amt, Fraktion oder Partei ist für Klimaschutz
  zuständig?" and the original question is echoed unchanged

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
word-bounded, these pattern families, each rewritten to
"welches Gremium, Amt, Fraktion oder Partei":

- `wer`
- `welche Person` / `welche Personen`
- `welche Frau` / `welche Frauen`
- `welcher Herr` / `welcher Herrn` / `welche Herren`
- `welcher Mann` / `welche Männer`

#### Scenario: Person phrase with plural
- **WHEN** the query contains "welche Personen" or "welche Frauen"
- **THEN** the phrase is rewritten to the broad target and the rest of the
  query is untouched

### Requirement: Whitespace-tolerant matching
Pattern matching SHALL treat runs of whitespace (spaces, tabs, newlines)
and leading/trailing whitespace around matched words as equivalent to a
single space, so newlines or double spaces inside a pattern cannot defeat
the rewrite.

#### Scenario: Newline inside the pattern
- **WHEN** the query is "welche\n  Personen waren beteiligt?"
- **THEN** the pattern still matches and is rewritten, with surrounding
  whitespace preserved as-is

### Requirement: Pass-through and single application
Queries without a person-addressing pattern SHALL be returned unchanged.
The rewrite SHALL be applied once per query: the rewritten text MUST NOT be
fed through the registry again by the same request, and the replacement
phrase itself SHALL NOT match any pattern.

#### Scenario: Non-matching query unchanged
- **WHEN** the query "Welches Gremium beschloss den Haushalt?" is posted
- **THEN** retrieval receives the query unchanged

#### Scenario: No cascade
- **WHEN** a query contains the pattern and gets rewritten
- **THEN** the replacement phrase is not re-scanned and the final query
  contains exactly one broadened target phrase per matched span

### Requirement: No raw queries in logs
Rewrite decisions SHALL be logged with pattern id, match span positions and
a character count only. The raw query string and the rewritten string SHALL
NOT be written to persistent logs, because queries may contain person names
that must not outlive the request.

#### Scenario: Rewrite logging
- **WHEN** a query matching a registered pattern is processed
- **THEN** the log entry contains the pattern id and offsets, never the
  query or rewrite text
