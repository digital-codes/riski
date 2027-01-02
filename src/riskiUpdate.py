"""riskiUpdate — one-command update pipeline (change: unified-update-pipeline).

Composes the existing, individually idempotent pipeline steps into a
cron-safe sequence:

    snapshot → sync → ocr → summaries → content → teasers → geo → tags
    → pii_masks

Failure philosophy (amended proposal, 2026-10-25 / 2026-11-26):

- **Criticality classes.** ``snapshot`` and ``sync`` are critical — on
  failure the run stops (the sync baseline deliberately stays put, so the
  next run re-fetches the window). All enrichment phases are best-effort:
  a failure is recorded and the remaining phases still run. The pipeline
  heals by *retrying on the next run*, never by auto-rollback; the
  snapshot remains a manual recovery point for the operator.
- **Per-File stage ledger** (``src/db/stageLedger.py``): each phase
  reconciles its stage against reality (artifacts/rows that already exist
  are marked done) and records item failures where the underlying script
  reports them; stages with an idempotent ``done``-check never mark failed
  work as complete.
- **Raw-text guarantee (PII/geo interplay).** Geo phases consume raw text
  only (``File_chunks`` / ``AgendaItem.name``); nothing in this pipeline
  applies the PII guard or writes masked text into stored fields — the
  PII guard is a request-path control in ``src.search.pgResultSummarizer``.
  The trailing ``pii_masks`` phase (change: mask-pii-text) runs on
  EVERY update and writes DERIVED mirror columns
  (``File_chunks.text_pii`` / ``File.teaser_pii``, person names replaced by
  same-length "X" runs) — raw columns stay untouched. The mirrors are
  maintained unconditionally; ``pii.use_pii_text`` gates only the
  summarizer's consumption of them.
- **Cron contract.** An exclusive ``flock`` prevents overlapping runs; a
  per-phase timeout bounds hung LLM calls (timed-out phases are recorded
  failed and retried next run); exit codes: 0 = all executed stages
  done/empty, 1 = critical failure, 2 = partial success with recorded
  failures.
- **Startup preflight (change: update-preflight-dirs, 2026-12-28).** Before
  the phase loop, every target directory the SELECTED phases' scripts touch
  is created (`mkdir -p`) and proven writable (crawl json/pdf dirs, crawl
  log dir, ocr md/pdf dirs, sums dir, erasure artifacts + watermark dirs,
  snapshot/report dir, summary-log dir); the required env exports of the
  selected phases are validated (PERSON_NAME_PUBLIC_KEY for sync,
  PERSON_NAME_PRIVATE_KEY for pii_masks — PEM-parsed via src.privacy),
  pg_dump/pg_restore on PATH for snapshot/grounding, DB reachability, and
  the path-contract consistency (instance-config dirs must sit inside the
  RISKI_DATA_DIR tree). For the gate-consuming phases (sync/ocr) it also
  provisions the ingest-gate DDL — File checksum columns +
  ``file_ingest_state`` view (idempotent additive, same contract as
  ``python -m src.update.pgIngestGate ensure``; ``RISKI_INGEST_GATE=legacy``
  skips it) — because the gate schema is not a migration and a host
  without it silently degrades the crawler to folder behavior. A failed
  preflight stops the run BEFORE any phase with a named problem list
  (`--check` runs exactly the same preflight without executing any
  phase). Data-root contract: ``RISKI_DATA_DIR`` rewrites the crawler's
  instance-config path defaults (see src/instanceConfig.py) — deployments
  no longer need ``RISKI_PATHS__*`` for consistency, only for per-key
  overrides.
- **Report.** A markdown report is re-rendered after every phase (an
  interrupted run still leaves a usable report) into the snapshot
  directory. It states the run's GOALS verbatim (``--phases``/
  ``--skip`` subset or the full pipeline) and splits the outcome into
  completed / failed / timed-out phases plus phases not part of the
  run (by request or after a critical stop), with a goal-check verdict
  (GOALS MET / PARTIALLY MET / NOT MET) next to the exit code.
  Additionally every run appends exactly one JSONL summary record
  (date, exit code, sync counters, per-phase status/duration,
  per-stage processed counts) to ``results/update_summary.jsonl``
  (change: update-summary-log; append-only, log-only failure
  semantics, path override ``RISKI_SUMMARY_LOG``).

Usage:
    python src/riskiUpdate.py [--check]
                              [--phases sync,enrich] [--skip teasers]
                              [--last-date ISO] [--phase-timeout SECONDS]
"""

# Dual-mode import support.
try:
    import _bootstrap  # noqa: F401  (script mode: puts repo root on sys.path)
except ImportError:
    pass

import argparse
import dataclasses
import fcntl
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import text

from src.db import DB_NAME, get_engine
from src.db.stageLedger import STATUS_DONE, STATUS_EMPTY, STATUS_FAILED, StageLedger
from src.instanceConfig import DEFAULT_DATA_DIR, section as _section

# ----------------------------------------------------------------------
# data directories (match the pipeline scripts' operational defaults)
# ----------------------------------------------------------------------

# Coarse data root shared with the pipeline scripts' env contract
# (pgIngestGate reads the same var directly; oparlUpdate's dirs derive
# from the instance config, which back-derives its path defaults from
# RISKI_DATA_DIR — see src/instanceConfig.py).
#
# Phase dirs derive from the instance config ``paths`` section — NOT from
# the bare RISKI_DATA_DIR env: ``section("paths")`` already merges
# Karlsruhe defaults < config/instance.yaml < RISKI_DATA_DIR (rewrites
# the ko* keys) < RISKI_PATHS__* overrides, so a host whose
# instance.yaml pins e.g. /mnt_cloud paths gets the enrichment phases on
# the same tree as the crawler without exporting RISKI_DATA_DIR (todo §21
# follow-up 2026-12-30: the ocr/sums dirs used to come from env-or-/
# mnt_ai-default and quarantined foreign deployments on /mnt_ai).
_paths = _section("paths")
DATA_DIR = Path(os.getenv("RISKI_DATA_DIR", DEFAULT_DATA_DIR))  # report-only
PDF_DIR = Path(_paths["pdf_dir"])
MD_DIR = Path(_paths["extracted_dir"])
SUMS_DIR = Path(_paths["sums_dir"])
from src.instanceConfig import setting as _ic_setting
SNAPSHOT_DIR = _ic_setting("update", "snapshot_dir", env="RISKI_SNAPSHOT_DIR")
# cumulative one-line-per-run summary (change: update-summary-log)
_summary_log = _ic_setting("update", "summary_log", env="RISKI_SUMMARY_LOG")
SUMMARY_LOG = Path(_summary_log) if os.path.isabs(_summary_log or "") \
    else Path(__file__).resolve().parent.parent / (_summary_log or "results/update_summary.jsonl")
LOCK_FILE = _ic_setting("update", "lock_file", env="RISKI_UPDATE_LOCK")

CRITICAL = "critical"
BEST_EFFORT = "best-effort"

EXIT_OK = 0
EXIT_CRITICAL = 1
EXIT_PARTIAL = 2

MAIN_TABLES = ("Paper", "File", "File_chunks", "AgendaItem", "Meeting",
               "Person", "Consultation", "Organization", "Location",
               "Membership")


# ----------------------------------------------------------------------
# run context / phase results (task 3.1)
# ----------------------------------------------------------------------

