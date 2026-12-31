# instance-config Specification

## Purpose

Deployment-instance configuration: a second instance of the pipeline (new
database, new download folders, another city's OParl backend) is created by
configuration only — one instance config file with environment overrides
(env > config file > Karlsruhe code defaults) — without editing source
code. Implemented by `src/instanceConfig.py`,
`config/instance.yaml.template` (tracked) + the deployment-local live
`config/instance.yaml`, the instance-aware crawler/enrichment modules,
`GET /instance`, and `scripts/bootstrap_instance.sh`.

## Requirements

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

### Requirement: Config-anchored environment defaults
Every environment-controlled knob with a default value SHALL have that
default anchored in `config/instance.yaml.template` (THE shipped
defaults file, single source; change defaults-single-source-instance-yaml
— superseding the 2026-12-30 amendment which still mirrored a code-side
DEFAULTS dict).
Code SHALL hold STRUCTURAL WIRING only — the required-key manifest, the
env-alias mapping and the derivation rule tables — never default
values; the import SHALL fail loudly when the shipped defaults file
misses a required key.
Call sites SHALL resolve through the instanceConfig helpers — never
through an `os.getenv` literal default in module code.

#### Scenario: Deployment-shape defaults come from instance.yaml only
- **WHEN** a default value for any knob (paths, OParl endpoints, knobs'
  fallbacks) is needed and no live config file exists
- **THEN** the value resolves from the shipped
  `config/instance.yaml.template` — no code-side duplicate exists

#### Scenario: Missing required key fails loudly
- **WHEN** the shipped defaults file is missing or lacks a key in the
  required manifest (structural list in code)
- **THEN** the import fails with a named error listing the missing
  key paths — never a silent partial defaults set

#### Scenario: Key-set equality enforced by tests
- **WHEN** the config-anchored test suite runs
- **THEN** the required manifest, the shipped template and the merged
  defaults carry the same key set (and the suite's verbatim-default /
  host-path guards stay green)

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

### Requirement: Per-interpreter pinned dependency sets

The repository SHALL ship one pinned dependency freeze per supported
CPython minor the pipeline is deployed on: `requirements.txt` (Python
3.12, dev box / primary production) and `requirements-py311.txt`
(Python 3.11 hosts; ka-ris deployment pattern, full flow in
`docs/deployment-py311.md`). Each freeze SHALL resolve on its target
interpreter (`pip install -r <file>` with zero "no matching
distribution" errors) and carry the full import surface; compiled
package pins (numpy, blis, thinc, …) are interpreter-minor specific
(motivation: numpy==2.5.5 frozen on 3.12 is unresolvable on 3.11,
candidates end at 2.4.6).

#### Scenario: Deployment host with Python 3.11 builds its venv from the repo
- **WHEN** `python3.11 -m venv .venv` and `pip install -r
  requirements-py311.txt` run on a Python 3.11 host against the repo
  checkout
- **THEN** pip resolves every pin, the full pipeline import surface is
  importable, and the unit suite passes

#### Scenario: Freeze consistency guard
- **WHEN** the dependency-consistency guard test runs
  (`test_unit_requirements.py`)
- **THEN** every shipped freeze exists and parses pin-only, every
  package name frozen for 3.12 is also pinned for 3.11 (additional
  pip-resolved transitives allowed), and each file's header names its
  target Python minor only (no cross-target notes)

### Requirement: Interpreter note in every requirements file

Every shipped requirements freeze SHALL carry a header comment naming
its target Python minor and the regeneration/verification command, so
regeneration sessions cannot reuse the wrong interpreter.

#### Scenario: Header names the target interpreter
- **WHEN** a freeze file is read
- **THEN** its header states the target Python minor and how the freeze
  is regenerated and verified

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

### Requirement: OParl endpoint defaults (web2)

The Karlsruhe DEFAULTS in `src/instanceConfig.py` and the shipped
`config/instance.yaml.template`
point `oparl.system_url` and `frontend.oparl_link` at the CURRENT OParl
endpoint (`https://web2.karlsruhe.de/ris/oparl`, change `oparl-endpoint-web2`).
The default `oparl.url_rewrites` list is EMPTY: the web2 endpoint serves
proper `/ris/oparl` paths, so the legacy "/ris prefix restore" rule is not
needed; the rewrites MECHANISM stays for other instances or endpoint
regressions (env override `RISKI_OPARL__URL_REWRITES` / config file). The
stored data was migrated once with `scripts/upgrade_oparl_urls.py`
(idempotent rewrite of the `oparlId` columns and `data` payloads; 111,763
rows).

#### Scenario: Karlsruhe defaults point at web2

- **WHEN** no instance config overrides are set
- **THEN** the crawler, file proxies and frontend oparl links use
  `https://web2.karlsruhe.de/ris/oparl` and no `/ris`-prefix rewrite runs

#### Scenario: Legacy endpoint via override

- **WHEN** an instance override points the system URL back at web1
- **THEN** the crawler honours the override and an instance-config
  `url_rewrites` entry can restore the `/ris` prefix without code changes

### Requirement: OParl bodies are enumerated from the system object

The crawler SHALL discover the body IDs to crawl from the OParl `system`
object's `bodies` list instead of a hardcoded body ID. An instance config
entry MAY restrict the crawl to a subset of discovered body IDs; all
discovered bodies SHALL be crawled otherwise. A backend that fails body
enumeration SHALL abort the run with a clear error rather than silently
crawling a wrong body.

#### Scenario: Non-default body IDs are crawled
- **WHEN** the configured OParl system exposes bodies with IDs other than
  "0001"
- **THEN** the crawler enumerates them from the system object and crawls
  their collections

#### Scenario: Configured subset
- **WHEN** the instance config lists specific body IDs
- **THEN** only those bodies' collections are crawled

### Requirement: Crawler transport parameters are configurable

Page size, request delay and URL-rewrite rules SHALL come from the instance
configuration (defaults preserving today's Karlsruhe values: page size 1000,
delay 0.25 s). URL rewrites SHALL be an ordered list of regex/replacement
pairs applied to fetched URLs; the legacy Karlsruhe `web1.karlsruhe.de`
rewriter SHALL be expressible as one such entry, and an empty list SHALL
mean no rewriting.

#### Scenario: Backend-specific rewriting
- **WHEN** the configured backend serves document URLs that need
  rewriting before download
- **THEN** each configured regex/replacement pair is applied to fetched
  URLs in order

### Requirement: City-specific matching rules are configuration

The address-block boilerplate heuristic (house number + postal code +
city), the venue-noise patterns, the document-type canonicalization rules
(e.g. Karlsruhe's `Haushalt THH <n>` product codes) and the organization
classification name-regex rules SHALL be read from the instance config,
with the current Karlsruhe rules as code-level defaults. The organization
classification default SHALL fall back to the configured fallback label.

#### Scenario: Address heuristic for another city
- **WHEN** the instance config names "München" as city
- **THEN** the address-block regex matches `<PLZ> München` instead of
  `<PLZ> Karlsruhe`

#### Scenario: Document-type rules for another backend
- **WHEN** the configured backend uses document-type names without
  Karlsruhe product-code conventions
- **THEN** canonicalization falls through verbatim for unknown patterns
  instead of misclassifying them

### Requirement: Instance endpoint and frontend branding

The API SHALL expose `GET /instance` returning the frontend-relevant
instance settings: display title, city name, legal/imprint and privacy
links, data-source list, map center/zoom, and the default search query.
The web app SHALL fetch this at startup and render branding, map view
center and legal pages from it instead of hardcoded strings.

#### Scenario: Frontend adapts to the instance
- **WHEN** the app starts against an API serving a different instance
  config
- **THEN** title, footer, legal texts, map center and default query come
  from `GET /instance`

### Requirement: Fresh-instance bootstrap

The repository SHALL provide a documented bootstrap path (script + README
section) that creates a fresh database (name/credentials via the existing
`DB_*`/`POSTGRES_URL` resolution), generates the schema, runs crawl →
import → OCR → summaries → embeddings → geo loading from the configured
sources, and starts the API — entirely driven by the instance config.

#### Scenario: Second instance end-to-end
- **WHEN** the bootstrap script runs with a second instance's config
- **THEN** a new database is populated from the configured OParl backend
  and the API serves it, without touching the original instance's database
  or data directories
