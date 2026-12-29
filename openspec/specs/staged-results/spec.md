# staged-results Specification

## Purpose

Delivers search results to interactive clients in stages instead of one
monolithic response: the file list becomes available right after recall, the
timeline after timeline building, and the graph last. Each stage is fetchable
separately by sessionId so the frontend can render progress incrementally.

## Requirements

### Requirement: Staged search pipeline

The search pipeline SHALL execute in three stages per query: (1) recall,
producing the top file list, (2) timeline building, producing the timeline,
(3) graph building, producing the graph. Each completed stage's results SHALL
be stored under the session id and SHALL be fetchable independently of the
later stages, so the file list is available before the timeline, and the
timeline before the graph.

#### Scenario: File list ready before timeline

- **WHEN** the first stage (recall) completes for a query
- **THEN** the top file list is stored under the session id and can be
  returned to the client while timeline and graph are not yet built

#### Scenario: Timeline ready before graph

- **WHEN** the second stage (timeline building) completes for a session
- **THEN** the timeline is stored under the session id and can be returned
  while the graph is not yet built

### Requirement: Staged follow-up endpoints

The API SHALL expose follow-up endpoints that accept a sessionId and return a
single stage's results: one returning the timeline and one returning the
graph. Calling a follow-up endpoint for a stage that has not been built yet
SHOULD trigger that stage's computation for the session. Calling them out of
order SHALL be safe: requesting the graph SHALL also make earlier stage
results available for subsequent requests.

#### Scenario: Single-stage follow-up results
- **WHEN** the timeline or the graph follow-up endpoint is called with a
  sessionId
- **THEN** the response contains exactly that stage's results

#### Scenario: On-demand stage computation
- **WHEN** a follow-up endpoint is called for a stage that has not been
  built for the session
- **THEN** that stage's computation is triggered and its results are
  returned

#### Scenario: Out-of-order requests are safe
- **WHEN** the graph is requested before the timeline was fetched
- **THEN** the graph response is produced and the earlier stage results
  are available for subsequent requests

### Requirement: Timeline file events match the summary document set

The timeline SHALL emit file events only for documents the summary pane's
document set contains — the expanded answer set of the session
(`File`/`AuxFile` events whose OParL key appears in the session's top-files
list after the agenda-block expansion). Whether the user has selected,
refused or excluded a document in the summary is irrelevant: the listed set
is the scope. Context events (Meetings, AgendaItems, Papers) SHALL be
pane-vouched through the document's own OParl semantics: such an event
renders only when an edge of the traversal connects it to a pane document,
directly or through a context chain (Paper → Consultation → Meeting →
AgendaItem). Organization or other hub objects SHALL NOT vouch or bridge
context chains (a consultation's organization connects nearly every
consultation to a body), and a vouched Meeting SHALL NOT fan out to its
unrelated agenda items. File nodes SHALL absorb propagation, so the
meeting or paper of an unrelated packet sibling or name-seeded agenda
block never becomes a context event. The
answer-set expansion SHALL be computed at most once per session and SHALL
converge to the same document set in both request orders (timeline
requested before or after the summary) and in the monolithic pipeline; the
traversal result of the timeline stage SHALL be reused for the expansion
(no second association-table walk).

#### Scenario: One event per document — traversal dedup by sid

- **WHEN** one paper (or meeting/agenda item) is associated with several
  pane documents (one junction row per pair)
- **THEN** the traversal keeps one object per sid and the timeline shows
  ONE event per paper (e.g. paper vo/33952 once, not once per pane file);
  the pane documents' own file events remain the document entries

#### Scenario: Packet sibling files are not timeline events

- **WHEN** an answer file shares a Vorlage paper whose packet contains
  documents the summary pane does not list
- **THEN** the grouped timeline carries no file events for those sibling
  documents, while the paper event itself is kept as context

#### Scenario: Context of an unrelated traversal quarter suppressed

- **WHEN** the name-seeded agenda blocks or packet siblings retrieve
  meetings and papers that no pane document is connected to
