# Tasks — pii-person-erasure-mirrors

## 1. Erasure pipeline engine (scripts/pii_person_mask.py)

- [x] 1.1 spaCy NER candidate discovery with guard chain (street suffix,
      location stems, titles/function words, acronym/junk/shape filters)
- [x] 1.2 Length-preserving masks (same-length X-runs), blank-fill erasure
      for chunks, sentence-drop for teasers, erasure-wins-over-mask merge
- [x] 1.3 LLM recall stage: per-sentence windows, caps, retry with
      Retry-After/backoff, verbatim-in-window + guard validation of
      returned names
- [x] 1.4 Context-anchored masks (title/function/genitive contexts), unconditional
- [x] 1.5 Damage self-healing: re-derive from raw, restore street/acronym
      damage, reproduce prior blanks; row-level repair fallback for
      garbled/HTML rows (no exceptions leak out)
- [x] 1.6 Persistent decisions cache (`tmp/pii_redact/llm_decisions.json`,
      versioned, saved per batch) with cache idempotence on reruns
- [x] 1.7 Self-test suite (`tmp/pii_redact/selftest_pii.py`) covering
      street restore, genitive/given-name masks, erasure, idempotence

## 2. Given-name vocabulary pass (scripts/pii_givenvocab_mask.py)

- [x] 2.1 Build vocabulary from structured `Person.givenname` (≥3 chars),
      combined word-boundary regex, street-compound and shape guards
- [x] 2.2 Dry-run verification on teaser sample (15 masks / 300 rows,
      10 street rejections)
- [x] 2.3 Apply on `File_chunks` (all rows) and `File` after the v7 pass
      — 2026-12-01: File 52,095 scanned / 1,229 rows changed / 1,383 masks
      (2,039 street-guard rejects); File_chunks 95,981 scanned / 3,420
      rows changed / 4,835 masks (13,621 street rejects); 0 errors.
      Apply-loop bugs fixed pre-write (bare-sid rowkey, 3-column unpack,
      keys-as-string UPDATE placeholders) — no partial mirror writes ever
      committed. Rerun is a verified fixed point (full dry: 0 changed);
      change CSVs recorded into `results/pii_redact_20261130/changes/` at
      the merge step.
- [x] 2.4 Re-run residual probes
      — 2026-12-01: given-name pass fixed point (full dry 0 changed /
      2,039 street skips); surname class closed by a family-name vocab
      pass (`--surnames`, 602 parts, boundary + attached genitive `s`):
      File 134 rows / 147 masks; File_chunks 861 rows / 1,120 masks;
      Tier C lowercase in-word compounds REJECTED by size (109,985
      occurrences — ordinary words like "Kreislaufwirt" would match).
      Engine fixes for the residual classes: (a) NER-PER label outranks
      POS noise ("Frau Szope" — md tags rare surnames NOUN/ADV), (b)
      street-shrink salvage (spaCy glues "Szope\nStadtbibliothek" —
      trim the institution tail, never mask through whitespace, keep
      true street chains), (c) whitespace-preserving mask fill: inner
      spaces stay spaces, literal OCR `\n` pair becomes newline+space
      (exact length). v8 applied both tables; see 3.2a.
- [x] 2.5 Verify battery re-run after v8/v9
      — 2026-12-01 post-v9: chunk length parity 0; teaser parity 4
      (pre-existing); Szope visible 0; Dominika visible 0 (the one
      regex hit is the substring 'Dominikaner-Kirche'); Mentrup 2
      accepted in-word compounds; apparent Schütz hits are Schützen*/
      substrings (zero exact-token leaks); idempotence dry 0/0.
      v9 engine additions: leading role-word trim (_ROLE_TOK_RE incl.
      'leiter', up to 4 tokens), mid-span title tolerance in
      shape_pieces (all-title spans still rejected), salvage-glue for
      PER-labelled pipe/underscore-glued spans with structure-preserving
      fill ('Rose Marie | Beck' → 'XXXX XXXX | XXXX'), whitespace kept
      and literal OCR '\n' → newline+space in _mask_fill.

## 3. Production runs and verification

- [x] 3.1 v6 apply: teasers (720 rows) + chunks (5,200 rows), 0 failed LLM
      calls, damage restores 13,106 + 4,022
- [x] 3.2 v7 cache-building apply (decisions cache rebuilt; near-zero
      changes confirm consistency)
