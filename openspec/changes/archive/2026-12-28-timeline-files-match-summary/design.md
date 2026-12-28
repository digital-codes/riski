# Design

See proposal.md for motivation. Current flow: stage 1 recall seeds up to
`TOP_K = 100` files; `timeline_stage` traverses the association tables
(`find_related_objects`) from those seeds — with agenda-item name seeds as
block anchors — and `build_timeline` emits EVERY retrieved object as an
event. Packet siblings (paper → all its packet files) and agenda-block
sibling documents therefore enter the timeline although the summary pane
never listed them (live probe "rückbau herrenalber strasse": 87 pane files
vs 124 timeline file events outside it). The summary pane's document set is
the block-expanded answer set — `block_expand_top_files` runs in the
`/summarize` path AFTER the stage-1 payload is out, which is why the
timeline (usually requested before the summary finishes) cannot simply read
it.

## Data-model findings (verified live, relation inventory)

`find_related_objects` demonstrates ONE way to retrieve related elements;
the verified carrier map is `src/search/graphModel.ADJACENCY`. Walking the
junction inventories (`pg_class` row counts live) against the traversal:

| carrier | rows | walked? | role |
|---|---|---|---|
| `Paper__auxiliaryFile__File` | 39,037 | yes | packet files (the file-event noise source) |
| `File__paper__Paper` | 27,648 | NO | mainFile channel — 1 file links exclusively through it; no amendment needed |
| `Paper__consultation__Consultation` | 14,858 | yes | consultation context |
| `Meeting__agendaItem__AgendaItem` | 18,980 | yes | agenda context |
| `Meeting__auxiliaryFile__File` | 6,838 | yes | meeting documents |
| `File__meeting__Meeting` | 9,631 | NO | **gap: 9,658 files meeting-linked without packet/agenda fallback — their meeting context is traversal-blind today** |
| `Meeting__invitation__File` / `resultsProtocol__File` / `verbatimProtocol__File` | 974/297/455 | NO | **gap: typed meeting documents (invitation, results/verbatim protocol) — the strongest meeting-context anchors, 3,516 endpoints** |
| `AgendaItem__auxiliaryFile__File` | 1,157 | yes | per-TOP files |
| `Paper__subordinatedPaper__Paper` | 394 | NO | **gap: paper series** — small, semantically strong (346 rows touch packet-scope files) |
| `Consultation__organization__Organization`, `Paper__underDirectionOf__Organization` | 15,193/13,485 | yes | org context |
| `AgendaItem__consultation__*` and friends | empty (-1) | correctly not walked | OParl import writes FK columns (`AgendaItem.meetingSid` 19,211/19,211, `consultationSid` 15,241; `Consultation.paperSid` 15,012) — matches todo #13's finding |

