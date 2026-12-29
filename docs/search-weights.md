# Search recall weights

How hybrid search weights its recall signals (change: `fix-hybrid-search-ranking`).

> **Sync rule.** This document and the module docstring of
> `src/search/pgHybridSearch.py` (plus `rrf_fuse`) document the same behaviour.
> The code is the source of truth; any behavioural change to the weights,
> the fusion or the rerank gating **must update both in the same commit**.
> Config values live in `config/instance.yaml` (`search` section) and
> `src/instanceConfig.py` `DEFAULTS["search"]` — those two must also stay
> identical.

## Signals

| Signal | Key | Source | Direction |
|---|---|---|---|
| Lexical | `lex` | Trigram similarity over `name` columns (`lexical_candidates`) | higher similarity = better |
| Quoted phrase | `lex` | ILIKE containment + `word_similarity` over quoted spans (`phrase_candidates`) | higher similarity = better |
| Name vectors | `nv` | `{table}_name_vecs` pgvector cosine (`name_vector_candidates`) | lower distance = better |
| Content vectors | `vc` | `contentEmbeddings` best chunk per file (`content_vector_candidates`) | lower distance = better |
| Term rank | `bm25` | german-config tsvector rank over `File_chunks.text_pii` (`bm25_candidates`) | higher `ts_rank_cd` = better |

Signals run per item table (Paper, File, AgendaItem, Meeting) in parallel and produce ranked candidate lists.

## Content-vector oversampling and per-file collapse (`Vc`, change: content-chunking)

Content vectors are CHUNK-granular: a file is represented by every
`contentEmbeddings` row of its chunks (a file has ~1–70 chunk vectors),
so raw nearest-neighbour order would return many rows of the same file.
The vector signal therefore collapses per file:

1. **Oversample the HNSW window**: `limit × 6` neighbours, floored at
   300 and capped at 1000 rows; `hnsw.ef_search` is widened to the same
   value for the scan (src/search/pgHybridSearch.py
   `content_vector_candidates`).
2. **Dedup in the application**, not SQL: `DISTINCT ON (oparlKey)` would
   force an oparlKey-first sort the HNSW index cannot serve (measured
   ~8.5 s vs ~0.02 s for the index-ordered scan). The app keeps the
   per-file MINIMUM cosine distance and its `chunk_index`, then sorts
   files by that best distance and truncates to `limit`.
3. **One line per file** reaches the fusion — carrying the file's BEST
   chunk as the collapse witness. Runner-up chunk hits of the same file
   are intentionally dropped: they cannot widen the window, they only
   confirm it. Legacy mode (chunk-memory disabled) queries only
   `chunk_index = 0` head vectors, which is per-file by construction.

Tuning knobs (all three interact): the oversample multiplier, the 300/1000
floor/cap pair, and `ef_search`. A heavily multi-chunk file can occupy up
to 70 window slots before dedup — the floor/ceiling pair exists so enough
DISTINCT files survive dedup in the worst case. If recall at the tail of
the fusion candidate list degrades for chunk-rich files, raise the
oversample multiplier first, then `ef_search`.

## Term-rank signal (`bm25`, change: add-bm25-hybrid-search)

bm25-style ranking where trigram similarity saturates: a GENERATED
`tsvector` column `text_tsv` over the PII-masked `File_chunks.text_pii`
(`to_tsvector('german'::regconfig, …)`, GIN index) matched against
`websearch_to_tsquery('german', …)` and scored with `ts_rank_cd`. Ranked
order, not containment: unquoted multi-term queries discriminate
all-terms matches from partial ones (websearch AND-semantics — partial
matches are excluded entirely), German inflections collapse to stems
(`Anträge` → `antrag`). File-only signal, chunk-grain with per-file
collapse (best `ts_rank_cd` wins, tie → lowest `chunk_index`),
provenance `bm25`/`bm25_chunk` on the fused candidates.

- Quoted spans are EXCLUDED from the tsquery (the phrase arm owns them);
  stop terms are stripped like the lexical signal; a parsed-empty query
  produces no candidates and never a table-wide scan.
- Calibration: `ts_rank_cd` normalized via `bm25_floor` (0.02) /
  `bm25_ceiling` (0.25) into the same [0,1] blend scale as the other
  signals; weights slot `bm25` (default 0.8, medium like `nv`).
- Adoption gate + kill switch: `search.bm25_recall` (default **false**;
  env overlay `RISKI_SEARCH__BM25_RECALL` > config file > defaults), plus
  the conventional hard switch `RISKI_BM25_RECALL=0`.
