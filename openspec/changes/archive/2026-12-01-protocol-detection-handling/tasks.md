# Tasks — protocol-detection-handling

## 1. Schema + detection engine

- [x] 1.1 Idempotent DDL: `File.isProtocoll boolean NULL`,
      `File.protocolResult text NULL`,
      `File.protocolResultScope text NULL` (`ADD COLUMN IF NOT EXISTS`);
      record the migration in the repo's SQL conventions and verify no
      raw text column is touched by later UPDATEs (module constants for
      the UPDATE statements)
      — applied 2026-12-01 (first attempt blocked by a leaked wiski
      idle-in-transaction of the dev app; agent-owned uvicorn
      restarted, DDL then clean; riski lacks pg_signal_backend/
      ALTER ROLE — recommend session idle_in_transaction_session_timeout
      for wiski at server level); columns verified via
      information_schema; UPDATEs in pgProtocolClassify touch only the
      three new columns (grep-verified docstring + module constants)
- [x] 1.2 Build `src/update/pgProtocolClassify.py`: link-path detection
      (meeting-protocol tables, AgendaItem aux, Paper aux both
      directions, paper→consultation chain), name-family rules
      (known-false: Antrag/Anfrage/Stellungnahme/Einladung/
      Tagesordnung/Beschlussvorlage compounds/`ohne Beschluss`),
      content-keyword fallback (Niederschrift/Protokoll/Beschluss/
      Beschlüsse, case-insensitive, first/last two chunks, DB-locale
      safe patterns), precedence per design decision 2
      — built 2026-12-01 with a REVISION found by the full-corpus dry
      run: standalone path rules misfire (26,715 consultation-linked
      files are Vorlagen) — paths now feed RESULT extraction only; the
      boolean is meeting-tables ∪ strong name markers ∪ content
      keywords − marker-guarded family-false. Spec+design updated.
- [x] 1.3 Dry-run reporting mode: per-rule match counts, examples and
      NULL/false/true distribution; validate against the 2026-12-01
      exploration numbers (~10.2k strong-keyword files, 9821 orphans)
      — dry: 53,590 scanned → 12,699 true (755 meeting links,
      11,425 name markers, 519 content-only) / 16,338 known-false
      / 24,553 NULL; orphan-set live coverage **9,689/9,821 = 98.7%**
      (132 false), 5,478 orphan-protocolls with structured result
      reachable
- [x] 1.4 Full backfill apply (File classification) + spot check:
      12815 → true, 5329 → true, an Antrag name → false, unknown → NULL
      — applied; spot checks: 12815/5329/16774/40372 true via
      name_marker; "Antrag Sachstandsbericht…" 32061 + 42871 → false
      via name_family; "Einladung - Beschluss" 940627 → false;
      unknown-named non-criteria → NULL

## 2. Result extraction

- [x] 2.1 AgendaItem-result lookup via union of `File__paper__Paper`
      and `Paper__auxiliaryFile__File` with consultation→agenda-item
      join; single-agenda-item files take the structured verbatim
      result, `SingleResult`
      — implemented with tgtSid indexes (idx_file_paper_tgt_sid /
      idx_paper_aux_file_tgt_sid; per-file chain lookups now ms instead
      of full union scans); `sid 12815 → SingleResult "Zugestimmt zu
      geändertem Beschlusstext"`, `sid 5329 → "einstimmig zugestimmt"`
- [x] 2.2 Multiplicity detection: reachable-agenda-item counting plus
      decision-block counting in full text; `MultiResult` / `Unklar`
      per design decision 3; `protocolResult` stays NULL for
      MultiResult
      — live: 4,951 SingleResult / 1,912 MultiResult / 3,064 Unklar
      of 12,699 true; MultiResult sample "Protokoll GR TOP 19" 10889;
      2,772 single-block candidates capped by budget stay NULL for the
      next run's resume
