# Design — protocol-detection-handling

## Context from exploration (2026-12-01, verified against live DB)

- `Meeting__resultsProtocol__File` (300 files) / `Meeting__verbatimProtocol__File`
  (455, disjoint) capture meeting-level protocols with ≥99% / ~58% keyword
  match; ~9.8k strong-keyword protocol files (9.2k of them name-hinted,
  "Protokoll … TOP n" series) are reachable through neither meeting table
  nor `AgendaItem__auxiliaryFile__File`.
- Per-TOP protocol excerpts attach as **paper auxiliary files**
  (`Paper__auxiliaryFile__File`); the direct `File__paper__Paper` link
  returns `AgendaItem.result` = NULL for file 12815 while the
  aux-file path yields "Zugestimmt zu geändertem Beschlusstext" — both
  link directions must be used.
- Across the 9,821-file orphan set: 6,155 (63%) reach a paper chain
  (union of both directions), 6,139 a consultation, 5,532 (56%) a
  non-null `AgendaItem.result` (2,891 since 2021 / 2,641 before — not
  age-gated; the cutoff is the ~2019 paper-link era).
- Result-only summarizer probes (mistral-small, masked text): structured
  wording reproduced verbatim; no-vote items answered with the fixed
  reference wording; classic summarize restated statements.

## Decisions

1. **Column names** (user-specified spelling preserved):
   `File.isProtocoll` (boolean, tri-state), `File.protocolResult`
   (text), `File.protocolResultScope` (text enum
   `SingleResult`/`MultiResult`/`Unklar`, NULL like the others).
   `false` is only set by name-family rules (Antrag/Anfrage/
   Stellungnahme/Einladung/Tagesordnung/ Beschlussvorlage compounds/
   `ohne Beschluss`) — never by absent keywords. DDL idempotent
   (`ADD COLUMN IF NOT EXISTS`), no NOT NULL backfill constraints.
2. **Precedence** for `isProtocoll`: meeting-protocol link table →
   `true`; agenda-item auxiliary link to a decided agenda item →
   `true`; paper auxiliary to consultation of decided item → `true`;
   name protocol-marker → `true`; name family false-rule → `false`
   (family pattern only when NO protocol marker co-occurs in the name —
   measured 2026-12-01: naive family match fires 2,008× on the 9,821
   orphan set, mostly "Protokoll TOP n: Anfrage/Antrag …" per-TOP
   excerpts whose TOP SUBJECT is the motion; marker-guarded rule fires
   138×, all genuine Stellungnahme/Beschlussvorlage); content keyword
   (start/end two-chunk windows, both Beschluss spellings) → `true`;
   else `NULL`. Coverage of the orphan set ≈ 9,683/9,821 true. The
   classifier never clears an existing `true` (stability), only
   upgrades `NULL` and may refresh `false` per name rules.
3. **Multiplicity**: count decision blocks with the same
   begin/end-window method at coarser resolution: distinct agenda-item
   results reachable → count them (1 → Single, ≥2 → MultiResult);
   without chain results, count distinct
   Beschluss/Beschluß/Abstimmung block headings in the full chunk text
   (≥2 → MultiResult); 0 → Unklar. LLM extraction runs only when the
   scope is SingleResult-candidate and no structured result exists;
   its answer must appear verbatim in the masked document text
   (substr check) before being stored.
4. **Summarization**: `ResultSummarizer._file_text` / prompt assembly
   gains a per-file protocol flag lookup (single SQL by `oparlKey`,
   cached per summarize() call). Protocol files contribute their
   section through the protocol prompt (catalog id, e.g.
   `summarizer.protocolResult`) whose instruction is registered in the
   LLM prompt catalog (capability `llm-prompt-registry`): structured
   result verbatim → extraction fallback → fixed reference wording;
   statement paraphrase forbidden. Multi/Unklar scope switches the
   section to the declarative wording. NULL/false keep the current
   prompt (fail-open). The per-response echo rule and sealed-context
   rewrite behaviour are unaffected (same code paths).
5. **Update hook**: `src/update/pgProtocolClassify.py` exposes
   `--file/--chunk`-free plain mode plus optional `--sid` row scoping
   consistent with the PII hook; registration in the update
   orchestration after the masking phase, mirroring
   `pii-person-erasure-mirrors` task 4.1 conventions. The backfill
   pass is a one-shot full run; per-run costs are bounded by streaming
   windows per file (first/last two chunks) instead of full-table
   regex scans.
6. **Privacy**: the extractor reads masked mirrors (`teaser_pii` /
   `text_pii`) like the summarizer does under `use_pii_text`; LLM
   windows carry masked text only; the classification writes metadata
   columns exclusively. `protocolResult` derived from
   `AgendaItem.result` is structured public data, not person data.

## Risks / trade-offs

- Content-keyword fallback can capture non-protocol "Beschluss" bodies;
  mitigation: begin/end windows + name-family rules (the exploration
  showed 26k Beschluss hits corpus-wide but only 10.2k with the strong
  pair near start/end).
- `AgendaItem.result` quality varies ("Kenntnisnahme" is no vote);
  the summarizer states it verbatim rather than interpreting —
  extraction falls back to the document.
- 4,290 orphan files lack the paper chain entirely; their result comes
  only from document extraction (single-topic) or stays NULL with
  Unklar/MultiResult scope.