- Measured 2026-12-07 (golden set, `docs/bm25-golden-set.md`; tracked
  query input in `data/eval/bm25_golden_queries.json`, raw run artifacts
  on disc under gitignored `results/` only):
  identifier-heavy multi-term queries gain nothing in the fused top-10
  (already covered by trigram names + phrase arm); single-entity queries
  reorder strongly at weight 0.8. The gate therefore stays false until a
  weight sweep or a labeled /ask set justifies enabling.

### Query classes — where the signal can and cannot help (measured)

| query class | measured effect | why |
|---|---|---|
| identifier probes (rare tokens present in `File.name`) | **+0** fused top-10 (12/12 queries) | trigram names + phrase arm already cover; bm25 candidates rank behind the top-10 |
| single rare entity terms | full top-10 reorder at weight 0.8 | chunk-text-heavy ordering displaces name-first ordering; gain plausible but unproven — needs labels + a 0.4–0.6 weight sweep |
| long conjunctive topic queries (≥6 substantive terms) | **inert** — top-10 identical on 40/41 real story topics | websearch AND-match needs ONE chunk containing ALL terms; story topics average 5.7 terms (29/41 have ≥6) and no chunk does (`allterms@10` = 0 in both arms), so the bm25 candidate stream is effectively empty |
| quoted-phrase queries | no independent contribution | the phrase arm owns the quoted span; bm25 scores only the unquoted remainder |
| 2–4 co-occurring **body-text** terms absent from `File.name` | possible profit — the one class bm25 uniquely addresses (law/techn. vocabulary, project names: invisible to the name signals, vectors risk near-misses) | per-chunk `ts_rank_cd` targets the densest passage; viable AND-match only in this term-count band |

Evidence: `docs/bm25-golden-set.md` (28-query golden set) and the
story-topic A/B on 41 `stories/` headlines with `kg_groundings`
evidence-recall (`results/bm25_stories_report.md`, on disc in gitignored
`results/`). Whether /ask traffic actually contains the last class is
exactly what the registered labeled-/ask-set leftover must answer.

## Quoted-phrase recall (`search`/`ask` queries, change: quoted-phrase-search)

A quoted span in the user query ("die Anstoß") is searched as one exact
term and adds candidates to the **lexical slot** of every table:

- **Match (names)**: case-insensitive containment of the phrase in the
  name column (`name ILIKE '%<phrase>%'`, wildcards escaped) — no
  similarity threshold: containment is the guarantee.
- **Match (body text, change: phrase-recall-chunk-text)**: for the File
  table the phrase additionally matches the STORED DOCUMENT TEXT
  (`File_chunks.text ILIKE '%<phrase>%'`) — minutes/Anträge whose file
  names don't mention the term. Best chunk = shortest containing chunk,
  recorded as `phrase_chunk` provenance and used as the summary-refine
  input for that file. The trigram index `idx_file_chunks_text_trgm`
  (GIN `gin_trgm_ops`, created by pgGen + API-startup self-heal,
  maintained by every chunk INSERT) accelerates the containment match.
- **Score**: name hits use `word_similarity(phrase, lower(name))`
  (≈1.0 when the name contains the phrase verbatim). Body-text hits are
  scored as verbatim containment (norm_lex(1.0)) — `word_similarity`
  saturates against long chunks and cannot discriminate. Both ride the
  lexical calibration and the configured lexical weight — verbatim phrase
  hits therefore outrank fuzzy lexical/vector matches.
- **Ordering tie-break**: newest attached-meeting date first, then
  `oparlKey` (location-intent broad-hit convention) — among body-text hits
  and at equal scores.
- **Stop terms**: quoted spans are exempt from stop-term stripping on both
  the query side and the phrase side; the unquoted remainder is stripped
  as usual.
- **Provenance**: matched candidates carry `phrase_match` (the matched
  phrase) and — for body-text hits — `phrase_chunk` next to the lexical
  `lexical_sim`; phrase-matched Files take part in the lexical rerank
  override.
- **Kill switch**: `RISKI_PHRASE_RECALL=0` degrades quoted spans to plain
  text (pre-change behaviour; the sanitizer still accepts the syntax).
- **Surfaces**: prompt-facing stages (intent decoder, listwise/cross-encoder
  rerank, summarizer) and the embedding inputs always receive the quote-free
  form (`src/search/queryPhrase.bare_query`); threads and echo keep the raw
  form so quoted phrases survive follow-up concatenation.

## Weighted RRF formula (`search.fusion_mode: "rrf"`)

```
score(id) = Σ over contributing signals s:  w_s / (k + rank_s)
```

- `k = 60` (`RRF_K`)
- `rank` is the 1-based position in that signal's ranked list
- a signal that did not match the id contributes nothing — weights scale only what exists

**Worked example** (k=60, lexical tops first list, `b` hit by two signals):

