# kg-grounded-summary Specification

## Purpose
Ground the answer summarizer in extracted kg statements: facts (topic, requested action, outcome, cost, dates, author) from paper+response pairs travel with the documents into the summarizer prompt; flagged fields are excluded.

## Requirements

### Requirement: Statement-grounded summary prompt
The result summarizer SHALL, per document with a kg pair, fetch the pair's statements (`kg_statements` via `kg_pairs.paper_sid`) and include a German grounding block in the prompt ("Extrahierte Fakten (kg): …") — built ONLY from the pair's `response` statements (the verified decision side: outcome, result, cost, dates); request-stage statements SHALL NOT enter the prompt. The grounding instruction SHALL NOT be an inline per-path note: the summarizer SHALL assemble BOTH call paths — the initial summary and the full-content refinement — from cataloged instruction sections, with a shared grounding-priority section appended whenever ≥ 1 grounding block is present (same pattern as the protocol result rule). Documents whose pair carries an informative request paper (request type `informationsvorlage`) SHALL contribute NO grounding block — they stay informative add-ons with normal content only. Extraction of the grounding block SHALL be per-field: only non-null, non-flagged response-statement field values enter the block; a document whose statements hold no usable value gets no block (teaser-only grounding, previous behaviour).

#### Scenario: Outcome sentence grounded
- **WHEN** a document's response statement holds outcome "einstimmig zugestimmt" and the summary without grounding would say "wird geprüft"
- **THEN** the generated summary states the decision outcome correctly

#### Scenario: Request-stage facts stay out of the prompt
- **WHEN** a pair's request statement carries fields (topic, requested action, cost estimate) that the response statement does not repeat
- **THEN** the grounding block contains no request-stage values — neither labeled nor merged into the response fields

#### Scenario: Priority section present on both paths
- **WHEN** a summary is generated with grounding (initial teaser path and refined full-content path)
- **THEN** both prompts carry the same cataloged grounding-priority section (visible in the per-call debug log with a distinct call id suffix), and it is absent when no statements were used

#### Scenario: Heterogeneous statement shapes
- **WHEN** one document's response statement has outcome set but cost/dates empty, and another has cost set but outcome empty
- **THEN** each grounding block contains exactly the non-null response fields of its document — no empty "Kosten:"/"Ergebnis:" fragments, no placeholders

#### Scenario: Informative document stays an add-on
- **WHEN** a top document belongs to a pair whose request paper is an informative template
- **THEN** the summarizer grounds it only in its document text (no "Extrahierte Fakten (kg)" block), and the document remains in the answer's file list

#### Scenario: No statements fall back
- **WHEN** a document has no kg pair (few documents lack one — the 59-textless skipped set), or its response statement holds no usable (non-null, unflagged) field value
- **THEN** the summarizer behaves exactly as before (teaser layer; no grounding block for that document)

### Requirement: Flagged fields are not groundable
Statement fields carrying failure flags (`_flags`/`_flagged` blocks in `fields_json` — kgFlagFailures) SHALL be stripped from the grounding block: the flagged value stays in the `_flagged` note (available for the model only as conspicuous doubt, not as fact) or is omitted entirely; the plain (blanked) field may not be groundable.

#### Scenario: Hallucinated cost never grounds
- **WHEN** a statement's `involved_cost` was flagged `cost-misattribution` and blanked with a note
- **THEN** the grounding block for that document contains no cost statement, or the flagged note explicitly marked as unsicher (when configured) — never a plain number

### Requirement: Grounding provenance statement
The summarizer SHALL declare the grounding source in its provenance footer when statements were used (grounding = "kg-StatementLayer v1" plus pair count), so an operator can tell grounded answers from plain ones.

#### Scenario: Provenance footer extended
- **WHEN** the summary used statements for 3 of 5 documents
- **THEN** the footer states grounding coverage 3/5 and the kg-layer provenance marker, displayed in the PDF export together with the footer's existing fields

### Requirement: Grounding facts exposed per file
The system SHALL expose the grounding data of the answer's documents to clients: each `/summarize` file entry whose pair has response-stage grounding SHALL carry a `grounding` field containing the pair id and the extracted fields (the same non-null, unflagged values that enter the prompt); files without grounding carry no such field. The exposure is part of the same response payload — no separate endpoint.

#### Scenario: Grounded file entry carries pair facts
- **WHEN** the summarize endpoint returns and a file's pair has response statements
- **THEN** that file entry contains `grounding` with the pair id and the response fields

#### Scenario: Ungrounded file entries carry no grounding field
- **WHEN** a file has no pair, an informative pair, or no usable response fields
- **THEN** its entry carries no `grounding` field (clients render no facts control)

### Requirement: No-contradiction guarantee for grounded answers
The grounding-priority section SHALL make the extracted statements the authoritative factual baseline for grounded documents: the generated answer MUST NOT contradict a statement-recorded fact (outcome, vote results, costs, dates). When the document's full text appears to differ from the statement record (e.g. the text names a dissenting argument while the protocol-verified statement records approval without objections), the answer SHALL follow the statement record and, where relevant, describe the divergence (text vs. extracted/verified record) instead of asserting the full-text version.

#### Scenario: Dissenting voice in full text, clean protocol
- **WHEN** the document body describes a councillor speaking against a proposal, but the response statement (from the verified protocol) says the joint body accepted it without objections
- **THEN** the summary reports the acceptance as recorded by the statement layer — it does not state "accepted with one vote against"; a divergence note stays optional and must not invert the recorded result

#### Scenario: Statement-level authority over doc excerpt
- **WHEN** the model would derive a cost or date from a chunk that conflicts with the response statement's cross-checked `involved_cost`/`start_date`
- **THEN** the summary uses the statement values
