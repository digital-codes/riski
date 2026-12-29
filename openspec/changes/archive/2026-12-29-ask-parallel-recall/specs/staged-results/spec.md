# Spec Delta

## ADDED Requirements

### Requirement: Summary context prewarm
The recall stage of a staged session MAY prewarm the summary context
(the summary inputs of the fused-first candidates) while the rerank
stage runs. Prewarming performs database reads only — no model or
embedding requests. The summary stage consumes prewarmed entries when
present and falls back to its own fetches otherwise. The summary output
MUST be identical with and without prewarm, and prewarming MUST NOT
change what recall returns.

#### Scenario: Summary identical with and without prewarm
- **WHEN** the same session's summary is produced once with prewarm filled
  and once with the prewarm disabled
- **THEN** the summary text, document list, refused/excluded verdicts, and
  grounding blocks are identical

#### Scenario: Prewarm failure is harmless
- **WHEN** the prewarm fetch fails or a needed key was not prewarmed
  (e.g. the gate kept a file outside the prewarmed set)
- **THEN** the summary stage fetches that input itself and the summary
  completes unchanged

#### Scenario: No remote calls from prewarm
- **WHEN** the prewarm runs during the rerank call
- **THEN** only local database reads happen (never model/embedding
  requests), and the prewarm never delays the recall response beyond the
  rerank wait itself

#### Scenario: Prewarm respects non-session consumers
- **WHEN** the summarizer runs outside a staged session (scripts,
  regeneration consumers)
- **THEN** it behaves exactly as before (no prewarm, direct fetches)
