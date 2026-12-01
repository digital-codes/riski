# summary-feedback Specification

## Purpose

One-click quality feedback ("Gut" / "Schlecht") on the generated summary,
with an explicit privacy acknowledgment, submitted with the sealed
conversation history to a new feedback endpoint that appends a capped JSON
log entry.

## Requirements

### Requirement: Feedback controls below the summary

The work page SHALL render, below the generated summary text, a feedback
row with two small buttons labelled "Gut" and "Schlecht", a checkbox
labelled "Privacy" visually marked with an exclamation sign, and one German
explanation line below the buttons. The feedback row SHALL appear whenever
a summary is displayed — including the offline snapshot landing view
(where no sealed history exists to send).

#### Scenario: Feedback row visible

- **WHEN** a summary is displayed on the work page (live session or offline
  snapshot)
- **THEN** the "Gut" and "Schlecht" buttons, the "Privacy" checkbox with
  exclamation sign, and the German explanation line are visible below the
  summary text

#### Scenario: Explanation line states flag meaning and data flow

- **WHEN** the feedback row is displayed
- **THEN** the German explanation states that clicking the Privacy checkbox
  indicates a potential privacy risk or an incorrect citation in the
  summary, and that clicking a button stores the verdict (with the checkbox
  flag and the current search history) on the server

#### Scenario: Snapshot feedback sends no history

- **WHEN** the user sends feedback on the offline snapshot landing view
- **THEN** the request is sent without a sealed history and the entry is
  logged with `thread: null`

### Requirement: Feedback submission

Clicking "Gut" or "Schlecht" SHALL send exactly one feedback request
containing the verdict ("good" or "bad"), the current state of the Privacy
checkbox, the summary text as currently displayed, and the opaque state
pair (thread state token and its session id) when one exists. A successful
send SHALL be visibly acknowledged; a failed send SHALL be recoverable.
Feedback submission SHALL never affect the summary or the rest of the work
page.

#### Scenario: Positive feedback sent

- **WHEN** the user clicks "Gut"
- **THEN** one POST request with verdict "good", the checkbox state, the
  displayed summary text and the state pair is sent, the choice is
  acknowledged, and both buttons are disabled until the next summary

#### Scenario: Send failure is recoverable

- **WHEN** the feedback request fails (e.g. API unreachable)
- **THEN** a German error hint is shown, the buttons remain usable for
  retry, and no other pane is affected

#### Scenario: Feedback resets per summary version

- **WHEN** a new summary replaces the displayed one (new search, refine,
  or refine after document toggles)
- **THEN** the feedback row is reset (buttons re-enabled, previous choice
  and checkbox cleared) — both the initial and refined summaries can
  receive feedback

### Requirement: Feedback endpoint

The API SHALL expose `POST /feedback` accepting a verdict, the privacy flag
(true when the user indicated a potential privacy risk or an incorrect
citation), and the sealed history (state token + session id). The endpoint
SHALL decode the state token with the session-bound seal and SHALL append
one JSON log entry per call; a token that fails to open SHALL be logged
without history instead of failing the request.

#### Scenario: Valid feedback appended

- **WHEN** a feedback request with a valid sealed token arrives
- **THEN** the log gains one entry with the timestamp, verdict, privacy
  flag, session id, the summary text as sent to the frontend (verbatim),
  and the decoded history (q0, turns), and the response is 200 with a
  small acknowledgement body

#### Scenario: Broken seal does not fail

- **WHEN** the state token is expired, tampered or foreign-session
- **THEN** the entry is appended with `thread: null` and the response is
  still 200

#### Scenario: Invalid verdict rejected

- **WHEN** the verdict is not "good" or "bad"
- **THEN** the API responds 422 and nothing is appended

### Requirement: Feedback log size cap

The feedback log file `log/feedback.json` SHALL contain at most 1000
entries. Appending beyond the cap SHALL remove the oldest entries first.
Concurrent appends SHALL not corrupt the file (reads always see valid JSON
or the previous complete state).

#### Scenario: Cap enforced

- **WHEN** the 1001st feedback entry is appended
- **THEN** the log contains exactly 1000 entries with the oldest entry
  removed

#### Scenario: Concurrent appends stay consistent

- **WHEN** two feedback requests arrive at the same time
- **THEN** both entries end up in the log and the file remains valid JSON
