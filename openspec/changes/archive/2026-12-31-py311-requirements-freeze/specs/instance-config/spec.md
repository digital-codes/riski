# Spec Delta

## ADDED Requirements

### Requirement: Per-interpreter pinned dependency sets

The repository SHALL ship one pinned dependency freeze per supported
CPython minor the pipeline is deployed on, named
`requirements-py<major><minor>.txt` (e.g. `requirements-py311.txt` for
Python 3.11; the legacy `requirements.txt` keeps its role as the
dev-box/Python-3.12 artifact). Each file SHALL freeze a set that
resolves AND imports cleanly on its target interpreter (same import
surface as the dev freeze), and each file SHALL be installable with
`pip install -r <file>` on that interpreter without cross-interpreter
pin failures (e.g. numpy wheels that require a newer Python).

#### Scenario: Deployment host with Python 3.11 builds its venv from the repo
- **WHEN** `python3.11 -m venv .venv` and `pip install -r
  requirements-py311.txt` run on a Python 3.11 host against the repo
  checkout
- **THEN** pip resolves every pin, the full pipeline import surface is
  importable, and the unit suite passes

#### Scenario: No cross-interpreter pin failures in the suite guard
- **WHEN** the dependency-consistency guard test runs
- **THEN** every shipped `requirements-py*.txt` exists, parses
  (pin-only lines), and matches the package-name set of
  `requirements.txt` (versions may differ per interpreter), and each
  file's header names its target Python minor

### Requirement: Interpreter note in every requirements file

Every shipped requirements freeze SHALL carry a header comment naming
its target Python minor and the regeneration/verification command, so
regeneration sessions cannot reuse the wrong interpreter.

#### Scenario: Header names the target interpreter
- **WHEN** a freeze file is read
- **THEN** its header states the target Python minor and how the freeze
  is regenerated and verified
