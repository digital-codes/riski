# ai-transparency-marking Specification

## Purpose

Public AI-Act marking of the summary output: the summary card carries the
official EU "AI modified"/"AI generated" icons, and the home page discloses
the system's risk classification and transparency duties (Art. 50 AI Act)
with verifiable Bundesnetzagentur citations, plus a research-project /
complaint-handling notice.

## Requirements

### Requirement: Summary card icon marking

The summary card SHALL display the "AI MODIFIED" marking icon in its header
(next to the heading) and an "AI GENERATED" marking icon in its footer. The
icons SHALL be the SVG assets under `app/public/icons/ai-act/` (dark
variants on the light card) and each icon SHALL have a German tooltip
naming the marking. Icons SHALL be decorative-only links-free images with
alt text describing the marking ("KI-modifiziert" / "KI-generiert").

#### Scenario: Icons visible with a summary

- **WHEN** a generated summary is displayed on the work page
- **THEN** the card header shows the "AI MODIFIED" icon and the card footer
  shows the "AI GENERATED" icon, both with German alt/tooltip text

#### Scenario: No icons without a summary

- **WHEN** no summary is shown (no results, or the topic-list answer mode)
- **THEN** no marking icons are rendered

#### Scenario: PDF export carries the header marking

- **WHEN** the user saves the summary as PDF via the card's export button
- **THEN** the exported document's header shows the "AI MODIFIED" icon and
  the AI disclaimer text, so a published printout still carries the
  Art. 50 disclosure

### Requirement: Home page AI risk and classification section

The home page SHALL contain a German section "KI & Risikoeinstufung" placed
above the "Datenschutz" section. The section SHALL state what the system
does (AI-generated summaries of Ratsinformationssystem content), that it is
classified as "begrenztes Risiko" (limited risk) under the AI Act with
transparency obligations as the operative duty, and SHALL cite the
Bundesnetzagentur for both the risk-stage classification and the Art. 50(4)
deployer disclosure duty.

#### Scenario: Section placement and content

- **WHEN** the user opens the home page
- **THEN** the "KI & Risikoeinstufung" section appears above the
  "Datenschutz" section and contains the limited-risk statement and both
  Bundesnetzagentur citations

#### Scenario: Citation links resolve

- **WHEN** the user clicks the risk-stages citation link to
  `https://www.bundesnetzagentur.de/DE/Fachthemen/Digitales/KI/2_Risiko/start_risiko.html`
  or the Art. 50 citation link to
  `https://www.bundesnetzagentur.de/DE/Fachthemen/Digitales/KI/4_Transparenzpflichten/start.html`
- **THEN** the linked Bundesnetzagentur page loads and its content matches
  the citing statement (risk stages / Art. 50 deployer duties)

### Requirement: External links open in a new tab

Every external link in the "KI & Risikoeinstufung" section (including any
further outbound citations) SHALL open in a new tab and SHALL carry
`rel="noopener"`; internal hash-route links (Datenschutzerklärung,
Impressum) are unaffected.

#### Scenario: External link click

- **WHEN** the user clicks any external link inside the "KI &
  Risikoeinstufung" section
- **THEN** the target opens in a new browser tab with `rel="noopener"` and
  the riski page stays open

### Requirement: Research project and feedback notice

The home page AI section SHALL include a notice, adjacent to the AI
statements, stating in German that riski is a public research project, that
feedback on the AI summaries is welcome, and that complaints will be dealt
with as quickly as possible.

#### Scenario: Notice visible near the AI statements

- **WHEN** the user reads the "KI & Risikoeinstufung" section
- **THEN** the research-project notice with the feedback and complaint
  statements is present in the same section