kg-side relation channel: `tag_assignments` (125,155 rows) +
`related_by_tags` (the hints card's related documents) is query-scoped
relevance — deliberately kept OUT of the timeline (the answer set is the
user-vouched boundary, same decision as geo-gating).

## Goals / Non-Goals

**Goals:**
- Timeline file events (`File`/`AuxFile` event types) = exactly the
  document set the summary pane lists (`result["summary_files"]` keys — the
  expanded answer set), regardless of selected/refused/excluded state.
- Same set in both request orders (timeline requested before or after
  `/summarize`).
- Context events (Meeting/AgendaItem/Paper/Consultation) anchor the file
  events to their OParl dates — and are THEMSELVES pane-vouched (D5): a
  meeting/paper/agenda item renders only when an edge connects it to a pane
  document (directly or via other context objects).

**Non-Goals:**
- No change to the network graph scopes (`documents`/`full` toggle stays).
- No change to the map/geo scope (already summary-gated, change: geo-gating).
- No new query-time scoring of file events (the answer set IS the score
  verdict).
- No API contract changes (`/timeline` shape unchanged; client adapts by
  itself through fewer events).
- No kg-tag-driven timeline events (the shared-tag channel stays on the
  hints card; see data-model findings).
- No traversal rewrite onto `graphModel.ADJACENCY` as a generic walk
  (D4 alternative note).

## Decisions

### D1: The timeline stage owns the canonical answer-set expansion

Dedup rule discovered with the fix (user report, paper vo/33952 rendered
once per pane file): every traversal retrieval that joins a junction table
appends its objects by sid — `Paper__auxiliaryFile__File` returns one row
per (paper, pane file) pair, so a paper shared by two answer files
otherwise enters `related_objects` (and the timeline) twice. All
event-bearing object classes (Paper, Meeting, AgendaItem, Organization)
dedup at append time; the typed edge log keeps the per-file relations.

`timeline_stage(session, stage1, sess=None)` gains the session handle and
runs the agenda-block expansion ON its own traversal result:

1. `find_related_objects` (full traversal, agenda name seeds — as today).
2. Build the expanded answer set by calling the same core
   `expand_top_files_by_agenda_block(...)` the summarize path uses, but
   with the in-hand traversal (no second traversal — the current
   `block_expand_top_files` re-runs `find_related_objects` whenever
   `sess["_stage2"]` is not yet set, which is exactly the timeline-first
   request order).
3. Write the expanded list back into `sess["result"]["top_files"]` and set
   `sess["top_files_expanded"] = True` — the identical mutation the
   `/summarize` endpoint performs, so the summarizer skips its own
   expansion (the existing idempotence flag) and the summary pane's
   document list IS the timeline's allowed set by construction.
4. `/summarize`-first order: `sess["top_files_expanded"]` is already set —
   the stage reads the expanded `top_files` and skips its own expansion.

The monolith (`search_and_build_timeline`) passes no session: it expands on
the in-memory stage1 copy before filtering, then returns the expanded
`top_files` — the summarizer (running afterwards) consumes the same list,
so all three orders agree.

### D2: The gate lives in `build_timeline`

`build_timeline(typed, allowed_keys=None)` keeps every non-file event and
emits `File`/`AuxFile` events only when their `oparlKey` is in
`allowed_keys` (the expanded answer set). `timeline_events` (the stats
payload) is built from the same filtered stream, so the report counters and
the rendered card agree. `allowed_keys=None` keeps today's unfiltered
behaviour (used nowhere after this change except as a defensive default).

- Alternative — filter in the frontend (Vue, drop events not in
  summaryFiles): rejected: /timeline is a public API for other consumers
  too, and the grouping windows would still count phantom events.
- Alternative — restrict the traversal seeds to the answer set only
  (drop name-seed blocks entirely): rejected: the name-seed blocks exist to
  bring agenda-paper context (meetings, TOP numbers) of touched agenda
  items into the answer; the CONTEXT objects are wanted — only the file
  events overreach.
- Alternative — filter only `AuxFile`, keep traversal `File` events:
  rejected — traversal `File` objects beyond the answer set come from the
  same packet expansion (they simply surface under the File type when
  directly associated); the pane set is the only defensible boundary.

### D3: Expansion factoring for reuse without double traversal

The expansion core (`expand_top_files_by_agenda_block`) is already a
standalone function; this change feeds it the traversal in hand and
extracts the argument assembly (query terms, text provider) into a small
helper shared by `block_expand_top_files` (summarize path — keeps its
re-use of `sess["_stage2"]` when present) and the timeline stage. The
summarize path keeps its current `sess["_stage2"]` reuse semantics.

### D5: Context events are pane-vouched (discovered live: "fällung platanen")

D2's first implementation kept ALL context events — for an answer set of 55
documents spread over the whole corpus this still produced 277 events
(105 meetings) whose relation to the pane was unexplainable ("55 entries
since 2008"). Context objects therefore vouch ONLY through the edges:
`_vouched_context_keys(edges, allowed_keys)` starts from the pane file
nodes and vouches the context endpoints of edges they participate in;
context nodes propagate.

**Second refinement (user report, meeting 1545)**: unrestricted context
propagation bridged through ORGANIZATION hubs — `Consultation__
organization__Organization` (15,193 rows) links nearly every consultation
to the body, so `Paper → Consultation → Organization → OTHER Consultation
→ Meeting (Dec 2007, unrelated)` vouched whole other eras. The vouching
walk is therefore relation- and type-aware:

- ANCHOR hop: from a pane file, every carrier vouches the other end
  (Paper/Meeting/AgendaItem).
- CONTEXT chains: Paper→Consultation (its consultations), Paper→Paper
  (subordinated series), Consultation→Meeting/AgendaItem/Paper (FK
  columns), AgendaItem→Meeting.
- HUBS never vouch, never bridge: Organization/Body/Person/Location are
  excluded, and a vouched Meeting does NOT fan out to its other agenda
  items (meetings aggregate hundreds of topics; the papers of unrelated
  TOPs may not ride on a pane document's meeting).

Measured on the exact user query "fällung platanen" (55 pane documents):
277 ungated → 135 pane-vouched events (48 meetings, 47 papers, 40 aux
files), 0 file leaks; the previously-vouched unrelated meeting 1545
(Dec 2007) disappears, while every pane document's own meeting keeps
rendering (direct-carrier spot check: meeting 4370 present).

- The full traversal still SHARES its context objects with the graph
  stages; the gate is a timeline-render decision, not a traversal cut.

### D6: Context retrieval completes to the verified relation set

The traversal gains the three verified context gaps as ADDITIONAL walks
(context objects only — the file-event gate makes them timeline-safe even
though some carriers retrieve files):

1. `File__meeting__Meeting`: the meeting of a hit file via its direct
   carrier (dedup guard as with the packet path) — recovers meeting
   context for the 9,658 packet/agenda-blind files, and their meeting's
   other documents arrive attached to that meeting node (file events from
   this quarter never render, answer-set gate).
2. Typed meeting-file carriers: `Meeting__invitation__File`,
   `Meeting__resultsProtocol__File`, `Meeting__verbatimProtocol__File` —
   invitation + results/verbatim protocol enter the meeting context
   (consistent with the OParl semantics that already typed them).
3. `Paper__subordinatedPaper__Paper`: series papers as Paper context
   (paper events only; series are paper-to-paper, no file carriers —
   gate keeps it naturally).

The dedup/edge-logging conventions of `find_related_objects` apply to all
three (typed edges through the same edge log so the graph stages see the
enriched traversal consistently). Capacity note: sized at thousands of
rows, the additions are bounded by the seeds — no unbounded walking (each
walk joins from the current frontier: seed files → meetings/papers).

- Alternative — rewrite the traversal on `graphModel.ADJACENCY` as a
  generic walk: rejected for this change (behaviour-preserving context
  addition vs traversal rewrite is a project of its own); the ADJACENCY map
  stays the reference for which carriers are live.

## Risks / Trade-offs

- [Stage-1 payload inconsistency: the client's stage-1 raw file list lacks
  the block siblings until /summarize] → pre-existing behaviour (today the
  sibling list also only exists after /summarize); the summary pane — the
  surface the user compares against — is consistent with the timeline by
  construction.
- [Expansion runs at /timeline time (text reads per sibling candidate)] →
  same once-per-session cost the summarize path paid; idempotent via the
  existing expansion flag; the traversal is reused, only the scoring core
  re-runs.
- [Cross-session divergence: exclusion changes after /timeline] → the
  timeline is a stage snapshot by design (staged-results contract); the
  user's selected/refused state was never reflected in the timeline card.
- [Monolith contract grows block-sibling files in `top_files`] → matches
  the interactive behaviour; regeneration scripts get the same answer set
  the summary pane shows.
- [D4 grows the context-event count for previously context-blind files
  (meeting types dominate)] → intended (context events are the anchoring
  dates); measured live in the acceptance probe to stay in the hundreds,
  not thousands, per query (bounded by seed joins).

## Migration Plan

1. Code change (git revert as rollback); no data or API shape change.
2. Live before/after probe per query class (typical topical query,
   packet-heavy query, weak recall) verifying: timeline file events ⊆
   summary pane keys; context events unchanged in count.
3. Unit tests gate the filter, the both-orders consistency, and the
   context-passthrough.

## Open Questions

- (none)
