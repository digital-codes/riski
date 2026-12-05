# Project todo — unfinished items

> Working list of open items, checked by the agent on every session start
> (see root `AGENTS.md`): if this list is non-empty, ask the user whether
> to handle items. Every completed change must sync this list before
> archiving (strike items or update their state). Newest evidence/commands
> per item; keep entries thorough enough to resume cold.

## 1. kgModelSelect nemotron leg on live riski pairs — DONE 2026-12-03

- **Evidence**: `results/kg_model_selection.md` — nemotron leg on 6
  hidden live pairs (statuses temporarily reset to `identified`, then
  restored): 6/6 request + 6/6 response ok, field fill 0.708,
  15.0 s/pair, 0 fails; crosschecks all `passed` with SystemOne noul
  0.137–0.146 (verdict upserts refresh those 6 rows — evidence policy
  respected). Recommendation `nvidia/NVIDIA-Nemotron-3-Super-120B-A12B`
  consistent with the 2026-11-29 ristuning gate → flip evidence is
  complete; `openspec/changes/nemotron-import/` is ready to archive.

## 2. Cheap alternative to the SystemOne route for bulk usage

- **What**: `SYSONE_*` in `src/private.py` (`SYSONE_MDL="metis"`,
  `https://api.greenpt.ai/v1/systemone`) is the decision/verdict protocol
  used by `pgIntentRouter` (intent decoding — **per /ask query, bulk,
  expensive**), `kgTagSystemOne` (document tagging, nightly), the inline
  crosscheck verdicts, and `kgTune` diagnose. Operator 2026-12-03: it is
  expensive; find an alternative for bulk usage. **Limited sets of tests
  may keep using SystemOne** until the alternative lands.
- **Candidates to evaluate** (parity gates required: deterministic
  answers, same noul/choice semantics):
  - `OLC_SYSONE_*` ollama cloud `clef:27b-cloud` (same protocol, budget
    already in use for kg tagging).
  - local `d3:2b` ollama route (known: 24 s/doc, poor token packing —
    only viable if latency budget relaxed for batch jobs).
  - HF `HF_SYSONE` (`vllm-d3-GGUF`) — **rejected for kg** 2026-11-19:
    truncates states >512 tokens (`docs/kg-hf-evaluation.md`); revisit
    only with a chunk-and-aggregate wrapper.
  - a plain chat "verdict" prompt on a cheaper cloud model (lossy:
    loses the noul/choice score contract; needs a mapping layer).
- **Scope**: the intent router is the priority (bulk); kg tagging can
  follow. Do NOT touch the greenpt route for the diagnose/ccllm role.
- **Acceptance**: parity report on a labeled sample (intent labels +
  tagging confidences vs metis baseline), cost per 1k calls, latency;
  documented decision in `docs/` + config switch in `private.py`.

## 2. Ops: OLC (ollama.com) fallback credits exhausted — DONE 2026-12-03

- **What was open**: `KgRemote("olc")` fallback (kgTopicStory fallback
  chain; same budget serves kg tagging) returned `402 Payment Required` —
  ollama.com credits empty.
- **Evidence of resolution**: operator refilled ollama.com credits
  2026-12-03 (`log/llm_debug.log` kgTopicStory.filter.olc @ 18:43:20 was
  the failing call; change `topic-story-term-focus` task 4 noted it).
## 2b. kgTopicStory filter gate: generic terms intermittently all-false — NEW 2026-12-03

- **What**: for umbrella terms (`sanierung`, sometimes `kaiserstrasse`) the
  `story-relevance-filter` LLM (mistral-small, temperature 0) sometimes
  returns `related: false` for every candidate while still emitting one
  ad-hoc area label per candidate (observed: 60 areas / 0 related on 160
  candidates), yielding `stories=0` with `status=ok`. A retry of the same
  run can produce the story (morning run: first attempt all-false, later
  attempt related=true).
- **Candidate fix** (separate change, not urgent): adjust
  `PROMPT_FILTER` so the term itself defines the topical relation instead
  of demanding one cohesive shared theme under ≤3 areas.
- **Evidence**: `log/llm_debug.log` kgTopicStory.filter.1 @ 18:21:48
  (sanierung: 0/160 related) and @ 18:41:58 (kaiserstrasse: 0/160).

## 3. Grounding verification completion (documentation trail) — DONE 2026-12-03

