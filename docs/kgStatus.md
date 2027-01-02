# kg pipeline — status & resume guide

**Last checkpoint:** 2026-11-17 ~22:33 (end of session, change
`kg-statement-extraction`, schema spec-driven, **13/18 tasks complete**).

## Current store state (PostgreSQL kg layer — change kg-store-postgres-cutover)

*Updated 2026-11-18 ~11:00 — bulk extraction running (see below).*

| table | rows | notes |
|---|---|---|
| `pairs` | 8,301 | two groups: ~216 response-bearing pairs processed FIRST, then the response-less mass; checkpoint-commits every 5 pairs |
| `pair_documents` | full input-doc lists per pair; response role = verified protocols (267 pairs) |
| `file_meta` | chunk counts per paired doc |
| `pair_links` | 259 consecutive history links (design D10) |
| `pairs.pre_stage` | 259 pre-stage flags |
| `statements` | `author` 17,718 · `link` 474 · `request`/`response` growing with the bulk run |
| `crosschecks` | d3:2b SystemOne verdicts (noul) — task 6.1 done, extension runs on demand |
| `file_tags` | vector-tier tags (50-doc sample, threshold 0.55) |
| `tags` | 23 ris-ki tags with German descriptions |

Key events since the last checkpoint:

* **d3:2b integrated via `POST /v1/systemone`** (the model's ONLY
  serving route — chat/generate/completions unsupported by design, see
  https://ollama.com/library/d3): cross-checks 9/9 + 10/10 passed with
  noul scores ≤ 0.18. Language-model fallback kept (`--verdict-model`).
* **Response-document mass found** (`File__paper__Paper`, 3,346
  papers): kgProtocols structural path B + session-date guard + outcome
  derivation from protocol wording → 267 verified-response pairs
  (details in `docs/kgProtocols.md`).
* **Ballot screenshots integrated** (`kgAbstimmung.py`, design D13):
  631 per-TOP vote screenshots attached (with OCR-clipped-digit
  cross-checks vs the textual outcome; `pair_documents.verify_note`
  carries the detail) → **792 pairs with response docs**;
  `docs/kgAbstimmung.md`.
* **Extraction order**: response-bearing pairs first (user decision);
  restart commands below.

Stats JSONs: `results/kg_identification_stats.json`,
`results/kg_protocols_stats.json` · run logs:
`results/kg_statements_run.log`, `results/kg_statements_run2.log`.

## Verified ollama facts (important for resume)

* Runner context must be bounded: `kgRemote` uses **native**
  `/api/chat` with `options.num_ctx` (default 16384; smoke tests at
  8192). A hot model with 80k ctx eats 15.9 GB VRAM — unload first:
  `curl -s localhost:11434/api/generate -d '{"model":"<m>","keep_alive":0}' -X POST`
* **Stop the previous model before switching** — concurrent hot models
  share GPU/CPU and stall everything.
* Extraction model (2026-11-18, user decision): **local ollama is
  retired for kg** — everything runs on the OLC cloud models:
  extraction `gpt-oss:20b-cloud` (OLC_SUMMARY, ~3–6 s/pair, concise
  German), cross-check verdicts `metis` via greenpt SYSONE_URL (SystemOne —
  **switched 2026-11-18: same protocol, half the OLC_SYSONE cost,
  verified on 8 live pairs — 7/8 identical verdict directions, the one
  deviation a borderline 0.548/0.158 case**),
  tagging `clef:27b-cloud` one-call-all-tags. NOTE the terminology
  (2027-01-02): the TAGGER route `--endpoint olc` genuinely rides the
  ollama cloud; the DECISION route in the kg chain is now named
  `decision` (greenpt metis via private.py SYSONE_*; 'olc' remains its
  deprecated alias). `--endpoint olc` is the
  scripts' default; german-only output is enforced in the prompts
  (the earlier mistral runs mixed English otherwise). Local candidates
  remain documented for history + `kgModelSelect --include-local`.

## Resume — the bulk statements run (task 5 continuation)

**Running since 2026-11-18 10:46** (`results/kg_statements_run4.log`,
PID file `results/kg_statements_run.pid`): response-bearing pairs
first, then the rest; `--commit-every 5` keeps every interruption loss
below 5 pairs. Monitor with:

```bash
tail -f results/kg_statements_run4.log
python -m src.kg.kgStats   # or quick check:
python3 -c "from src.kg.kgStore import KgStore; s=KgStore(); print(s.pair_counts_by_status())"
```

**Restart after new protocol attachments** (the queue is built at
start; new response pairs need a restart to join the front):

```bash
kill $(cat results/kg_statements_run.pid)   # stops at next checkpoint
# restart:
nohup .venv/bin/python -m src.kg.kgStatements \
      --model mistral:latest > results/kg_statements_run4.log 2>&1 &
```

**Cross-check a batch anytime** (concurrent with extraction; store has
busy_timeout 120 s):

```bash
python -m src.kg.kgCrossCheck --limit 20 --tuning-report --iteration <n>
```

## HF endpoint evaluation (2026-11-19) — tried, not adopted

HF_SUMMARY (Nemotron-30B) is chat-parity with OLC; HF_SYSONE (vllm-d3)
refuses states >512 tokens (batch size). Full analysis:
`docs/kg-hf-evaluation.md`. Cost lever: the decision model (SystemOne
volume), not the LLM chat — metis (greenpt) was selected for price.

## Cookies (2026-11-20): our app sets none

The cookie warnings in the browser console are all
`TS01ea880d`-class — an F5/BIG-IP load-balancer session cookie emitted
by **web1.karlsruhe.de itself** when the related-document download
links are opened. Verified live: `curl -I` on a RIS file URL shows
`Set-Cookie: cookiesession1=...`; our API (/health, /search,
/followup) sets zero cookies, same for the frontend. Nothing to fix
in riski — they are user-triggered third-party cookies.

## Field-level failure flags (2026-11-20, running)

`kgFlagFailures.py` attaches per-field failure flags to statements
(`_flags` marker + `_flagged` note block inside `fields_json`; suspect
VALUES blanked — hallucinated facts cannot stand as field values).
Modes: hallucination / date-mismatch / cost-misattribution /
executor-mismatch / other. Full pass over the 277 failed pairs running
(`results/kg_flagfailures_run1.log`); kgExport exposes the blocks, the
next `kgMigrate --apply` syncs them to the PG `kg_statements.fields_json`.
The three quality infrastructure layers now in force:
1. pair level — crosschecks.verdict/reason (D12/D14 loop)
2. statement field level — `_flags`/`_flagged` (this layer)
3. attachment level — `pair_documents.verify_note` (kgProtocols/kgAbstimmung OCR gates)

## ARCHIVED: kg-statement-extraction (2026-11-20)

The prototype change completed all 22 tasks and is archived as
`openspec/changes/archive/2026-11-20-kg-statement-extraction/` — its
behavior now lives in the main specs
(`openspec/specs/kg-pair-identification/` +
`openspec/specs/kg-statement-extraction/`). The SQLite producer is
fully migrated to the `kg_*` PostgreSQL layer
(`kg-postgres-integration`, complete — the riskiUpdate orchestrator
wiring stays deferred until `unified-update-pipeline` lands; interim
phase verification via `scripts/kgUpdateVerify.py`).
Result snapshot: 8,301 pairs / 15,400 statements / 52,912 kg-topic
tags / 8,094 cross-checks (7,708 passed).

## Provider status (2026-11-19, operator "provider check")

| provider | route | status | kg use |
|---|---|---|---|
| ollama local | :11434 | **DOWN** (shutdown after model retirement) | none needed |
| ollama.com cloud | OLC_* | ✓ up (models 24, chat 1.6 s, sysone clef 0.8 s) | extraction + clef verdicts |
| greenpt | SYSONE_* metis | ✓ up (0.2 s) | inline cross-check verdicts |
| HF endpoints | HF_* | HF_SUMMARY 503 (paused again), HF_SYSONE endpoint itself unresolvable (404 unknown-host) — likely deleted/paused | none (evaluation doc: not adopted) |
| CCLLM | glm-5.3 cloud | ✓ up (1.1 s) | kgTune failure diagnosis |

## Failure diagnosis (2026-11-19, D14)

Failed cross-checks are re-examined by `kgTune.py` via the dedicated
**CCLLM** route (reason + system_issue class); verdict upgrades and
prompt-reset flow per `docs/kgTune.md`. `KgRemote.systemone()` retries
429s (shared endpoint with the tagger). Operational lesson: long-lived
background loops must start with `setsid` (shell aborts killed two
batches) and every bulk script needs its retry-loop wrapper.

## Tagging: SystemOne one-call tier (2026-11-18)

`kgTagSystemOne.py` assigns ALL 23 ris-ki tags in a single
`/v1/systemone` call per document (noul score 0..1 = tag confidence,
default threshold 0.5) plus qualifier sub-questions (Neubau / Sanierung
= reconstruction / Erweiterung / Rückbau / Ausbau for the construction
tags). Verified on a 20-doc sample: 17 tagged, 37 assignments, high
confidences (0.91–0.96), plausible topics (Rahmenplan → city
development 0.96, Sanierung qualifier 0.94). Endpoint `olc` ≈ 1.1–4 s
per doc (≈ 4.4k input tokens); `ollama` local d3:2b works but is much
slower (24 s, poor token packing). Cross-check extraction verdicts use
the same SystemOne route.

```bash
python -m src.kg.kgTagSystemOne --endpoint olc          # bulk (resumable)
python -m src.kg.kgTagSystemOne --endpoint olc --limit 50
python -m src.kg.kgTagSystemOne --min-confidence 0.6     # stricter re-run
```

## Pipeline order (all stages idempotent/resumable)

```bash
python -m src.kg.kgIdentify          # 1. pair discovery        (8301+ pairs)
python -m src.kg.kgEscalate --tier 2 # 1b. regex outcome fill
python -m src.kg.kgChains --db       # 1c. pre_stage + links    (D10)
python -m src.kg.kgProtocols         # 1d. verified protocols
python -m src.kg.kgAuthors           # 2. party authors
python -m src.kg.kgTagSystemOne --endpoint olc  # 3b. tagging (bulk-ready)
python -m src.kg.kgStatements        # 4. statements (nemotron backend,
                                     #    change: nemotron-import)
python -m src.kg.kgCrossCheck        # 5. round-trip check      (inline per run)
python -m src.kg.kgModelSelect       # 6. model comparison      (report per flip)
python -m src.kg.kgExport            # 7. JSON export
python -m src.kg.kgStats             # stats report refresh
```

## Verification trail (completed; hides the stale build checklist)

The former building checklist (tasks 6.1/7.1/7.2/8.1/8.2 — kgCrossCheck,
kgModelSelect, kgExport, end-to-end run) is all implemented and verified
in production (changes kg-statement-extraction → nemotron-import; the
2026-12-03 `riskiUpdate` full-flow run is the end-to-end evidence). The
stale TODO rows were hidden here deliberately so the open item list is
not duplicated: live unfinished items live in `docs/todo.md` only.
Cross-checked 2026-12-03: kgCrossCheck runs inline per extraction run
(PG `kg_crosschecks` 8,139 verdicts), kgModelSelect carries the
deepinfra leg, kgExport emits the store JSON, grounding published
8,314 records through the gated migrator.

Unit tests: `.venv/bin/python -m pytest src/tests/test_unit_kg_*.py -q`
(44 tests, all green at checkpoint).

## Query threads (2026-11-20, kg-app-integration D7/D8 — implemented)

Thread semantics as the user specified ("Forum am Recht" 4-turn
scenario, budget at 5):

- **Chips mode entry**: (a) weak recall — matched-entities max score
  < 0.025 (KG_RECALL_FLOOR; calibrated: topical 0.04+, gibberish
  0.016), (b) /ask with a non-thematic intent or empty results. Server
  returns exactly 5 vocab topic chips + präzisieren hint, cards
  suppressed, thread fresh with origin="chips".
- **Chip pick** amends the query (topic + example) and starts a normal
  search — normal cards; a new thread record is created there with
  origin "search", turn 1.
- **Followup classification** `pgIntentRouter.classify_thread_turn`:
  raw-case proform heuristic ("hat das" clause-final, "dem
  zugestimmt" proform + lowercase verb continuation; "das Forum" with
  capitalized noun = determiner); secondary no-topic-fire + low
  router confidence. `topic_focus_for_query` fires on almost anything
  (verified: even gibberish maps some topic at ~0.4) so the topic
  vector alone is NOT a thread-break signal; case-sensitive anaphora
  is the primary rule — fully-lowercase input prefers followup.
- **Concat** (updated by change: fix-followup-topic-chain): the topic
  chain — queries since the last break, ≤ `THREAD_WINDOW` (3) — plus the
  new query, joined with " · ", cap 750 chars; effective query returned
  as `result["query"]`. Earlier topics are never re-searched.
- **Budget**: turn_count >= 5 → new thread + `thread_reset: true` in
  the response (frontend shows inline notice).
- Verified live: 33→69→109 chars concat then break (36), turn 5 →
  reset turn 1; `scripts/test_kg_api.py` 9/9 PASS (incl. forged token
  → 400, chips mode, concat lengths).
- Files: `src/kg/kgFollowups.py` (new_thread/maybe_new_thread/
  advance_thread/effective_query), `src/pgIntentRouter.py`
  (classify_thread_turn/_is_deictic), `src/search/apiServer.py`
  (_thread_turn/_apply_thread_to_result/_apply_chips_mode/
  _thread_chips; SearchRequest+AskRequest gain `thread`),
  `app/src/components/WorkPage.vue` (thread state, chips sheet,
  "Neues Thema ⟲"), `app/src/api.js` (thread pass-through).

## Tag mirror retirement + gated kg import (2026-12-02, kg-tuning-import)

`kg_tags`/`kg_qualifiers`/`kg_doc_qualifiers` are retired to schema
`tag_retired` (evidence: `docs/tag_vocabulary.md` — 2,455/2,455
row-level match, exact 23/9 vocabulary pair sets); the migrator imports
tags through a verified phase (`verify_tag_counts`) and materializes
per-pair grounding facts as `kg_groundings` (`verify_grounding_counts`,
`--skip-grounding` available). The retired SQLite staging store is consumed only through the legacy
backfill (`kgMigrate --import-sqlite` — see `docs/kgMigrateKnit.md`). Pre-retirement snapshot:
`riski_agentic_2026-12-02_2325-pre-kgmirror-retire.dump`. Full apply
after retirement: gates green (52,912/52,912 tag keys, `new_rows: 0`),
`migrateTagLegacy --verify` parity True, `schema.sync check` clean.

## nemotron extraction backend + full-flow wiring (2026-12-03, nemotron-import)

Statement extraction integrates the baseline nemotron model
(`NVIDIA-Nemotron-3-Super-120B-A12B`, DeepInfra — benchmark winner of
the 2026-11-29 pipeline gate): named `deepinfra` endpoint resolving
model/parameters from the mirrored extraction config
(`config/extract_defaults.yaml`, corpus `config/corpora/ris-
karlsruhe.yaml`); key chain `DEEPINFRA_KEY` env → private `EMB_KEY`.
Smoke green (models list, JSON chat, German). Ollama stays the offline
`--endpoint` default; OLC remains the fallback cloud route. Statements
carry `extraction_meta`, grounding facts carry `model`/`provider`
provenance; grounding rows for the pre-nemotron statement pairs were
backfilled model-free (`--grounding-only`: 8,269 emitted, re-run no-op).
Published 2026-12-03 total: **8,314 kg_groundings** — 8,269
`backfill/backfill` + 45 nemotron rows from the first live full-flow
run (46 new pairs extracted against the deepinfra backend; grounding
gate green, `pair_only: 13`, failures 0). Fix shipped with the change:
the emission handler's `sqlite3.Row.get("confidence")` AttributeError
had silently voided grounding rows on every live statement run (tests
used dicts) — `_pair_confidence` now handles rows. The kg chain is now the
`grounding` phase of the one-command update flow (`src/riskiUpdate.py`
→ `scripts/kgUpdateVerify.py`, statements pinned `--endpoint deepinfra`,
`--statements-endpoint` overridable); new documents only at every layer.
Tags-phase leftover removed: pgCategorise's dead `File_tags_assoc`
existence gate replaced by the unified-store `source='llm'` skip via
`file_tags_assoc_compat` (12,140 files that were re-classified nightly
are skipped again).
