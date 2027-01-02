# Deploying on a Python 3.11 host (ka-ris pattern)

The pipeline installs from one pinned freeze per supported Python minor.
`requirements.txt` is frozen on Python 3.12 (dev box / primary prod);
`requirements-py311.txt` is frozen on **Python 3.11** for hosts where
system python3 is 3.11 (ka-ris deployment pattern). Do NOT cross-install:
pins of compiled packages (numpy, blis, thinc, …) are interpreter-minor
specific — first observed failure on 3.11 was `numpy==2.5.5`
unresolvable (the 3.12 pin; on 3.11 pip tops out at 2.4.6).

## Full first-deployment flow (py3.11)

1. **Pull the repo** on the host.

2. **Venv + pinned set**:
   ```bash
   python3.11 -m venv .venv
   .venv/bin/pip install -r requirements-py311.txt
   ```
   The install must complete with zero "no matching distribution"
   errors (verified on py3.11 before the freeze was shipped). Sanity:
   the 18-module import sweep + unit suite —
   `.venv/bin/python -m pytest src/tests -m unit` (green on py3.11:
   839 passed / 9 skipped at freeze time).

3. **Instance config**: the repo ships only the template — the live
   config is git-ignored:
   ```bash
   cp config/instance.yaml.template config/instance.yaml
   ```
   Pin the instance paths (`paths.*`, `update.snapshot_dir`) and
   instance knobs in `config/instance.yaml` (e.g. ka-ris:
   `/mnt_cloud/oklab-shared/odd26/ka-ris/…`). Alternatively resolve
   everything via env (see the config doc; precedence
   `RISKI_PATHS__*` > `RISKI_DATA_DIR` > config file > defaults).

4. **Credentials + keys** (`src/private.py` and/or env):
   `DB_*`/`POSTGRES_URL`, `PERSON_NAME_PUBLIC_KEY` (+
   `PERSON_NAME_PRIVATE_KEY` for `pii_masks`), model endpoints
   (`docs/dataprotection.md` for the key pair).

5. **Preflight** (creates/proves all target dirs, validates keys,
   provisions the ingest-gate DDL, checks DB reachability — no phases):
   ```bash
   .venv/bin/python src/riskiUpdate.py --check
   ```
   Exit 0 = ready. With the instance yaml pinned to `/mnt_cloud`, all
   `[preflight] ok:` lines (incl. `ocr pdf_dir`/`ocr md_dir`/
   `summary sums_dir` — enrichment dirs follow the SAME config paths
   section as the crawler) must show the configured tree.
   Update-phase budget knobs live in the same config: per-phase
   `update.phase_timeout` (2 h), per-chain-sub-stage
   `update.chain_phase_timeout` (4 h; env `RISKI_CHAIN_PHASE_TIMEOUT`),
   outer `update.grounding_timeout` (3 h). Phases are window-scoped
   (only this run's new/modified items); an EMPTY window = an empty
   pass; legacy full-cache scans stay reachable via the explicit
   `legacy` scopes (env `RISKI_PGEN_IMPORT_SCOPE` / `RISKI_OCR_SCOPE`
   / `RISKI_SUMMARIZE_SCOPE` / `RISKI_TAGS_SCOPE`) for one-off
   backfills. The grounding chain streams its per-stage progress as
   `[kg] …` lines.

6. **Cron** (per README pattern) — run the pipeline via the project
   venv (system python lacks spacy/pgvector):
   ```bash
   0 3 * * * flock -n /tmp/riski-update.lock \
       /home/<host>/.venv/bin/python /srv/riski/src/riskiUpdate.py \
       >> /var/log/riski-update.log 2>&1
   ```

## Maintenance notes

- After dependency changes regenerate the freeze FROM that host's
  interpreter: `.venv311/bin/pip freeze --exclude pip --exclude
  setuptools --exclude wheel > requirements-py311.txt`
  (dev box: same command under `.venv`, target `requirements.txt`) and
  verify with the unit suite. The consistency guard
  (`src/tests/test_unit_requirements.py`) fails the suite when the
  files drift apart (missing package names, wrong/missing interpreter
  header, divergent spaCy model pin).
- Both files must never be installed on the wrong interpreter — the
  headers say which minor each targets.
