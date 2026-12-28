# Spec Delta

## MODIFIED Requirements

### Requirement: Database-backed slot vocabularies
Slot vocabularies SHALL be resolvable from a list of value sources: database
queries (table, column, optional filter, e.g. factions from `Person`),
trigram similarity matches against a database table (table, column,
acceptance threshold — resolving a free-text query to the best-matching
rows rather than exact or regex matches), and hard-coded config values.
Loaded values SHALL be normalised (trimmed, lowercased); the user query
SHALL be lowercased before the decoder call. Vocabularies SHALL be loaded
per request (no cache required).

The gremium slot vocabulary SHALL be kind-level: it carries the generic
meeting-body kinds (Gemeinderat, Ortschaftsrat, Ausschuss, Beirat) as hard
config values, not the individual organization names or shortnames. The
gremium choice question SHALL therefore stay below the SystemOne
choice-option limit (chunking remains as a safety net); concrete meeting
bodies SHALL be resolved from the query text at resolve time instead.

#### Scenario: Councils come from the database
- **WHEN** the gremium slot vocabulary is built
- **THEN** it contains the generic kinds (e.g. "gemeinderat",
  "ortschaftsrat", "ausschuss", "beirat") and no per-body organization
  names or shortnames — individual bodies no longer enter the choice
  question, they are resolved from the query text

#### Scenario: Choice question carries kinds only
- **WHEN** the decoder questions are built
- **THEN** the gremium slot choice question offers exactly the kinds as
  options, as a single un-chunked question while the kind count stays
  below the 26-option limit

#### Scenario: Case-insensitive matching
- **WHEN** the query contains mixed-case or the vocabulary contains names with
  leading whitespace (" CDU-Fraktion")
- **THEN** matching is performed in normalised lowercase space and still
  succeeds

#### Scenario: Trigram source resolves free text to table rows
- **WHEN** a slot declares a trigram source (e.g. the `location` slot against
  `Street.name` / `District.name`, or the gremium slot's body resolution
  against `Organization`) and the query contains an approximate or embedded
  name ("was passiert am freidrichsplatz", "letzte sitzung
  umweltausschuss")
- **THEN** the slot resolves to the best-matching table rows above the
  source's acceptance threshold, with similarity scores, instead of requiring
  an exact or regex match

## ADDED Requirements

### Requirement: Gremium body resolution
The concrete meeting body of a gremium-scoped question SHALL be resolved
from the raw query text, independent of the kind-level choice vocabulary.
Resolution SHALL try, in order: configured organization groups (Gemeinderat
sub-organization merge), an exact normalized match of the slot value
(option-selection turns carry full body names), kind-scoped body extraction
from the query with the kind token(s) removed first (deterministic
compound/word containment — a body name word appears as or inside a query
word — for the common case, and kind-scoped trigram word similarity
between organization names/shortnames and the query above the acceptance
threshold as the typo fallback), and finally the broad-kind fallback (all
current organizations of the kind). Matching SHALL be typo-tolerant and
compound-tolerant; a bare kind reference alone SHALL never select a
specific body.

#### Scenario: Named district resolves the Ortschaftsrat
- **WHEN** "was wurde im letzten ortschaftsrat neureut beschlossen?" is
  decoded with kind "ortschaftsrat"
- **THEN** the body "Ortschaftsrat Neureut" is resolved from the query text
  and the answer scopes to its latest held meeting with documents

#### Scenario: Committee embedded in a compound resolves
- **WHEN** "letzte sitzung umweltausschuss" is decoded with kind "ausschuss"
- **THEN** "Ausschuss für Umwelt und Gesundheit" is resolved from the
  compound "umweltausschuss" and the session is scoped accordingly

#### Scenario: Typo-tolerant body match
- **WHEN** the query misspells the district ("ortschaftsrat neuereut")
- **THEN** the best-matching organization above the acceptance threshold is
  still resolved

#### Scenario: Abbreviation resolves via shortname
- **WHEN** the query names a body only by its shortname ("letzte sitzung
  hfa")
- **THEN** the organization whose shortname matches the query is resolved

#### Scenario: Bare kind keeps the broad scope
- **WHEN** "was wurde im letzten ortschaftsrat beschlossen?" names no
  district and no other body-carrying residual text
- **THEN** the scope is all organizations of the kind (no district is
  arbitrarily selected) and the existing several-organizations note applies

#### Scenario: Ambiguous body match reports alternates
- **WHEN** two organizations score within the configured ambiguity delta
  of the best match
- **THEN** the best-matching body scopes the answer and a note names the
  alternates found

#### Scenario: No matching body falls back honestly
- **WHEN** the kind is known but no organization matches the query's
  residual text above the threshold
- **THEN** the answer falls back to the broad kind scope (or unscoped
  search when the kind itself has no matching organizations), with the
  resolution note visible in the response

#### Scenario: Meeting selection semantics unchanged
- **WHEN** a gremium body resolves via trigram extraction and the query
  carries a month or "letzte"
- **THEN** the meeting selection behaves exactly as before (latest held
  meeting with documents; month filter states emptiness explicitly)
