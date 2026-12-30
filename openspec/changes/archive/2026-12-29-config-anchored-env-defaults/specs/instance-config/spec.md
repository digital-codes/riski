# Spec Delta

## MODIFIED Requirements

### Requirement: Instance configuration file and resolution order

The system SHALL read instance-specific settings (OParl system URL, data
directories, geo sources, matching rules, branding, map center, default
query) from a single config file, overridable per entry by environment
variables (`RISKI_<SECTION>__<KEY>`). Resolution order: environment, then
config file, then code defaults; no config SHALL mean today's Karlsruhe
behavior. Environment-controlled knobs with default values are anchored
in the config defaults per "Config-anchored environment defaults".

#### Scenario: Second instance without code edits
- **WHEN** an instance config names another OParl system URL, a different
  database name and different data directories
- **THEN** crawl, import, enrichment and serving run against that instance
  with no source-file changes

#### Scenario: Environment wins
- **WHEN** an instance config value is also provided as an environment
  variable
- **THEN** the environment variable is used

#### Scenario: No config means Karlsruhe defaults
- **WHEN** no instance config file exists and no overrides are set
- **THEN** the pipeline behaves exactly as the current Karlsruhe deployment

#### Scenario: One data-directory contract for crawler and enrichment
- **WHEN** an instance config file pins the `paths` section (e.g.
  `/mnt_cloud` trees) and NO `RISKI_DATA_DIR` is exported
- **THEN** the orchestrator's enrichment phase directories (
  `ko_pdf`/`ko_extracted`/`ko_sums` consumers) resolve from the SAME
  merged `paths` section as the crawler — not from a bare env-or-
  hardcoded fallback — and the preflight's `--check` claps all phases
  onto the configured tree (amendment 2026-12-30: the OCR/sums dirs used
  to skip the config file layer and quarantined such deployments on the
  `/mnt_ai` Karlsruhe default)

#### Scenario: Live config file is deployment-local
- **WHEN** the repository is cloned fresh
- **THEN** only `config/instance.yaml.template` ships (parity-guarded to
  `DEFAULTS`), the live `config/instance.yaml` is git-ignored, and a
  deployment starts from pure `DEFAULTS` until it copies the template
  and pins its values (amendment 2026-12-30; enforced by
  `test_live_config_file_is_not_tracked`)

## ADDED Requirements

### Requirement: Config-anchored environment defaults
Every environment-controlled knob with a default value SHALL have that
default anchored in the code-side `DEFAULTS` mapping of
`src/instanceConfig.py`, mirrored by the shipped
`config/instance.yaml.template` (amendment 2026-12-30: the live
`config/instance.yaml` is deployment-local and git-ignored — the parity
guard watches the template).
Call sites SHALL resolve through the instanceConfig helpers — never
through an `os.getenv` literal default in module code.

#### Scenario: DEFAULTS anchor applies with neither env nor file value
- **WHEN** neither a knob's env variable nor its config file key is set
- **THEN** the value comes from the `DEFAULTS` anchor (today's effective
  default), never from a call-site literal

### Requirement: Legacy environment aliases
Environment names outside the `RISKI_<SECTION>__<KEY>` scheme (e.g.
`REMOTE_LLM_LOG`, `KG_APP_INTEGRATION`, `RISKI_STORY_*`) SHALL be
declared in one alias table mapping each name to its config
`(section, key)` and SHALL keep working unchanged. Resolution: the
named env variable first, then the config file value, then the
`DEFAULTS` anchor. Effective behavior of every migrated knob SHALL be
unchanged: same env name, same effective default, same parsing.

#### Scenario: Legacy env var keeps working against the config default
- **WHEN** a deployment sets `REMOTE_LLM_LOG=0` (aliased to a config key)
  without touching the config file
- **THEN** the call-log disables exactly as before the refactor

#### Scenario: Config file value applies when env unset
- **WHEN** an aliased knob's env variable is unset and the instance config
  file sets the mapped key
- **THEN** the config file value applies

### Requirement: Verbatim env-default guard
An enforcement test SHALL grep module code (src/ and scripts/, excluding
tests) for verbatim `os.getenv` literal defaults and only accept names
on the exempt allowlist declared next to the alias table in
instanceConfig (bootstrap variables `RISKI_INSTANCE_CONFIG`,
`RISKI_DATA_DIR`, credentials `POSTGRES_URL`, `POSTGRES_RO_URL`,
`RISKI_PG_ADMIN_DB`, foreign endpoints `RIS_DATABASE_URL`,
`SYSONE_TIMEOUT`); a new verbatim default outside the allowlist SHALL
fail the unit suite.

#### Scenario: Verbatim defaults stay out
- **WHEN** the enforcement test scans module code for `os.getenv` calls
  with inline literal defaults
- **THEN** only the exempt bootstrap/credential/endpoints allowlist may
  appear and any other literal default fails the suite
