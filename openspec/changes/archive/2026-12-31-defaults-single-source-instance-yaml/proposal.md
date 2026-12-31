# Proposal

## Why

The owner directive: there must be only ONE single source for defaults
— the `instance.yaml` file. Today the default VALUES exist TWICE: the
code-side `instanceConfig.DEFAULTS` dict (a full literal copy) AND the
shipped `config/instance.yaml.template` (which already carries a
key-set-identical copy — verified 2026-12-31: template-only keys = [],
code-only keys = []). Any future default edit that touches only one of
the two sides can drift silently (the parity guard catches it late).

## What Changes

- **SINGLE SOURCE**: `instanceConfig.DEFAULTS` is built by parsing the
  shipped template at import time (`_template_defaults()` — already in
  place); the code-side literal dict is DELETED. The template carries
  every section/key (values + comments); code carries only structural
  wiring (env aliases, RISKI_DATA_DIR derivation map, required-key
  completeness).
- **Completeness enforcement**: a required-key manifest in code (key
  paths only, no values) is checked at import — a template missing a
  required key fails the import LOUDLY (named list), never silently.
- The template header text ("this file is a TEMPLATE") updates: it is
  THE defaults source AND the deployment's starting config (copy to the
  live path, pin instance values).
- Call sites unchanged: `flag()`/`setting()` resolution order remains
  env > live config file > shipped defaults; RISKI_DATA_DIR derivation,
  bootstrap allowlist, ALIASES untouched. **BREAKING: none**
  (key sets already identical; behavior byte-equal for every context).

## Capabilities

### Modified Capabilities

- `instance-config`: the defaults single-source contract — the shipped
  `config/instance.yaml.template` is the sole defaults carrier; code
  holds structural wiring (required keys, derivation rules) but no
  default values; completeness is enforced at import.

## Impact

- `src/instanceConfig.py` — DEFAULTS built from the template; the
  code-side dict deleted; DEFAULT_DATA_DIR derives from the template's
  paths.json_dir; completeness check.
- `config/instance.yaml.template` header text update (it IS the
  defaults file now).
- README wording (env-knob anchoring table row, Setup references) —
  "anchored in instance.yaml".
- Tests: required-key completeness test; key-set equality between the
  template and the required manifest (the old parity tests collapse
  into it, keep both for belt-and-braces).
