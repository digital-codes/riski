# Design

## Context

`requirements.txt` came from `.venv/bin/pip freeze` on Python 3.12.16
(todo §4). The ka-ris deployment host runs Python 3.11; the first night
setup crashed on `numpy==2.5.5` — on 3.11 pip can only see numpy ≤
2.4.6 (2.5.x wheels target newer CPython). Cross-minor freezes are
inherently non-portable for compiled packages (numpy, blis, thinc,
rapidfuzz, spacy ecosystem), so a per-minor freeze file is the durable
fix.

## Approach

1. Build `.venv311` locally with `/usr/bin/python3.11`.
2. Derive the install list from `requirements.txt` (package NAMES
   only), let pip resolve 3.11-compatible versions, install, then
   `pip freeze` → `requirements-py311.txt`.
3. Verify on 3.11: the 18-module import sweep used by todo §4 +
   `pytest src/tests -m unit` fully green.
4. Add header comments (both files) + README matrix + the unit-suite
   consistency guard. Compatibility ground truth: a
   `pip install --dry-run -r requirements-py311.txt` on 3.11 must
   resolve (run in the implementation task, not asserted by CI to avoid
   network-dependent unit tests).

## Decision notes

- **Don't lower `requirements.txt` pins to 3.11**: the dev box runs
  3.12 (todo §4 contract); downgrading numpy etc. there could churn
  API surface (numpy 2.2 vs 2.5) for no benefit. Two files, same name
  set, versions per interpreter.
- **Name-set guard direction**: every package NAME frozen for 3.12 must
  also be present in the 3.11 freeze (staleness caught); the 3.11 file
  may carry ADDITIONAL pip-resolved transitive pins (observed: newer
  httpx → httpcore2 + truststore). Versions per interpreter are
  expected.
- **No lock tools (pip-tools/uv) introduced**: the project ships plain
  freezes (established pattern); introducing a second tool class for
  this is out of scope.
- spaCy model: the de_core_news_md pin is `py3-none-any` — identical in
  both files.

## Open Questions

(none — owner decision 2026-12-31: "custom requirements.txt for py 3.11".)
