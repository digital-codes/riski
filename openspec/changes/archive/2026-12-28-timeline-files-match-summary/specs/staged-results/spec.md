# Spec Delta

## ADDED Requirements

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
