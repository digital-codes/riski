# Spec Delta: kg-statement-extraction

## ADDED Requirements

### Requirement: Informative sources excluded from statement extraction
Statement extraction SHALL NOT harvest facts from informative documents: pairs whose request paper is an informative template (request type `informationsvorlage` class) SHALL be skipped as extraction sources (their documents typically reach hundreds of pages and carry no authoritative decision facts). Informative documents stay listed in the pair record as add-on documents; already-extracted statement records remain stored (evidence rows are never deleted) and MUST be derivable as non-authoritative so grounding consumers skip them. A later re-classification of a pair away from the informative class makes its pair eligible for a normal (re-)extraction.

#### Scenario: Informative pair not extracted
- **WHEN** the extraction pass reaches a pair whose request paper type is informative
- **THEN** no statement extraction runs for that pair, and the pair's informative documents remain listed with their role

#### Scenario: Legacy informative statements stay derivable as non-authoritative
- **WHEN** statement records from earlier runs exist for informative pairs
- **THEN** they remain in the records unchanged, and the read path can exclude them by pair type without any record rewrite

#### Scenario: Re-classification restores extraction
- **WHEN** a previously informative pair's paper type is corrected to a request class in the source system
- **THEN** the pair re-enters normal extraction on a subsequent run (set-diff semantics)
