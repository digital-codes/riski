# Tasks

## 1. Build the 3.11 freeze

- [x] 1.1 Create `.venv311` from `/usr/bin/python3.11` (pip upgraded to
  latest in that venv).
- [x] 1.2 Generate the package-name list from `requirements.txt`;
  install into `.venv311` with resolution (no cross-python pins),
  capturing the resolver log; force the spaCy model wheel exactly as in
  `requirements.txt` (direct URL + sha256).
- [x] 1.3 Freeze → `requirements-py311.txt`; header: target interpreter
  (3.11), regeneration + verification commands (same wording as the
  changed `requirements.txt` header, which must also state 3.12
  explicitly).
- [x] 1.4 Update the `requirements.txt` header (Python 3.12 note) only —
  no version pins change.

## 2. Verify on 3.11

- [x] 2.1 Import sweep: all 18 update-pipeline/kg module imports from
  todo §4 succeed under `.venv311/bin/python`.
- [x] 2.2 `pytest src/tests -m unit` fully green under `.venv311` (note:
  skip the rismdl-synced-names test per its env gap, or document the
  expected env difference).
- [x] 2.3 Ground-truth resolution check: `--dry-run` install of
  `requirements-py311.txt` inside `.venv311` resolves with zero
  "no matching distribution" errors.

## 3. Documentation + guard

- [x] 3.1 README Setup + cron sections: per-host matrix
  (3.11 → `requirements-py311.txt`, 3.12 → `requirements.txt`), plus
  regeneration commands per file (docs crosscheck with
  `docs/todo.md` §4 note update).
- [x] 3.2 New unit test: consistency guard — both freezes exist,
  parse pin-only, same package-name set, headers name their target
  Python minor; wired as `-m unit`.
- [x] 3.3 `docs/todo.md` §4 updated: freeze matrix state + the
  deployment-host 3.11 evidence (numpy 2.5.5 failure trace), striked or
  rewritten per current state.

## 4. Workflow follow-up

- [x] 4.1 docs crosscheck (README bullets vs files vs guard) +
  deployment steps for the ka-ris host (pull → venv → install) in
  `docs/todo.md`; then commit + archive per OpenSpec discipline.
  *Done 2026-12-31: committed `7926a45`.*
