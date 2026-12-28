# Tasks — pii-filetitle-mirrors

## 1. Schema and backfill

- [ ] 1.1 Add `name_pii` column to `File` (same DDL convention as
      `teaser_pii`), backfill creates it unconditionally
- [ ] 1.2 Extend the erasure pass invocation with `--title` mode:
      operate on `File.name`, guard chain reuses location/street guards
      (title strings may contain street names), erasure = full-mask span
- [ ] 1.3 Register the title pass in the update backfill phase after the
      teaser pass (and after the given-name pass), sharing the decisions
      cache

## 2. Consumers

- [ ] 2.1 `src/search/pgResultSummarizer.py`: LLM-visible document metadata
      uses `name_pii` when `use_pii_text` is true (raw fallback NULL);
      citations keep `oparlKey`
- [ ] 2.2 Audit other `f["name"]` call sites (`apiServer.py`, timeline)
      for model-visible paths; display-only paths stay raw
- [ ] 2.3 Retrieval untouched: `File_name_vecs` keep embedding raw `name`
      (verify build code unchanged)

## 3. Verification

- [ ] 3.1 Length parity for `name_pii` across all rows; raw `name`
      byte-identical before/after
- [ ] 3.2 Probe pass: "Dr Jopen" (sid 16833), "Bettina Lisbach"-family
      titles resolve to masks or X-fill; street-named titles untouched
- [ ] 3.3 Summarizer result contract test extended (masked title in
      payload with `use_pii_text`)
- [ ] 3.4 Rerun idempotence with the persisted decisions cache
- [ ] 3.5 Update `docs/ai-transparency.md` §6 (filenames finding resolved
      in part: `name` masked; `filename` documented as opaque)