- **THEN** those meetings/papers do not render as timeline events (the
  graph stages are unaffected)

#### Scenario: Context chain of a pane document kept

- **WHEN** a pane file's paper leads to its consultation and meeting
- **THEN** the paper, consultation-derived meeting and agenda item remain
  context events (the chain is vouched through pane-vouched nodes)

#### Scenario: Meeting events carry the public session-calendar address

- **WHEN** a timeline event points to a meeting (detail link
  `https://web2.karlsruhe.de/ris/oparl/bodies/0001/meetings/10531`)
- **THEN** the event additionally carries the public web-view address
  `https://sitzungskalender.karlsruhe.de/db/ratsinformation/termin-10531`
  (termin-<meeting number>), and the frontend renders it next to the
  detail link ("Web-Ansicht"); non-meeting events carry no web-view
  address

#### Scenario: Organization hubs do not bridge eras

- **WHEN** two consultations share the same consulting organization (body)
  and only one is chained to a pane document
- **THEN** the other consultation and its meetings stay out of the
  timeline even though both consult the same organization

#### Scenario: Agenda-expanded sibling documents are timeline events

- **WHEN** the agenda-block expansion adds a sibling document to the
  summary pane's document set ("TOP 13.1/13.2" blocks)
- **THEN** that document's file event appears on the timeline

#### Scenario: Timeline requested before the summary completes

- **WHEN** the client fetches `/timeline` while `/summarize` has not yet
  finished
- **THEN** the timeline's file events are restricted to the same expanded
  document set the summary will present, and the summarizer finds the
  expansion already performed (no duplicate expansion, no divergence)

#### Scenario: Context events for pane-anchored objects unchanged

- **WHEN** a traversal retrieves meetings, agenda items and papers through
  carriers a pane document itself uses (packet of the pane file, the pane
  file's direct meeting carrier, its agenda item)
- **THEN** those context events still render on the timeline (the vouching
  only removes objects NO pane document is connected to)

#### Scenario: Meeting context through the direct file carrier

- **WHEN** an answer file links to its meeting via `File__meeting__Meeting`
  and neither a paper packet nor an agenda item anchors it
- **THEN** the timeline still carries that meeting's context (including its
  invitation/results/verbatim protocol documents as context), instead of
  the file arriving contextless

#### Scenario: Paper series retrieved as context

- **WHEN** an answer file's paper is part of a subordinated-paper series
- **THEN** the series papers appear as paper context events (never as file
  events)

#### Scenario: Monolithic pipeline consistent

- **WHEN** a non-interactive consumer runs the three-stage pipeline in one
  call
- **THEN** the returned timeline is filtered with the same document set the
  returned top-files list carries

### Requirement: Search result card layout (search_topic)

The interactive client SHALL render the `search_topic` result view with the
following card order: (1) summary card (once the summary stage delivered;
loading state before), (2) map card — only when geo data is available,
(3) timeline card, (4) network graph card (moved from the former first
position to last). The former top-10-files card SHALL be dropped from the
view. The former unstyled tags/related-documents paragraph block SHALL be
dropped from the view. The summary card SHALL no longer embed the related
section; instead a separate styled related-hints card SHALL follow the
summary card.

#### Scenario: Card order matches the contract

- **WHEN** a `search_topic` query returns files, meta, and geo data
- **THEN** the view shows summary card, then related-hints card (when
  allowed), then map, then timeline, then network graph — no top-10-files
  card and no unstyled tags/related-documents paragraph

### Requirement: Related-hints card visibility

The related-hints card SHALL show the refinement chips (kg topic hints the
user can pick to refine the query) and the related documents. It SHALL be
rendered ONLY when the result did NOT find a kg topic with a sufficiently
high score to enable a topical summary (topic focus below the topical
threshold) AND the search delivered NO files ("Verfeinerung & verwandte
Dokumente" is the card for the nebulous case — a real hit list leaves no
room for it). The chips SHALL be presented as interactive options — their
purpose is to give the user hints for refining the search query — not as
document list content.