```
lists: lex = ["a", "b"], nv = ["b"]
weights: lex = 1.5, nv = 1.2
score(a) = 1.5/61            = 0.02459
score(b) = 1.5/62 + 1.2/61   = 0.04379   → b first
```

Weights *re-scale within the rank window*; a big weight cannot push a deep
rank above a top rank of a hit-by-everything match — multi-signal matches
still win, plain RRF ordering is preserved between equal-weight items.

## Score-blend fusion (`search.fusion_mode: "scores"`, default)

RRF discards within-signal strength: entries at ranks 1 and 50 differ by
`1/61 - 1/110` only, no matter whether the underlying cosine distances
are 0.33 vs 0.47. Score blending keeps that information:

```
norm_l(s)  = clamp((sim - lex_floor) / (1 - lex_floor), 0, 1)
norm_v(d)  = clamp((vec_far - d) / (vec_far - vec_near), 0, 1)
score(id)  = Σ over contributing signals s:  w_s · norm_s
```

- lexical (`lex`): trigram similarity, floor = `lex_floor` (default 0.4)
- name/content vectors (`nv`/`vc`): cosine distance, 1.0 at `vec_near`
  (0.30) → 0.0 at `vec_far` (0.90)
- weights: the same `fusion_weights`; ties broken deterministically on
  oparlKey
- anchors (`search.fusion_score_calibration`) are the calibration knobs —
  `vec_near`/"vec_far" reflect the empirically observed distance range of
  live queries; raise `lex_floor` for stricter name matching.

Measured effect (live corpus): "beteiligungsportal" lexical sim 0.83 →
norm 0.71 × 1.5 = 1.07 outranks an excellent content chunk (0.35 → 0.92 ×
1.0) — under plain RRF both would sit at nearly the same rank points.
`"rrf"` remains available as kill switch.

## Why lexical gets the highest weight

The query "beteiligungsplatform" should surface the file whose name is
literally "Beteiligungsplattform". Content embeddings score such
head-titled documents only mediocre (the body text dominates), and the old
hard rerank cutoff then dropped them entirely. So:

1. lexical 1.5 > nv 1.2 > vc 1.0 keeps exact-name hits near the top,
2. the rerank gate in `src/search/pgTimeline.py.search_stage` keeps lexically-certain
   files (see below) instead of discarding them.

## Configuration

Instance config `search` section (`config/instance.yaml`); every entry can
be overridden per environment with `RISKI_SEARCH__<KEY>` (nested keys via
double underscores, e.g. `RISKI_SEARCH__FUSION_WEIGHTS__LEX=2.0`).

```yaml
search:
  fusion_weights: {lex: 1.5, nv: 1.2, vc: 1.0}
  weighted_fusion: true           # false = plain RRF (kill switch)
  fusion_mode: "scores"           # scores = normalized blending; rrf = rank-only
  fusion_score_calibration:       # score-blend anchors below fusion_weights
    lex_floor: 0.4
    vec_near: 0.30
    vec_far: 0.90
  rerank_cutoff: 0.8              # rerank acceptance cutoff in search_stage
  lexical_rerank_override: true   # keep lexically-matching Files below the cutoff
```

Resolution order per entry: environment → `config/instance.yaml` → code
defaults (`src/instanceConfig.DEFAULTS["search"]`).

## Rerank gating

After reranking (`src/search/pgTimeline.py.search_stage`), files scoring below
`rerank_cutoff` are normally dropped. With
`search.lexical_rerank_override: true` a File whose recall provenance
includes `lexical` (i.e. `lexical_sim` above the similarity threshold —
always true if present) is kept with merged score
`fusion_score × min(rerank_score, rerank_cutoff)`, which ranks it *after*
all fully-accepted files; these files remain candidates for the summary.

## Recall depth and the rerank window

Two more `search` knobs control *how deep* recall reaches before the final
`top_k` cut (relevant for minutes protocols: their names are opaque —
"Protokoll GR 24.02.2026 TOP 3" — so lexical can't catch them and only a
well-ranked *content* match can; measured: the Feb-2026 Beteiligungs-
plattform budget minutes ranks ~85 in the content signal, previously culled
by the fixed 50-candidate depth and the `top_files` top_k cut):

- `search.per_signal` (default 100, per signal & table) — recall depth;
  `file_candidates` exposes up to `max(top_k, per_signal)` fused entries.
- `search.rerank_max_candidates` (default 60) — rerank (and thus any
  combined-score reordering) runs over the first N candidates by fused
  score *before* the `top_k` cut. Candidates beyond the window keep the
  clamped fallback score `fusion × rerank_cutoff`, at/below every reranked
  file. Batch reranker reranks the window in one HTTP call; chat reranker
  makes N LLM calls — lower the window for chat deployments.

