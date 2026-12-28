# Design

See proposal.md for motivation. Current state: the gremium slot vocabulary
is DB-derived per-body (31 normalised options live: 7 Ortschaftsräte, ~20
Ausschüsse/Beiräte, Gemeinderat + DHH sub-org, hard "ortschaftsrat"/
"ausschuss"); `resolve_gremium` does exact/substring/group matching of the
decoder's slot choice; the location slot already demonstrates the
`pg_trgm word_similarity` pattern (`resolve_location`, threshold/delta/top_k
config on a trigram source).

## Goals / Non-Goals

**Goals:**
- Shrink the `slot_gremium` choice question to generic body kinds
  (Gemeinderat, Ortschaftsrat, Ausschuss, Beirat) — the EU 26-option
  choice limit stops being exercised by production vocabulary.
- Resolve the concrete body from the raw query at resolve time via
  trigram word similarity against `Organization` (typo-tolerant,
  compound-tolerant: "sitzung umweltausschuss" → Ausschuss für Umwelt und
  Gesundheit; "ortschaftsrat neureut beschlossen" → Ortschaftsrat Neureut).
- Keep every existing user-visible contract: meeting scoping, notes,
  slot-filling options, forced-option turns, response shape.

**Non-Goals:**
- No change to the SystemOne protocol client (`build_questions`/
  `parse_answers` mechanics); the 26-option chunking stays as a safety net
  (unused by the prod vocab, still covered by tests).
- No DB migration (pg_trgm is installed; `Organization` is ~100 rows —
  no index required).
- No new intent; `ask_gremium_recent` semantics are untouched.
- No change to other slots (`doc_type`, `topic_follow`, `location`).

## Decisions

### D1: Kind vocabulary as hard config values

The `gremium` slot's `sources` in `config/intents.yaml` become a single
`hard` list (kinds, lowercase-normalised by the existing loader):
`["Gemeinderat", "Ortschaftsrat", "Ausschuss", "Beirat"]`.

- Alternative A — derive kinds from `Organization.classification`: rejected,
  the classification is an import provenance field with heterogeneous
  values ("Beschließender Ausschuss", "Beteiligungsgesellschaft",
  "Sonstiges"); kinds must be stable query-language concepts, not
  DB import labels.
- Alternative B — keep the per-body DB vocabulary plus chunking: rejected,
  that is the 2026-12-27 workaround (todo §15); it bloats every decode
  round-trip and re-encodes a mutable body taxonomy in the decision model.
- DB rows still drive *body resolution* (trigram), so a new Ortschaftsrat
  or Ausschuss in the OParL import is routable without config edits.

### D2: Compound-first body resolution inside `resolve_gremium` (resolve-time, not decode-time)

`resolve_gremium(session, term, groups, month, year, query=..., body_spec=...)`
gains a query-driven body-extraction step. Resolution order:

1. **Group config** (unchanged): "Gemeinderat"/merged DHH names via the
   existing groups map — Gemeinderat keeps its unique, first-class
   treatment.
2. **Exact normalized org name** (unchanged): covers forced option turns
   (slot-filling options carry full org names as `topic`), custom configs,
   and any slot value that already is a full body name.
3. **Kind + body extraction** (new): when the slot term is one of the
   configured kinds and a query is available, the kind token(s) are
   first stripped from the normalised query (whole words only — "letzte
   ortschaftsrat" drops the kind; "umweltausschuss" is a body compound and
   is untouched). The body is then picked from kind-scoped live
   organisations by compound evidence:
   a. **Compound/word containment tier** (deterministic, rebuilt live
      during apply): an organisation name/shortname word (≥ 3 chars,
      German stopword-filtered) equals a query word (exact) or is a
      substring of one / contains one (both ≥ 4 chars). This handles
      districts ("durlach"), full committee names and buried compounds
      ("umweltausschuss" → the word "umwelt" of "Ausschuss für Umwelt und
      Gesundheit"). Ties share the tier; secondary = summed matched-word
      length, then name order.
   b. **Trigram typo tier**: only when (a) finds nothing —
      `word_similarity` between each organisation word and the residual
      query (SQL pass, like the location slot), accepted above
      `threshold: 0.5`.
   Scope could NOT be trigram-only: live calibration measured naive
   `word_similarity(organisation_name, "umweltausschuss")` ranking the
   short "Bauausschuss" (0.58) and "Ausschuss für öffentliche
   Einrichtungen" (0.78, word-set overlap) ABOVE the correct "Ausschuss
   für Umwelt und Gesundheit" (0.86 via its compound only after
   containment) — word-set dilution of long multi-word names. Hence
   containment-first with trigram as the typo fallback.
   The best body wins; all rows named like the best form `orgs`,
   runner-ups within `ambiguity_delta: 0.1` become `alternates` + a
   "mehrere Gremien …" note. The extraction runs before the organisation
   table autoload (a resolved body is pure SQL/Python).
