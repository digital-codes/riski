# Proposal

## Why

Protocol documents (Niederschriften, Protokolle, Beschlussauszüge) are the
most personal-content-heavy file class in the corpus, yet only ~755 files are
captured in the dedicated meeting-protocol link tables while ~9.8k keyword- and
name-matching protocol files are reachable through no structured path at all.
Their personal statements (e.g. "Stadträtin Schütz (CDU): …") get masked in the
mirrors, but the result summarizer still restates their content; a
result-only handling for protocol files was explored and proven feasible
(`tmp/pii_redact/probe_out.txt`).

## What Changes

- Add three File columns (mirrors stay untouched): `isProtocoll`
  tri-state boolean with `false` meaning *known NOT protocol* (e.g. Antrag,
  Einladung), `NULL` unknown; `protocolResult` (extracted result statement);
  `protocolResultScope` (`SingleResult` / `MultiResult` / `Unklar` / `NULL`).
- Identify protocols from all available paths: the two meeting-protocol link
  tables, agenda-item and paper auxiliary-file links, the paper→consultation
  chain, `File.name` keywords, and content keywords (Niederschrift /
  Protokoll / Beschluss / Beschlüsse, case-insensitive, near beginning or
  end). Explicit rules define precedence; content-only detection never sets
  known-`false`.
- For classified protocols extract the result: prefer a structured
  `AgendaItem.result` reachable through the paper chain — only when exactly
  one agenda item is in play; otherwise count decision blocks
  (Beschluss/Beschluß/Abstimmung patterns) and set
  `protocolResultScope = MultiResult`; the LLM result-only extraction
  (proven in exploration) fills `protocolResult` for single-topic files;
  `Unklar` when the count is ambiguous.
- Extend the result summarizer with a protocol branch: protocol files use a
  result-only prompt (structured result when present, extraction fallback,
  fixed "please read the referenced document" wording), and never restate
  personal statements; non-protocol and unknown files keep the current
  prompt.
- Register the detection/extraction stage in the update orchestration so new
  ingestions are classified like the `--sid` row-scoped `pii_mask_*` hook.

## Capabilities

### New Capabilities

- `protocol-classification`: identification of protocol files from link
  paths, name and content keywords; tri-state `isProtocoll` column
  semantics; result extraction with multiplicity detection
  (Single/Multi/Unklar); update-hook integration; no writes to raw text
  columns.

### Modified Capabilities

- `result-summarizer`: new requirement — protocol files summarize with the
  result-only prompt (structured `protocolResult` preferred, extraction
  fallback, document-reference fallback); statement content of protocol
  files must not enter summaries.

## Impact

- **DB**: new columns `File.isProtocoll`, `File.protocolResult`,
  `File.protocolResultScope`; backfill jobs compute them (read raw
  `teaser`/`File_chunks.text` + link tables, write only the new columns).
- **Pipeline**: new `src/update/pgProtocolClassify.py` (detection +
  extraction), wired into the update orchestration after the masking phase.
- **Search**: `src/search/pgResultSummarizer.py` gains the protocol branch
  and prompt (prompt text via the existing LLM prompt conventions in
  `src/private.py` constants).
- **No breaking changes**: NULL classification keeps today's summarizer
  behaviour (fail-open); mirrors and raw text untouched.
