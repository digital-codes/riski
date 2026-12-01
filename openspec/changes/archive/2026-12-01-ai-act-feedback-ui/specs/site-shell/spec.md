# Spec Delta

## MODIFIED Requirements

### Requirement: Home page content
The app SHALL serve a home page at the root route containing: a hero section with the riski logo image, a short description of what riski does (explanation of the Karlsruhe Ratsinformationssystem), a section "KI & Risikoeinstufung" on the AI usage, risk classification and transparency duties (placed above the privacy note), a GDPR/privacy note section, and a link to the imprint page. The home page SHALL offer a prominent entry point into the work page.

#### Scenario: Home page renders
- **WHEN** the user opens the app root URL
- **THEN** the home page is shown with logo, project description, AI risk/classification section, privacy note, and imprint link

#### Scenario: Entry to work page
- **WHEN** the user clicks the primary call-to-action on the home page
- **THEN** the app navigates to the work page

#### Scenario: AI section precedes the privacy note
- **WHEN** the user scrolls the home page
- **THEN** the "KI & Risikoeinstufung" section appears between the project description and the "Datenschutz" section
