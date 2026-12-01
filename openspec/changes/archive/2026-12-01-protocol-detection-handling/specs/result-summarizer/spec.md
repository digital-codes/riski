# result-summarizer Specification

## ADDED Requirements

### Requirement: Protocol-aware result-only summarization

When the summarization context contains protocol files
(`File.isProtocoll = true`), the summarizer SHALL use a dedicated
protocol prompt for those files' context section. For
`protocolResultScope = MultiResult` or `Unklar` it SHALL be declarative
(multiplicity indicator, document reference). Files with
`isProtocoll` NULL or `false` SHALL keep the existing behaviour.

#### Scenario: Structured result is stated verbatim

- **WHEN** a protocol file with `protocolResult = "Zugestimmt zu
  geändertem Beschlusstext"`, `SingleResult` is in the context
- **THEN** the summary repeats that result wording and does not include
  statement content from the protocol

#### Scenario: Result extraction from document text

- **WHEN** a single-topic protocol file has no structured
  `protocolResult`
- **THEN** the summary contains only the extracted Abstimmungsergebnis
  line found in the (masked) document text — e.g. "Abstimmungsergebnis:
  Einstimmige Zustimmung (43 Ja)" — and no statement content

#### Scenario: Multi-topic protocol stays declarative

- **WHEN** a protocol file with `protocolResultScope = MultiResult` is in
  the context
- **THEN** the summary indicates that the file covers several agenda
  items' results and references the document, without summarizing any
  statement

#### Scenario: No result available

- **WHEN** the protocol file neither carries a structured result nor an
  extractable decision statement
- **THEN** the context contribution reduces to the fixed document-
  reference wording

#### Scenario: Non-protocol behaviour unchanged

- **WHEN** a summarization run contains only `isProtocoll` NULL/false
  files
- **THEN** the summarizer behaves exactly as specified by the existing
  requirements of this capability
