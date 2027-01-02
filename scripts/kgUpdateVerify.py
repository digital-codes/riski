"""Snapshot-backed dry-run verification of the kg phase chain.

Task 4.1 of kg-postgres-integration: prove the kg stages compose safely
inside the update-workflow phase pattern (snapshot → phases → verify →
report) WITHOUT merging the pending `unified-update-pipeline`
orchestrator (`src/riskiUpdate.py` on the dev branch). When that change
lands, each phase function here is expected to port 1:1 into its phase
registry (cursor-gated, best-effort class).

Sequence per run:

1. SNAPSHOT — pg_dump -Fc of riski_agentic into RISKI_SNAPSHOT_DIR
   (default: instance-config `update.snapshot_dir`; same env contract as
   riskiUpdate; verified with pg_restore --list); critical: on failure
   the run stops. With `--snapshot skip` (riskiUpdate in-run mode) the
   chain ADOPTS the caller's pre-run dump (RISKI_RUN_SNAPSHOT,
   TOC-verified) instead — ONE snapshot per run, no second 1 GB+ dump
   before grounding.
2. KG PHASES — the kg stages, each individually idempotent, writing
   the PostgreSQL kg layer directly (change: kg-store-postgres-cutover;
   no staging store, no migration phase):
   identify (resumable set-diff), chains, protocols, abstimmung,
   statements (inline crosscheck, cloud models; grounding records
   materialize in place), tags (SystemOne into the unified store),
   authors, crosscheck tuning.
3. VERIFY — PG row counts ≥ previous run's recorded baseline
   (kg_ingestion_runs cursor semantics; each stage records its own
   cursor row).
4. REPORT — markdown next to the snapshot.

Usage::

    python scripts/kgUpdateVerify.py --snapshot-only   # just backup
    python scripts/kgUpdateVerify.py --dry-run         # plan, no writes
    python scripts/kgUpdateVerify.py                   # full verify run
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import private as pr
from sqlalchemy import text

from src.db import get_engine
from src.db.db_snapshot import DEFAULT_SNAPSHOT_DIR, create_snapshot


# same env contract as riskiUpdate (RISKI_SNAPSHOT_DIR); the DEFAULTS
# snapshot anchor (instanceConfig `update.snapshot_dir`) is the
# Karlsruhe-local path — deployments pin theirs in the config/env
from src.instanceConfig import setting as _uv_setting
SNAP_DIR = _uv_setting("update","snapshot_dir", env="RISKI_SNAPSHOT_DIR") or DEFAULT_SNAPSHOT_DIR

# snapshot policy (change kg-store-postgres-cutover follow-up 2027-01-02):
# when the chain runs INSIDE riskiUpdate with its `--snapshot skip`
# flag it ADOPTS the run's pre-phase pg_dump (passed via the
# RISKI_RUN_SNAPSHOT env) as its rollback anchor instead of pg_dumping
# a second 1 GB+ snapshot before grounding. Standalone invocations keep
# the default (`--snapshot own` = dump + verify as before).

# statement extraction backend for the chain's statements phase
# (change: nemotron-import). Production pin: deepinfra/nemotron — flipped
# only after a recorded kgModelSelect comparison leg (task 4.2/4.3);
# fallback remains the `decision` cloud block (formerly `olc`).
STATEMENTS_ENDPOINT = "deepinfra"

# per sub-phase deadline inside the chain (the outer 3h budget is the
# orchestrator's `update.grounding_timeout`; this bounds EACH individual
# stage so e.g. a stuck identify phase cannot eat the full chain budget).
# Dedicated knob `update.chain_phase_timeout` (env RISKI_CHAIN_PHASE_TIMEOUT,
# fallback RISKI_PHASE_TIMEOUT): the statements stage with the full pair
# backlog needs ~4h (2027-01-01 deployment: 2480 pairs ≈ 2h at the
# 7200s default killed the stage mid-pool) — the default rides the
# shipped instance.yaml.
from src.instanceConfig import setting as _chain_setting

_CHAIN_PHASE_TIMEOUT = float(
    _chain_setting(
        "update", "chain_phase_timeout",
        env="RISKI_CHAIN_PHASE_TIMEOUT",
        env_alt=("RISKI_PHASE_TIMEOUT",),
    ) or 14400.0)


def snapshot() -> str:
    """Critical phase: consistent full-DB dump, verified.

    Delegates to ``src.db.db_snapshot.create_snapshot`` (the shared
    snapshot implementation): since the person-privacy cutover the
    FORCE-RLS gate on ``"Person_meta"`` blocks a plain pg_dump with
    "policy would affect the query" unless the maintenance credential is
    stamped (``PGOPTIONS app.access_level=999`` +
    ``--enable-row-security`` — exactly what the shared helper does)."""
    out = create_snapshot(pr.DB_NAME, target_dir=SNAP_DIR)
    env = dict(os.environ, PGPASSWORD=pr.DB_PWD)
    # chain-specific fidelity check: at least 10 tables with data
    chk = subprocess.run(["pg_restore", "--list", str(out)], env=env,
                         capture_output=True, text=True)
    n = sum(1 for line in chk.stdout.splitlines() if "TABLE DATA" in line)
    if n < 10:
        raise RuntimeError(f"snapshot TOC verification failed ({n} TABLE DATA entries)")
    print(f"[snapshot] {out} ({os.path.getsize(out)/1e6:.1f} MB, {n} tables with data)")
    return str(out)


def snapshot_skip_mode() -> str | None:
    """--snapshot skip: ADOPT the caller's pre-run snapshot instead of
    dumping a second one (change kg-store-postgres-cutover follow-up
    2027-01-02: when the chain runs as part of riskiUpdate, the run's
    snapshot phase dump is the rollback anchor for the kg stage writes —
    one snapshot per run). The caller passes the dump via the
    ``RISKI_RUN_SNAPSHOT`` env; the path is TOC-verified with the same
    fidelity bar as our own dump (≥10 TABLE DATA entries) — a missing or
    non-verified file does NOT abort the (best-effort) phase but is
    reported loud so the operator knows the rollback anchor is absent."""
    run_snap = os.environ.get("RISKI_RUN_SNAPSHOT")
    if not run_snap:
        print("[snapshot] chain snapshot skipped "
              "(RISKI_RUN_SNAPSHOT not set — no per-run rollback anchor)")
        return None
    if not os.path.exists(run_snap):
        print(f"[snapshot] run snapshot MISSING: {run_snap} — proceeding "
              "without a rollback anchor (reported loud, not fatal)")
        return None
    env = dict(os.environ, PGPASSWORD=pr.DB_PWD)
    chk = subprocess.run(["pg_restore", "--list", str(run_snap)], env=env,
                         capture_output=True, text=True)
    n = sum(1 for line in chk.stdout.splitlines() if "TABLE DATA" in line)
    if n < 10:
        raise RuntimeError(
            f"run snapshot TOC verification failed ({n} TABLE DATA "
            f"entries): {run_snap}")
    print(f"[snapshot] run snapshot adopted: {run_snap} "
          f"({os.path.getsize(run_snap)/1e6:.1f} MB, {n} tables with data) "
          "— no second dump")
    return str(run_snap)


def phase(name: str, cmd: list[str], dry: bool) -> dict:
    if dry:
        print(f"[{name}] dry-run: would run {' '.join(cmd)}")
        return {"phase": name, "status": "planned"}
    # stream the sub-phase output (deployment finding 2027-01-01: the
    # chain sat for hours producing per-item ticker lines so output was
    # only printed at exit — impossible to distinguish progress from a
    # hang). Popen + drain thread keep the exit-code contract and make
    # every line visible live.
    import threading as _th
    import time as _t

    t0 = _t.time()
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        bufsize=1,
    )
    lines: list[str] = []
    holder: dict = {"rc": None, "drained": False}

    def _drain():
        while True:
            line = proc.stdout.readline()
            if line:
                stripped = line.rstrip("\n")
                lines.append(stripped)
                print(f"[{name}] {stripped}", flush=True)
            if proc.poll() is not None:
                holder["rc"] = proc.returncode
                holder["drained"] = True
                return

    th = _th.Thread(target=_drain, daemon=True)
    th.start()
    th.join(_CHAIN_PHASE_TIMEOUT)
    if not holder["drained"]:
        proc.kill()
        th.join(10)
        raise RuntimeError(
            f"[{name}] exceeded {_CHAIN_PHASE_TIMEOUT}s — killed")
    dt = _t.time() - t0
    rc = holder["rc"]
    status = "ok" if rc == 0 else "failed"
    tail = lines[-1:] or [""]
    print(f"[{name}] {status} in {dt:.0f}s | {tail[0][:100]}")
    if rc != 0:
        print("".join(lines)[-1500:])
    return {"phase": name, "status": status, "seconds": round(dt, 1),
            "returncode": rc}


def pg_baseline() -> dict:
    e = get_engine(readonly=True)
    # change kg-tuning-import: File_tags_assoc is retired to schema
    # tag_retired — count from wherever it lives; the readonly role has no
    # tag_retired privileges, so the fallback reads through the shared engine
    # (same pattern as src.update.migrateTagLegacy)
    with e.connect() as c:
        in_public = c.execute(text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = 'File_tags_assoc'"
        )).scalar()
        schema = "public" if in_public else "tag_retired"
    base = {
        "kg_pairs": None, "kg_statements": None, "kg_crosschecks": None,
        "kg_tags_assoc_kg_topic": None,
    }
    with e.connect() as c:
        base["kg_pairs"] = c.execute(text("SELECT COUNT(*) FROM kg_pairs")).scalar()
        base["kg_statements"] = c.execute(text("SELECT COUNT(*) FROM kg_statements")).scalar()
        base["kg_crosschecks"] = c.execute(text("SELECT COUNT(*) FROM kg_crosschecks")).scalar()
    if schema == "public":
        with e.connect() as c:
            base["kg_tags_assoc_kg_topic"] = c.execute(
                text('SELECT COUNT(*) FROM "File_tags_assoc" WHERE scheme = \'kg-topic\'')).scalar()
    else:
        from src.db import get_engine as _ge

        with _ge().connect() as c:
            base["kg_tags_assoc_kg_topic"] = c.execute(
                text(f'SELECT COUNT(*) FROM "{schema}"."File_tags_assoc" '
                     "WHERE scheme = 'kg-topic'")).scalar()
    return base


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--snapshot-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-statements", action="store_true",
                    help="skip the LLM statement phase (cloud cost)")
    ap.add_argument("--statements-endpoint", default=STATEMENTS_ENDPOINT,
                    help="statement extraction backend for the statements "
                    "phase (named KgRemote endpoint; production reference: "
                    "deepinfra/nemotron, fallback decision-formerly-olc)")
    ap.add_argument("--snapshot", choices=["own", "skip"], default="own",
                    help="own = dump + verify this chain's snapshot "
                    "(standalone default); skip = ADOPT the caller's "
                    "pre-run dump (RISKI_RUN_SNAPSHOT env, TOC-verified) "
                    "— used by riskiUpdate so a run generates ONE "
                    "snapshot, not two")
    args = ap.parse_args()

    from sqlalchemy import text  # noqa: F401

    snap = snapshot_skip_mode() if args.snapshot == "skip" else snapshot()
    if args.snapshot_only:
        if args.snapshot == "skip":
            print("--snapshot-only is meaningless in skip mode "
                  "(the caller owns the dump)")
        return 0

    baseline = pg_baseline()
    print("[baseline] before phases:", baseline)

    py = sys.executable
    results = [
        phase("identify", [py, "-m", "src.kg.kgIdentify"], args.dry_run),
        phase("chains", [py, "-m", "src.kg.kgChains"], args.dry_run),
        phase("protocols", [py, "-m", "src.kg.kgProtocols"], args.dry_run),
        phase("abstimmung", [py, "-m", "src.kg.kgAbstimmung"], args.dry_run),
    ]
    if not args.skip_statements:
        results.append(phase("statements", [py, "-m", "src.kg.kgStatements",
                                            "--endpoint", args.statements_endpoint],
                             args.dry_run))
    results.append(phase("tags", [py, "-m", "src.kg.kgTagSystemOne", "--endpoint", "decision", "--limit", "200"],
                         args.dry_run))
    results.append(phase("authors", [py, "-m", "src.kg.kgAuthors"], args.dry_run))
    results.append(phase("crosscheck-tune", [py, "-m", "src.kg.kgTune", "--limit", "60"],
                         args.dry_run))
    # (change kg-store-postgres-cutover) the SQLite→PostgreSQL migrate
    # phase is retired: stages write the kg_* layer directly; kgMigrate
    # remains only as the legacy --import-sqlite backfill tool.

    after = pg_baseline()
    grew = {k: after[k] - baseline[k] for k in baseline}

    report = {
        "date": date.today().isoformat(),
        "snapshot": snap,
        "baseline_before": baseline,
        "baseline_after": after,
        "delta": grew,
        "phases": results,
    }
    out = os.path.join("results", f"kg_update_verify_{date.today().isoformat()}.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print(json.dumps({"delta": grew, "phases": [p["status"] for p in results],
                      "report": out}, indent=1))
    failed = [p for p in results if p["status"] == "failed"]
    # (change kg-store-postgres-cutover) the SQLite store-backup step is
    # retired with the store: the kg_* layer lives inside the PostgreSQL
    # database covered by this run's pre-phase pg_dump snapshot.
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
