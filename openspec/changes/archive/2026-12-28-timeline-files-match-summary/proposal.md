# Proposal

## Why

The timeline card leaks. Its traversal re-derives every packet neighbour of
the ~100 recall seeds (paper→all packet files, agenda-block expansion,
meeting/agenda context) and emits ALL retrieved objects as events —
measured live on "rückbau herrenalber strasse": 87 files in the summary
pane vs 124 of 191 timeline file events that are NOT in the summary pane
(65% noise: documents sharing a Vorlage packet or an agenda block with a
hit, but unrelated to the query). The user reads the timeline as "what
happened around my answer" and gets documents the answer pane never vouched
for. The map already went through the identical hardening
(geo-gating: graph-scope POIs dropped in favour of the summary document
list) — the timeline is the last pane still showing unfiltered traversal
output.

**Data-model check (updated per review)**: `find_related_objects` should be
read as a demonstration of relation retrieval, not as the authoritative set
of relations. The verified relation map (`src/search/graphModel.ADJACENCY`,
live-checked row counts) shows the traversal walks 7 junctions, but the
model carries more — and the context quarter of the timeline is genuinely
blind for some of them:

- `File__meeting__Meeting` (9,631 rows): 9,658 files are meeting-linked
  with NO packet/agenda fallback — the traversal never retrieves their
  meeting context (Niederschrift/protocol-attachment style files).
- `Meeting__invitation__File` / `resultsProtocol__File` /
  `verbatimProtocol__File` (974/297/455 rows, 3,516 endpoints): the
  typed meeting document junctions — invitation, results protocol,
  verbatim protocol — are never walked, although they are the strongest
  meeting-context anchors.
- `Paper__subordinatedPaper__Paper` (394 rows): document series (e.g. the
  bridge-planning series) are not retrieved as paper context.
- `File__paper__Paper` ("mainFile", 27,648 rows): verified non-issue —
  exactly 1 file links exclusively through it (aux duplicates the rest), so
  the packet channel's role stays as-is.
- Empty OParl junctions (`AgendaItem__consultation__*` etc.) are correctly
  not walked — the live route is the FK columns (AgendaItem
  19,211/19,211 meeting, 15,241 consultation).

So the fix is two-sided: (a) the file-event gate to the answer set (the
noise), and (b) the context retrieval upgraded to the verified relation set
(missing meeting/protocol/series context — contexts, not file events).

## What Changes

- **Timeline file events match the summary pane's document set**: file
  events (types `File`/`AuxFile`) in the grouped timeline are restricted to
  the answer set — the same `oparlKey`s the summary pane lists (selected,
  refused or excluded state is irrelevant; the list itself is the scope).
- **Canonical answer-set expansion moves into the timeline stage**: the
  staged `/timeline` call typically runs BEFORE `/summarize`, so the stage
  now performs the agenda-block expansion once per session on its own
  traversal and stores the expanded set in the session result — the
  summarizer picks it up (idempotent, `top_files_expanded`), keeping the
  summary pane and the timeline consistent regardless of request order.
  Both request orders (timeline-before-summary, summary-before-timeline)
  converge to the same file set.
- **Context events are pane-vouched (D5)**: Meeting/AgendaItem/Paper events
  are emitted only when an edge of the traversal connects them — directly
  or via other context objects — to a document of the summary pane (paper
  of a pane file, meeting of a pane document, agenda item of a pane
  TOP-document). File nodes absorb propagation: the meeting of an
  unrelated packet sibling or name-seeded agenda block stays out (measured
  on "fällung platanen": 277 ungated events incl. 105 meetings → 95
  pane-vouched events, 15 meetings on 55 pane documents).
- **Context retrieval follows the verified relation map**: the timeline
  traversal additionally walks `File__meeting__Meeting`, the three typed
  meeting-file junctions and `Paper__subordinatedPaper__Paper` (context
  events only — retrieval-side completion per the ADJACENCY map, not new
  query paths), so a hit file that links to its meeting through any live
  carrier gets its meeting/protocol context on the timeline.
- **kg tag relations stay out of the timeline** (decision): the shared-tag
  channel (`tag_assignments`, `related_by_tags`) is query-scoped relevance,
  but the answer set is the user-vouched boundary — the same decision as
  geo-gating; kg related documents keep surfacing in the hints card.
- **No API contract change**: `/timeline` keeps returning the grouped
  timeline; the session result's `top_files` only gains the block siblings
  it always had after `/summarize`.

## Capabilities

### New Capabilities

- (none)

### Modified Capabilities

- `staged-results`: new requirement on the timeline content scope (file
  events limited to the summary pane's document set; staging order safe in
  both directions; context events unchanged).

## Impact

- `src/search/pgTimeline.py`: `timeline_stage` (expand + filter),
  `build_timeline` (allowed-key gate), factoring of the block-expansion
  core for reuse, and the added context-relation walks in
  `find_related_objects` (per the verified `graphModel.ADJACENCY` map);
  `search_and_build_timeline` monolith path (expansion before filtering).
- `src/search/apiServer.py`: `_ensure_stage2` passes the session through;
  `/summarize` already skips expansion when `top_files_expanded` is set
  (no change expected beyond verification).
- Frontend: none (the fetched timeline simply contains fewer file events
  and, for previously context-blind files, the missing meeting events).
- Specs: delta on `openspec/specs/staged-results/spec.md`.
- Tests: unit tests for the allowed-key gate + expansion consistency +
  context coverage through the new relation carriers; live-DB check
  quantifying the leak before/after and the meeting-context recovery
  for `File__meeting__Meeting`-anchored files.
