# Proposal

## Why

`requirements.txt` is a pip-freeze made on the dev box (Python 3.12.16,
todo §4). The ka-ris deployment host runs **Python 3.11**, where several
pins do not resolve — first failure observed: `numpy==2.5.5` has no
wheel compatible with 3.11 (pip's candidate list ends at 2.4.6 there),
so `pip install -r requirements.txt` aborts mid-run and the deployment
venv cannot be built from the repo (owner report 2026-12-31).

## What Changes

- Ship a **second pinned freeze, `requirements-py311.txt`**, generated
  on Python 3.11 (`/usr/bin/python3.11`) from the same SOFT dependency
  contract (same import surface, all 18 pipeline/kg modules importable,
  unit suite green under 3.11) — `requirements.txt` (3.12) stays the
  dev-box/primary artifact.
- Header comments on BOTH files stating which Python minor they target
  and how to regenerate/verify, so the next freeze can't silently reuse
  the wrong interpreter.
- README Setup / cron bullets: per-host install matrix (3.11 host →
  `requirements-py311.txt`, 3.12 dev box → `requirements.txt`).
- A small **consistency guard** in the unit suite: both files exist,
  parse line-by-line, cover the same package NAME set (versions may
  differ per interpreter), and neither carries the known-cross-python
  trap without its interpreter note in the header.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `instance-config` — deployment-provisioning surface: the pinned
  dependency sets become per-Python-minor artifacts (provisioning step
  of a new deployment), documented with the same owner rule as the
  config template split (repo ships both files; no per-host edits
  needed).

## Impact

- **New file** `requirements-py311.txt` (pin freeze generated with
  `/usr/bin/python3.11`, verified live: module import sweep + unit
  suite).
- `requirements.txt` header comment clarifies 3.12-only (no pins
  changed — dev box keeps working).
- README Setup bullet + cron section updated (which file per host).
- Unit suite: new consistency-guard test; existing 837 tests untouched.
- No runtime code changes; no behavior change for tests or pipeline.
