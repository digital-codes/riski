# Proposal

## Why

The existing `pii-text-masking` capability masks the `*_pii` mirrors with a
pure `Person`-table vocabulary match. Production data shows three leak classes
it cannot cover: bare given-name mentions that the vocabulary pass leaves
untouched when producers never masked the row, full names that neither spaCy
NER (used for write-time production) nor the vocabulary reliably catches in
table-heavy markdown (e.g. "Antrag der Stadträtin Bettina Lisbach, der
Stadträte XXXXXXXXXXXXXX …" in the same sentence), and name-shaped residue
after NER misses that stays visible without any review record. Because the
generative summarizer consumes the mirrors, every residual name risks exactly
the wrong-context fabrication the mirrors exist to prevent. A measured rerun
probe found person-context given-name leaks ("Bettina" 224, "Friedemann" 62,
"Sonja"/"Thomas"/"Herbert"/"Gabriele"/"Jürgen") in a 20k-row sample, plus
~350 bare or context-bearing occurrences overall.

## What Changes

- **Replace the mirror backfill engine** with a deterministic multi-stage
  erasure pipeline (`scripts/pii_person_mask.py`): spaCy NER candidates +
  guard chain (street suffixes, location stems, titles/stopwords, acronym and
  junk filters), context-anchored masks (e.g. "Stadträtin …", genitive
  "Mentrups"), LLM recall stage (`Mistral` via the instance summary
  credentials) with per-window review, and persistent decisions cache.
- **Low-confidence erasure policy**: sentences whose name-shaped candidates
  end up neither masked nor LLM-resolved are removed entirely in the teaser
  mirror and blank-filled (same length) in the chunk mirror — length and
  `char_start`/`char_end` invariants hold in all cases.
- **Given-name vocabulary final pass** (`scripts/pii_givenvocab_mask.py`):
  word-boundary masking of `Person.givenname` tokens outside street
  compounds, independent of NER/LLM (deterministic, covers the measured leak
  class).
- **Damage self-healing**: each run re-derives every mirror from the raw
  column; vocabulary/masking damage from earlier passes (e.g.
  `XXXX-XXXXXXXXX-Straße`) is restored automatically (13,106 + 4,022 spans in
  the production runs). Raw `text`/`teaser` columns remain untouched at all
  times (**BREAKING** for anything writing mirrors without re-derivation:
  the backfill no longer treats the previous mirror as the source of truth).
- **Idempotence via persisted decisions**: reruns (also `--no-llm`) load the
  persisted decision cache; without it, a rerun would erase sentences the LLM
  had resolved (measured: 33/300 teasers, 79/200 chunks would change).
- **Audit artifacts**: change CSVs (`table`, key columns only — PII-free),
  detail CSVs and run logs under `results/pii_redact_20261130/`
  (local-only per repo convention), self-test suite, residual-risk audit
  scripts; AI-Act/GDPR classification and risk register in
  `docs/ai-transparency.md`.
- **Out of scope (documented residual)**: `File.name`/`filename` leak names
  (e.g. "Gutachen_Dr_Jopen"); handled in docs as unresolved issue, not in
  this change.

## Capabilities

### New Capabilities

- `pii-person-erasure`: erasure-pipeline behavior of the mirror backfill —
  multi-stage name recognition with confidence-based sentence erasure,
  length-preserving mirrors under all policies, decisions-cache idempotence,
  street/location guards, given-name vocabulary pass, damage self-healing,
  and the PII-free audit trail.

### Modified Capabilities

- `pii-text-masking`: the backfill requirement changes from "vocabulary
  mirror rebuild" to "erasure-pipeline rebuild" (write-time producer
  vocabulary masking and the `use_pii_text` consumption switch are
  unchanged). Mirror maintenance stays ungated by `use_pii_text`.

### Unmodified behavior (retained by `pii-text-masking`)

The write-time mask rules, the name-field vocabulary restrictions
(`name`/`givenname`/`familyname` only, never `affix`/`formofaddress`/
`gender`), the mirror storage requirements and the `use_pii_text`
consumption switch stay exactly as specified in the existing capability.
