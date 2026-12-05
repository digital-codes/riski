# Spec Delta

## MODIFIED Requirements

### Requirement: PII-free context and summaries (person names)

Generated summaries SHALL NOT contain person names (PII). Enforcement is
ARCHITECTURAL — prompt instructions alone are no valid control, because the
model copies names it can see. The guard operates in two layers: person
names in the document context entering the prompt are replaced by
per-request-consistent pseudonyms (`[PERSON_1]`, `[PERSON_2]`, …) BEFORE
generation (deterministic, vocabulary-based detector over the decrypted
`"Person_meta"` display names — capability `person-privacy`; cached;
word boundaries), and the produced summary runs the same
detector AFTER generation, with surviving occurrences redacted
deterministically (`[PERSON_n]` / "(Name entfernt)", bare member-name lists
collapse to the marker) — no repair-LLM dependency. System prompts instruct
positively (reference persons only via pseudonyms and file/fraction
references). The displayed/stored summary is therefore never rendered with
an unredacted person name, regardless of model compliance.

#### Scenario: Names scrubbed before generation
- **WHEN** a document teaser/source chunk containing person names enters
  the summarization prompt
- **THEN** the names appear in the prompt as pseudonyms `[PERSON_n]`
  (consistent per request), never as real names

#### Scenario: Model enumerates despite scrubbing
- **WHEN** the model produces a name enumeration anyway (e.g. it
  hallucinates around membership questions)
- **THEN** the output verification finds surviving names and the stored
  summary is deterministically redacted before it renders

#### Scenario: Clean summaries pass through untouched
- **WHEN** the produced summary contains no person-name matches
- **THEN** the summary is stored as generated

#### Scenario: Public mirrors-only mode (no reveal key)
- **WHEN** the guard cannot load the decrypted name vocabulary because the
  serving process has NO reveal key configured (public website deployment;
  no keys needed since the RO role cannot reach `Person_meta` and the
  masked mirrors carry no names)
- **THEN** the guard logs the mode at INFO and stays disabled for that
  process (prompt context comes from the always-public `*_pii` masked
  mirrors); this is a supported configuration, not a failure

#### Scenario: Keyless process with masked mirrors disabled reports loudly
- **WHEN** the decrypted vocabulary is unavailable AND `pii.use_pii_text`
  is disabled on the same process
- **THEN** the combination is reported LOUDLY (raw columns with person
  names would reach prompts with neither control active)