#### Scenario: Hidden when the search delivered files
- **WHEN** a `search_topic` result carries at least one file in its top-file list (or selected summary files)
- **THEN** no related-hints card is rendered, regardless of related documents

#### Scenario: Hidden when topical summary enabled

- **WHEN** the query matched a kg topic above the topical threshold and the
  summary was generated with topic focus
- **THEN** no related-hints card is rendered (the summary stands alone)

#### Scenario: Shown for unfocused queries

- **WHEN** the query produced no topic focus above the threshold (plain
  search results) and related documents exist
- **THEN** the related-hints card follows the summary card with the
  refinement chips first, related documents second

#### Scenario: Chips are always inside a card
- **WHEN** any chip surface renders (refinement chips, clarification chips, weak-recall chips, follow-up question chips)
- **THEN** the chips are inside a styled card — never naked on the page
- **AND** a new search clears previously displayed chips with the other panes (no stale chips below a newer view)

#### Scenario: Chips refine the query (follow-up, not new search)

- **WHEN** the user picks a chip in the related-hints card
- **THEN** a FOLLOW-UP search is issued: the queries from the history are
  included in the query (amended query: prior query + chip topic/example)
  and the thread state is carried, so the server resolves the refinement in
  context
- **AND** a NEW search (the search button / a user-typed fresh query)
  clears the history — the server-side thread starts fresh

#### Scenario: Fetch timeline for a session

- **WHEN** the client requests the timeline for a sessionId whose first stage
  has completed
- **THEN** the response contains the timeline for that session's results

#### Scenario: Fetch graph for a session

- **WHEN** the client requests the graph for a sessionId whose first stage has
  completed
- **THEN** the response contains the graph for that session's results

#### Scenario: Out-of-order request

- **WHEN** the client requests the graph before ever requesting the timeline
- **THEN** the request succeeds and a subsequent timeline request returns the
  timeline for the same session

### Requirement: Per-stage frontend rendering

The frontend SHALL render each result pane as soon as its stage data arrives:
the file list after the first response, the timeline after the timeline
response, and the network view after the graph response. Panes awaiting their
stage SHALL show a loading state instead of remaining empty or hidden until
all data has arrived.

#### Scenario: File list appears first

- **WHEN** a search is started and the first-stage response arrives
- **THEN** the file list pane renders its entries while timeline and network
  view are still in their loading state

#### Scenario: Timeline appears second

- **WHEN** the timeline response for the session arrives
- **THEN** the timeline pane renders its events while the network view is
  still in its loading state

#### Scenario: Network view appears last

- **WHEN** the graph response for the session arrives
- **THEN** the network view renders the graph

#### Scenario: Search failure

- **WHEN** the first-stage request fails
- **THEN** the UI shows the error and does not leave panes in a permanent
  loading state

### Requirement: Summary context prewarm
The recall stage of a staged session MAY prewarm the summary context
(the summary inputs of the fused-first candidates) while the rerank
stage runs. Prewarming performs database reads only — no model or
embedding requests. The summary stage consumes prewarmed entries when
present and falls back to its own fetches otherwise. The summary output
MUST be identical with and without prewarm, and prewarming MUST NOT
change what recall returns.

#### Scenario: Summary identical with and without prewarm
- **WHEN** the same session's summary is produced once with prewarm filled
  and once with the prewarm disabled
- **THEN** the summary text, document list, refused/excluded verdicts, and
  grounding blocks are identical

#### Scenario: Prewarm failure is harmless
- **WHEN** the prewarm fetch fails or a needed key was not prewarmed
  (e.g. the gate kept a file outside the prewarmed set)
- **THEN** the summary stage fetches that input itself and the summary
  completes unchanged

#### Scenario: No remote calls from prewarm
- **WHEN** the prewarm runs during the rerank call
- **THEN** only local database reads happen (never model/embedding
  requests), and the prewarm never delays the recall response beyond the
  rerank wait itself

#### Scenario: Prewarm respects non-session consumers
- **WHEN** the summarizer runs outside a staged session (scripts,
  regeneration consumers)
- **THEN** it behaves exactly as before (no prewarm, direct fetches)
