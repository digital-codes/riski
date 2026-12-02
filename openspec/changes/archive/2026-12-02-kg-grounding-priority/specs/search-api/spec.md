# Spec Delta: search-api

## ADDED Requirements

### Requirement: Expand File nodes carry grounding facts
The `/expand` response SHALL attach grounding data to File nodes: a File node whose pair has response-stage statements carries a `grounding` field with the pair id and the extracted fields (same non-null, unflagged values as the summarizer grounding); File nodes without grounding carry no such field.

#### Scenario: File node with response statements
- **WHEN** `/expand` is called for a File node whose pair has usable response statements
- **THEN** the returned File node contains `grounding` with the pair id and the response fields

#### Scenario: File node without grounding
- **WHEN** `/expand` is called for a File node without response-stage grounding
- **THEN** its node object carries no `grounding` field
