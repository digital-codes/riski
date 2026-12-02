# Spec Delta: summary-refine

## ADDED Requirements

### Requirement: Grounding facts button with popover
The document list SHALL show a "Fakten" button on every file entry that carries grounding metadata. Activating the button opens a popover showing the extracted response facts in German (field labels and values, read-only, German date/number rendering consistent with the grounding block); activating again or clicking outside closes it. Entries without grounding metadata show no button. The popover is client-side (no additional fetch) and keeps the single-interactive-list guarantee — it opens over the list without duplicating the file rows.

#### Scenario: Facts button appears only where facts exist
- **WHEN** the document list renders with one grounded and one ungrounded file
- **THEN** only the grounded file's row shows the "Fakten" button

#### Scenario: Popover shows the extracted fields
- **WHEN** the user activates the "Fakten" button of a grounded file
- **THEN** a popover opens with the response fields (labels + values as recorded), and closes on a second activation or an outside click

#### Scenario: No duplication of the document list
- **WHEN** the popover is open
- **THEN** the file list stays rendered once and the popover floats above it
