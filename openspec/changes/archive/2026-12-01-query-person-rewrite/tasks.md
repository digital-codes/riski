# Tasks — query-person-rewrite

## 1. Registry and engine

- [x] 1.1 `config/queryRewrites.yaml` with the initial pattern families
      (wer/welche Person/welche Frau/welcher Herr/welcher Mann +
      plurals), id/pattern/replacement/grammar fields
- [x] 1.2 Pure rewrite module (compile once, positional splice,
      whitespace-normalized matching, single-pass guarantee) with unit
      tests for every pattern, plural forms, newline/tab/multi-space
      variants, no-cascade and pass-through cases

## 2. Pipeline wiring

- [x] 2.1 Apply rewrite directly after input sanitation: insert the call
      immediately after `validate_user_query` in `/ask`
      (src/search/apiServer.py:773); the sanitized+rewritten query feeds
      decision decode, recall and everything downstream; response keeps
      the original question
- [x] 2.2 Apply in the `/search` fallback path immediately after its
      `validate_user_query` call (src/search/apiServer.py:650) — same
      registry, same semantics
- [x] 2.3 Log pattern id + span offsets only (no query text) in the
      rewrite log site
- [x] 2.4 Apply in `/followup` after sanitation (sealed state chain must
      not carry original person-phrasings); response echoes the original
      via a response-local copy only

## 3. Verification

- [x] 3.1 Live API checks: "Wer ist in den Umweltausschuss berufen?"
      and "welche Personen waren antragsberechtigt?" reach retrieval as
      the broadened institutional queries; stored stage state (`/timeline`)
      carries only the rewritten form; response echoes the original
- [x] 3.2 Log audit: no raw query text in `results/apiServer_run.log`
      (grep count 0); trace is opt-in and logs the rewritten query
- [x] 3.3 Confirm idempotence across retries (same request replays the
      same rewritten query — covered by unit tests `test_idempotent`,
      `test_no_cascade_single_appication`)