4. **Broad-kind fallback** (current generic behaviour preserved): when no
   organisation exceeds the threshold (e.g. "letzte ortschaftsrat"),
   the existing exact/substring path yields all organisations of the kind
   — exactly today's generic-term behaviour — and the bounded slot-filling
   options can still take over downstream.

The kind scope regexes and thresholds live in a `trigram` source on the
gremium slot (shape parallel to the location slot):
`{tables: ["Organization"], column: name, alt_column: shortname,
threshold: 0.5, ambiguity_delta: 0.1, top_k: 5, kind_scopes: {…}}` where
`kind_scopes` maps kind → case-insensitive regex over the organisation
name ("ortschaftsrat": `ortschaftsrat`, "ausschuss": `ausschuss`,
"beirat": `beirat`, "gemeinderat": `gemeinderat`). A kind without a scope
or an absent trigram source skips step 3 (config-driven kill behaviour).

- Alternative — LLM slot extraction of the body (chat call like
  `gremium_meeting_extract`): rejected: an extra LLM round-trip per /ask
  for a 29-row closed set; trigram/containment is deterministic, free, and
  already the project pattern for free-text → row resolution.
- Alternative — embeddings: overkill for a small closed vocabulary.

`shortname` is scored too (max over name/shortname words) so common
abbreviations ("hfa", "aug") resolve without entering the choice
question. The DB names are the only candidates the OParL import produces,
so newly imported bodies work immediately (generalisation goal).

### D3: Compound-tolerant term matching in the decode-path helpers

The gremium-date override (`_apply_gremium_date_override`) and the
explicit-body pre-check (`is_gremium_session_query`) match vocabulary
terms with `\b<term>\b`, which misses German compounds live-verified today
("gemeinderatssitzung" does not match the term "gemeinderat" → the
override never fires for that phrasing; only the noul model saves it).
Both term matchers switch to plain containment (`term in normalised
query`), the convention `gremium_slot_options` already documents. With the
kind vocabulary this pins the kind for both compound positions — word head
("sitzung umweltausschuss im april" → slot "ausschuss") and word-suffix
compounds/genitives ("gemeinderatssitzung", "bauausschusses") — and D2
does the body work.

### D4: Prompt and description wording

`intent-gremium-slot-question` (prompt registry) and the
`ask_gremium_recent` intent description state that the choice names a
*gremium kind* and the concrete body/or district is taken from the query
text — the criteria labels "Gremium <kind>" stay mechanically valid.

## Risks / Trade-offs

- [Trigram calibration on multi-word committee names ("Ausschuss für
  Umwelt und Gesundheit" vs "umweltausschuss")] → default `threshold: 0.4`
  (below location's 0.5: bodies form a small closed set, a false body
  falls into alternates/notes rather than unrelated content); acceptance
  task calibrates on live queries (umweltausschuss→AUG, bauausschuss→BA,
  durlach→OR-Durlach, neureut, hfa shortname) and records the chosen
  thresholds in the config comments.
- [Distinct-prefix pairs (Ortschaftsrat Wettersbach vs Hohenwettersbach —
  one name embeds the other)] → alternates note lists both; scope follows
  the best name (the same best-name-vs-similar-name pattern
  `resolve_location` already exhibits for street/district names).
- [Behaviour change for queries that today decode the full body choice
  directly] → decode parity acceptance set (the existing choice utterances
  + live golden phrases) gates the switch; the noul intent decision is
  untouched, only the slot shrinks.
- [\b-term → containment widening in the override could over-fire] → the
  override additionally requires a date frame (month/letzte), unchanged;
  unit tests pin the old misses as new examples. Edge: a "gemeinderats­
  fraktion" query with a month would pin the kind — accepted, the result
  degrades to the (correct-noun, imprecise-scope) Gemeinderat session
  view rather than an error.
- [Chunking tests now test unused code] → kept deliberately as a guard
  (a future config can still push the vocab over 26); status quo
  documented in tasks.

## Migration Plan

1. Config + code + prompt changes in one change; unit tests extended
   (body resolution with fake rows; vocab/kinds; override compounds);
   live-DB test class extended (trigram resolution on the real 29 orgs).
2. Live acceptance: decode 2-3 golden queries per kind through the real
   decoder, confirm resolved orgs/meeting + notes.
3. Rollback = `git revert` of the change (no data, no API change); config
   alone cannot half-enable it (absent trigram source → step 3 skipped,
   broad-kind behaviour — a mild, documented degradation).

## Open Questions

- (none — threshold calibration is an implementation task with a
  recorded result, not a spec-level unknown)
