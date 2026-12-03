# Proposal

## Why

A term like "turmbergbahn" in `kg_groundings` spans ~24 meetings across many
years, but grepping is all operators get today — there is no way to turn such
a topic into an understandable narrative. The non-authoritative communal
newsletter corpus (`/mnt_ai/data/ka_data/ka_aktuelles/output/`, ~535 daily
directories) never enters this picture, although it carries exactly the
public-facing context (announcements, costs, critics) that makes council
decisions legible. A manual LLM-assisted reporting step bridges both sources
and produces grounded, source-tracked stories per topic.

## What Changes

- Add a standalone operator pipeline (`scripts/kgTopicStory.py`) that runs
  per search term:
  1. collects matching grounding rows (same text-cast ILIKE semantics as
     `kgJsonbSearch`) with their identity columns,
  2. joins the matched pairs through `kg_statements` (meeting dates, topics,
     source refs, actors) and scans the newsletter corpus
     (`YYYY-MM-DD/*.md`) for related articles,
  3. filters/group candidates per term into topical areas by LLM relevance
     verdicts (raw substring hits are not always topically related),
  4. picks 2–3 analytical views per topical area (seed palette: cost,
     ecology, social impact, traffic, budget — final choice by the LLM as an
     educated best guess per topic),
  5. writes a factual, grounded German story per term + topical area using
     the summary LLM (chat-default model), limited to about two A4 pages
     (token-equivalent budget), including guessed topics, tags,
     qualifiers and aspects, plus a summary JSON of the meetings/documents
     actually used.
- Default term list for the first run: `turmbergbahn`, `wildparkstadion`,
  `kultur`, `kaiserstrasse`, `staatstheater`, `haushalt` (deduplicated).
- Output directory `stories/` (overridable): one `<term>-<topic>.md` (story)
  plus `<term>-<topic>.json` (meetings + documents actually used: pair ids,
  sids, meeting dates, source refs, newsletter paths) per term and topical
  area.
- Register the new prompts in `config/instruction_prompts.json` with source
  pointers (strict call identification is enforced project-wide).
- Database stays read-only; the script writes only local story files.

## Capabilities

### New Capabilities

- `kg-topic-stories`: manual, low-frequency LLM operator pipeline that turns
  a search term into grounded topical stories — grounding/statement
  collection from the readonly kg layer, related-article scanning of the
  communal newsletter corpus (location/format change-tolerant), LLM topical
  filtering and view selection, German story generation with tag/qualifier
  guesses, and per-story source summaries.

### Modified Capabilities

- (none — `kg-postgres-store`, `llm-prompt-registry` behaviour is unchanged;
  the new tool only consumes both contracts)

## Impact

- New file `scripts/kgTopicStory.py`; new prompt-registry entries (4 prompt
  ids) in `config/instruction_prompts.json`; new `stories/` output directory
  (git-ignored, operator-produced); optionally a `docs/` topic page.
- Reuses `src.db` readonly engine, `src.remote.chat()` (summary model), and
  the `kgJsonbSearch` search helpers; no schema, pipeline, or API changes.
- LLM cost is bounded by manual, low-frequency invocation; a `--limit` cap
  protects per-term runs.