- **Evidence**: kgStatus.md build checklist hidden (all rows verified
  implemented; `kg_crosschecks` 8,139 verdicts carry the inline verdicts,
  kgModelSelect carries the deepinfra leg with a recorded live row,
  kgExport functional, the 2026-12-03 full-flow run = end-to-end). The
  remaining pair-only anchored grounding rows (13 of 8,314) are
  by-design evidence carriers, not a defect; re-anchoring happens
  automatically on pair churn via the gated upsert
  (`kgMigrate --apply --skip-tags`) if sids ever resolve.

## 4. Ops: dev-box interpreter gap for the update pipeline — DONE 2026-12-03

- **Evidence**: project venv `.venv` (git-ignored) created with
  `/usr/bin/python3.12` (3.12.16 — same series as the production
  machine), so the freeze is prod-installable by construction.
  `requirements.txt` is now a pinned `pip freeze` (81 packages,
  `--exclude pip/setuptools/wheel`), regenerated with
  `.venv/bin/pip freeze --exclude pip --exclude setuptools --exclude
  wheel > requirements.txt`. Covers the whole import surface incl. the
  previously missing `spacy`, `nltk`, `pypdf`, `cryptography`,
  `rapidfuzz`, `beautifulsoup4`, `geopy`, `osmium` and the spaCy model
  `de_core_news_md` (pinned as a direct-URL wheel). Verified: all 18
  update-pipeline/kg modules import under `.venv/bin/python` (incl.
  `src.update.pgPiiMask` + `src.update.pgProtocolClassify` →
  `scripts/pii_person_mask`, the two formerly failing phases), and
  `pytest src/tests -m unit` is green (638 passed, 1 skipped).
  README Setup + cron section and the dev-box commands in
  `docs/kg*.md` now use `.venv/bin/python`. Prior workaround
  (`/home/agent/bin/python3.14`) no longer needed.

## 5. `test_integration_updateReport` hermeticity (pre-existing)

- **What**: `src/tests/test_integration_updateReport.py::
  test_report_collects_sync_stats_and_ledger_transitions` fails on clean
  HEAD too (verified via `git stash` A/B, 2026-12-03): the report's
  "Enrichment stages" summary line `teaser: done=0 failed=1 empty=0` is
  absent because the live-DB ledger state cooks the fixture; not
  hermetic, unrelated to any current change.
- **Fix idea**: the fixture should use an isolated ledger stage set or
  assert only against rows it recorded (the assertion predates the
  pii_masks/protocols phases); also align mock list with the phase set
  (new phases must be added to its mock tuple — done once in
  nemotron-import via `_phase_grounding`).

## 6. change archives — DONE 2026-12-03

- `update-summary-log` archived to
  `openspec/changes/archive/2026-12-03-update-summary-log/` (3/3 tasks;
  delta synced: update-orchestration now 8 requirements; docs crosscheck
  green — README + orchestrator docstring quote the JSONL path and
  `RISKI_SUMMARY_LOG` override).

## 7. nemotron-import archive — DONE 2026-12-03

- **Evidence**: archived to
  `openspec/changes/archive/2026-12-03-nemotron-import/` (all artifacts
  + 23/23 tasks done; delta specs synced to `openspec/specs/
  kg-statement-extraction/` (12 reqs) and `openspec/specs/
  update-orchestration/` (7 reqs); docs crosscheck green — kgMigrateKnit
  and the handoff header updated to the 8,314-rounding state).

## 8. db-ingest-gate follow-ups (change archived 2026-12-03 →
##    openspec/changes/archive/2026-12-03-db-ingest-gate)

- **Operator cleanup apply**: census dry-run reports 50,750 eligible
  files ≈ 22.4 GB PDF + 388 MB MD reclaimable
  (`python -m src.update.pgIngestGate cleanup` → review → `--apply`).
  Refuses until hashes are backfilled (they are: 52,173 stamped).
- **Drop the retired `File.content` column** (empty live; last reader
  queries moved to chunk presence by db-ingest-gate): sweep remaining
  readers, additive migration `ALTER TABLE "File" DROP COLUMN content`,
  only after the rismdl-migration boundary is clear (rismdl carries no
  content fields; the column is riski-legacy). **Boundary now clear**:
  person-privacy cutover complete 2026-12-04 (todo §10) — the drop is
  unblocked, run as its own small change.

## 9. schema-server upload to ris-ki.de — NEW 2026-12-04 (operator action)

