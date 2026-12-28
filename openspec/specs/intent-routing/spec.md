# intent-routing Specification

## Purpose

Routes natural-language user questions to appropriate answer handlers using a
fast decision model (SystemOne protocol): decodes the question into an intent
via `config/intents.yaml`, resolves slot vocabularies from the database and
config (exact/regex and trigram free-text sources), derives structured
filters, scopes gremium questions to the correct meeting, and guarantees a
useful fallback (unscoped search or an honest "nothing found") for every
query.

## Requirements

### Requirement: Ask endpoint

The API SHALL expose `POST /ask` accepting a query, an optional sessionId, and
optional search parameters (top_k, signals); it SHALL run the first pipeline
stage (recall) and return the first-stage result contract (top_files,
matched_entities, facets, applied_filters) plus the decoded intent, resolved
slots, and echoed derived filters. The timeline and graph SHALL NOT be part of
this response; clients retrieve them via the staged follow-up endpoints using
the returned sessionId. The endpoint SHALL fall back to plain unscoped search
when the decision-model endpoint is unreachable.

#### Scenario: Routed question returns decoded intent and result

- **WHEN** "was wurde im letzten ortschaftsrat neureut beschlossen?" is posted
- **THEN** the response contains the gremium-scoped first-stage result
  (top_files, no timeline/graph payload), the decoded intent name, the
  resolved gremium/meeting slots, and the derived filters; timeline and graph
  arrive via the staged follow-up endpoints

#### Scenario: Decision model unreachable degrades to search

- **WHEN** the SystemOne endpoint cannot be reached
- **THEN** `/ask` returns plain first-stage results with intent `search_topic`
  and does not fail

#### Scenario: Session id accepted

- **WHEN** a previously returned sessionId is passed
- **THEN** the request succeeds and the session is reused (v1: context is not
  yet consulted)

### Requirement: Intent configuration file
Intent definitions SHALL live in `config/intents.yaml`. Each intent SHALL
define at minimum a unique `name`, a German `description` used as decoder
criterion, and example utterances (`choices`) usable as decoder test cases;
optional routing metadata (handler, answer mode, structured filters) and slot
definitions SHALL be read from the same file. A fallback intent (`search_topic`)
SHALL exist and be used when no other intent matches confidently.

#### Scenario: Harness and router share one config
- **WHEN** the decoder test harness and the `/ask` router load the config
- **THEN** both resolve the same intent names, descriptions, and example
  utterances without duplication

#### Scenario: Fallback intent
- **WHEN** a query matches no specific intent above threshold
- **THEN** the query is routed to the fallback intent and answered with plain
  unscoped search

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