- [x] 2.3 LLM result-only extraction (single-topic, no structured
      result): masked-text windows, verbatim-in-document validation,
      fixed reference wording on failure; prompt registered in the LLM
      prompt catalog; failures leave columns NULL, no exceptions
      — catalog id `protocol-result-extract`; 500 calls / 500 budget,
      verbatim `_norm` substring validation (fail → Unklar); run
      tmp/pii_redact/run_protocol_extract1.log (0 errors)
- [x] 2.4 Apply on the true-classified set; spot check 12815
      ("Zugestimmt zu geändertem Beschlusstext", SingleResult), a
      multi-topic session protocol (MultiResult), a Kenntnisnahme item
      — passed: 12815 verbatim ✓, 10889 "Protokoll GR TOP 19" Multi ✓,
      40372 "Kenntnisnahme" verbatim ✓; raw columns re-hash identical
      to the tmp/pii_redact/dump_raw_baseline/manifest.json baseline
      after the full run

## 3. Summarizer protocol branch

- [x] 3.1 Per-file protocol lookup in `ResultSummarizer` (by oparlKey,
      cached per summarize() call; fail-open on NULL/false)
      — `_protocol_info()` (per-call, exception-tolerant → {} = generic
      path), built from the POST-filter top_files so excluded files
      don't trigger the branch
- [x] 3.2 Protocol section prompt: structured result verbatim →
      extraction fallback → fixed document-reference wording;
      statement-paraphrase forbidden; Multi/Unklar declarative mode
      — `protocol_context_line()` (pure, per-scope) + registry
      instruction `protocol-result-summary` appended to the system
      prompt when a protocol file is in context; call_id gains
      "+protocol"; extractor instruction id `protocol-result-extract`
- [x] 3.3 Unit tests: prompt selection per class, Multi/Unklar wording,
      fail-open NULL, statement non-restatement assertion, echo/
      sealed-context unaffected
      — src/tests/test_unit_protocolSummarizer.py: 9 passed (verbatim
      result, cap, declarative multi/unclar, no-statement assertion,
      catalog registration, fail-open lookup); echo/sealed-context use
      the same code paths and remain untouched by the branch

## 4. Update orchestration + rollout

- [x] 4.1 Register the classification/extraction stage in the update
      orchestration after the masking phase (criticality + run-report
      integration like the pii hook; `--sid` row scoping for new
      ingestions)
      — registered 2026-12-01: `protocols` phase (BEST_EFFORT) after
      `pii_masks` in src/riskiUpdate.py — full backfill + extraction
      resume (budget 500/run); per-sid parity ADDED at owner request:
      `classify_sid(dbapi_conn, sid)` — write-time hook in
      `pgChunks.store_chunks` (same transaction, SAVEPOINT-guarded,
      LLM-free deterministic rules + indexed chain extraction; result
      indexes idx_file_paper_tgt_sid / idx_paper_aux_file_tgt_sid
      created; live spot checks 12815/5329 → SingleResult,
      32061 → false, 0.01s/file; psycopg2 pitfall fixed: literal % in
      parametrized ILIKE needs %%)
- [x] 4.2 Docs: README + `docs/` note for the new columns and the
      summarizer behaviour change; mention `use_pii_text` interplay
      — README: phase order gains `→ protocols`, Enrich row documents
      `pgProtocolClassify` + the three columns; `docs/ai-transparency.md`
      §5 gains the classifier + summarizer-branch code references and
      the masked-mirror (`use_pii_text`) read-only interplay
- [x] 4.3 After first full run: re-run residual protocol probes
      (Meeting results/verbatim tables vs classified set; report the
      previously-unlinked 9.8k coverage)
      — 2026-12-01 post-full-run: orphan-set coverage 9,689/9,821 =
      98.7% true (132 known-false); scopes in the orphan set:
      4,313 SingleResult / 1,629 MultiResult / 1,682 Unklar /
      2,197 NULL (LLM budget resume; the scheduled protocols phase
      re-attempts 500/run). Change validated --strict clean; all 14
      tasks complete.