@dataclasses.dataclass
class PhaseResult:
    name: str
    criticality: str
    status: str = "pending"          # ok | failed | timeout | skipped
    duration: float = 0.0
    counters: Dict[str, Any] = dataclasses.field(default_factory=dict)
    errors: List[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class RunContext:
    started_at: str = ""
    finished_at: str = ""
    snapshot: Optional[str] = None
    phases: List[PhaseResult] = dataclasses.field(default_factory=list)
    selection: Dict[str, Any] = dataclasses.field(default_factory=dict)
    sync_stats: Dict[str, Any] = dataclasses.field(default_factory=dict)
    row_deltas: Dict[str, Any] = dataclasses.field(default_factory=dict)
    stage_summaries: Dict[str, Dict[str, int]] = dataclasses.field(default_factory=dict)
    poison: List[Dict[str, Any]] = dataclasses.field(default_factory=list)
    errors: List[str] = dataclasses.field(default_factory=list)

    def phase(self, name: str) -> PhaseResult:
        for p in self.phases:
            if p.name == name:
                return p
        raise KeyError(name)

    @property
    def exit_code(self) -> int:
        statuses = [p.status for p in self.phases if p.status != "skipped"]
        if any(p.status in ("failed", "timeout") and p.criticality == CRITICAL
               for p in self.phases):
            return EXIT_CRITICAL
        if any(s in ("failed", "timeout") for s in statuses):
            return EXIT_PARTIAL
        return EXIT_OK


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------

def _row_counts(engine) -> Dict[str, int]:
    counts = {}
    with engine.connect() as conn:
        for table in MAIN_TABLES:
            try:
                counts[table] = conn.execute(
                    text(f'SELECT count(*) FROM "{table}"')).scalar()
            except Exception:  # noqa: BLE001 - table may not exist yet
                counts[table] = -1
    return counts


@contextmanager
def _argv(*args: str):
    """Temporarily replace sys.argv for argparse-only main() entry points."""
    old = sys.argv
    sys.argv = ["riskiUpdate", *args]
    try:
        yield
    finally:
        sys.argv = old


def _run_with_deadline(fn: Callable[[], Any], timeout: float) -> Any:
    """Run fn() with a deadline; raise TimeoutError when it exceeds it.
    The worker thread is a daemon: an orphaned phase dies with the process
    (its idempotent successor retries the work)."""
    result: Dict[str, Any] = {}

    def worker():
        try:
            result["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised in caller
            result["error"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise TimeoutError(f"phase exceeded {timeout}s deadline")
    if "error" in result:
        raise result["error"]
    return result.get("value")


# ----------------------------------------------------------------------
# phase adapters (task 3.2) — reusing the *current* entry points
# ----------------------------------------------------------------------

def _phase_sync(ctx: RunContext, last_date: Optional[str]) -> Dict[str, Any]:
    from src.update import syncIncremental

    # explicit crawl output dir = the instance config's json_dir (env
    # RISKI_PATHS__JSON_DIR > config file > RISKI_DATA_DIR-derived
    # /mnt_ai default): identical to the dir the preflight initialised
    window_out: List[str] = []
    code = syncIncremental.sync(
        last_date=last_date, output_folder=_section("paths")["json_dir"],
        window_out=window_out)
    if code != 0:
        raise RuntimeError(f"syncIncremental exited {code}")
    ctx.pdf_window = [Path(p) for p in window_out]
    ctx.file_stems = {p.stem for p in ctx.pdf_window}
    print(f"[sync] pdf window: {len(ctx.pdf_window)} file(s) written by this crawl",
          flush=True)
    # resolve to File.sids for the windowed phases (protocol classify)
    ctx.file_sids: list[int] = []
    if ctx.file_stems:
        with get_engine().connect() as conn:
            try:
                sids = conn.execute(text(
                    'SELECT sid, filename FROM "File" '
                    'WHERE filename = ANY(:names)'),
                    {"names": sorted(
                        f"{s}.pdf" for s in ctx.file_stems)}).fetchall()
                ctx.file_sids = sorted(int(r[0]) for r in sids)
            except Exception as exc:
                # resolution is best-effort: on failure the phases run in
                # their pre-window behavior for THIS call (named loudly)
                ctx.file_sids = []
                print(f"[sync] warning: window sid resolution failed: "
                      f"{type(exc).__name__}: {exc}", flush=True)
    print(f"[sync] pdf window: {len(ctx.pdf_window)} file(s) written "
          f"by this crawl; {len(ctx.file_sids)} File.sid(s) resolved",
          flush=True)
    # AgendaItem window (owner rule: every phase processes only new/
    # modified entries): the run's item log carries this run's per-entity
    # entries (element_type='AgendaItem'); resolve oparlIds to sids for
    # the geo reference matchers.
    ctx.item_sids_agendaitems: list[int] = []
    engine = get_engine()
    with engine.connect() as conn:
        row = conn.execute(text(
            'SELECT baseline, end_state, total_new, total_modified, errors, id '
            'FROM "oparlUpdateRuns" ORDER BY run_timestamp DESC LIMIT 1'
        )).mappings().first()
        run_id = int(row["id"]) if row else None
        if run_id is not None:
            try:
                oparl_ids = [r[0] for r in conn.execute(text(
                    'SELECT oparl_id FROM "oparlUpdateRunItems" '
                    "WHERE run_id = :rid AND element_type = 'AgendaItem'"),
                    {"rid": run_id}).fetchall()]
                if oparl_ids:
                    ai_rows = conn.execute(text(
                        'SELECT sid FROM "AgendaItem" '
                        'WHERE "oparlId" = ANY(:ids)'),
                        {"ids": sorted(oparl_ids)}).fetchall()
                    ctx.item_sids_agendaitems = sorted(int(r[0]) for r in ai_rows)
            except Exception as exc:
                print(f"[sync] warning: AgendaItem window resolution failed: "
                      f"{type(exc).__name__}: {exc}", flush=True)
    print(f"[sync] AgendaItem window: {len(ctx.item_sids_agendaitems)} sid(s)",
          flush=True)
    # run-row counters from the just-finished run
    with engine.connect() as conn:
        row = conn.execute(text(
            'SELECT baseline, end_state, total_new, total_modified, errors '
            'FROM "oparlUpdateRuns" ORDER BY run_timestamp DESC LIMIT 1'
        )).mappings().first()
    return dict(row) if row else {}


def _ocr_stats_with_keys(ctx: RunContext,
                         window_pdfs: Optional[List[Path]] = None) -> Dict[str, Any]:
    """pgOcr with per-item outcome keys (stage-ledger recording). A failed
    OCR attempt first checks the PDF itself: invalid/empty PDFs
    (pdfinfo where available, else `file`; missing tools → unknown) are
    terminal, not retryable failures.

    Window mode (2026-12-31, deployment-share OPR fix): with an explicit
    PDF window from the sync capture the phase scans ONLY those files —
    the full pdf_dir listing (up to 106k files over the FUSE share)
    hung the phase for the whole PHASE_TIMEOUT without sending a single
    OCR request. `import.ocr_scope` = `legacy` keeps the full-scan
    (one-off backfills)."""
    from src.update.pgOcr import find_missing, find_missing_window, ocr_pdf_to_markdown, pdf_status

    from src.instanceConfig import setting as _ic_setting

    scope = (_ic_setting("import", "ocr_scope",
                         env="RISKI_OCR_SCOPE") or "window").lower()
    stats = {"missing": 0, "ocr_ok": 0, "ocr_failed": 0, "empty": 0,
             "ok_keys": [], "failed_keys": [], "empty_keys": []}
    if scope == "legacy":
        # full-scan fallback (one-off backfills; the deployment-share
        # behavior that hung the phase is exactly this path)
        missing = find_missing(PDF_DIR, MD_DIR)
    elif window_pdfs:
        missing = find_missing_window(window_pdfs, MD_DIR)
    else:
        # window scope, nothing written by this crawl → empty phase
        # (deliberately NOT a full listing — that is the share hang)
        print("[ocr] window scope: no PDFs written by this crawl — "
              "phase empty", flush=True)
        return stats
    MD_DIR.mkdir(parents=True, exist_ok=True)
    stats["missing"] = len(missing)
    MD_DIR.mkdir(parents=True, exist_ok=True)
    for pdf_path in missing:
        try:
            markdown = ocr_pdf_to_markdown(pdf_path)
        except Exception as exc:  # noqa: BLE001 - item failure: keep going
            reason = str(exc)[:300]
            if pdf_status(pdf_path) == "invalid":
                stats["empty"] += 1
                stats["empty_keys"].append(pdf_path.stem)
                print(f"  [ocr] {pdf_path.name}: invalid/empty PDF — "
                      "classified terminal (no retry)")
                continue
            stats["ocr_failed"] += 1
            stats["failed_keys"].append((pdf_path.stem, reason))
            continue
        if not markdown:
            stats["empty"] += 1
            stats["empty_keys"].append(pdf_path.stem)
            continue
        (MD_DIR / (pdf_path.stem + ".md")).write_text(markdown, encoding="utf-8")
        stats["ocr_ok"] += 1
        stats["ok_keys"].append(pdf_path.stem)
    return stats


def _phase_ocr(ctx: RunContext, ledger: StageLedger) -> Dict[str, Any]:
    stats = _run_with_deadline(
        lambda: _ocr_stats_with_keys(ctx, getattr(ctx, "pdf_window", None) or []),
        PHASE_TIMEOUT)
    ctx.md_window = [MD_DIR / f"{stem}.md" for stem in stats["ok_keys"]]
    print(f"[ocr] md window: {len(ctx.md_window)} file(s)", flush=True)
    for key in stats["ok_keys"]:
        ledger.record(key, "ocr", STATUS_DONE)
    for key, reason in stats["failed_keys"]:
        ledger.record(key, "ocr", STATUS_FAILED, reason=reason)
    for key in stats["empty_keys"]:
        ledger.record(key, "ocr", STATUS_EMPTY, reason="no extractable text")
    return {k: v for k, v in stats.items() if not k.endswith("_keys")}


def _phase_summaries(ctx: RunContext, ledger: StageLedger) -> Dict[str, Any]:
    from src.update.pgSummarize import _run_summarizer
    from src.instanceConfig import setting as _ic_setting

    scope = (_ic_setting("import", "summarize_scope",
                         env="RISKI_SUMMARIZE_SCOPE") or "window").lower()
    window = list(getattr(ctx, "md_window", None) or [])
    if scope != "legacy" and window:
        _run_with_deadline(
            lambda: _run_summarizer(MD_DIR, SUMS_DIR, files=window),
            PHASE_TIMEOUT)
    elif scope != "legacy":
        # window scope, no OCR output this crawl → phase empty
        # (deliberately NOT a full src-tree read — that hung the phase)
        print("[summaries] window scope: no OCR markdown this crawl — "
              "phase empty", flush=True)
    else:
        # legacy one-off backfill: corpus-wide scan (q98 semantics)
        _run_with_deadline(
            lambda: _run_summarizer(MD_DIR, SUMS_DIR), PHASE_TIMEOUT)
    return {}


def _phase_content(ctx: RunContext, ledger: StageLedger) -> Dict[str, Any]:
    from src.update import pgAddSummaries

    def run():
        # window mode is EXPLICIT (empty window ⇒ empty pass) as soon as
        # this run carried a sync window; only the true-CLI legacy path
        # (no window attribute) falls back to the full corpus workspace
        if not hasattr(ctx, "pdf_window"):
            with _argv("--embed-missing",
                       "-s", str(SUMS_DIR), "-f", str(MD_DIR)):
                pgAddSummaries.main()
            return {}
        import tempfile
        from pathlib import Path as _P
        wins = sorted(getattr(ctx, "file_stems", None) or [])
        with tempfile.NamedTemporaryFile("w", suffix=".txt",
                                         delete=False) as fh:
            fh.write("\n".join(wins))
            stems_path = fh.name
        with _argv("--embed-missing",
                   "-s", str(SUMS_DIR), "-f", str(MD_DIR),
                   f"--stems-file={stems_path}"):
            try:
                pgAddSummaries.main()
            except SystemExit as exc:  # argparse/validation exits
                if exc.code not in (0, None):
                    raise RuntimeError(f"pgAddSummaries exited {exc.code}")

    _run_with_deadline(run, PHASE_TIMEOUT)
    return {}


def _phase_teasers(ctx: RunContext, ledger: StageLedger) -> Dict[str, Any]:
    from src.update import pgTeasers

    # window mode (owner rule: every phase processes only new/modified):
    # the empty-missing scan + LLM gen run ONLY against this run's File
    # sids (ctx.file_sids); CLI-only (no window attribute) keeps the
    # missing-teaser corpus scan.
    args: list = []
    if hasattr(ctx, "pdf_window"):
        ids = sorted(getattr(ctx, "file_sids", None) or [])
        import tempfile as _tf
        with _tf.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("\n".join(str(s) for s in ids))
            args = ["--ids-file", fh.name]

    def run():
        with _argv(*args):
            try:
                pgTeasers.main()
            except SystemExit as exc:  # argparse/validation exits
                if exc.code not in (0, None):
                    raise RuntimeError(f"pgTeasers exited {exc.code}")
        return {}

    _run_with_deadline(run, PHASE_TIMEOUT)
    return {}


def _phase_geo(ctx: RunContext, ledger: StageLedger) -> Dict[str, Any]:
    from src.update import pgAddDistrictRefs, pgAddFileGeoRefs, pgAddStreetRefs

    # window mode (2027-01-01, owner rule: every phase processes only
    # new/modified entries): File sids + AgendaItem sids of THIS run
    # (the run's item log). CLI-only (no window attribute) keeps the
    # full-corpus behavior; the empty window passes files but the
    # matchers get an EMPTY map (they write nothing).
    window: bool = hasattr(ctx, "pdf_window")
    import tempfile as _tf
    file_path: str | None = None
    agenda_path: str | None = None
    if window:
        file_sids = sorted(getattr(ctx, "file_sids", None) or [])
        with _tf.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("\n".join(str(s) for s in file_sids))
            file_path = fh.name
        agenda_sids = sorted(getattr(ctx, "item_sids_agendaitems", None) or [])
        with _tf.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("\n".join(str(s) for s in agenda_sids))
            agenda_path = fh.name

    parts = []

    def run():
        with _argv(*(["--prune"] + (["--sid-file", file_path] if window else []))):
            code = pgAddFileGeoRefs.main()
        if code not in (0, None):
            raise RuntimeError(f"pgAddFileGeoRefs exited {code}")
        parts.append("fileGeoRefs")
        with _argv(*([f"--items-file={agenda_path}"] if window else [])):
            pgAddStreetRefs.main()
        parts.append("streetRefs")
        with _argv(*([f"--items-file={agenda_path}"] if window else [])):
            pgAddDistrictRefs.main()
        parts.append("districtRefs")

    _run_with_deadline(run, PHASE_TIMEOUT)
    return {"steps": parts}


def _phase_tags(ctx: RunContext, ledger: StageLedger) -> Dict[str, Any]:
    from src.update import pgCategorise

    # window mode (2027-01-01): the tagger re-scanned the FULL File table
    # (+40k rows) per run — with the run's sid file the three passes see
    # only this crawl's items; an empty window = empty pass (the
    # backfill needs the one-off `import.tags_scope=legacy` setting).
    if not hasattr(ctx, "pdf_window"):
        with _argv("all"):
            code = pgCategorise.main()
        if code not in (0, None):
            raise RuntimeError(f"pgCategorise exited {code}")
        return {}
    from src.instanceConfig import setting as _ic_setting
    scope = (_ic_setting("import", "tags_scope",
                         env="RISKI_TAGS_SCOPE") or "window").lower()
    if scope == "legacy":
        with _argv("all"):
            code = pgCategorise.main()
        if code not in (0, None):
            raise RuntimeError(f"pgCategorise exited {code}")
        return {}
    sids = sorted(getattr(ctx, "file_sids", None) or [])
    import tempfile as _tf
    with _tf.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        fh.write("\n".join(str(s) for s in sids))
        sid_path = fh.name
    with _argv("all", f"--sid-file={sid_path}"):
        code = pgCategorise.main()
    if code not in (0, None):
        raise RuntimeError(f"pgCategorise exited {code}")
    return {}


def _phase_pii_masks(ctx: RunContext, ledger: StageLedger) -> Dict[str, Any]:
    """Refresh the PII-masked text mirrors (change: mask-pii-text); the
    phase = vocabulary backfill + ERASURE STAGE over this run's changed
    rows (change: pii-person-erasure-mirrors, task 4.1): scripts/
    pii_person_mask.py re-derives the mirrors of new/stale sids through
    the NER/LLM erasure pipeline with the persistent decisions cache
    shared between runs, budget-capped (RISKI_PII_ERASURE_MAX_FILES).
    UNCONDITIONAL on every update run (user amendment): columns are ensured
    and mirrors incrementally rebuilt, so they always exist and stay fresh —
    ``pii.use_pii_text`` gates only the summarizer's CONSUMPTION of the
    mirrors, never their maintenance (a kill switch that also stopped
    maintenance would let mirrors go stale and re-enabling would serve
    outdated masks). ``--force`` remains a manual maintenance run (Person
    imports change names; full rebuild including the erasure engine)."""
    from src.update.pgPiiMask import run_stage

    counters = _run_with_deadline(run_stage, PHASE_TIMEOUT)
    return counters or {}


def _phase_protocols(ctx: RunContext, ledger: StageLedger) -> Dict[str, Any]:
    """Classify protocol files + extract their results
    (change: protocol-detection-handling, capability
    protocol-classification). Unconditional and idempotent like
    pii_masks: stable reclassification; already-scoped result files are
    skipped, so the phase completes LLM extraction for every remaining
    NULL-scope protocol file (unlimited by default since task 4.3's
    resolution: the --extract-limit knob was dropped; per-sid ingestions
    are extracted eagerly by the write-time hook, without LLM)."""
    from src.update.pgProtocolClassify import main as classify_main
    # window mode is EXPLICIT: as soon as this run carried a sync window
    # (ctx.pdf_window set by _phase_sync), the protocol classify gets a
    # sid file — even when the window resolved to ZERO sids (a stale
    # empty file ⇒ classify nothing). Without that, an empty window
    # silently triggered the legacy FULL-corpus reclassification
    # (52k files scanned + 29k writes per run — the deployment flood).
    if not hasattr(ctx, "pdf_window"):
        classify_main(["--apply", "--extract"])
        return {}
    sids = sorted(getattr(ctx, "file_sids", None) or [])
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        fh.write("\n".join(str(s) for s in sids))
        sid_file = fh.name
    classify_main(["--apply", "--extract", f"--sid-file={sid_file}"])
    return {}


GROUNDING_TIMEOUT = float(_ic_setting(
    "update", "grounding_timeout", env="RISKI_GROUNDING_TIMEOUT"))  # 3h


def _phase_grounding(ctx: RunContext, ledger: StageLedger) -> Dict[str, Any]:
    """Run the gated kg chain (change: nemotron-import, D8; capability
    ``kg-statement-extraction`` / ``kg-postgres-store``).

    The kg stages are new-docs-only by construction: identification skips
    pair keys already in the kg layer (``kg_pairs``), statement extraction
    resumes on ``status='statements'``, SystemOne tagging skips docs with
    assignments in the unified store, all stages upsert. Since change
    kg-store-postgres-cutover the stages write the PostgreSQL kg layer
    DIRECTLY — there is no staging store and no trailing migration
    phase. The chain runner keeps its own verification gates (per-table
    row-count baselines)."""
    from pathlib import Path

    script = Path(__file__).resolve().parent.parent / "scripts" / "kgUpdateVerify.py"
    run_phase = next(
        (r for r in getattr(ctx, "phases", []) if r.name == "grounding"), None)
    from types import SimpleNamespace as _SimpleNS  # local: tiny ctx shim
    result = run_phase or _SimpleNS(counters={})
    cmd = [sys.executable, str(script), "--snapshot", "skip"]
    env = dict(os.environ)
    if getattr(ctx, "snapshot", None) and Path(ctx.snapshot).exists():
        env["RISKI_RUN_SNAPSHOT"] = str(ctx.snapshot)
    else:
        result.counters["snapshot_retained_reason"] = (
            "run snapshot missing for the grounding anchor")
        print("[grounding] run snapshot missing — chain proceeds WITHOUT "
              "a rollback anchor (reported, not fatal)", flush=True)
    # stream the chain's output (deployment finding 2027-01-01: with
    # stdout=PIPE the whole chain ran INVISIBLE for hours — the phase's
    # 3h deadline consumed with zero console lines, so an operator
    # cannot tell healthy LLM backfill from a hang). Line-streaming
    # loop with the same deadline via Popen.
    proc = subprocess.Popen(  # noqa: S603 - fixed repo script, no shell
        cmd, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        bufsize=1,
    )
    out_lines: list[str] = []

    def _drain(deadline_s: float) -> int | None:
        """Consumer thread: stream lines until EOF; return the rc at EOF."""
        while True:
            line = proc.stdout.readline()
            if line:
                stripped = line.rstrip("\n")
                out_lines.append(stripped)
                print(f"[kg] {stripped}", flush=True)
                continue
            if proc.poll() is not None:
                return proc.returncode

    import threading

    code_holder: dict = {"rc": None, "done": False}

    def _runner():
        code_holder["rc"] = _drain(GROUNDING_TIMEOUT)
        code_holder["done"] = True

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join(GROUNDING_TIMEOUT)
    if not code_holder["done"]:
        proc.kill()
        raise RuntimeError(
            f"kgUpdateVerify exceeded {GROUNDING_TIMEOUT} s — killed")
    rc = code_holder["rc"]
    if rc not in (0, None):
        tail = "\n".join(out_lines[-25:])
        result.counters["snapshot_retained_reason"] = (
            "grounding failed (chain rollback anchor kept)")
        raise RuntimeError(f"kgUpdateVerify exited {rc}:\n{tail}")
    # single snapshot per run: the grounding phase was the last consumer
    # of the run's pre-phase dump — delete it now (retained on failure).
    _remove_snapshot_after_grounding(ctx, result)
    # link the chain's structured report into the update report:
    # kgUpdateVerify writes results/kg_update_verify_<date>.json with
    # per-phase statuses + counter deltas; the grounding phase's
    # counters land in the update report's "Phase counters" block.
    chain_report = _phase_grounding_chain_report()
    if chain_report:
        print(f"[grounding] chain report: {chain_report}", flush=True)
    # merge the phase bookkeeping into the returned counters (the run
    # loop stores THIS dict as the phase counters)
    out = {"output": "\n".join(out_lines)[-2000:],
           "chain_report": chain_report}
    out.update({k: v for k, v in getattr(result, "counters", {}).items()
                if v is not None})
    return out


def _phase_grounding_chain_report() -> Optional[str]:
    """Latest `results/kg_update_verify_<stamp>.json` (kgUpdateVerify's
    structured report — per-phase statuses + counter deltas). Today's
    file wins when several exist (re-runs in one day); None when the
    chain wrote none."""
    import glob

    results_dir = SUMMARY_LOG.parent
    matches = sorted(glob.glob(str(results_dir / "kg_update_verify_*.json")))
    same_day = [p for p in matches
                if Path(p).name.endswith(f"{datetime.now():%Y-%m-%d}.json")]
    return (same_day[-1] if same_day
            else (matches[-1] if matches else None))


# stage definitions for ledger integration: stage -> (candidate universe,
# done-check). The candidate universe is derived from reality; `pending()`
# filters it by the ledger.
def _stage_defs(ledger: StageLedger) -> Dict[str, Dict[str, Any]]:
    engine = get_engine()

    def files_with_chunks():
        """Candidate universe per chunk presence — `File.content` is
        retired (empty since the chunk unification; querying it made the
        reconciliations silently no-op)."""
        with engine.connect() as conn:
            return [r[0] for r in conn.execute(text(
                'SELECT f."oparlKey" FROM "File" f WHERE EXISTS '
                '(SELECT 1 FROM "File_chunks" fc WHERE fc."file_sid" = f.sid)'))]

    return {
        "summary": {
            "candidates": lambda: [p.stem for p in sorted(MD_DIR.glob("*.md"))],
            "check": lambda key: (SUMS_DIR / f"{key}.md").is_file(),
        },
        "content": {
            "candidates": files_with_chunks,
            "check": lambda key: _db_scalar(
                'SELECT EXISTS (SELECT 1 FROM "File_chunks" fc '
                'JOIN "File" f ON f.sid = fc."file_sid" '
                'WHERE f."oparlKey" = :k)',
                key, engine),
        },
        "teaser": {
            "candidates": files_with_chunks,
            "check": lambda key: _db_scalar(
                'SELECT teaser IS NOT NULL FROM "File" WHERE "oparlKey" = :k',
                key, engine),
        },
        "geo": {
            "candidates": files_with_chunks,
            "check": lambda key: _db_scalar(
                'SELECT (SELECT count(*) FROM "Streets_items_Files" sf '
                'JOIN "File" fl ON fl.sid = sf.file_id WHERE fl."oparlKey" = :k) + '
                '(SELECT count(*) FROM "Districts_items_Files" df '
                'JOIN "File" fl ON fl.sid = df.file_id WHERE fl."oparlKey" = :k)',
                key, engine),
        },
        "tags": {
            "candidates": files_with_chunks,
            "check": lambda key: _db_scalar(
                'SELECT count(*) > 0 FROM file_tags_assoc_compat WHERE oparl_key = :k',
                key, engine),
        },
    }


def _db_scalar(sql: str, key: str, engine) -> Any:
    with engine.connect() as conn:
        try:
            return conn.execute(text(sql), {"k": key}).scalar()
        except Exception:  # noqa: BLE001 - table/row missing
            return None


def _reconcile_stage(ledger: StageLedger, stage: str, definition: Dict[str, Any]) -> int:
    """Mark ledger rows done whose data already satisfies the stage."""
    try:
        candidates = definition["candidates"]()
    except Exception as exc:  # noqa: BLE001 - candidates need the DB up
        return 0
    return ledger.reconcile(stage, definition["check"], candidates)


# ----------------------------------------------------------------------
# startup preflight (change: update-preflight-dirs, 2026-12-28)
#
# Initialises and validates EVERY target directory the selected phases'
# scripts use and the required env exports BEFORE any phase runs — the
# deployment failure mode this prevents: a host exporting only
# RISKI_DATA_DIR left oparlUpdate's crawl dirs on the instance-config
# Karlsruhe defaults (/mnt_ai/... on a foreign host → PermissionError in
# the sync phase after the report had already been filed). Problems are
# named, collected, and returned; the caller decides to abort.
# ----------------------------------------------------------------------

PHASE_NAMES: tuple = ("snapshot", "sync", "ocr", "summaries", "content",
                      "teasers", "geo", "tags", "pii_masks", "protocols",
                      "grounding")


def _selected_names(phases: Optional[str], skip: Optional[str]) -> List[str]:
    """Phase-name selection without the ledger-backed registry (used by
    ``--check`` and the preflight); same semantics as PhaseRegistry.select."""
    wanted = PHASE_NAMES
    if phases:
        names = [p.strip() for p in phases.split(",") if p.strip()]
        unknown = [w for w in names if w not in wanted]
        if unknown:
            raise SystemExit(f"unknown phase(s): {', '.join(unknown)}")
        wanted = [n for n in wanted if n in names]
    if skip:
        skipped = {p.strip() for p in skip.split(",") if p.strip()}
        wanted = [n for n in wanted if n not in skipped]
    return list(wanted)


def _probe_writable(d: Path) -> Optional[str]:
    """Create *d* (mkdir -p) and prove writability with a real file
    round-trip; None on success, else a one-line error description."""
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / f".riski_update_probe_{os.getpid()}"
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("")
        probe.unlink()
    except OSError as exc:
        return f"{d}: {exc}"
    return None


def _preflight_dirs(selected: List[str]) -> Dict[str, Path]:
    """label -> directory every selected phase's script will touch. The
    report/snapshot + summary-log dirs are always included (both are
    written even when the phase loop never starts)."""
    paths = _section("paths")
    dirs: Dict[str, Path] = {
        "report/snapshot dir": Path(SNAPSHOT_DIR),
        "summary-log dir": Path(SUMMARY_LOG).parent,
    }
    if "sync" in selected:
        dirs["crawl json_dir"] = Path(paths["json_dir"])
        dirs["crawl pdf_dir"] = Path(paths["pdf_dir"])
        crawl_log = Path(paths["log_filename"])
        if not crawl_log.is_absolute():
            crawl_log = Path.cwd() / crawl_log
        dirs["crawl log dir"] = crawl_log.parent
    if "ocr" in selected:
        dirs["ocr pdf_dir"] = PDF_DIR
        dirs["ocr md_dir"] = MD_DIR
    if "summaries" in selected or "content" in selected:
        dirs["summary sums_dir"] = SUMS_DIR
    if "pii_masks" in selected:
        from src.update.pgPiiMask import (ERASURE_ARTIFACTS_DIR,
                                          ERASURE_STATE_PATH)

        dirs["erasure artifacts dir"] = Path(ERASURE_ARTIFACTS_DIR)
        dirs["erasure watermark dir"] = Path(ERASURE_STATE_PATH).parent
    if "grounding" in selected:
        dirs["kg verify results dir"] = Path.cwd() / "results"
    return dirs


def _preflight_contract_problems() -> List[str]:
    """Fail fast when the two env contracts disagree where it breaks
    phases: the crawler's PDF dir and MD cache must sit inside the same
    tree the enrichment phases derive from RISKI_DATA_DIR. (json_dir and
    sums_dir consumers are self-contained — the crawler imports exactly
    what it crawled, so no cross-phase mixup can occur there.)"""
    paths = _section("paths")
    expected = {"pdf_dir": PDF_DIR, "extracted_dir": MD_DIR}
    problems = []
    for key, exp in expected.items():
        configured = paths.get(key)
        if configured and Path(configured) != Path(exp):
            problems.append(
                f"path contract clash: instance config paths.{key} = "
                f"{configured} but the enrichment phases use {exp} "
                f"(RISKI_DATA_DIR={DATA_DIR}) — crawler and enrichment "
                "would write to different trees; set RISKI_DATA_DIR to "
                f"the tree root or override with RISKI_PATHS__"
                f"{key.upper()}")
    return problems


def _preflight_env_problems(selected: List[str]) -> List[str]:
    """The env exports required by the SELECTED phases; validators come
    from src.privacy (PEM-parsing, file:// + inline-PEM aware, non-raising)."""
    from src import privacy

    problems = []
    if "sync" in selected and not privacy.public_key_available():
        problems.append(
            "PERSON_NAME_PUBLIC_KEY is not set or not a readable RSA "
            "public PEM — the privacy-mode import fails loudly on the "
            "first person record (docs/dataprotection.md); set it before "
            "running sync")
    if "pii_masks" in selected and not privacy.private_key_available():
        problems.append(
            "PERSON_NAME_PRIVATE_KEY is not set or not a readable RSA "
            "private PEM — the pii_masks masking vocabulary would stay "
            "verbatim (degraded mirrors); required in the update env "
            "(docs/dataprotection.md)")
    return problems


def _preflight_binary_problems(selected: List[str]) -> List[str]:
    import shutil

    if not {"snapshot", "grounding"} & set(selected):
        return []
    missing = [b for b in ("pg_dump", "pg_restore")
               if shutil.which(b) is None]
    return [f"{name} not found on PATH (snapshot/grounding need "
            "pg_dump -Fc dumps verified via pg_restore --list)"
            for name in missing]


def _preflight_db_problem() -> Optional[str]:
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        return (f"database unreachable ({DB_NAME}): "
                f"{type(exc).__name__}: {exc}")
    return None


def _preflight_script_problems(selected: List[str]) -> List[str]:
    if "grounding" not in selected:
        return []
    script = Path(__file__).resolve().parent.parent / "scripts" / \
        "kgUpdateVerify.py"
    if not script.is_file():
        return [f"grounding chain script missing: {script}"]
    return []


def _preflight_gate_problems(selected: List[str]) -> List[str]:
    """DB download-gate readiness: the gate DDL (File checksum columns +
    ``file_ingest_state`` view) is not a migration — it is provisioned
    only by the pgIngestGate CLI, and a host that never ran it silently
    degrades the crawler/OCR to folder behavior (missing-skip decisions,
    no checksum stamping). The preflight provisions the idempotent DDL
    for the phases consulting the gate (same additive contract as
    ``pgIngestGate ensure``); ``RISKI_INGEST_GATE=legacy`` disables the
    gate entirely."""
    if not {"sync", "ocr"} & set(selected):
        return []
    from src.update.pgIngestGate import ensure_gate_ddl, gate_enabled

    if not gate_enabled():
        return []
    err = ensure_gate_ddl()
    if err:
        return [err]
    print("[preflight] ok: ingest-gate DDL (File columns + "
          "file_ingest_state view)", flush=True)
    return []


def preflight(phases: Optional[str] = None, skip: Optional[str] = None,
              selected: Optional[List[str]] = None) -> List[str]:
    """Initialise all target directories of the selected phases, validate
    the required env exports / binaries / DB reachability, and return a
    list of human-readable problems (empty = ready to run)."""
    names = selected if selected is not None else _selected_names(phases, skip)

    problems: List[str] = []
    dirs_ok = []
    for label, d in _preflight_dirs(names).items():
        err = _probe_writable(d)
        if err is None:
            dirs_ok.append((label, d))
        else:
            problems.append(f"cannot initialise {label} — {err}")
    for label, d in dirs_ok:
        print(f"[preflight] ok: {label} {d}", flush=True)
    problems.extend(_preflight_contract_problems())
    problems.extend(_preflight_env_problems(names))
    problems.extend(_preflight_binary_problems(names))
    problems.extend(_preflight_script_problems(names))
    db_problem = _preflight_db_problem()
    if db_problem:
        problems.append(db_problem)
    else:
        # gate DDL needs a reachable DB; with the DB down the generic
        # problem above is already named
        problems.extend(_preflight_gate_problems(names))
    return problems


# ----------------------------------------------------------------------
# orchestrator
# ----------------------------------------------------------------------

PHASE_TIMEOUT = float(_ic_setting(
    "update", "phase_timeout", env="RISKI_PHASE_TIMEOUT"))  # 2h per phase


class PhaseRegistry:
    """Ordered phases with criticality (task 3.1)."""

    def __init__(self):
        self._phases: List[Dict[str, Any]] = []

    def add(self, name: str, criticality: str, fn: Callable, **kwargs) -> None:
        self._phases.append({"name": name, "criticality": criticality,
                             "fn": fn, "kwargs": kwargs})

    def names(self) -> List[str]:
        return [p["name"] for p in self._phases]

    def select(self, phases: Optional[str], skip: Optional[str]) -> List[Dict[str, Any]]:
        selected = self._phases
        if phases:
            wanted = [p.strip() for p in phases.split(",") if p.strip()]
            unknown = [w for w in wanted if w not in self.names()]
            if unknown:
                raise SystemExit(f"unknown phase(s): {', '.join(unknown)}")
            selected = [p for p in self._phases if p["name"] in wanted]
        if skip:
            skipped = {p.strip() for p in skip.split(",") if p.strip()}
            selected = [p for p in selected if p["name"] not in skipped]
        return selected


def build_registry(ctx: RunContext, ledger: StageLedger,
                   last_date: Optional[str] = None) -> PhaseRegistry:
    registry = PhaseRegistry()
    registry.add("snapshot", CRITICAL,
                 lambda: str(create_snapshot_phase()))
    registry.add("sync", CRITICAL,
                 lambda: _phase_sync(ctx, last_date))
    stage_defs = _stage_defs(ledger)
    registry.add("ocr", BEST_EFFORT, lambda: _phase_ocr(ctx, ledger))
    registry.add("summaries", BEST_EFFORT, lambda: _phase_summaries(ctx, ledger))
    registry.add("content", BEST_EFFORT, lambda: _phase_content(ctx, ledger),
                 stage="content", defs=stage_defs)
    registry.add("teasers", BEST_EFFORT, lambda: _phase_teasers(ctx, ledger),
                 stage="teaser", defs=stage_defs)
    registry.add("geo", BEST_EFFORT, lambda: _phase_geo(ctx, ledger),
                 stage="geo", defs=stage_defs)
    registry.add("tags", BEST_EFFORT, lambda: _phase_tags(ctx, ledger),
                 stage="tags", defs=stage_defs)
    registry.add("pii_masks", BEST_EFFORT,
                 lambda: _phase_pii_masks(ctx, ledger))
    registry.add("protocols", BEST_EFFORT,
                 lambda: _phase_protocols(ctx, ledger))
    registry.add("grounding", BEST_EFFORT,
                 lambda: _phase_grounding(ctx, ledger))
    return registry


def create_snapshot_phase() -> Path:
    from src.db.db_snapshot import create_snapshot

    return create_snapshot(DB_NAME, target_dir=SNAPSHOT_DIR)


def _remove_snapshot_if_sync_ok(ctx: "RunContext",
                                result: "PhaseResult",
                                keep_when_grounding: bool = False) -> None:
    """Delete the pre-run snapshot dump after a SUCCESSFUL incremental
    sync (owner policy 2026-12-31: snapshots are large, 1 GB+; a
    successful sync closed the recovery window it was taken for).

    Change kg-store-postgres-cutover follow-up (2027-01-02, single
    snapshot per run): when the run SELECTS the ``grounding`` phase the
    retention window stays OPEN past the sync — the run snapshot is the
    kg chain's rollback anchor (the chain runs with ``--snapshot skip``
    and ADOPTS this dump instead of pg_dumping a second one). The dump
    is deleted in the grounding phase afterwards (chain success);
    retention on failure mirrors the §27 rule.

    Guard rails:
    * only the exact dump path THIS run's snapshot phase created
      (``ctx.snapshot``) — everything else (operator's manual dumps,
      the person-privacy pre-migration snapshot) is never touched;
    * records the decision in the phase counters (`snapshot_removed`
      / `snapshot_retained_reason`) so the report + summary log carry
      the outcome;
    * never raises — a share hiccup on unlink must not fail an
      otherwise-successful sync (loud print instead).
    """
    dump_path = ctx.snapshot
    if not dump_path:
        return
    if keep_when_grounding:
        try:
            if Path(dump_path).exists():
                result.counters["snapshot_retained_reason"] = (
                    "grounding phase pending (chain rollback anchor)")
                print(f"[snapshot] sync ok — pre-run snapshot retained for "
                      f"the grounding phase: {dump_path}", flush=True)
            else:
                result.counters["snapshot_retained_reason"] = "already gone"
        except OSError as exc:
            result.counters["snapshot_retained_reason"] = str(exc)
        return
    try:
        p = Path(dump_path)
        if not p.exists():
            result.counters["snapshot_retained_reason"] = "already gone"
            return
        p.unlink()
        result.counters["snapshot_removed"] = p.name
        print(f"[snapshot] sync ok — pre-run snapshot removed: {p.name}",
              flush=True)
    except OSError as exc:
        result.counters["snapshot_retained_reason"] = str(exc)
        print(f"[snapshot] sync ok but pre-run snapshot could not be "
              f"removed ({dump_path}): {exc}", flush=True)


def _remove_snapshot_after_grounding(ctx: "RunContext",
                                     result: "PhaseResult") -> None:
    """§27 extension (single snapshot per run): the grounding phase was
    the last consumer of the run's pre-phase dump — delete it after a
    SUCCESSFUL chain (retention mirrors the sync rule: on chain failure
    the dump stays as the recovery point; unlink errors are recorded,
    never raised)."""
    dump_path = getattr(ctx, "snapshot", None)
    if not dump_path:
        return
    try:
        p = Path(dump_path)
        if not p.exists():
            result.counters["snapshot_retained_reason"] = "already gone"
            return
        p.unlink()
        result.counters["snapshot_removed_after_grounding"] = p.name
        print(f"[snapshot] grounding ok — run snapshot removed: {p.name}",
              flush=True)
    except OSError as exc:
        result.counters["snapshot_retained_reason"] = f"grounding: {exc}"
        print(f"[snapshot] grounding ok but the run snapshot could not be "
              f"removed ({dump_path}): {exc}", flush=True)


def _post_phase_reconcile(name: str, stage: Optional[str],
                          defs: Optional[Dict], ledger: StageLedger) -> None:
    """After a successful best-effort phase, reconcile its stage: data
    reality wins over a stale failed ledger row."""
    if not stage or not defs or stage not in defs:
        return
    try:
        _reconcile_stage(ledger, stage, defs[stage])
    except Exception as exc:  # noqa: BLE001 - reporting only
        print(f"  reconcile({stage}) failed: {exc}")


def run_update(phases: Optional[str] = None, skip: Optional[str] = None,
               last_date: Optional[str] = None,
               phase_timeout: Optional[float] = None,
               poison_threshold: int = 3,
               report_dir: Optional[str] = None,
               preflight_dirs: bool = False) -> int:
    ctx = RunContext(started_at=datetime.now(timezone.utc).isoformat())
    global PHASE_TIMEOUT
    if phase_timeout is not None:
        PHASE_TIMEOUT = phase_timeout

    if not acquire_lock():
        print("another riskiUpdate run holds the lock — exiting", flush=True)
        return EXIT_OK

    # startup preflight (change: update-preflight-dirs): initialise + prove
    # every target directory of the selected phases and validate the env
    # exports BEFORE anything touches the DB — a failing preflight stops
    # the run before a phase can crash mid-way on an uninitialised target
    # tree (the StageLedger below needs the database, the preflight doesn't)
    if preflight_dirs:
        problems = preflight(selected=_selected_names(phases, skip))
        if problems:
            print("[preflight] FAILED — run stopped before any phase:",
                  flush=True)
            for p in problems:
                print(f"  - {p}", flush=True)
            print("[preflight] fix the listed items and re-run "
                  "(python src/riskiUpdate.py --check re-reports them)",
                  flush=True)
            release_lock()
            return EXIT_CRITICAL

    ledger = StageLedger()
    registry = build_registry(ctx, ledger, last_date=last_date)
    selected = registry.select(phases, skip)
    # report-verbatim goal statement: what this run was asked to do
    # (--phases/--skip verbatim, none = full pipeline) + the resolved
    # phase list
    ctx.selection = {"phases": phases, "skip": skip,
                     "selected": [p["name"] for p in selected]}

    # initialise every phase result so skipped phases appear in the report
    all_results = {name: PhaseResult(name, crit, "skipped")
                   for name, crit in
                   ((p["name"], p["criticality"]) for p in registry._phases)}
    engine = get_engine()
    counts_before = _row_counts(engine)

    report_path = Path(report_dir or SNAPSHOT_DIR) / (
        f"update_report_{datetime.now():%Y-%m-%d_%H%M}.md")
    critical_failure = False

    try:
        for phase in selected:
            name, crit = phase["name"], phase["criticality"]
            result = PhaseResult(name, crit)
            ctx.phases = [r for r in ctx.phases if r.name != name] + [result]
            ctx.phases.sort(key=lambda r: registry.names().index(r.name))
            print(f"[{name}] running ({crit}) ...", flush=True)
            start = time.time()
            try:
                counters = phase["fn"]()
                result.status = "ok"
                result.counters = counters or {}
                if name == "snapshot":
                    ctx.snapshot = counters if isinstance(counters, str) else str(counters)
                if name == "sync":
                    ctx.sync_stats = counters or {}
                    # owner policy (2026-12-31): when the incremental
                    # sync finished successfully the pre-run snapshot is
                    # obsolete (the DB advanced; the next runs' snapshot
                    # becomes the new recovery point) — delete it right
                    # here so 1 GB+ dumps do not pile up on the share.
                    # Delete ONLY this run's file (path from the phase
                    # result); never the operator's historical dumps
                    # (e.g. the person-privacy pre-migration snapshot).
                    # Single-snapshot-per-run (2027-01-02): when the run
                    # selects `grounding`, the window stays open past the
                    # sync — the dump is the kg chain's rollback anchor
                    # (deleted after the grounding phase completes).
                    _remove_snapshot_if_sync_ok(
                        ctx, result,
                        keep_when_grounding="grounding" in {
                            ph["name"] for ph in selected})
            except TimeoutError as exc:
                result.status = "timeout"
                result.errors.append(str(exc))
            except Exception as exc:  # noqa: BLE001 - phase failure recorded
                result.status = "failed"
                result.errors.append(f"{type(exc).__name__}: {exc}")
            finally:
                result.duration = round(time.time() - start, 1)

            if result.status in ("failed", "timeout"):
                ctx.errors.append(f"{name}: {result.errors[0]}")
                if crit == CRITICAL:
                    render_report(ctx, registry, all_results, counts_before,
                                  _row_deltas(counts_before,
                                              _row_counts(engine)),
                                  ledger, poison_threshold, report_path)
                    break

            # ledger reconciliation for successful best-effort stages
            stage = next((p.get("stage") for p in registry._phases
                          if p["name"] == name), None)
            defs = next((p.get("defs") for p in registry._phases
                         if p["name"] == name), None)
            if result.status == "ok":
                _post_phase_reconcile(name, stage, defs, ledger)

            ctx.stage_summaries = {
                s: ledger.summary(s) for s in ledger.stages
            }
            ctx.poison = ledger.poison(threshold=poison_threshold)
            ctx.row_deltas = _row_deltas(counts_before, _row_counts(engine))
            render_report(ctx, registry, all_results, counts_before,
                          ctx.row_deltas, ledger, poison_threshold, report_path)
    finally:
        ctx.finished_at = datetime.now(timezone.utc).isoformat()
        ctx.stage_summaries = {s: ledger.summary(s) for s in ledger.stages}
        ctx.poison = ledger.poison(threshold=poison_threshold)
        ctx.row_deltas = _row_deltas(counts_before, _row_counts(engine))
        render_report(ctx, registry, all_results, counts_before,
                      ctx.row_deltas, ledger, poison_threshold, report_path)
        append_summary_log(ctx, registry, all_results)
        release_lock()

    print(f"report: {report_path}", flush=True)
    return ctx.exit_code


def _row_deltas(before: Dict[str, int], after: Dict[str, int]) -> Dict[str, Dict]:
    return {t: {"before": b, "after": a, "delta": a - b}
            for t, b, a in zip(MAIN_TABLES,
                               (before[t] for t in MAIN_TABLES),
                               (after[t] for t in MAIN_TABLES))}


# ----------------------------------------------------------------------
# cumulative summary log (change: update-summary-log)
# ----------------------------------------------------------------------

def append_summary_log(ctx: RunContext, registry: PhaseRegistry,
                       all_results: Dict[str, PhaseResult]) -> None:
    """Append exactly one JSONL record per run to ``SUMMARY_LOG``.

    One line carries run date, exit code class, sync retrieval counters,
    per-phase status/duration and per-stage processed counts (ledger
    summaries + row deltas) — enough to audit a run from the log alone.
    Append-only: re-runs and partial runs each add their own line, never
    rewriting history. Failure to append is a warning, never a run error
    (log-only semantics; the exit code is decided before the append)."""
    try:
        executed = {p.name: p for p in ctx.phases}
        record = {
            "date": (ctx.started_at or "")[:10],
            "started_at": ctx.started_at,
            "finished_at": ctx.finished_at,
            "exit_code": int(ctx.exit_code),
            "snapshot": str(ctx.snapshot) if ctx.snapshot else None,
            "sync": dict(ctx.sync_stats or {}),
            "phases": [
                {"name": name, "status": p.status, "duration": p.duration}
                for name, p in sorted(
                    {**(all_results or {}),
                     **{k: v for k, v in executed.items()}}.items())
            ],
            "stages": {s: dict(v) for s, v in (ctx.stage_summaries or {}).items()},
        }
        record["row_deltas"] = {
            t: v.get("delta") for t, v in (ctx.row_deltas or {}).items()
        }
        log_path = Path(SUMMARY_LOG)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"[summary-log] append failed (run continues): {exc}",
              file=sys.stderr, flush=True)


# ----------------------------------------------------------------------
# locking (task 3.5)
# ----------------------------------------------------------------------

_lock_handle = None


def acquire_lock() -> bool:
    global _lock_handle
    _lock_handle = open(LOCK_FILE, "w")
    try:
        fcntl.flock(_lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _lock_handle.close()
        _lock_handle = None
        return False
    return True


def release_lock() -> None:
    global _lock_handle
    if _lock_handle is not None:
        fcntl.flock(_lock_handle, fcntl.LOCK_UN)
        _lock_handle.close()
        _lock_handle = None


# ----------------------------------------------------------------------
# report (task 3.6)
# ----------------------------------------------------------------------

def render_report(ctx: RunContext, registry: PhaseRegistry,
                  all_results: Dict[str, PhaseResult],
                  counts_before: Dict[str, int],
                  counts_after: Dict[str, Any],
                  ledger: StageLedger, poison_threshold: int,
                  report_path: Path) -> None:
    report_dir = report_path.parent
    report_dir.mkdir(parents=True, exist_ok=True)
    lines: List[str] = []
    lines.append(f"# RISKI update report — {ctx.started_at}\n")
    lines.append(f"- finished: {ctx.finished_at or '(running)'}")
    lines.append(f"- snapshot: {ctx.snapshot or '(none)'}")
    lines.append("- exit code semantics: 0 = all done, 1 = critical "
                 "failure, 2 = partial (recorded stage failures)")

    executed = {p.name: p for p in ctx.phases}
    sel = ctx.selection or {}
    selected_names: List[str] = sel.get("selected") or [
        name for name in registry.names()
        if (executed.get(name) or all_results.get(name) or
            PhaseResult(name, "best-effort")).status != "skipped"]
    criticality = {p["name"]: p["criticality"] for p in registry._phases}
    status_by_name = {}
    for name in registry.names():
        p = executed.get(name) or all_results.get(name) or \
            PhaseResult(name, "best-effort", "skipped")
        status_by_name[name] = p.status
    ok_names = [n for n in selected_names if status_by_name[n] == "ok"]
    failed_names = [n for n in selected_names if status_by_name[n] == "failed"]
    timeout_names = [n for n in selected_names if status_by_name[n] == "timeout"]
    # never executed: selected but skipped = run stopped earlier (critical
    # failure); unselected + skipped = not requested
    stopped_before = [n for n in registry.names()
                      if n in selected_names and status_by_name[n] == "skipped"]
    not_requested = [n for n in registry.names() if n not in selected_names]

    # ------------------------------------------------------------------
    # Goals: what this run was asked to do, verbatim
    # ------------------------------------------------------------------
    lines.append("\n## Goals (what this run was asked to do)\n")
    if sel.get("phases"):
        requested = f"subset via `--phases {sel['phases']}`"
        if sel.get("skip"):
            requested += f" minus `--skip {sel['skip']}`"
        lines.append(f"- requested: {requested}")
    elif sel.get("skip"):
        lines.append(f"- requested: full pipeline except `--skip {sel['skip']}`")
    else:
        lines.append("- requested: full pipeline (all phases)")
    lines.append("- goal: every requested phase completes with status "
                 "ok/empty (exit code 0); requested phases:")
    for name in selected_names:
        lines.append(f"  - {name} ({criticality.get(name, 'best-effort')})")
    lines.append("")

    lines.append("\n### Outcome (goal check)\n")
    if ok_names:
        ok_detail = ", ".join(
            f"{n} ({(executed.get(n) or all_results.get(n)).duration}s)"
            for n in ok_names)
        lines.append(f"- completed: {ok_detail}")
    else:
        lines.append("- completed: none")
    for name in failed_names:
        p = executed.get(name) or all_results.get(name)
        reason = p.errors[0] if p.errors else "(no error recorded)"
        lines.append(f"- failed: {name} ({p.duration}s) — {reason}")
    if not failed_names:
        lines.append("- failed: none")
    if timeout_names:
        for name in timeout_names:
            p = executed.get(name) or all_results.get(name)
            lines.append(f"- timed out: {name} ({p.duration}s) — "
                         f"{p.errors[0] if p.errors else 'phase deadline'}")
    else:
        lines.append("- timed out: none")
    if stopped_before:
        lines.append("- not executed, run stopped earlier: "
                     + ", ".join(stopped_before))
    if not_requested:
        lines.append("- not part of this run (by request): "
                     + ", ".join(not_requested))
    verdict, why = {
        EXIT_OK: ("GOALS MET", "all executed phases done/empty"),
        EXIT_PARTIAL: ("PARTIALLY MET",
                       f"{len(failed_names) + len(timeout_names)} of "
                       f"{len(ok_names) + len(failed_names) + len(timeout_names)} "
                       "executed phases failed/timed out (failures are "
                       "recorded and retried on the next run)"),
        EXIT_CRITICAL: ("NOT MET",
                        "a critical phase failed — the run stopped"),
    }[int(ctx.exit_code)]
    lines.append(f"- goal check: {verdict} — exit code {int(ctx.exit_code)}"
                 f" ({why})")
    lines.append("")

    lines.append("\n## Phases\n")
    lines.append("| phase | criticality | status | duration (s) |")
    lines.append("|---|---|---|---|")
    for name in registry.names():
        p = executed.get(name) or all_results.get(name) or \
            PhaseResult(name, "best-effort", "skipped")
        lines.append(f"| {name} | {p.criticality} | {p.status} | {p.duration} |")
    lines.append("")

    # phase counters + artifact paths (change: pii-person-erasure-mirrors
    # task 4.2): per-run masking statistics and CSV/stat file locations
    # land in the report (the run snapshot dir keeps the report next to
    # the data, the erasure artifacts live under results/ per its env
    # default)
    counters: Dict[str, Any] = {}
    for name in registry.names():
        p = executed.get(name) if name in executed else \
            all_results.get(name)
        if p is not None and p.status == "ok" and p.counters:
            counters[name] = p.counters
    if counters:
        lines.append("## Phase counters\n")
        for name in registry.names():
            if name in counters:
                links = {}
                if name == "grounding" and \
                        isinstance(counters[name], dict) and \
                        counters[name].get("chain_report"):
                    links = {"chain_report": counters[name]["chain_report"]}
                    shown = {k: v for k, v in counters[name].items()
                             if k != "chain_report"}
                lines.append(
                    f"- {name}: "
                    + json.dumps(shown if links else counters[name],
                                 ensure_ascii=False,
                                 sort_keys=True, default=str))
                for label, link in links.items():
                    lines.append(f"  - {label}: `{link}`")
        lines.append("")

    if ctx.sync_stats:
        lines.append("## Sync\n")
        for key, value in ctx.sync_stats.items():
            lines.append(f"- {key}: {value}")
        lines.append("")

    stage_lines = []
    for stage in ledger.stages:
        summary = ledger.summary(stage)
        stage_lines.append(
            f"- {stage}: done={summary['done']} failed={summary['failed']} "
            f"empty={summary['empty']}")
    if stage_lines:
        lines.append("\n## Enrichment stages (persistent per-item ledger; "
                     "crosses runs — not this run's phase list)\n")
        lines.append("- status of every tracked item (file) per stage, "
                     "reconciled against data reality after each phase; "
                     "the Phases table above shows only what THIS run "
                     "executed")
        lines.extend(stage_lines)
        lines.append("")

    poison = ledger.poison(threshold=poison_threshold)
    if poison:
        lines.append(f"## Poison items (failed >= {poison_threshold} attempts)\n")
        for p in poison:
            lines.append(f"- {p['oparlKey']} [{p['stage']}] "
                         f"attempts={p['attempts']} — {p['reason']}")
        lines.append("")

    if counts_after and any(v.get("delta") for v in counts_after.values()):
        lines.append("## Row deltas\n")
        lines.append("| table | before | after | delta |")
        lines.append("|---|---|---|---|")
        for table, d in counts_after.items():
            lines.append(f"| {table} | {d['before']} | {d['after']} | {d['delta']} |")
        lines.append("")

    if ctx.errors:
        lines.append("## Errors\n")
        for err in ctx.errors:
            lines.append(f"- {err}")
        lines.append("")

    text = "\n".join(lines)
    _write_report_resilient(report_path, text)


def _write_report_resilient(report_path: Path, text: str,
                            attempts: int = 3) -> str | None:
    """Deployability report writer (change: update-report-stale-handle,
    deployment finding 2026-12-31 15:43): the FUSE share invalidated the
    report's file handle mid-run (OSError 116 Stale file handle) and the
    final re-render crashed the process AFTER every phase had succeeded.
    Write via a temp file + atomic replace with brief retries; on final
    failure return a local fallback path (repo results/) instead of
    raising so the run's exit code reflects the PHASES, not a share
    hiccup."""
    import time

    for attempt in range(1, attempts + 1):
        tmp = report_path.with_suffix(f".tmp{os.getpid()}")
        try:
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, report_path)
            return None
        except OSError as exc:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            if attempt < attempts:
                time.sleep(1.0 * attempt)
                continue
            fallback = Path("results") / report_path.name
            fallback.parent.mkdir(parents=True, exist_ok=True)
            try:
                fb_tmp = fallback.with_suffix(f".tmp{os.getpid()}")
                fb_tmp.write_text(text, encoding="utf-8")
                os.replace(fb_tmp, fallback)
                print(f"[report] {report_path}: {exc} — resolved with a "
                      f"local copy at {fallback}", flush=True)
                return str(fallback)
            except OSError as exc2:
                print(f"[report] {report_path}: {exc} — local fallback "
                      f"also failed ({exc2}); report text printed to log",
                      flush=True)
                print(text, flush=True)
                return str(fallback)


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="One-command RISKI update pipeline (snapshot → sync → enrich → report)")
    parser.add_argument("--phases", default=None,
                        help="comma-separated subset (snapshot,sync,ocr,summaries,content,teasers,geo,tags,pii_masks)")
    parser.add_argument("--skip", default=None, help="comma-separated phases to skip")
    parser.add_argument("--last-date", default=None,
                        help="ISO timestamp overriding the tracked sync baseline")
    parser.add_argument("--phase-timeout", type=float, default=None,
                        help="per-phase deadline in seconds (default: RISKI_PHASE_TIMEOUT or 7200)")
    parser.add_argument("--poison-threshold", type=int, default=3,
                        help="report items whose stage failed >= N consecutive runs")
    parser.add_argument("--check", action="store_true",
                        help="initialise/validate all target directories and required "
                             "env exports of the selected phases, then exit "
                             "(0 = ready, 1 = problems listed)")
    args = parser.parse_args(argv)
    if args.check:
        problems = preflight(phases=args.phases, skip=args.skip)
        if problems:
            print("[preflight] problems found:", flush=True)
            for p in problems:
                print(f"  - {p}", flush=True)
            return EXIT_CRITICAL
        print("[preflight] all checks passed — ready to run.", flush=True)
        return EXIT_OK
    return run_update(phases=args.phases, skip=args.skip,
                      last_date=args.last_date,
                      phase_timeout=args.phase_timeout,
                      poison_threshold=args.poison_threshold,
                      preflight_dirs=True)


if __name__ == "__main__":
    raise SystemExit(main())