- [x] 3.2a v8 engine-fix apply (2026-12-01): File 52,095 / 3,816 rows /
      49,025 masks; File_chunks 95,981 / 59,642 rows / 253,055 masks
      (restored 4,027, blanked 9,942; LLM 0 windows — all cache-resolved;
      ERROR FALLBACKS 1 row File / 5 rows chunks, previous masks kept);
      normalization pass with whitespace-preserving fill: mirrors now
      keep inner spaces (`XXXXXXX XXXXX`) and literal OCR `\n` becomes
      newline+space; 13 chunk rows + 16,628 teaser rows recomposed;
      idempotence: rerun 0 would-modify both tables. Pre-run dump:
      `tmp/pii_redact/dump_preV8/` (52,095 + 96,009 rows, sha256
      manifest) with one-command restore (`restore_piicols.py`).
- [x] 3.3 Final verification battery: length parity queries both tables,
      teaser-shortening-only check, `use_pii_text` consumer still resolves
      mirrors (`src/instanceConfig.py`), spot-check SQL probes for known
      people (Mentrup, Szope) outside street shapes
      — 2026-12-01 post-v9/v10: chunk length parity 0 (full table);
      teaser never grows (0), 4 erasured rows, 0 NULL-when-raw;
      use_pii_text resolves True (config + consumer + SQL column);
      Szope 0 visible, Dominika 0 (substr hit is "Dominikaner-Kirche"),
      Mentrup 2 accepted in-word compounds, Schütz apparent hits are
      Schützen*-place/club substrings (0 exact-token)
- [x] 3.4 Idempotence proof with persisted cache: dry-run over 300 teaser +
      200 chunk rows expecting zero changes; repeat once with `--no-llm`
      — both variants 0 would-modify; cache 162,887 entries resolved
      offline; re-verified after the v10 vocabulary pass
- [x] 3.5 Redo residual LLM spot-audit without endpoint contention
      (batch size 8, smaller sample, after all passes finished)
      — audit2b.py (150 random sentences, batch 8, 0 failed calls):
      post-v9 0 leftovers. The companion vocabulary probe then exposed
      a REAL leak class: surnames ending in street suffixes
      (Kalmbach/Lisbach: -bach ∈ _SUFFIXES) were vetoed by
      is_street_compound in the family-vocab pass (statement headers
      "Stadtrat Kalmbach (FW|FÜR)", "Stadträtin Lisbach (GRÜNE):"
      visible). Fix: `_exact_vocab_token` — single hyphen-free
      vocabulary tokens outrank the suffix collision; family pass
      reapplied (File 2,193 rows / 2,725 masks; chunks ~8,296 rows /
      ~11,878 masks incl. crash-recovered flush — also fixed the
      flush-on-iterating-cursor "no results to fetch" bug with a
      dedicated upd_cur). Post-fix: Kalmbach/Lisbach/Döring 0 visible,
      parity 0, fresh audit2b clean.

## 4. Update-workflow integration

- [x] 4.0 Row-scoped runs: `--sid` on `pii_person_mask.py` and
      `pii_givenvocab_mask.py` (File: that teaser row; --chunk: all chunks
      of that file) — verified by live dry-runs (teaser + chunks of
      sid 16833, scope and zero-guest-writes confirmed) — the hook for
      regular updates on newly ingested entries; row-scoped LLM review
      FORCES fresh decisions (persisted decisions cache bypassed — no
      read, no write; cache mtime unchanged live-verified)

- [x] 4.1 Register the erasure pass as the backfill stage in the update
      orchestration (runs after teaser/chunk backfill; force mode keeps
      full rebuild), reusing the decisions cache between runs
      — DONE 2026-12-28 (postponed 2026-12-01, implemented on owner
      request): `pgPiiMask.run_stage` = vocabulary backfill THEN the
      erasure stage; `run_erasure_stage` scopes to chunk-stale sids plus
      new sids above a persisted sid watermark
      (`tmp/pii_redact/backfill_watermark.json`, bootstraps to max(sid));
      budget cap `RISKI_PII_ERASURE_MAX_FILES` (250, deferred roll over);
      force = uncapped full rebuild; the engine gets batch row scoping
      (`--sids-file`, decisions cache SHARED — the cache bypass stays
      bound to `--sid` review runs). riskiUpdate `_phase_pii_masks` calls
      `run_stage` under the phase deadline. Live smoke (dry-run, one
      post-2026-12-01 sid): 112 masks + 57 context masks + 21 street
      restores wanted, 0 errors, cache-resolved windows, no writes.
