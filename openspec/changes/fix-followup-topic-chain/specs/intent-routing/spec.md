# Spec Delta: intent-routing

## ADDED Requirements

### Requirement: Effective query follows the topic chain

The thread state SHALL carry a topic chain: the queries accumulated since
the last thread break. A follow-up turn (nachfrage, deictic fallback, or
option selection with history) SHALL append its query to the chain; a
thread break (fresh topic, user reset, forced turn-budget break, or
rejected state token) SHALL reset the chain to that query alone. When a
turn amends a prior query, the effective search query SHALL be the chain
concatenation — never queries from before the last break.

#### Scenario: Follow-up after topic breaks stays in its topic

- **WHEN** queries 1–2 form a topic chain, queries 3 and 4 are classified
  as fresh topics, and query 5 ("wer leitet es") is classified as a
  follow-up of query 4 ("was ist das stadtarchive …")
- **THEN** the effective search query is query 4 concatenated with query 5
  only; queries 1–3 are not part of the search query

#### Scenario: Multi-turn chain within one topic

- **WHEN** query 2 ("was waren die argumente") is a follow-up of query 1
  ("forum recht warum und wo wird es gebaut")
- **THEN** the effective search query concatenates both queries (existing
  two-turn behavior preserved)

#### Scenario: Break resets the chain

- **WHEN** a turn is classified as a fresh topic ("neues Thema")
- **THEN** the chain resets to that query, and a later follow-up
  concatenates only with it, not with earlier topics

#### Scenario: Forced break and rejected token start empty

- **WHEN** the turn budget forces a thread reset, the user resets the
  thread, or the sealed state token is rejected
- **THEN** the chain starts empty and the query is searched as-is

#### Scenario: Option turn amends its own topic

- **WHEN** a chip-pick option turn follows a prior query with history
- **THEN** the effective search query is the chain concatenation
  (chain + option topic), consistent with text follow-up turns

#### Scenario: Character cap preserved

- **WHEN** the chain concatenation exceeds the configured character budget
- **THEN** it is tail-truncated to the budget (newest content kept)

#### Scenario: Pre-change sealed state opens without chain

- **WHEN** a sealed state token from before this change is opened (no
  chain field present)
- **THEN** the thread opens with an empty chain, the chain rebuilds from
  the next turn, and no error is raised
