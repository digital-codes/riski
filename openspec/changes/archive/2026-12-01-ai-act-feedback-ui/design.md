# Design

## Context

riski is a FastAPI backend (`src/search/apiServer.py`) plus a Vue 3 app
(`app/`). Summaries render in `SummaryCard.vue` (header = heading + red AI
disclaimer, body = markdown, bottom = document list). Follow-up state is
already an AES-GCM sealed token (`src/kg/kgFollowups.py`: `seal_state` /
`open_state`, session-bound, `v1.` prefixed) carried as `state` +
`state_session` in WorkPage (`stateToken`/`stateSession`); the landing view
is a bundled offline snapshot (`snapshotMode`). The EU labelling icon SVGs
sit in `app/public/icons/ai-act/` (no vite `base` override, so public assets
resolve at the app origin root). `log/` is gitignored and already receives
runtime logs (`llm_debug.log`, `api_debug.log`). The Bundesnetzagentur
citation targets were fetched and verified on 2026-12-01: the Risikostufen
page carries the "Begrenztes Risiko → Transparenzpflichten" block, the
Transparenzpflichten page the Art. 50(4) deployer table row for
public-interest text.

## Goals / Non-Goals

**Goals:**

- Honest, verifiable public marking: icons on the summary card, a
  classification section on the home page, working citations.
- A feedback channel that is cheap for users (2 clicks + optional checkbox)
  and useful for operators (verdict + conversation history in one JSON log).
- Zero impact on search/summary behavior; feedback failures never surface as
  page errors beyond a local hint.

**Non-Goals:**

- No feedback analytics/aggregation UI, no admin moderation view.
- No change to the sealing scheme itself (feedback reuses `open_state` as-is).
- No e-mail/contact infrastructure for complaints (the notice describes the
  in-app feedback buttons as the channel).
- No re-classification discussion: the docs work confirms the existing
  assessment, it does not re-derive it (see
  `docs/ai-transparency.md` §1/§6).

## Decisions

### D1 — Icon pairing: header "AI MODIFIED", footer "AI GENERATED"

The user's working hypothesis ("modified is probably the right one") is
adopted for the header: the summary output is presented as a rework of
harvested council documents, so the "AI MODIFIED" EU marking goes next to
the heading. The footer gets the second marking, "AI GENERATED", because
the summary text itself is fully machine-written — carrying both marks is
the legally safe (over-inclusive) reading of Art. 50(4) sentence 2 and
mirrors the two disclosure facets (content source modified / text
generated). Variant: `*_black transparent.svg` (dark glyphs for the white
card). Files are referenced by public URL with percent-encoded spaces
(`/icons/ai-act/LABEL_AI%20MODIFIED_black%20transparent.svg`) — no build
import, so the 12 loose SVGs stay untouched. Alternative considered:
self-drawn inline SVG — rejected, the official assets already exist and
C2PA-style tooling may later check for them.

### D2 — Feedback row lives in SummaryCard, state lives in WorkPage

`SummaryCard.vue` renders the icons (header/footer) and a new feedback strip
as the card's footer block, below the document list. It owns only the
checkbox state and emits `feedback({ verdict, privacy })`; `WorkPage.vue`
attaches `stateToken`/`stateSession` and calls the API. Rationale: the card
already owns the summary presentation; WorkPage owns all session/thread
plumbing (existing pattern: `refine`, `toggle-file` are also card-emitted,
page-handled). The strip renders whenever a summary is displayed —
including the offline snapshot landing view (user correction: the feedback
line was expected below the canned summary as well); in snapshot mode the
request simply carries no sealed history (`state`/`session_id` null →
`thread: null` entry). Reset semantics: WorkPage binds the card's reset to
the session by keying state — a new search (new `sessionId`) resets the
feedback row (user correction: one verdict per conversation was too
strict — a watched `summary` change resets the row, so the initial AND
every refine output accept fresh feedback; entries are not distinguished
in the log, the timestamp separates them).

### D3 — API contract and seal failure handling

The feedback explanation line must state two things (user requirement): that
checking the "Privacy" box indicates a potential privacy risk or an
incorrect citation in the summary, and that clicking a button stores the
verdict (with the checkbox flag and the search history) on the server.

`POST /feedback` body: `{ "verdict": "good"|"bad", "privacy": bool,
"state": str|null, "session_id": str|null }` → `{"ok": true}`. Pydantic
`Literal["good","bad"]` yields the 422 for unknown verdicts. The `privacy`
flag carries the checkbox's meaning: the user flagged a potential privacy
risk or an incorrect citation in the summary. The sealed
history is decoded with `open_state(state, session_id)`; any failure
(expired, tampered, missing session key, plain ValueError/InvalidTag) is
caught and logged as `thread: null` — feedback about a bad summary must not
be lost to a stale token, and the endpoint is unauthenticated by design.
The frontend treats the state pair as OPAQUE: `_consumeState` stores
whatever the latest response provides (`state`/`state_session` — present
on every /ask and /followup response, not only when followup chips were
generated) and feedback returns it verbatim; seal/decode is backend
policy (session-bound seal, no database).
Entries contain only: ISO timestamp, verdict, privacy flag, the last
summarizer output verbatim as sent to the frontend (initial or refined —
no distinguishing field, the timestamp separates them), session id,
decoded thread (`q0`, sanitized turns) when available. No IP, no user agent
(data minimization).

