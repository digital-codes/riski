# Spec Delta

## MODIFIED Requirements

### Requirement: Config-anchored environment defaults
Every environment-controlled knob with a default value SHALL have that
default anchored in `config/instance.yaml.template` (THE shipped
defaults file, single source; change defaults-single-source-instance-yaml).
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
