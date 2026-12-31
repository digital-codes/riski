# Tasks

- [x] 1. Build the required-key manifest (`REQUIRED_DEFAULT_KEYS`, dotted
  paths for every leaf callers resolve) and `_require_completeness()` —
  import-time loud failure; delete the code-side `DEFAULTS` literal dict,
  set `DEFAULTS deepcopy(_template_defaults())`; `DEFAULT_DATA_DIR`
  derives from the template's paths.json_dir.
- [x] 2. Template header text: THE defaults file + deployment starting
  point (not "a template copy only").
- [x] 3. Tests: `test_required_manifest_covers_template` (key sets equal),
  `test_missing_required_key_fails_named` (fixture: broken template copy
  via RISKI_TEST template path + import isolation), plus the existing
  suite stay-green.
- [x] 4. Docs sync: README config-anchoring wording (single source =
  instance.yaml), `docs/config-migration-2026-12-29.md` note, `docs/todo.md`
  §26 entry; commit + archive per OpenSpec discipline.
