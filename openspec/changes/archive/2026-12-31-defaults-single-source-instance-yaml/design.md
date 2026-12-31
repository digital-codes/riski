# Design

## Context

`DEFAULTS` in `src/instanceConfig.py` is a full literal dict; the
shipped template carries a key-set-identical copy (verified same key
set 2026-12-31; the code-side dict predates the template split change
`py311…`/config-anchored change and stayed only as a safety net). Two
carriers = drift risk.

## Approach

1. `_template_defaults()` (already reads the tracked template) becomes
   the sole builder: `DEFAULTS = _shipped`.
2. Structural manifest: `REQUIRED_DEFAULT_KEYS` (tuple of dotted key
   paths — every leaf that callers resolve). `_require_completeness()`
   at import raises `RuntimeError` listing missing paths (import-time
   loud failure per spec; never a silent partial set).
3. `DEFAULT_DATA_DIR` = parent of the template's paths.json_dir (code
   keeps no value).
4. Template header rewritten: this file IS the defaults source and the
   deployment's starting point (copy to the live path).
5. Tests: manifest ⊆ template keys, template ⊇ manifest, verbatim
   guard unchanged; old value-parity tests (shipped-file-equals-
   defaults) keep running — they're tautological for the VALUES now,
   but still pin the merge behavior with a live config file.

## Decision notes

- No lazy import-time parse per call: DEFAULTS is materialized once
  (same as today) — the template is tracked, always present in a
  checkout; failure mode is a named import-time error, not a fallback.
- The live-instance scenario (deployment pin overrides) is untouched —
  `_build_config` order: template defaults < config file < env.
- `DEFAULT_DATA_DIR` remains as a derived convenience (report-only in
  riskiUpdate now).
