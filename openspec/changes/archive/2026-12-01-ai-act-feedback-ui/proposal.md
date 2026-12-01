# Proposal

## Why

The AI-Act assessment documents (`docs/ai-transparency.md`, `docs/ai-act/`)
classify riski as a **limited-risk ("begrenztes Risiko") AI system** whose
operative duty is Art. 50 transparency: the summaries shown to the public are
machine-generated text about matters of public interest (Art. 50(4) sentence
2), so the artificial generation must be disclosed visibly — the current red
text disclaimer alone does not implement the icon-based marking the EU Code
of Practice envisages, and the risk classification is not communicated
anywhere in the app. In addition, the prototype has no feedback channel:
users cannot signal whether a summary was good or bad, and complaints about
AI content are not recorded, which makes the "we deal with complaints"
statement of the public-facing page unverifiable.

## What Changes

- **Compliance docs revised, assumption confirmed** — `docs/ai-transparency.md`
  and `docs/ai-act/ai-act-compliance.txt` are updated to explicitly confirm
  the "begrenztes Risiko" (limited risk) classification, citing the
  Bundesnetzagentur KI-Service-Desk pages (Risikostufen, Transparenzpflichten
  — both link-checked and content-matched), recording the KI-Compass
  evaluation outcome (transparency obligations under Art. 50(1), 50(2) and
  50(4) sentence 2; no Art. 50(3), no Art. 50(4) sentence 1), and stating the
  honest PII caveat: masking is best-effort and residual names cannot be
  excluded (links to §2 residual risks).
- **Summary card marking icons** — the EU "AI MODIFIED" icon is added to the
  header of the summary card and the "AI GENERATED" icon to its footer
  (SVGs from `app/public/icons/ai-act/`, black/transparent variants for the
  white card).
- **Front-page AI section** — a new German section "KI & Risikoeinstufung"
  above the "Datenschutz" section on the home page: what the system does,
  why it is limited-risk (with the two Bundesnetzagentur citations as
  outbound links), which Art. 50 duties follow, and a notice that riski is a
  public research project, that feedback is welcome, and that complaints are
  handled as quickly as possible.
- **Feedback UI on the work page** — below the generated summary text: two
  small buttons "Gut" and "Schlecht", a "Privacy" checkbox marked with an
  exclamation sign (checking it indicates a potential privacy risk or an
  incorrect citation), and a German explanation line underneath stating
  this meaning and that a click stores the verdict plus the search history
  on the server.
- **Feedback pipeline** — clicking "Gut" or "Schlecht" posts the verdict, the
  current checkbox state and the sealed thread state (history token +
  session id) to a new `POST /feedback` route. The backend decodes the seal
  (`open_state`), appends one JSON entry to `log/feedback.json` and caps the
  log at 1000 entries by dropping the oldest ones.

## Capabilities

### New Capabilities

- `ai-transparency-marking`: public AI-Act marking of the summary output —
  icon marking (header/footer of the summary card) and the home-page
  disclosure section (classification, Art. 50 citations, research-project
  and complaint-handling notice).
- `summary-feedback`: the "Gut"/"Schlecht" feedback control with privacy
  acknowledgment checkbox, the `POST /feedback` endpoint, sealed-history
  decoding and the capped JSON feedback log (`log/feedback.json`).

### Modified Capabilities

- `site-shell`: the "Home page content" requirement gains the AI
  risk/classification section (placed above the privacy note); everything
  else in the capability is unchanged.

## Impact

- `app/src/components/HomePage.vue` (new AI section), `SummaryCard.vue`
  (icons, feedback row), `WorkPage.vue` (feedback handler wiring,
  snapshot-mode gating), `app/src/api.js` (new `sendFeedback()`).
- `src/search/apiServer.py` (new `POST /feedback` route) plus a small
  feedback-log helper module; new runtime artifact `log/feedback.json`
  (add to `.gitignore`).
- Docs: `docs/ai-transparency.md`, `docs/ai-act/ai-act-compliance.txt`,
  README sections touched by the change.
- No database schema change, no breaking API change; the feedback endpoint
  is additive and fails soft (feedback loss must never break the work page).