- [x] 4.2 Add run statistics + artifact paths to the update run report so
      per-update masking counts land in `results/` runs instead of tmp/
      — DONE 2026-12-28: the engine writes `--stats-json` per pass; the
      stage writes change CSVs + stats + sid lists under
      `results/pii_erasure_updates/<stamp>/` and returns them as phase
      counters; the update report renders a new `Phase counters` block
      (render_report) with per-phase statistics/artifact paths.
- [x] 4.3 Decide and document LLM budget for scheduled runs (batch/wave
      limits) so periodic updates cannot run unbounded
      — DECIDED + DOCUMENTED 2026-12-28: per run <= 250 files
      (`RISKI_PII_ERASURE_MAX_FILES`), engine-capped discovery windows
      (12/row) and batch 16 sentences/call, table-pass deadline
      `RISKI_PII_ERASURE_TIMEOUT` (5400 s), phase deadline, dry-run +
      `--no-llm` observation knobs (`RISKI_PII_ERASURE_APPLY` /
      `RISKI_PII_ERASURE_NO_LLM`); documented in pgPiiMask docstring +
      README pii_masks bullet.

## 5. Documentation and audit trail

- [x] 5.1 `docs/ai-transparency.md`: AI Act classification (deployer,
      Art. 50 duties), GDPR mapping, risk register, citation list
- [x] 5.2 `results/pii_redact_20261130/` with README inventory, changes/
      (PII-free), detail/logs/audits (local-only), tools/
- [x] 5.3 OpenSpec change `pii-person-erasure-mirrors` (this change)
- [x] 5.4 Sync specs after apply (`openspec sync-specs`) and archive the
      change
- [x] 5.5 Filename surface decision: mask `File.name`/`filename` (same
      procedure) or accept as documented residual in
      `docs/ai-transparency.md` §6 with owner + review date
      — DECIDED (owner, 2026-12-01): filenames taken as-is, NO masking
      (no `name_pii`/`filename_pii` mirrors). Documented residual in
      `docs/ai-transparency.md` §6 (owner: app owner; review at next
      data-protection review, recommended <6 months). Change
      `pii-filetitle-mirrors` marked NOT-applied (design reference
      only).

## 6. Acceptance checks

- [x] 6.1 `LENGTH(text_pii) = LENGTH(text)` for all chunks;
      `teaser_pii` only shorter (dropped sentences), never longer
      — post-v10: 0 chunk mismatches (full table); teaser 0 grown /
      4 erasured / 0 NULL-when-raw
- [x] 6.2 Raw columns byte-identical to pre-run values (no update ever
      wrote `text`/`teaser`)
      — code-scoped audit: every UPDATE in the pipeline targets
      mirror columns only (pii_person_mask.py SQL_UPD_FILE/SQL_UPD_CHUNK;
      pii_givenvocab_mask.py `{col}` = teaser_pii/text_pii;
      pgPiiMask.py VALUES-update sets text_pii/teaser_pii). No
      retroactive DB statement log exists, so a forward baseline was
      created as the standing verification: raw sha256 manifest
      `tmp/pii_redact/dump_raw_baseline/manifest.json`
      (File.teaser 52,095 rows 9392019f…, File_chunks.text 96,009
      rows b3c5a257…) — every future masking run re-verifies.
- [x] 6.3 Change CSVs contain only table+key columns (no text)
      — audited 39 change CSVs (tmp + results/): all 2- or 3-column
      key-only, 0 bad files (script in session log)
- [x] 6.4 Rerun idempotence holds with the persisted cache
      — 3.4 evidence: cached+`--no-llm` variants 0 would-modify;
      re-verified post-v10
- [x] 6.5 Known persons invisible outside street/acronym shapes in a random
      20k-row vocabulary probe and the LLM spot-audit
      — audit2b post-v10: LLM 150 sentences / 0 names / 0 failed calls;
      vocabulary probe 14,560 occurrences all in by-design keeper
      shapes (role titles "Oberbürgermeister", party names, first-name
      parts inside street compounds); exact-token person residuals 0
      (Kalmbach/Lisbach/Döring/Szope/Dominika classes closed)
