# Design — pii-person-erasure-mirrors

## Context

The mirrors (`File.teaser_pii`, `File_chunks.text_pii`) exist and are
maintained by write-time vocabulary masking plus a backfill
(`src/update/pgPiiMask.py`), consumed by the summarizer via
`use_pii_text`. Production scans show the vocabulary approach cannot cover
names absent (or shaped differently) in `Person` names, bare given names, or
table-cell mentions. A rebuild pass ran over the production database
(52,095 teasers, 95,981 chunks scanned; 720 + 5,200 rows updated; 194,530 +
41,628 masks; 13,106 + 4,022 damage restores, 3,571 blanked sentences,
0 failed LLM calls). The engine lives in `scripts/pii_person_mask.py`
(spaCy `de_core_news_md` + guard chain + context anchors + LLM recall +
decisions cache) and `scripts/pii_givenvocab_mask.py` (deterministic
given-name pass). See `docs/ai-transparency.md` for the legal/privacy
classification (AI Act Deployer, not high-risk; GDPR technical measure) and
`results/pii_redact_20261130/README.md` for the artifact inventory.

## Goals / Non-Goals

- Goals: no visible person names in the mirrors beyond NER/LLM/vocab misses;
  length parity always; idempotent reruns; publishable change CSVs; the
  capability runs standalone AND later inside the update workflow.
- Non-Goals: masking `File.name`/`filename` (open issue, see below); masking
  surnames via vocabulary (street/common-word collisions make it unsafe);
  changing producer-time masking semantics; changing the raw columns ever.

## Decisions

1. **spaCy `de_core_news_md` over `sm`/`lg`** — md kept real names the sm
   model turned into ORG/MISC junk (Kita, Pflegeheim) at ~115k chars/s full
   pipeline; lg doubles latency for marginal recall gains. NER labels are
   advisory: every candidate must additionally pass the guard chain and,
   where applicable, the POS check ("mask more rather than miss" policy).
2. **Guard chain before masks** (street suffixes, location stems, titles/
   function words, acronyms, junk/shape, digit filters) — streets like
   "Mozartstraße" or "Hans-Sachs-Weg" stay untouched; roads keep person
   names by design because they name places, not people. Compounds are only
   restored, never split ("XXXX-XXXXXXXXX-Straße" → "Hans-Sachs-Straße").
3. **Context anchors unconditional** (v6): a name-shaped token preceded by
   person context is masked without waiting for an LLM verdict; anchors are
   capped to non-street shapes. This fixed genitives and "Leitung: Dr. …"
   lines that LLM windows kept missing.
4. **LLM as recall booster, not decision maker**: every LLM-returned name
   must occur verbatim in the reviewed window AND pass the same guards;
   decisions are keyed by window digest and PERSISTED
   (`tmp/pii_redact/llm_decisions.json`, versioned). Alternative considered:
   trusting LLM verdicts → rejected (model misses bare given names;
   non-determinism would make reruns drift).
5. **Erasure over ambiguity** (user decision 2026-11-30): unresolved
   sentences are dropped (teaser) or blank-filled (chunks). This removes
   "no candidate detected at all is fine" drift into an auditable default:
   either masked, resolved, or gone.
6. **Given-name vocabulary pass as a separate deterministic stage** —
   structured `Person.givenname` (not display-name parsing, which mixed in
   roles like "Oberbürgermeister" and faction entries). Surnames are
   deliberately excluded (collision risk: "Wald"→"Waldstraße").
7. **Artifacts in `results/pii_redact_20261130/`** following the repo
   convention (`results/` intentionally untracked): `changes/` (PII-free,
   may be committed via `git add -f`), `detail|logs|audits/` (contain
   names — local only, delete after review).

## Risks / Trade-offs

- **Update-pipeline integration pending**: the erasure pipeline is a
  standalone script so far; the update workflow still only runs the
  vocabulary backfill. Integration task below wires it into
  `src/update/` orchestration after the one-shot runs settle.
- **`--no-llm` without cache is destructive by policy** (unresolved →
  erase). The persisted cache is the mitigation; the CLI help and the
  `results/README.md` state this.
- **Masking quality depends on `mistral-small-2603` availability**; the
  pipeline degrades to erasure (safe direction) on repeated LLM failure.
- **X-runs leak mention counts** (how many names per doc) — accepted, keeps
  citations valid.
- **Residuals documented, not hidden**: filenames leak names; OCR-garbled
  names may evade detection; street/institution names keep person-derived
  parts. See `docs/ai-transparency.md` §2/§6.

## Migration Plan

1. One-shot production runs (v6/v7) rebuild all mirrors from raw
   (completed for teasers + chunks; log + CSVs in results/).
2. Given-name pass applies on top (chunks first, then teasers).
3. Update-orchestration integration makes the pass repeatable per update.
4. Verification battery: length parity, spot SQL probes for known people,
   idempotence reruns (dry-run expecting zero changes), residual audit.

## Open Questions

- Filename/title masking surface (`File.name`, `filename`): same procedure
  applies; needs a product decision whether search result titles should
  mask names (they are PII-bearing but also user-facing identifiers).
- Where the erasure pass slots into `update-orchestration` (after teaser
  backfill) and who supplies LLM budget limits for scheduled runs.
