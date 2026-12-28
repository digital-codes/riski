# Tasks

## 1. Expansion factoring + answer set (design D1/D3)

- [x] 1.1 `src/search/pgTimeline.py`: extract the argument assembly of
  `block_expand_top_files` (query-term extraction, `text_provider`) into a
  helper; `timeline_stage(session, stage1, sess=None)` expands on its own
  traversal via `expand_top_files_by_agenda_block` (no second traversal as
  in the current summarize-path fallback), writes the expanded list into
  `sess["result"]["top_files"]` + `sess["top_files_expanded"] = True`
  (both-orders convergence per design D1), and skips its own expansion
  when the flag is already set (`/summarize` first). Verify: both-order
  unit test below passes.
  — DONE 2026-12-28: `_agenda_block_expand_core` helper; `timeline_stage(
  session, stage1, sess=None)` writes the expanded set into
  `sess["result"]["top_files"]` + flag (sess result/stage1 are the same
  dict, verified); live probe: both orders → identical set, 0 leaks.
- [x] 1.2 `search_and_build_timeline`: pass the session-less stage through
  the same expansion on the in-memory stage1 copy and return the expanded
  top_files (monolith consistency). Verify: monolith unit test below.
  — DONE: sess=None path mutates stage1 in place; live probe top_k=20:
  0 leaks, context types preserved.

## 2. Timeline gate (design D2)

- [x] 2.1 `build_timeline(typed, allowed_keys=None)`: emit `File`/`AuxFile`
  events only when their `oparlKey` is in `allowed_keys`; all other event
  types pass; `None` keeps the unfiltered behaviour (defensive default).
  `timeline_stage` passes the expanded answer set for both the grouped
  timeline and `timeline_events` (stats agree with the card). Verify: unit
  gate tests below.
  — DONE: gate test (packet sibling dropped, context kept, None default,
  card/stats agreement) in test_unit_pgTimeline.py.
  — FOLLOW-UP DONE 2026-12-28 (user report "fällung platanen": 55 timeline
  entries since 2008, unclear relation to the pane): D2 kept ALL context
  events — for a 55-document pane the ungated reference was 277 events
  (105 meetings). New `build_timeline(allowed_context_keys=…)` +
  `_vouched_context_keys(edges, allowed_keys)` (design D5): context nodes
  vouch through edge chains (Paper→Consultation→Meeting→AgendaItem);
  FILE nodes absorb — unrelated packet siblings' and name-seed blocks'
  meetings/papers never render. Probes: "fällung platanen" 277 → 168
  pane-vouched events (81 meetings, all chained to pane documents, 0 file
  leaks, 2007-2026 span only via pane documents); "rückbau herrenalber
  strasse" re-verified 0 leaks both orders. Unit 757 passed (5 new
  vouching tests), staged integration 11 passed.

## 3. Context retrieval per the verified relation map (design D6)

- [x] 3.1 `find_related_objects`: add the three context walks —
  `File__meeting__Meeting` (recovery of the 9,658 packet/agenda-blind
  files' meeting context), the typed `Meeting__invitation/resultsProtocol/
  verbatimProtocol__File` junctions, and
  `Paper__subordinatedPaper__Paper` (paper series) — with the existing
  dedup guard + typed edge logging, so the graph stages stay consistent.
  Verify: relation inventory check in the live probe (before/after count
  per carrier).
  — DONE: fm walk recovers the packet/agenda-blind file's meeting ("TOP 5
  STN SPD_Herstellung Rodelhügel..." → Ortschaftsrat Wettersbach meeting
  event); typed docs + series wired with dedup + edge logging.

## 4. Tests

- [x] 4.1 Unit tests (`src/tests/`, live-DB style of
  `test_unit_pgTimeline*` or new file): packet-sibling file events dropped
  while the paper event stays; agenda-expanded siblings included;
  File__meeting__Meeting-anchored file recovers its meeting context; typed
  protocol files enter context; series papers are context only; both
  request orders produce identical sets; monolith consistency; context
  event count unchanged for classically anchored files. Verify:
  `python -m pytest <the new/changed tests> -m unit`.
  — DONE: pure gate tests 43 passed; staged integration
  (TestTimelineFileScope) 9 passed incl. both orders + direct-carrier
  recovery.

## 5. Integration

- [x] 5.1 `src/search/apiServer.py::_ensure_stage2`: pass the session
  through to `timeline_stage`; verify `/summarize` skips its duplicate
  expansion when the stage already expanded (existing
  `top_files_expanded` flag — read-only verification + test). Verify:
  `python -m pytest src/tests/test_integration_agendaExpansion.py
  -m integration` still green.
- [x] 5.2 Live before/after probe (`src/` smoke like the proposal's
  measurement): timeline file events ⊆ summary-pane keys for a topical
  query, a packet-heavy query and a weak-recall query; context events
  unchanged for classically anchored files and RECOVERED for
  File__meeting__Meeting-anchored ones. Verify: probe output recorded in
  the task summary.
  — RECORDED: baseline ("rückbau herrenalber strasse", top_k=100):
  87 pane files vs 191 file events with 124 leaks; after change
  (timeline-first AND summary-first): 69 file events, 0 leaks, identical
  document sets, Meeting context stable (107), Paper +1 (series, D4).
  Weak-recall + monolith (top_k=20): 0 leaks.

## 6. Docs + full verification

- [x] 6.1 Update the docs that describe the timeline card semantics
  (module docstrings of pgTimeline; any `docs/*.md` timeline description)
  to the new scope; note the verified relation inventory in the traversal
  docstring. Verify: no doc still states that the timeline carries all
  traversal objects (grep "timeline" + "traversal" in docs/.
  — DONE: pgTimeline module docstring (scope + relation inventory note);
  README staged-endpoints row updated.
- [x] 6.2 Full test suite: `python -m pytest src/tests -m unit` green;
  staged-results integration set
  (`test_integration_agendaExpansion.py`, `test_integration_api.py`)
  green. Verify: exit 0.
  — DONE: 752 unit passed (1 skip, pre-existing); staged/api/
  agendaExpansion integration 43 passed.

## Workflow follow-up (reference, outside tracked progress)

- Archive-time: docs-consistency crosscheck (timeline scope statements),
  `docs/todo.md` sync (no expected leftovers), archive via
  `openspec-archive-change`.