- **What**: the live `https://ris-ki.de/ris/doc-types` page serves a
  prototype-era scheme (5 lowercase German concepts). The current schema
  (8 schemes, 102 concepts, both projects) is exported as a
  byte-deterministic, test-validated bundle in `exports/schema-server/`
  (per scheme: `index.php` + `.ttl`/`.json`/`.xml`; combined
  `schema.ttl`; generator `scripts/schemaExport.py`, validation
  `src/tests/test_schema_export.py`). Upload is a manual operator step
  on the remote host (Apache + PHP, AlmaLinux, SELinux, webroot
  `/var/www/html/ris-schema/ris/<scheme>/`): doc-types = single `.ttl`
  replacement (Option A) or full 8-scheme rsync + Apache RewriteRule /
  Directory blocks for the 7 new schemes (Option B, recommended).
- **Steps + verification matrix**: `docs/schema-server-upload.md`
  §3–§4 (incl. the `DirectoryIndex index.php` line for the
  `/var/www/html/ris-schema/ris` parent block so `https://ris-ki.de/ris/`
  stops 403ing and serves the generated overview page). Regeneration
  loop after registry changes: §5.
- **Acceptance**: per-scheme curl check on the live server returns the
  expected concept counts (doc-types 6: Motion/Information/Agenda/Result/
  Decision/Report instead of the old lowercase scheme); `https://ris-ki.de/ris/`
  returns 200 with the scheme list.

## 10. person-privacy live cutover (change `person-privacy-port`, task 7.3) — DONE 2026-12-04

- **Evidence**: `riski_agentic_2026-12-04_1728.dump` (pre-migration
  snapshot); 719/751 names encrypted into `"Person_meta"` (single shared
  `key_id 89abd181a50a0a67`), 32 whitespace-empty skipped, 751 records
  JSONB-redacted, `Person.name/givenname/familyname` dropped (0 name
  cols); reveal decrypts both states, gate verify exit 0, masking
  vocabulary 1710 names decrypted (mirrors rebuilt from decrypt), guard
  vocab live, privacy mode True, DDL snapshot regenerated (+ `--dry-run`
  ran). Residual: 32 skipped names were whitespace-only stubs, dropped
  unencrypted (deletion semantics).
- **Operator left-over**: cron (update pipeline) and apiServer
  environments need `PERSON_NAME_PUBLIC_KEY` + `PERSON_NAME_PRIVATE_KEY`
  (see `docs/todo.md` §12 and `docs/dataprotection.md` §trust matrix);
  a running apiServer should be restarted so the PII guard picks up the
  decrypted vocabulary.
- pg_dump got `--enable-row-security` + `PGOPTIONS app.access_level=999`
  in `src/db/db_snapshot.py` (FORCE RLS otherwise blocks snapshots —
  applies to every future snapshot/restore).

## 12. Configure person-privacy env on deployment hosts — NEW 2026-12-04 (conf wired, env deploy open)

- **What/use-case split** (resolved 2026-12-04 after operator feedback):
  the PUBLIC website apiServer runs KEYLESS by design — `wiski` cannot
  reach `"Person_meta"` (verified live: privilege denied, mirrors visible:
  52,095 teaser + 96,087 chunk mirrors), the guard logs INFO "mirrors-only
  mode". `riski-api.supervisor.conf` documents this as the default and
  the guarded (bookkeeping/internal) opt-in. **Remaining (operator)**:
  (a) only for guarded/internal deployments: deploy the shared pair at
  `~/.ris-keys/` (private mode 0600) and append the two vars to the
  process env, then restart; (b) the update-cron environment needs
  `PERSON_NAME_PRIVATE_KEY` (masking vocabulary) + `PERSON_NAME_PUBLIC_KEY`
  (import) — without it the mirrors degrade to verbatim copies (loud).
  Hallucination residual for keyless public serving registered in
  `docs/ai-transparency.md` §2. Runbook: `docs/dataprotection.md`.

## 11. PII residuals outside the person-privacy boundary — NEW 2026-12-04

- **What** (registered during person-privacy-port; each a separate
  future change): author names inside `kg_statements.fields_json`
  (kg authors stage writes plaintext); `File.name`/filename title
  strings (design reference change `pii-filetitle-mirrors` — introduce
  `File.name_pii`); `Location` address fields (street/house number).
  Documented in `docs/dataprotection.md` §attacker model.

## Deferred by design (keep visible, do not treat as bugs)

- rismdl's own `Grounding` table population — belongs to the future
  generic-datamodel migration (kg-tuning-import D5/D6).
- `Recurrent` reltype rows for recurring budget items and the deferred
  `skos:exactMatch` party/GND bridges (kg-tuning-import-handoff optional
  hooks; separate change).
- `document-teasers`/`kgTagSchema` stage docs still describe the retired
  local-tag seeding — cosmetic doc drift only (kgStatus.md pipeline
  block cleaned up 2026-12-03).
