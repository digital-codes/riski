# Tasks

## 1. Compliance docs — confirm the limited-risk classification

- [x] 1.1 In `docs/ai-transparency.md`, add the explicit classification block
  to §1: "begrenztes Risiko / limited risk" with the BNetzA citations
  (Risikostufen page, Transparenzpflichten page — URLs from
  `docs/ai-act/ai-act-compliance.txt`), the KI-Compass outcome (Art. 50(1),
  50(2), 50(4) sentence 2 apply; 50(3) and 50(4) sentence 1 do not), the PII
  caveat (best-effort masking, no guarantee — reference §2 residual risks),
  and "Stand: 2026-12-01"; verify every added link with `curl -sI` (HTTP 200)
  and that the linked page contains the cited wording.
- [x] 1.2 In `docs/ai-transparency.md` §4, change the marking section from
  "Vorschläge" to implemented state (summary-card icons AI MODIFIED/AI
  GENERATED, home-page section, feedback buttons); verify the section no
  longer promises future behavior and cross-references the new UI elements.
- [x] 1.3 In `docs/ai-act/ai-act-compliance.txt`, add a short confirmation
  header (classification confirmed, date, pointer to `docs/ai-transparency.md`
  §1 and the app markings); verify the file still lists its source links
  unchanged.

## 2. Backend — feedback log and /feedback route

- [x] 2.1 Create `src/search/feedbackLog.py`: `append_feedback()` with
  `threading.Lock`, read-modify-write, 1000-entry cap (oldest dropped),
  temp-file + `os.replace` atomic write, cwd-independent default path
  `<repo root>/log/feedback.json`, `RISKI_FEEDBACK_LOG` override, corrupt-file
  `.bak` recovery; verify with `src/tests/test_unit_feedbackLog.py` covering:
  append order, cap at 1000 (1001st drops the first), concurrent appends from
  two threads produce valid JSON with both entries, corrupt file recovery
  (`pytest src/tests/test_unit_feedbackLog.py -q`).
- [x] 2.2 Add `POST /feedback` to `src/search/apiServer.py`: pydantic model
  (`verdict: Literal["good","bad"]`, `privacy: bool`, `state`/`session_id`
  optional), decode via `open_state(state, session_id)` with catch-all →
  `thread: null`, append entry (ISO timestamp, verdict, privacy, session id,
  thread), return `{"ok": true}`; verify with
  `src/tests/test_integration_feedback.py` (TestClient, `RISKI_FEEDBACK_LOG`
  + `STATE_TOKEN_SECRET` env): valid seal → decoded history in log; expired/
  tampered token → 200 with `thread: null`; unknown verdict → 422 and nothing
  appended.

## 3. Frontend — api client, summary-card icons and feedback row

- [x] 3.1 Add `sendFeedback(verdict, { privacy, state, sessionId })` to
  `app/src/api.js` (POST `/feedback` via the shared `post()` helper); verify
  the export resolves and the request body matches the D3 contract (manual
  curl against dev server or component test).
- [x] 3.2 In `SummaryCard.vue`: render "AI MODIFIED" icon in the header and
  "AI GENERATED" icon in the footer block — percent-encoded public URLs
  (`/icons/ai-act/LABEL_AI%20MODIFIED_black%20transparent.svg`,
  `/icons/ai-act/LABEL_AI%20GENERATED_black%20transparent.svg`), German alt
  text and tooltips ("KI-modifiziert", "KI-generiert"); icons appear only
  when a summary is shown; verify in dev browser (icons visible, not
  stretched, tooltips work) and that the icons are absent without a summary.
- [x] 3.3 In `SummaryCard.vue`: add the feedback strip as the card footer
  below the document list — small "Gut"/"Schlecht" buttons, "Privacy"
  checkbox with an exclamation mark, German explanation line below that
  states (a) checking the box indicates a potential privacy risk or an
  incorrect citation and (b) a click stores the verdict plus the search
  history on the server; emit `feedback({verdict, privacy})`; disable both
  buttons and show the acknowledgment after a successful emit; failed sends
  show a German retry hint and keep buttons usable; verify interactions in
  dev browser (click → request payload in network tab; simulated 500 →
  hint, no crash).
