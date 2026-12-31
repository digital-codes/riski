"""One-command incremental synchronisation (crawl + PostgreSQL import).

Runs the incremental OParl crawl (``crawl_oparl``, run recorder started but
NOT finalised) and then invokes ``pgGen``'s import against the crawl output
folder. The run row is finished with ``success=true`` and the advanced
``end_state`` only when the import exits successfully; otherwise the run is
recorded with ``success=false`` and ``end_state`` reset to the pre-crawl
baseline so the next run re-fetches the same window.

Standalone ``oparlUpdate`` keeps its own behaviour (records its own
successful run) — see design D3 of the ``incremental-oparl-sync`` change.
"""

# Dual-mode import support: allow running this file directly as a script
# (``python src/<name>.py``) as well as importing it as ``src.<name>``.
try:
    import _bootstrap  # noqa: F401  (script mode: puts repo root on sys.path)
except ImportError:
    pass

import argparse
import logging
import os

from src.update.oparlUpdate import crawl_oparl  # module attr: monkeypatchable in tests

logger = logging.getLogger(__name__)


def _default_system_url() -> str:
    """Instance-config-resolved OParl system URL (env > config file >
    Karlsruhe default)."""
    from src.instanceConfig import section

    return section("oparl")["system_url"]


def _default_output_folder() -> str:
    from src.instanceConfig import section

    return section("paths")["json_dir"]


def sync(system_url: str | None = None,
         output_folder: str | None = None,
         last_date: str | None = None,
         recorder=None,
         window_out: list | None = None) -> int:
    """Crawl incrementally, then import the crawled JSON into PostgreSQL.

    ``system_url``/``output_folder`` default to the instance config (env
    override > config file > Karlsruhe defaults). Returns a process exit
    code: 0 on success, 1 when either phase failed. A *recorder* can be
    injected for tests; by default a real ``RunRecorder`` (DB-backed run
    tracking) is used.
    """
    from src.update.oparlRunLog import RunRecorder, resolve_baseline

    system_url = system_url or _default_system_url()
    output_folder = output_folder or _default_output_folder()
    # direct sync() calls bypass the crawler's main(): the PDF folder and
    # log file must follow the same instance config
    from src.update import oparlUpdate
    oparlUpdate.OUTPUT_FOLDER = output_folder
    oparlUpdate.OUTPUT_PDF_FOLDER = oparlUpdate._paths()["pdf_dir"]
    oparlUpdate._configure_logging()

    if recorder is None:
        recorder = RunRecorder()

    baseline, baseline_source = (
        (last_date, "--last-date override") if last_date
        else resolve_baseline(engine=recorder._engine)
    )
    logger.info("Sync baseline (%s): %s", baseline_source, baseline)

    # Phase 1: incremental crawl. The run row is started but NOT finalised —
    # the baseline may only advance after a successful import.
    # Window capture (change: windowed-oparl-import): every file the
    # crawl wrote this run — the import phase must read exactly these
    # (plus DB-resolved closures), never the full json_dir listing.
    saved_files: set = set()
    output_folder = output_folder or _default_output_folder()
    prev_save = oparlUpdate.save_json

    def _capturing_save(data, url):
        prev_save(data, url)
        saved_files.add(oparlUpdate.generate_descriptive_filename(data, url))

    oparlUpdate.save_json = _capturing_save
    # pdf window capture (change: windowed-oparl-import follow-up): the
    # OCR window = the PDFs written by THIS crawl (grabbed from the
    # module-level SAVED_PDF_FILES set; reset here for exact scope)
    oparlUpdate.SAVED_PDF_FILES.clear()
    saved_pdf_files = oparlUpdate.SAVED_PDF_FILES
    try:
        try:
            crawl_oparl(system_url, baseline, recorder=recorder, finalise=False)
        except KeyboardInterrupt:
            logger.warning("Crawl interrupted (Ctrl-C); recording partial run.")
            recorder.finish(success=False)
            return 1
        except Exception as ex:  # noqa: BLE001
            logger.exception("Crawl phase failed: %s", ex)
            recorder.set_end_state(baseline)  # do not advance the baseline
            recorder.finish(success=False)
            return 1
    finally:
        oparlUpdate.save_json = prev_save
    window_files = sorted(
        os.path.join(output_folder, name)
        for name in saved_files
        if os.path.exists(os.path.join(output_folder, name)))
    if window_out is not None:
        # the PDF window: paths written by the crawl (absolute, existing)
        window_out.clear()
        window_out.extend(sorted(
            p for p in saved_pdf_files if os.path.exists(p)))
    logger.info("Sync window: %d file(s) written by this crawl "
                "(windowed import scope; %d pdf)",
                len(window_files), len(window_out or []))

    # Phase 2: import the crawl output into the database (pgGen upserts
    # idempotently on oparlId — safe to re-run).
    try:
        window_files_p = window_files
        from src.pgGen import main as pggen_main
        pggen_main(output_folder, window_files=window_files_p)
    except SystemExit as ex:  # argparse-style failure inside pgGen
        logger.error("Import phase failed (exit %s); baseline NOT advanced.", ex.code)
        recorder.set_end_state(baseline)
        recorder.finish(success=False)
        return 1
    except Exception as ex:  # noqa: BLE001
        logger.exception("Import phase failed: %s; baseline NOT advanced.", ex)
        recorder.set_end_state(baseline)
        recorder.finish(success=False)
        return 1

    # New data landed: drop the search API's cached facet aggregates
    # (change: api-latency-optimization)
    try:
        from src.search.pgHybridSearch import invalidate_facet_cache
        invalidate_facet_cache()
        logger.info("Facet cache invalidated after import.")
    except Exception:  # noqa: BLE001 - cache invalidation is best-effort
        logger.warning("Could not invalidate facet cache.", exc_info=True)

    # Both phases succeeded: finalise the run with the advanced end state
    # (crawl_oparl has already set it to the latest timestamp seen).
    recorder.finish(success=True)
    logger.info("Incremental sync finished successfully.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="One-command incremental OParl synchronisation (crawl + pgGen import)."
    )
    parser.add_argument("--system-url", default=None,
                        help="Base URL of the OParl system (default: instance config)")
    parser.add_argument("--output-folder", default=None,
                        help="Folder with crawled JSON files (default: instance config)")
    parser.add_argument("--last-date", default=None,
                        help="ISO timestamp overriding the tracked baseline")
    args = parser.parse_args()
    raise SystemExit(sync(system_url=args.system_url,
                          output_folder=args.output_folder,
                          last_date=args.last_date))


if __name__ == "__main__":
    main()