Real rerank quality (not the pass-through fallback) is what lifts deep
matches like the minutes into the visible top ranks.

## Listwise chat rerank (fragment B, `search.listwise_rerank`, default on)

With the cross-encoder reranker dropped in favour of the SystemOne
decision model, `search_stage` ranks the fused-first candidates with
`SUMMARY_MDL` chat call(s) (`rerank-listwise` /
`rerank-listwise-user` prompts in
`config/instruction_prompts.json`) — as ONE call over the whole window
(`search.listwise_shards: 1`, the pristine behaviour) or as up to 4
concurrent window shards (`search.listwise_shards: 4`, the shipped
default; change ask-parallel-recall):

- `search.listwise_window` (default 50) — how many candidates the model
  sees; 50 because minutes protocols fuse at rank 30–45 behind
  name-vector ghost matches (~8k prompt tokens at 600-char snippets on
  a single call; sharded, each shard sees a contiguous fused slice of
  ~size window/shards with shard-local numbering, merged by shard-local
  rank with the fused order breaking cross-shard ties).
- `search.listwise_shards` (default 4, clamped 1..4) — MODEL-DEPENDENT:
  reasoning chat models (mistral-5*) reason per candidate, so per-call
  cost scales with prompt size and the shard fan-out wins (measured
  2026-12-29: 2.4/5.2 s sharded vs 4.8/6.0 s single-call wall);
  non-reasoning models (mistral-small class) measured WORSE sharded
  (+0.4..+2.5 s — fixed per-call latency dominates) and keep 1 there.
  Windows <= 5 candidates always stay single-call; a failing shard
  degrades its candidates to the fused fallback while the other shards'
  verdicts stand. Numbers + method: `docs/llm-latency-report.md`.
- Each candidate shows a **keyword-centred snippet** of its best chunk
  (`_listwise_snippet`, 600 chars): the window is centred on the first
  query-term hit (progressive suffix walk handles German compounds —
  the minutes say "Beteiligungsplattform" while the query was
  "Bürgerbeteiligungsplattform"); without a hit the naive head window
  applies.
- Model answer: strict JSON `{"relevant": [numbers]}` (reasoning tokens
  stay in the usage counters; the content strip carries the verdict);
  listed candidates get decaying rerank scores over their shard's local
  window (1.0 … 0.5, floored at `rerank_cutoff` so they pass the gate),
  model-judged "not relevant" candidates get a weak score (rejected
  unless the lexical override applies). Any failure (endpoint, JSON)
  silently falls back to fused order — per shard when sharded.
- Fired only when `RERANK_MODE is None` (i.e. no cross-encoder); a real
  reranker keeps precedence and listwise stays dormant.
- Kill switches: `search.listwise_rerank: false`;
  `RISKI_SEARCH__LISTWISE_SHARDS` (env override of the shard count);
  `RISKI_ASK_PARALLEL=0` disables the ask-path pool entirely (shards run
  sequentially AND the parallel summary-context prewarm switches off);
  metric ordering — `rerank_max_candidates` remains the classical
  rerank window (disjoint from `listwise_window`).

Measured effect (live, Feb-2026 decision package: minutes 677051 /
Beschlussvorlage 675635 / Anhang 676268 / Informationsvorlage 665090 /
Zwischenbericht 654359): all query variants
("bürgerbeteiligung", "beteiligungsportal", "öffentlichkeitsbeteiligung",
"Bürgerbeteiligungsplattform", "beteiligungsplatform") surface the
decision package in the top 10, "Bürgerbeteiligungsplattform" lands the
minutes at rank 6.

**Deployment status:** we dropped reranking in favour of the SystemOne
decision model (query understanding lives in `src/pgIntentRouter` /
`config/intents.yaml`, `RERANK_URL` unset → `RERANK_MODE = None` and the
batch branch passes everything through at 1.0). With the reranker absent:

- ordering = weighted fusion (fusion weights + `lexical_sim` override),
- `rerank_cutoff` / `rerank_max_candidates` are dormant,
- the recall-depth knobs (`per_signal`, window) still broaden/future-proof
  recall but deep matches cannot be *promoted* — promotion needs a real
  reranker or a follow-up fusion-level mechanism (e.g. signal-score
  blending instead of pure RRF ranks).

## Tuning guidance

- Symptom "exact name = title not found": raise `lex` (try 2.0) and verify
  `lexical_sim` shows in `top_files[].match`.
- Symptom "generic keyword floods results": lower `lex` a little or raise
  `rerank_cutoff`; only the pairwise *ratio* of weights matters (scaling
  all three by the same factor changes nothing).
- Emergency rollback: `weighted_fusion: false` (plain RRF) and
  `lexical_rerank_override: false` (strict old rerank gate) independently.
