"""Database-backed ingest gate (change: db-ingest-gate).

The database — not the download folders — decides whether a crawled
document needs downloading and processing:

* checksum: ``sha256`` per File, ported 1:1 from rismdl
  (``ris_ingest/generic.py``: ``sha256_file`` + ``CHECKSUM_ALGORITHM``),
  column names mirror rismdl's Document ingest record.
* classification: per-file meeting date resolved DB-side (earliest
  ``Meeting.start_date`` through every link path) via the
  ``file_ingest_state`` view; unlinked files classify like future files
  (conservative — non-OParl ingest channels carry no update feed).
* completeness: ``fully_ingested`` is derived (OCR chunks + teaser +
  unified-store tag + protocol classification) — never materialized,
  never dependent on the retired ``File.content`` column.
* skip matrix + blob verdicts: see design D4/D8; the verdicts ride in
  the stage ledger (``fileStageStatus``, stage ``blob``), bound to the
  checksum that produced them.
* DDL is not a migration: ``ensure_columns``/``ensure_view`` are applied
  via the CLI, and the riskiUpdate startup preflight provisions them
  automatically for the gate consumers (sync/ocr —
  ``ensure_gate_ddl``); a host without the DDL degrades to folder
  behavior.
* cleanup: manual, dry-run-first artifact reclamation.

Kill switch: ``RISKI_INGEST_GATE=legacy`` reverts every consumer to the
pre-gate folder-existence semantics.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import text

from src.db import get_engine, get_logger

log = get_logger("riski.update.ingest_gate")

CHECKSUM_ALGORITHM = "sha256"
BLOB_STAGE = "blob"
VIEW_NAME = "file_ingest_state"
KILL_SWITCH_ENV = "RISKI_INGEST_GATE"

# additive columns on File (rismdl-aligned naming; ingested_at is the one
# riski-side runtime addition)
DDL_COLUMNS: list[tuple[str, str]] = [
    ("checksum", "VARCHAR(64)"),
    ("checksum_algorithm", "VARCHAR(16)"),
    ("ingested_at", "TIMESTAMPTZ"),
]


def gate_enabled() -> bool:
    """Kill switch: anything but ``legacy`` keeps the DB gate on."""
    return os.getenv(KILL_SWITCH_ENV, "").strip().lower() != "legacy"


def sha256_file(path: str | os.PathLike) -> str:
    """Chunked sha256 of a file — 1:1 port of rismdl's generic import."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ----------------------------------------------------------------------
# DDL: additive columns + classification/completeness view
# ----------------------------------------------------------------------