### Requirement: Gremium meeting resolution
Gremium-scoped questions with a relative time expression ("letzter", "letzte
Sitzung") SHALL resolve the named organization and select the most recent
**held** meeting of that organization **that carries documents** (agenda
items or meeting files). Meetings whose documents are not yet published
(scheduled rows with zero agenda items/items/files) SHALL be skipped for
the answer and SHALL be explained in a clear note ("Dokumente für die
Sitzung am <date> sind noch nicht veröffentlicht — zuletzt mit Dokumenten:
<date>").

German month names (+ optional year) in the query SHALL select the target
meeting of the matched organization: "…im September" or "…im September
2026" → the held meeting in that month/year; a month without a year SHALL
default to the current year. When no held meeting with documents exists in
the requested month/year, the response SHALL state so explicitly and SHALL
NOT silently fall back to another month. Scheduled future meetings SHALL
never satisfy "letzte" or a month filter. The resolved meeting SHALL be
reported in the response.

#### Scenario: Latest held meeting wins
- **WHEN** "was wurde im letzten ortschaftsrat beschlossen?" is asked while
  the most recent scheduled meeting of that council lies in the future
- **THEN** the search is scoped to the most recently held meeting

#### Scenario: Latest meeting without documents is skipped
- **WHEN** the most recent held meeting row exists but carries no agenda
  items and no files, and the latest meeting with documents is older
- **THEN** the search scopes to that older meeting and the response notes
  that the newer session's documents are not yet published

#### Scenario: Month without year resolves to current year
- **WHEN** "themen der gemeinderatssitzung im september" is asked in the
  current year and the held September meeting carries documents
- **THEN** the search scopes to the September meeting of the current year

#### Scenario: Month filter without documents stated explicitly
- **WHEN** the requested month/year has no held meeting with documents
  for the organization
- **THEN** the response states that no documents exist for that month
  (with the neighbouring months if known), without falling back

#### Scenario: Unknown gremium falls through
- **WHEN** no organization matches the extracted gremium term
- **THEN** the request is answered with unscoped search and the response
  states that the gremium could not be resolved

### Requirement: Gremium session scopes are head-of-chain minimal views

The `ask_gremium_recent` intent SHALL resolve the gremium kind and the
meeting date (LLM extraction with JSON verdict, falling back to the
vocabulary/regex path on failure) and SHALL return ONLY the session
content: agenda topics with their files and the meeting documents —
computed by direct database aggregation, NOT the graph expansion (no
graph is built or attached at all for this intent). No graph, no timeline
card, no summary, no related documents, no refinement chips and no
follow-up questions SHALL be attached to a gremium-session response.
The topic list SHALL expose a popup on each topic with the topic
information (number, name, result, meeting date) and the document links
(download URL). A gremium session query is head-of-chain: the thread/context
state SHALL be reset (new thread, no sealed token flowing from the prior
conversation).

#### Scenario: Minimal session view

- **WHEN** a query resolves to `ask_gremium_recent`
- **THEN** the payload carries topics/files only — no `graph`/timeline card,
  no summary, no `related_documents`/chips, no `followups`

#### Scenario: Head-of-chain resets context

- **WHEN** a gremium session query follows a prior conversation
- **THEN** the thread restarts (no sealed token from the previous topic)

#### Scenario: Gremium and date extraction

- **WHEN** the query names a gremium kind and a date ("gemeinderat im
  april 2026", "letzte sitzung umweltausschuss")
- **THEN** the resolved target indicates that gremium kind and that date
  (relative "letzte" = latest held meeting with documents)

### Requirement: Session file list uses the File's downloadUrl

The meeting-scope (gremium session) answer SHALL assemble every file-list
entry (topic files and `top_files`) with the File row's download URL,
resolved from the file store by the file's OParL id/key. The file's OParL
entry URL (`oparlId`) SHALL NOT be substituted as the value of a file's
download URL: an entry without a resolvable download URL SHALL carry no
download URL (the frontend renders it as plain text), never a metadata
link.

#### Scenario: File with stored downloadUrl

- **WHEN** a session answer's file list contains a file whose File row has
  a download URL
- **THEN** the entry's `downloadurl` equals that download URL (a document
  link, e.g. `…/downloadfiles/…pdf`), not the file's OParL entry URL

#### Scenario: File without stored downloadUrl

- **WHEN** a session answer's file list contains a file whose File row has
  no download URL
- **THEN** the entry's `downloadurl` is absent/None — the OParL entry URL
  (`…/files/<id>`) is not delivered as a download link

#### Scenario: URL stays clickable in the topic popup

- **WHEN** the session topic list renders a file entry carrying a download
  URL
- **THEN** the card links that URL directly for download (no frontend
  fallback to the OParL entry URL is required for the link to work)

### Requirement: Decision-type scoping
Questions asking when/that something was decided ("wann wurde X beschlossen")
SHALL scope the search to decision-type documents and exclude documents whose
controlling meeting lies in the future. The derived filters SHALL be echoed in
the response.

#### Scenario: Beschluss filter applied
- **WHEN** a decision-date question is routed
- **THEN** the search carries a document-type filter restricting results to
  decision-type documents

#### Scenario: Future meetings excluded from decisions
- **WHEN** a document is attached to a meeting that has not taken place
- **THEN** it does not satisfy a decision-date question

### Requirement: Meeting-scoped answer presentation
A gremium-scoped answer SHALL present the resolved session as the answer
center instead of a generic search result: the graph centered on the
resolved meeting including its agenda items with their documents, and the
session's Tagesordnung plus auxiliary files as the primary documents.

#### Scenario: Graph centered on the resolved meeting
- **WHEN** a gremium-scoped question is resolved to a meeting
- **THEN** the graph contains the meeting node, its agenda items, the
  Tagesordnung and auxiliary files, and the agenda items' documents

### Requirement: Meeting-scoped topic summary
The summary pane for a gremium-scoped answer SHALL show a topic list
(agenda items with their files, each clickable) instead of the generic LLM
summary, and the answer SHALL not offer the map.

#### Scenario: Topic list with clickable files
- **WHEN** the meeting-scoped answer is rendered
- **THEN** the summary pane lists the agenda items with their files and
  clicking a file opens it in the detail panel

#### Scenario: No map for meeting scope
- **WHEN** a meeting-scoped answer is returned
- **THEN** the response does not offer georeferenced results and the UI
  shows no map

### Requirement: Meeting-scoped node interactions
Clicking a file or meeting in a meeting-scoped answer SHALL open the
existing detail panel with its links.

#### Scenario: Node clicks behave as before
- **WHEN** the user clicks the meeting node in the answer
- **THEN** the detail panel shows the link to the session's calendar page

### Requirement: Empty-result fallback ladder
When a routed search returns no results, the router SHALL retry once without
the intent-derived filters; if the unscoped retry also returns nothing, it
SHALL return an honest empty response naming the intent, the filters tried,
and the resolved scope so the user can reformulate.

#### Scenario: Over-filtered query retries unscoped
- **WHEN** a decision-filtered search returns zero results but unscoped search
  finds hits for the same topic terms
- **THEN** the response contains the unscoped result and reports that the
  decision filter found nothing

#### Scenario: Truly empty
- **WHEN** neither scoped nor unscoped search finds results
- **THEN** the response is an explicit "nothing found" with the tried scopes
  and no fabricated content

### Requirement: Decoder mode selection
The intent decoder SHALL use one of the SystemOne question modes (`choice`,
`noul` per-intent, `score`) selectable via configuration; the mode and the
model SHALL default to the values configured in `src/private.py`
(`SYSONE_URL`, `SYSONE_MDL`). The decoder test harness SHALL read the same
endpoint/model configuration instead of hardcoding them, and SHALL support
negative test cases (utterances belonging to no intent).

#### Scenario: Harness uses configured endpoint
- **WHEN** the decoder test harness is run
- **THEN** it calls the endpoint and model configured in `src/private.py`

#### Scenario: Negative cases can fall through
- **WHEN** a test utterance belongs to no intent
- **THEN** the harness records the fallback intent as an acceptable answer

### Requirement: Ask UI feedback
The web app search box SHALL call `/ask` and SHALL make the routing outcome
visible: the decoded intent (as a German label), the derived scope as filter
chips, and fallback notes as hint text.

#### Scenario: Routed answer shows its scope
- **WHEN** a gremium-scoped question is answered
- **THEN** the UI shows the intent label and a chip with the resolved
  council and its meeting date

#### Scenario: Over-filtered retry is visible
- **WHEN** the fallback ladder retried unscoped after an empty scoped search
- **THEN** the UI shows the fallback note so the user knows the filter
  found nothing

### Requirement: Ask UI empty state
When the `/ask` response contains an explicit empty response, the UI SHALL
show its message with the tried scope instead of silently rendering empty
panes.

#### Scenario: Honest empty state
- **WHEN** neither scoped nor unscoped search finds results
- **THEN** the UI shows the empty-response message with the tried scope and
  no fabricated content

### Requirement: Ask UI tolerant to plain search responses
The UI SHALL keep working when the routing fields are absent (plain
`/search` responses).

#### Scenario: Tolerates missing routing fields
- **WHEN** the response has no intent/routing fields (e.g. plain search
  contract)
- **THEN** the UI renders results without a route banner and without errors

### Requirement: Topic-follow slot decision (topic_follow)

The intent routing SHALL carry a dedicated follow-up decision as a
configured slot on `search_topic` (name: `topic_follow`, choices: nachfrage
/ neues Thema). The decision-model question SHALL include the previous
query as context ("Frage im Verlauf: {prev_query} — Neue Frage:
{current_query}") and decides per request whether the new request is a
follow-up (no subject of its own, refers to the prior topic) or a fresh
topic. `parse_answers` SHALL expose the structured answer in
`slots["topic_follow"]`. The /ask flow SHALL treat
`slots["topic_follow"] == "nachfrage"` OR the deictic-lexicon fallback as
a follow-up (facet amendment: effective query concat + answer-set
carry-over); anything else is fresh (thread break semantics).

#### Scenario: Pronoun followup detected by the model

- **WHEN** the previous query is "was ist das forum recht" and the new
  query is "wo wird es gebaut"
- **THEN** the topic_follow slot answers "nachfrage" and the effective
  query for the search is the concatenation of both queries

#### Scenario: Fresh topic decided by the model

- **WHEN** the previous query is "terrainkurweg" and the new query is
  "was macht die stadt beim klimaschutz" (a subject of its own)
- **THEN** the slot answers "neues Thema" and the thread resets (no
  carry-over, no concat)

#### Scenario: Lexicon fallback when the slot did not answer

- **WHEN** the slot answer is missing/unparseable but the query starts
  with a deictic proform ("wie viel kostet das")
- **THEN** the /ask treats it as a follow-up via the lexicon signal

#### Scenario: No previous query

- **WHEN** the request carries no thread history (first request)
- **THEN** no topic_follow question runs; the routing decides fresh by
  definition

### Requirement: Follow-up turns keep the search type

A follow-up turn SHALL never change the search type: when the turn amends
a prior query (concatenated request — option selection or nachfrage with
history), the routed intent SHALL be the thread's ORIGIN intent (carried
in the sealed state, defaulting to `search_topic`), not the follow-up
text's own decode. The origin intent SHALL be re-sealed so further turns
keep it. A fresh request (no prior turn) SHALL decode freely.

#### Scenario: Follow-up text decodes to another intent

- **WHEN** the thread started as a topic search ("sanierung
  staatstheater") and the follow-up "wer hat das beschlossen" alone
  decodes to the gremien intent
- **THEN** the follow-up turn routes as the origin intent (`search_topic`)
  with the concatenated query

#### Scenario: Origin intent persists across turns

- **WHEN** a follow-up turn completed
- **THEN** the sealed state carries the origin intent for the next turn

#### Scenario: Fresh request may change the search type

- **WHEN** a request carries no prior thread turn
- **THEN** the decode decides the intent without any pinning

### Requirement: Follow-up questions only for follow-up turns

Follow-up question generation (answer chips) SHALL run only for follow-up
turns — requests that amend a prior query. A fresh request SHALL NOT
generate follow-up questions (there is nothing to deepen yet); its sealed
state is still set so a later turn can open the thread. The frontend
SHALL additionally suppress the follow-up card ("Mögliche Vertiefungen")
next to a real hit list: it renders only for the nebulous case and never
next to a summary over selected files.

#### Scenario: Fresh request without questions

- **WHEN** an initial query returns an answer (e.g. "sanierung
  staatstheater")
- **THEN** the response carries no follow-up questions (generation does
  not run) but carries the sealed state

#### Scenario: Follow-up turn with questions

- **WHEN** a request amends a prior query
- **THEN** the response carries the follow-up questions grounded in the
  answer

#### Scenario: Card suppressed next to a summary with files

- **WHEN** the result view shows a summary with selected files (or a hit
  list)
- **THEN** no "Mögliche Vertiefungen" card renders

### Requirement: Follow-up grounding degrades without breaking the turn

A malformed LLM JSON answer during follow-up question generation SHALL NOT
fail the request: the payload is parsed with one brace-region fallback,
then quote-delimited question strings are salvaged deterministically,
else the questions degrade to an empty list. The sealed-state token
SHALL be sealed regardless of question-generation failures, so the token
chain survives an LLM outage in both /search and /followup.

#### Scenario: Malformed JSON salvaged

- **WHEN** the question generator returns JSON that no parser accepts but
  contains quoted question strings
- **THEN** the questions are recovered from the salvage pass (or are
  empty when none exist); the request does not error

#### Scenario: LLM outage keeps the token chain

- **WHEN** follow-up question generation fails in /search or /followup
- **THEN** the response still carries a fresh sealed state; /followup
  reports `state_refreshed` and empty questions

### Requirement: Follow-up requests are facet amendments

A classified follow-up request SHALL be treated as an AMENDMENT of the
original request within the same topic: the effective query is the
concatenation of the request history with the new input, AND the prior
answer set persists — up to 5 of the prior request's selected documents
(`top_docs` in the sealed context) travel into the next response marked
`via: "aus Ihrer vorherigen Anfrage"`, ranked after the new search hits.

#### Scenario: Facet amendment carries the answer base

- **WHEN** a follow-up request (deictic or low-signal) runs against a
  prior request whose selected documents are in the sealed context
- **THEN** the response's file list contains the new search hits first and
  the prior documents (marked "via") after them

#### Scenario: Follow-up with an empty new search

- **WHEN** the new search part of a follow-up yields no hits
- **THEN** the carried documents remain the answer (no topic jump)

### Requirement: Slot-filling options for underspecified requests

When intent routing decodes a clear intent but a REQUIRED slot cannot be
resolved uniquely (e.g. ask_gremium_recent with no/ambiguous body), the
backend SHALL respond with a structured OPTIONS payload
(`{mode: "options", options: {facet, entries}}`) instead of running an
unscoped or guessed search. The user's selection travels as an `option`
selection and fills the slot deterministically. Options SHALL only be
offered when the residual space is enumerable and small (≤ 12 entries for
the gremium facet); otherwise the pipeline degrades as before.

#### Scenario: "wann war die letzte sitzung"

- **WHEN** the request is decoded as ask_gremium_recent but no body is
  determinable
- **THEN** the response offers the known bodies as options (topic = body
  name, example = its latest held meeting date) instead of results

#### Scenario: Option selection fills the slot

- **WHEN** the user selects a body option
- **THEN** the scoped gremium search runs with an organization filter for
  the selected body

#### Scenario: Options only in bounded spaces

- **WHEN** the ambiguity space exceeds the bound (e.g. too many matching
  organizations)
- **THEN** no options payload; the pipeline behaves as before (unscoped
  search/hint)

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