### D4 — Feedback log: JSON list, lock, atomic replace, cap 1000

New helper `src/search/feedbackLog.py`: `append_feedback(entry)` performs
read-modify-write under a `threading.Lock`, trims to the last 1000 entries,
and writes via temp file + `os.replace` (atomic on POSIX), so a crash
mid-write leaves the previous complete file. Path resolution is
cwd-independent: `<repo root>/log/feedback.json` derived from
`__file__`, overridable via `RISKI_FEEDBACK_LOG` for tests. A corrupt
existing file is moved aside (`.bak`) and the log starts fresh instead of
poisoning every later append. `threading.Lock` is sufficient because the
supervisor runs a single uvicorn worker; multi-worker deployment is not in
use (noted in Risks). The user's literal `log/feeedback.json` was read as a
typo — the file is `log/feedback.json`. The log holds queries (personal
data): the file is created owner-only (explicit `chmod 0600` after the
atomic replace), and the service's process umask (`umask=077`) lives in
the DEPLOYMENT config (`riski-api.supervisor.conf`) — `os.umask()` is
process-global and must not be a hidden import side effect; pre-existing
protected files (`.env`, `src/private.py`) are unaffected by umask in any
case.

### D5 — Home page section: static German content, verbatim-marked quotes

The "KI & Risikoeinstufung" section is plain static markup in
`HomePage.vue` (no new config surface): a short statement of what the system
does, the classification statement ("begrenztes Risiko", transparency
obligations as the operative duty), two short verbatim quotes from the
Bundesnetzagentur pages (marked as quotes, linked, `target="_blank"
rel="noopener noreferrer"`), the Art. 50(4) sentence-2 disclosure
statement, and the research-project notice (public research project,
feedback welcome, complaints handled as quickly as possible, pointing at the
feedback buttons). The PII caveat sentence ("masking is best-effort; errors
cannot be ruled out") is included because it conditions the classification
statement. Styling reuses the `.section` pattern with a distinct tint
similar to `.privacy-note`.

### D6 — Docs: confirmation, not re-derivation

`docs/ai-transparency.md` gains an explicit classification block ("Einordnung:
begrenztes Risiko / limited risk") citing the two BNetzA pages + the
KI-Compass walk-through recorded in `docs/ai-act/ai-act-compliance.txt`
(result: Art. 50(1), 50(2), 50(4) sentence 2 apply; 50(3) and 50(4)
sentence 1 do not), plus the PII caveat (best-effort masking, §2 residual
risks) and a pointer to the now-implemented markings. §4 (public marking)
is updated from "Vorschläge" to "implementiert" (icons + front-page
section). `docs/ai-act/ai-act-compliance.txt` gets a short confirmation
header noting the confirmed classification and where it is documented.
Both host documents are German — revisions stay in the host document's
language (quoted BNetzA statements verbatim); new code files use English
docstrings/comments, German UI strings verbatim.

## Risks / Trade-offs

- [Sealed token expired (>7 days) at feedback time] → decoded as
  `thread: null`, entry still recorded; acceptable because most feedback
  happens within a session.
- [Multi-worker deployment would defeat `threading.Lock`] → single-worker
  supervisor today; if that changes, move the lock to an OS-level lockfile
  (task note in feedbackLog docstring).
- [Feedback log grows as an attack target (unauthenticated endpoint)] →
  1000-entry cap bounds the file; a further rate limit is out of scope but
  the endpoint ignores unknown fields and never executes content — entries
  are data, never rendered.
- [Log contains queries (personal data)] → the German explanation line
  states the data flow (verdict + search history stored on the server) and
  what the Privacy checkbox means; the log is gitignored, local-only, and
  capped; retention beyond 1000 entries is impossible by construction.
- [Icon SVGs use spaces in filenames] → percent-encoding in URLs; verified
  reachable under vite's public dir convention.
- [Classification quote drift (BNetzA page edits)] → quotes kept short,
  dated in the docs ("Stand: 2026-12-01"), links to the source page let
  readers verify; doc-review cadence (annual, §3) re-checks them.

## Migration Plan

Additive only: new route, new helper module, new UI blocks, doc edits. No
DB change, no config change, no breaking contract. Rollback = revert commit;
the only persistent artifact (`log/feedback.json`) is disposable and
gitignored. Deploy order irrelevant (frontend tolerates a missing
`/feedback` route via the recoverable-error path; backend route is inert
without frontend callers).

## Open Questions

None — icon pairing (D1) follows the user's stated lean; log filename typo
(D4) resolved to `log/feedback.json`.
