# kg-pair-identification

## MODIFIED Requirements

### Requirement: Database-driven pair discovery
The system SHALL discover request/response document pairs solely from
database tables and columns (Paper, File, File_chunks, AgendaItem,
Consultation, Meeting and concept tables) using read-only credentials
for the source access, and SHALL persist identified pairs, their
attachments and per-file metadata only into the kg layer (`kg_pairs`,
`kg_pair_documents`, `kg_file_meta`) of the same PostgreSQL database —
never into the core OParl tables — resumable without duplicating
output rows.

#### Scenario: Antrag with consultation and decision file
- **WHEN** a Paper of papertype "Anfrage" or "Antrag" is linked through a Consultation (role "Entscheidung", authoritative) to an AgendaItem of a Meeting whose organization is "Gemeinderat", and decision files are attached to that association set
- **THEN** one pair candidate is emitted containing paper, agenda item, consultation, meeting date, request files and response files

#### Scenario: Minimal sparse deployment
- **WHEN** the database contains only the minimal source tables (Location, Organisation, Meeting, AgendaItem, File, File_chunks) with sparse columns and no structured OParl relations
- **THEN** identification still runs using the remaining fields (names, results, dates) and marks candidates with lower confidence instead of aborting

#### Scenario: Wording variance tolerance
- **WHEN** papertype, result or role values deviate from canonical wording (e.g. "enstimmig zugestimmt", "Kenntnisnahme", mixed-case or hyphenation variants)
- **THEN** the system classifies them via a configurable mapping (regex/normalization layer) and reports unmatched values in its console output instead of silently dropping the item

#### Scenario: Writes land in the kg layer only
- **WHEN** identification of a previously unseen paper completes
- **THEN** the pair exists as a `kg_pairs` row with its attachments in `kg_pair_documents` and the core OParl tables (Paper, File, AgendaItem, Consultation, Meeting) carry no modifications from the stage
