# Design

## Context

`kgTopicStory.py` matches topics by ILIKE over one term-string per argument
(`collect_groundings` OR-combines orthographic variants of that one string;
`collect_newsletter` requires any variant as substring). quoted
multi-word arguments are matched literally against the payload text, which
never matches. The two collection functions and the run report are covered
by unit tests (`src/tests/test_unit_kgTopicStory.py`).

Measured live (2026-12-03): `sanierung` 348/8314 groundings, `kaiserstrasse`
104/8314, AND of both 14/8314; newsletter corpus contains articles covering
both tokens (e.g. `2024-02-07/Informationsveranstaltung_zum_
Sanierungsgebiet_Kaiserstraße-West.md`).

## Goals / Non-Goals

**Goals:**
- Quoted multi-word argument = one AND-combined topic (umbrella + focus).
- Same orthographic-variant expansion per token as for single terms.
- Per-token match counts in the run summary and story JSON provenance.
- Single-word topics and seeds behave exactly as today.

**Non-Goals:**
- No OR topics, no negation, no phrase quoting — plain tokens only.
- No prompt-registry changes; the filter prompt still receives the term as
  typed (the combined words are visible to the LLM without a new prompt).
- No changes to limit/areas semantics, stories outputs, or DB access.

## Decisions

- **Tokenization at the topic level**: `term.split()` inside `run_term`;
  each token expands via the existing `build_term_variants(token, expand)`
  (also under `--no-variants`: one variant per token). Lowercase comparison
  already happens for newsletters; ILIKE is case-insensitive.
- **Predicate shape**: per token an OR-chain over its variants with
  parameters `t<i>v<j>`; tokens AND-combined. `collect_groundings(conn,
  token_variants, limit)` counts `COUNT(*) FILTER (WHERE <token-pred>) AS
  tok<i>` per token — this replaces the per-variant `vvar<i>` counts.
- **Newsletter AND matching**: an article qualifies when every token has at
  least one variant hit in the lowercased text; the excerpt centers on the
  earliest hit position across tokens (replaces the single-variant `find`).
- **Report schema**: `variant_matches` → per-token `token_matches`
  (`{token: count}`); summary line prints `[tokens: <token>=<count>, ...]`.
  Artifacts slug unchanged (`slugify` already turns spaces into dashes).
- **Alternative rejected**: adding an `--and "term1 term2"` flag — pointless
  extra surface; the quoted-argument semantics match how operators type the
  command and how `kgJsonbSearch` already ANDs multiple terms.

## Risks / Trade-offs

- The filter LLM receives the raw multi-word term ("sanierung
  kaiserstrasse"); temperature 0 prompting may interpret the pairing
  oddly, but stories are filtered against the candidate set that already
  enforces the AND, so worst case is label wording, not scope creep.
- `matched` counts rows matching all tokens, while token counts are
  marginal counts (e.g. 348 vs 14); document this in the docs so the
  summary line does not read as contradictory.
- With larger `--limit` values the candidate JSON grows linearly; unchanged
  behavior relative to single terms.