def ensure_columns(engine=None, lock_timeout: str = "10s") -> None:
    """Create the additive File columns if absent (idempotent).

    Two hardening measures after the 2026-12-30 preflight hang (todo §21):
    (a) column presence is checked upfront and the ALTER is skipped
    entirely in the steady state — ``ADD COLUMN IF NOT EXISTS`` still
    queue-waits on ACCESS EXCLUSIVE once per call, which blocked the
    preflight behind any long-lived reader of ``"File"`` (an
    idle-in-transaction search session held it for >1 day);
    (b) the DDL transaction sets ``lock_timeout`` so real contention
    fails fast with a named error instead of hanging the caller
    (preflight reports `database unreachable`-style problems then).
    """
    engine = engine or get_engine()
    with engine.begin() as conn:
        dialect = conn.dialect.name
        if dialect == "sqlite":
            # sqlite ALTER TABLE has no IF NOT EXISTS — resolve presence upfront
            have = {r[1] for r in conn.execute(
                text('PRAGMA table_info("File")'))}
        else:
            have = {r[0] for r in conn.execute(text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'File'"))}
            conn.execute(text(f"SET LOCAL lock_timeout = '{lock_timeout}'"))
        for name, typ in DDL_COLUMNS:
            if name in have:
                continue
            if dialect == "sqlite":
                conn.execute(text(f'ALTER TABLE "File" ADD COLUMN {name} {typ}'))
            else:
                conn.execute(text(
                    f'ALTER TABLE "File" ADD COLUMN IF NOT EXISTS {name} {typ}'))


# every link path that can give a File a meeting date (design D1);
# ``Meeting.start_date`` is the reliable date column (``date`` is nearly
# empty in production).
_DATE_PATHS = """
      SELECT m0.start_date AS d
        FROM "File__meeting__Meeting" fm
        JOIN "Meeting" m0 ON m0.sid = fm."tgtSid"
       WHERE fm."srcSid" = f.sid
      UNION ALL
      SELECT m1.start_date FROM "AgendaItem__auxiliaryFile__File" aa
        JOIN "AgendaItem" a1 ON a1.sid = aa."srcSid"
        JOIN "Meeting" m1 ON m1.sid = a1."meetingSid"
       WHERE aa."tgtSid" = f.sid
      UNION ALL
      SELECT m2.start_date FROM "AgendaItem__consultation__Consultation" ac
        JOIN "Consultation" c2 ON c2.sid = ac."tgtSid"
        JOIN "Meeting" m2 ON m2.sid = c2."meetingSid"
       WHERE ac."srcSid" = f.sid
      UNION ALL
      SELECT m3.start_date FROM "Paper__auxiliaryFile__File" pa
        JOIN "Paper__consultation__Consultation" pc
          ON pc."srcSid" = pa."srcSid"
        JOIN "Consultation" c3 ON c3.sid = pc."tgtSid"
        JOIN "Meeting" m3 ON m3.sid = c3."meetingSid"
       WHERE pa."tgtSid" = f.sid
      UNION ALL
      SELECT m4.start_date FROM "Meeting__auxiliaryFile__File" ma
        JOIN "Meeting" m4 ON m4.sid = ma."srcSid"
       WHERE ma."tgtSid" = f.sid
      UNION ALL
      SELECT m5.start_date FROM "Meeting__resultsProtocol__File" rp
        JOIN "Meeting" m5 ON m5.sid = rp."srcSid"
       WHERE rp."tgtSid" = f.sid
      UNION ALL
      SELECT m6.start_date FROM "Meeting__verbatimProtocol__File" vp
        JOIN "Meeting" m6 ON m6.sid = vp."srcSid"
       WHERE vp."tgtSid" = f.sid
      UNION ALL
      SELECT m7.start_date FROM "Meeting__invitation__File" iv
        JOIN "Meeting" m7 ON m7.sid = iv."srcSid"
       WHERE iv."tgtSid" = f.sid
"""

_VIEW_SQL = f"""
SELECT
    f.sid                       AS file_sid,
    f."oparlKey"                AS oparl_key,
    f."downloadurl"             AS download_url,
    f."modified"                AS api_modified,
    f.checksum                  AS checksum,
    f.checksum_algorithm        AS checksum_algorithm,
    f.ingested_at               AS ingested_at,
    COALESCE(f."isProtocoll", false) AS is_protocol,
    EXISTS (SELECT 1 FROM "File_chunks" fc
             WHERE fc."file_sid" = f.sid)                    AS has_chunks,
    (f.teaser IS NOT NULL AND f.teaser <> '')                 AS has_teaser,
    EXISTS (SELECT 1 FROM file_tags_assoc_compat v
             WHERE v.oparl_key = f."oparlKey")               AS has_tags,
    COALESCE(f."protocolResultScope", '') <> ''                AS has_protocol_scope,
    (SELECT MIN(mm.d) FROM ({_DATE_PATHS}) mm
      WHERE mm.d IS NOT NULL)                                  AS mdate,
    (SELECT lb.status || '|' || lb.reason FROM "fileStageStatus" lb
       WHERE lb."oparlKey" = f."oparlKey"
         AND lb.stage = 'blob'
         AND f.checksum IS NOT NULL
         AND lb.reason LIKE (f.checksum || '%')
       ORDER BY lb."updatedAt" DESC LIMIT 1)                   AS blob_entry
FROM "File" f
"""

_VIEW_CLASS_SQL = f"""
SELECT g.*,
    CASE
        WHEN g.mdate IS NULL THEN 'unlinked'
        WHEN g.mdate < CURRENT_DATE THEN 'past'
        ELSE 'future'
    END AS mdate_class,
    CASE
        WHEN g.blob_entry IS NULL THEN 'none'
        WHEN g.blob_entry LIKE '%|__invalid__%' OR g.blob_entry LIKE '% invalid%'
             THEN 'invalid'
        WHEN g.blob_entry LIKE '% empty%' THEN 'empty'
        ELSE 'done'
    END AS blob_verdict,
    (g.has_chunks AND g.has_teaser AND g.has_tags
     AND (NOT COALESCE(g.is_protocol, false) OR g.has_protocol_scope)) AS fully_ingested,
    COALESCE((g.has_chunks AND g.has_teaser AND g.has_tags
      AND (NOT COALESCE(g.is_protocol, false) OR g.has_protocol_scope))
     OR g.blob_entry LIKE '% invalid%' OR g.blob_entry LIKE '% empty%'
        , false) AS ingest_done
FROM ({_VIEW_SQL}) g
"""


def ensure_view(engine=None) -> None:
    """(Re)create the classification/completeness view (idempotent).

    Derived per run — never materialized (design D7). Portable: Postgres
    uses ``CREATE OR REPLACE VIEW``; sqlite (tests) drops first."""
    engine = engine or get_engine()
    with engine.begin() as conn:
        # fail fast on lock contention instead of hanging the caller
        # (todo §21: DROP/CREATE below needs locks reachable through the
        # dependency check — a queued ACCESS EXCLUSIVE request behind a
        # stale reader would otherwise block it forever)
        if conn.dialect.name != "sqlite":
            conn.execute(text("SET LOCAL lock_timeout = '10s'"))
        # the view is dependency-free; dropping first also survives column
        # renames between revisions (CREATE OR REPLACE cannot rename)
        conn.execute(text(f'DROP VIEW IF EXISTS "{VIEW_NAME}"'))
        conn.execute(text(f'CREATE VIEW "{VIEW_NAME}" AS {_VIEW_CLASS_SQL}'))


def ensure_gate_ddl(engine=None) -> Optional[str]:
    """Provision the gate DDL (columns + view) and prove it usable.

    Idempotent, additive — the same contract as the CLI verbs. Returns
    None when the crawl/OCR consumers get a working gate; a non-empty
    string names the failure for a caller's problem list (the consumers
    themselves degrade to folder behavior — see oparlUpdate/pgOcr)."""
    try:
        ensure_columns(engine)
        ensure_view(engine)
        probe = engine if engine is not None else get_engine(readonly=True)
        with probe.connect() as conn:
            conn.execute(text(
                "SELECT checksum, checksum_algorithm, ingested_at "
                f"FROM {VIEW_NAME} WHERE false"))
    except Exception as exc:  # noqa: BLE001 — the caller reports, never raises
        return (f"ingest-gate DDL unusable — crawl/OCR degrade to folder "
                f"behavior ({type(exc).__name__}: {exc}); provision it with "
                f"'python -m src.update.pgIngestGate ensure' or remedy the "
                f"reported cause")
    return None


# ----------------------------------------------------------------------
# gate decisions (crawl + OCR candidacy)
# ----------------------------------------------------------------------

def load_gate_index(engine=None) -> dict[str, dict[str, Any]]:
    """One readonly pass over the gate view, keyed by download_url."""
    engine = engine or get_engine(readonly=True)
    with engine.connect() as conn:
        rows = conn.execute(text(
            f"SELECT download_url, oparl_key, mdate, mdate_class, "
            f"fully_ingested, ingest_done, blob_verdict, checksum, "
            f"checksum_algorithm, ingested_at, api_modified "
            f"FROM {VIEW_NAME} "
            f"WHERE download_url IS NOT NULL")).mappings().all()
    return {r["download_url"]: dict(r) for r in rows}


def record_ingest(oparl_key: str, checksum: str, engine=None) -> None:
    """Stamp checksum + algorithm + ingest timestamp on the File row."""
    engine = engine or get_engine()
    with engine.begin() as conn:
        conn.execute(text(
            'UPDATE "File" SET checksum = :c, checksum_algorithm = :a, '
            "ingested_at = CURRENT_TIMESTAMP WHERE \"oparlKey\" = :k"),
            {"c": checksum, "a": CHECKSUM_ALGORITHM, "k": oparl_key})


def blob_path(path: str | os.PathLike) -> tuple[str, bool]:
    """(sha256, is_probable_pdf) — magic-byte + minimum-size sniff (D8)."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(5)
    digest = sha256_file(path)
    return digest, (size >= 256 and head.startswith(b"%PDF-"))


def record_blob_verdict(oparl_key: str, checksum: str, verdict: str,
                        reason: str = "", engine=None) -> None:
    """Checksum-bound ledger verdict for the blob stage (D8)."""
    from src.db.stageLedger import STATUS_DONE, STATUS_EMPTY, StageLedger

    status = STATUS_DONE if verdict == "done" else STATUS_EMPTY
    ledger = StageLedger(engine=engine or get_engine())
    ledger.record(oparl_key, BLOB_STAGE, status,
                  f"{checksum} {verdict}: {reason}".strip())


def mark_missing(oparl_key: str, engine=None) -> None:
    """Terminal vanished-source marker (design D5): the deleted mirror."""
    engine = engine or get_engine()
    with engine.begin() as conn:
        conn.execute(text(
            'UPDATE "File" SET deleted = TRUE WHERE "oparlKey" = :k '
            "AND deleted IS NOT TRUE"), {"k": oparl_key})


# ----------------------------------------------------------------------
# CLI bodies: ensure / backfill-hashes / verify-past / cleanup
# ----------------------------------------------------------------------

def _pdf_dir() -> str:
    from src.update.oparlUpdate import OUTPUT_PDF_FOLDER

    return OUTPUT_PDF_FOLDER


def _md_dir():
    # same precedence as riskiUpdate's MD_DIR: instance config paths
    # section (config file > RISKI_DATA_DIR-derived > defaults, plus
    # RISKI_PATHS__EXTRACTED_DIR); no import cycle (instanceConfig is
    # standalone)
    from src.instanceConfig import section

    return Path(section("paths")["extracted_dir"])


def _pdf_path_for(url: str, pdf_dir: str) -> str:
    from src.update.oparlUpdate import sanitize_filename

    return os.path.join(pdf_dir, sanitize_filename(url.split("/")[-1]))


def _md_path_for(url: str, md_dir) -> Path:
    return Path(md_dir) / (Path(url).stem + ".md")


def backfill_hashes(apply: bool = False, pdf_dir: str | None = None,
                    batch: int = 500) -> dict:
    """Hash existing download-folder PDFs into File (resumable, batched).

    Missing PDFs are counted, not fatal. Dry-run default: counts only."""
    ensure_columns()
    ensure_view()
    engine = get_engine()
    pdf_dir = pdf_dir or _pdf_dir()
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT oparl_key, download_url FROM file_ingest_state "
            "WHERE checksum IS NULL AND download_url IS NOT NULL"
        )).mappings().all()
    stats = {"candidates": len(rows), "hashed": 0, "missing_pdf": 0,
             "not_pdf": 0, "applied": bool(apply)}
    log.info("backfill candidates: %d (apply=%s)", len(rows), apply)
    for i, row in enumerate(rows):
        path = _pdf_path_for(row["download_url"], pdf_dir)
        if not os.path.exists(path):
            stats["missing_pdf"] += 1
            continue
        try:
            checksum, is_pdf = blob_path(path)
        except OSError:  # unreadable file — same bucket as missing
            stats["missing_pdf"] += 1
            continue
        if not is_pdf:
            stats["not_pdf"] += 1
            continue
        if apply:
            record_ingest(row["oparl_key"], checksum)
        stats["hashed"] += 1
        if apply and (i + 1) % batch == 0:
            log.info("backfill progress: %d/%d", i + 1, len(rows))
    log.info("backfill done: %s", stats)
    return stats


def verify_past(fraction: float | None = None, limit: int = 0) -> dict:
    """Rolling re-hash of skipped past files (design D2 risk bound).

    Re-downloads a bounded sample, compares checksums, and marks drift
    (hash change updates the checksum + drops the OCR cache so the file
    reprocesses through the normal idempotent stages)."""
    import random

    from src.update.oparlUpdate import fetch_pdf  # same transport defaults

    from src.instanceConfig import setting

    fraction = float(fraction or setting(
        "update", "gate_verify_fraction", env="RISKI_GATE_VERIFY_FRACTION",
        cast=float))
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT oparl_key, download_url, checksum FROM file_ingest_state "
            "WHERE mdate_class = 'past' AND fully_ingested "
            "AND checksum IS NOT NULL AND download_url IS NOT NULL"
        )).mappings().all()
    sample = [r for r in rows if random.random() < fraction]
    if limit:
        sample = sample[:limit]
    stats = {"sampled": len(sample), "verified_ok": 0, "changed": 0,
             "failed": 0}
    md_dir = _md_dir()
    for row in sample:
        try:
            blob = fetch_pdf(row["download_url"])
            if not blob:
                stats["failed"] += 1
                continue
            digest = hashlib.sha256(blob).hexdigest()
            if digest == row["checksum"]:
                stats["verified_ok"] += 1
                continue
            record_ingest(row["oparl_key"], digest)
            _md_path_for(row["download_url"], md_dir).unlink(missing_ok=True)
            stats["changed"] += 1
        except Exception as exc:  # noqa: BLE001 — verification must not fail a run
            stats["failed"] += 1
            log.warning("verify-past failed for %s: %s",
                        row["download_url"], exc)
    log.info("verify-past: %s", stats)
    return stats


def _cleanup_rows(engine, keep_within_days: int):
    with engine.connect() as conn:
        return conn.execute(text(
            "SELECT oparl_key, download_url FROM file_ingest_state "
            "WHERE mdate_class = 'past' AND fully_ingested "
            "AND checksum IS NOT NULL "
            "AND (COALESCE(:keep, 0) = 0 OR mdate < CURRENT_DATE - :keep)"
        ), {"keep": keep_within_days}).mappings().all()


def run_cleanup(apply: bool = False, keep_within_days: int = 0,
                pdf_dir: str | None = None, md_dir=None) -> dict:
    """Cleanup CLI body: census (dry-run default), per-file deletion on
    ``--apply``. Refuses when hashes were never backfilled."""
    pdf_dir = pdf_dir or _pdf_dir()
    md_dir = md_dir if md_dir is not None else _md_dir()
    engine = get_engine(readonly=True)
    with engine.connect() as conn:
        with_hash = conn.execute(text(
            "SELECT COUNT(*) FROM file_ingest_state "
            "WHERE checksum IS NOT NULL")).scalar()
        total = conn.execute(text(
            f"SELECT COUNT(*) FROM {VIEW_NAME}")).scalar()
    if apply and not with_hash:
        raise SystemExit(
            "cleanup --apply refused: no checksums backfilled yet "
            "(run 'backfill-hashes --apply' first)")
    rows = _cleanup_rows(engine, keep_within_days)
    stats: dict[str, Any] = {
        "gate_files": total, "with_checksum": with_hash,
        "eligible": len(rows), "apply": bool(apply),
        "pdf_bytes": 0, "md_bytes": 0,
        "pdf_found": 0, "md_found": 0,
        "deleted_pdf": 0, "deleted_md": 0,
    }
    for row in rows:
        pdf_path = Path(_pdf_path_for(row["download_url"], pdf_dir))
        if pdf_path.exists():
            stats["pdf_found"] += 1
            stats["pdf_bytes"] += pdf_path.stat().st_size
        md_path = _md_path_for(row["download_url"], md_dir)
        if md_path.exists():
            stats["md_found"] += 1
            stats["md_bytes"] += md_path.stat().st_size
    if not apply:
        log.info("cleanup census (dry-run): %s", stats)
        return stats
    for row in rows:
        pdf_path = Path(_pdf_path_for(row["download_url"], pdf_dir))
        if pdf_path.exists():
            pdf_path.unlink()
            stats["deleted_pdf"] += 1
        md_path = _md_path_for(row["download_url"], md_dir)
        if md_path.exists():
            md_path.unlink()
            stats["deleted_md"] += 1
    log.info("cleanup applied: %s", stats)
    return stats


# ----------------------------------------------------------------------
# crawl-decision helper (used by oparlUpdate's PDF branch)
# ----------------------------------------------------------------------


def decide_pdf_download(url: str, index: dict[str, dict],
                        api_modified: str | None = None) -> tuple[str, dict]:
    """Gate decision for one PDF URL (design D4 matrix, checksum-first).

    Returns ``(decision, row)`` with ``decision`` in
    ``{"skip", "download_verify", "download"}`` — ``download_verify``
    means: download is required anyway, hash-compare for drift."""
    row: dict = index.get(url) or {}
    if not row:
        return "download", row  # unknown file → process as new
    cls = row.get("mdate_class")
    # ingest-complete = fully_ingested OR a terminal blob verdict bound to
    # the standing checksum (design D8: mislabelled/empty files never
    # reprocess while the checksum stands)
    fully = bool(row.get("ingest_done"))
    known = bool(row.get("checksum"))
    if cls == "past" and fully:
        # accelerator where the deployment provides timestamps: a payload
        # modified after the stored ingest refines the skip (never gates it)
        api_ts = api_modified or row.get("api_modified")
        ingested = row.get("ingested_at")
        if api_ts and ingested and str(api_ts) > str(ingested):
            return "download", row
        return "skip", row
    if fully and known:
        return "download_verify", row
    return "download", row


def _main_args(argv=None):
    import argparse

    ap = argparse.ArgumentParser(
        description="db-backed ingest gate (checksum, classification, cleanup)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ensure", help="create columns + view (no scanning)")
    b = sub.add_parser("backfill-hashes",
                       help="hash existing download-folder PDFs into File")
    b.add_argument("--apply", action="store_true")
    b.add_argument("--pdf-dir", default=None)
    b.add_argument("--batch", type=int, default=500)
    v = sub.add_parser("verify-past",
                       help="re-hash a bounded sample of skipped past files")
    v.add_argument("--fraction", type=float, default=None)
    v.add_argument("--limit", type=int, default=0)
    c = sub.add_parser("cleanup", help="reclaim download-folder artifacts")
    c.add_argument("--apply", action="store_true")
    c.add_argument("--keep-within-days", type=int, default=0)
    c.add_argument("--pdf-dir", default=None)
    c.add_argument("--md-dir", default=None)
    return ap.parse_args(argv)


def main(argv=None) -> int:  # CLI plumbing
    args = _main_args(argv)
    if args.cmd == "ensure":
        ensure_columns()
        ensure_view()
        print("columns + view ensured")
        return 0
    if args.cmd == "backfill-hashes":
        stats = backfill_hashes(apply=args.apply, pdf_dir=args.pdf_dir,
                                batch=args.batch)
        print(stats)
        return 0
    if args.cmd == "verify-past":
        stats = verify_past(fraction=args.fraction, limit=args.limit)
        print(stats)
        return 0
    if args.cmd == "cleanup":
        stats = run_cleanup(apply=args.apply,
                            keep_within_days=args.keep_within_days,
                            pdf_dir=args.pdf_dir, md_dir=args.md_dir)
        print(stats)
        return 0
    return 1


if __name__ == "__main__":
    import sys

    raise SystemExit(main())
