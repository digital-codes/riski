# kgTopicStory — grounded topical stories (manual operator tool)

`scripts/kgTopicStory.py` turns a search term into short, source-tracked
German "stories": for each term and topical area it writes
`stories/<term>-<topic>.md` (the narrative) plus `stories/<term>-<topic>.json`
(machine summary of the meetings and documents actually used). It is a
low-frequency inspection/reporting tool: read-only database access, local
writes confined to the output directory (`stories/`, git-ignored;
`--out` overrides).

## Pipeline per term

1. **Collect kg evidence (readonly):** all `kg_groundings` rows whose
   serialized payload matches the topic (like `kgJsonbSearch`, but with
   orthographic variant expansion per word and AND combination across the
   words of a multi-word topic, see below), joined with the pairs'
   `kg_statements` rows (request/response/grounding stage field bags).
2. **Collect newsletter evidence:** articles under
   `YYYY-MM-DD/*.md` of the non-authoritative communal newsletter corpus
   (default `/mnt_ai/data/ka_data/ka_aktuelles/output/`; the location and
   layout are treated as changeable — `--newsletter-dir` overrides, a
   missing corpus only downgrades to kg-only stories) whose text contains
   every word of the topic.
3. **LLM topical filter** (`prompt: story-relevance-filter`): candidates
   (pairs + newsletter articles, `--limit` cap, default 80) are judged for
   topical relation and grouped into at most `--areas` (default 3) topical
   areas; name collisions are dropped and counted.
4. **LLM view selection** (`story-views`): 2–3 analytical views per area
   (seed palette: cost, ecology, social, traffic, budget, safety, building).
5. **LLM story writing** (`story-write`): a factual German story, max ~2
   A4 pages (`STORY_MAX_WORDS = 1000`; one trim-and-regenerate pass, then
   the `length_trimmed` provenance flag stays set), including guessed
   topics/tags/qualifiers/aspects.

Every story carries a disclaimer header (AI-generated; kg layer
authoritative; newsletter non-authoritative) and separates three evidence
levels with inline provenance: proposals/Anträge (request stage), public
arguments (newsletter), and actual decisions (response/grounding stages +
meeting documents) — a proposal is never presented as a decision, and
unresolved proposals are marked as such.

## Orthographic variants (default on)

German terms are searched in all orthographic spellings by default:
`ae↔ä`, `oe↔ö`, `ue↔ü`, `ss↔ß` in both directions plus NFKC/NFKD Unicode
forms. Case study: `kaiserstrasse` matches 0 grounding rows on its own;
the `kaiserstraße` variant contributed 104 rows and 87 newsletter articles.
`--no-variants` opts out.

## Multi-word topics (AND combination)

A quoted argument with several words is one AND-combined topic (umbrella +
focus): a grounding or newsletter article counts as matched only when
**every** word occurs, each word searched across its own orthographic
variants. Separate plain arguments stay separate topics and run one after
the other. Example: `sanierung` alone matches 348 of 8314 groundings
(scattered over unrelated projects — usually too unfocused for the filter
stage), but `"sanierung kaiserstrasse"` keeps the 14 rows mentioning both.

The run summary reports a marginal (per-word) match count per token, i.e.
`[tokens: sanierung=348, kaiserstrasse=104]` next to `matched=14` (the AND
count) — the token counts are intentionally larger. The same token list and
counts are recorded in every story JSON's provenance. Slug/result naming
unchanged: the words are joined with dashes
(`stories/sanierung-kaiserstrasse-<topic>.md`).

## LLM identification, model and fallback

All LLM calls run temperature 0 via the prompt registry (identified
`prompt_id`s + `call_id` `kgTopicStory.<stage>.<n>`) and land in
`log/llm_debug.log` like every other identified call. The primary model is
the summary model (`SUMMARY_MDL` via `remote.chat`). When it fails,
is rate-limited or returns unusable output, the same prompt is retried
down the fallback chain — first via `KgRemote("olc")` (`OLC_SUMMARY_MDL`,
`.olc` call-id suffix), then via `KgRemote("deepinfra",
chat_model="openai/mistralai/Mistral-Small-3.2-24B-Instruct-2506")`,
`.di` call-id suffix) — and the effective model is recorded in the JSON
provenance. Throttling knobs: `RISKI_STORY_LLM_SLEEP` (default 1.5 s),
`RISKI_STORY_LLM_RETRY_SLEEP` (default 20 s), `RISKI_STORY_OLC_FALLBACK=0`
/ `RISKI_STORY_DI_FALLBACK=0` disable fallbacks, `RISKI_STORY_DI_MODEL`
overrides the DeepInfra model id. A failed term never aborts the run; the
end-of-run summary reports matched/scanned/filtered/stories per term, exit
code 1 only when nothing succeeded.

## Usage

```bash
.venv/bin/python scripts/kgTopicStory.py                     # seed terms:
#   turmbergbahn wildparkstadion kultur kaiserstrasse staatstheater haushalt
.venv/bin/python scripts/kgTopicStory.py kaiserstrasse       # umlaut-safe
.venv/bin/python scripts/kgTopicStory.py --from 2020-01-01 --to 2025-12-31 wildparkstadion
.venv/bin/python scripts/kgTopicStory.py --out /tmp/stories --limit 20 kultur haushalt
.venv/bin/python scripts/kgTopicStory.py "sanierung kaiserstrasse"  # AND topic
```

First full run (2026-12-03): 24 story pairs across all six seed terms;
e.g. `stories/turmbergbahn-turmbergbahn-grundsatzentscheidung.md`
(Januar-2025 Beschluss)
or `stories/kaiserstrasse-sanierungsgebiet-kaiserstrasse-west.md`.