- [x] 3.4 In `WorkPage.vue`: handle the card's `feedback` event — attach
  `stateToken`/`stateSession`, call `sendFeedback`, gate rendering on
  `!snapshotMode && !loading`, reset the feedback state when the session
  changes; verify: live search → buttons enabled, click sends verdict +
  checkbox + sealed state; landing snapshot view → no feedback row; new
  search → buttons re-enabled.

## 4. Home page — AI risk and classification section

- [x] 4.1 In `HomePage.vue`, insert the German section "KI & Risikoeinstufung"
  above "Datenschutz": what the system does (AI-generated summaries of RIS
  content), the "begrenztes Risiko" classification with the short verbatim
  BNetzA quotes marked as quotes, both citation links (`target="_blank"
  rel="noopener noreferrer"`, percent-free canonical URLs), the Art. 50(4)
  sentence-2 disclosure statement, the PII best-effort caveat, and the
  research-project notice (public research project, feedback welcome,
  complaints handled as quickly as possible); style consistent with
  `.privacy-note`; verify in dev browser (section placement, mobile layout,
  links open in a new tab).
- [x] 4.2 Re-verify both citation targets end-to-end: `curl -sI` returns 200
  for both BNetzA URLs and the page bodies contain the quoted statements
  ("Begrenztes Risiko" block; Art.-50-Abs.-4 Betreiberpflichten row) — record
  the check date next to the citation in `docs/ai-transparency.md`.

## 5. Integration checks and documentation sync

- [x] 5.1 End-to-end manual run: `uvicorn src.apiServer:app --port 8000` +
  dev frontend — submit "Gut" and "Schlecht", confirm `log/feedback.json`
  gains correctly shaped entries with decoded history, confirm 1000-entry
  cap behavior via a quick script, and confirm the work page is unaffected
  when the API is stopped mid-session (error hint only).
- [x] 5.2 Run the full test suite (`pytest src/tests -q`) and frontend build
  (`npm run build` in `app/`); fix any fallout from the new modules.
- [x] 5.3 Documentation sync per repo rules: README sections touched by this
  change (feedback endpoint in API.md/README API list, new UI elements),
  module docstrings (`feedbackLog.py`), and confirm no stale statements about
  marking/classification remain (`grep -rn "Vorschläge\|limited risk" docs/
  README.md | review hits`); verify referenced config keys/paths exist.

## 6. Amendments (user feedback during apply)

- [x] 6.1 Feedback strip visible on the offline snapshot landing view too
  (was live-session-only); snapshot sends carry no sealed history
  (`thread: null`) — spec `summary-feedback` and design D2 updated; verified
  headless (row visible, entry logged).
- [x] 6.2 Summary headline wraps on small screens (h2/header-actions
  `flex-wrap`, icons `flex-shrink: 0`) and the footer link row no longer
  overflows 375px viewports; verified headless at 375px (0px page-level
  horizontal scroll).
- [x] 6.3 Timeline card same width as the other cards (redundant nested
  container max-width/padding removed); verified headless (1160px == 1160px).
- [x] 6.4 PDF export ("Als PDF speichern") carries the header AI marking:
  "AI MODIFIED" icon + AI disclaimer in the exported header; spec scenario
  added; verified headless (icon loaded in the export frame, print invoked).
- [x] 6.5 Missing feedback context fixed: the sealed state pair is now
  captured from EVERY /ask and /followup response (previously only when
  followup chips were generated — the token was absent in most real
  searches, so entries had `thread: null`); the frontend treats the pair
  as opaque (store/return verbatim, `_consumeState`), the backend seals/
  decodes; verified headless with a live search (entry carries decoded
  q0 + thread turns + top_docs).
- [x] 6.6 File-creation mode: process umask (`umask=077`) moved to the
  deployment config (`riski-api.supervisor.conf`), not a hidden
  `os.umask()` import side effect; the feedback log additionally enforces
  `0600` per file (unit-tested); `.env`/`src/private.py` untouched.
- [x] 6.7 Feedback log gains the last summarizer output (verbatim as sent
  to the frontend; string/list/object shapes accepted), and feedback is
  accepted once per SUMMARY VERSION — a watched summary change re-enables
  the buttons after the initial run and after every refine (no
  distinguishing field in the log; the timestamp separates entries);
  spec/design/API.md/README updated; verified headless (initial + refined
  entries both carry their summary text).
