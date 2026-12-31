"""pgOcr — OCR missing PDFs into markdown files.

For every PDF in the PDF folder without a corresponding markdown file in
the markdown folder, runs Mistral OCR via the shared ``src.remote.ocr``
helper (endpoint/keys configurable in ``private.py``: ``OCR_URL``,
``OCR_KEY``, ``OCR_MDL``) and writes the concatenated page markdown as
``<stem>.md`` next to the other extracted documents.

Resumable: existing markdown files are skipped, failures are logged and
do not abort the run.
"""

# Dual-mode import support: allow running this file directly as a script
# (``python src/<name>.py``) as well as importing it as ``src.<name>``.
try:
    import _bootstrap  # noqa: F401  (script mode: puts repo root on sys.path)
except ImportError:
    pass

import argparse
from pathlib import Path

from src import remote

# Marker appended to the markdown when OCR was truncated to the first pages.
_TRUNCATION_NOTE = "\n\n<!-- OCR truncated to the first {max_pages} pages of {total} -->"
_TRUNCATION_NOTE_NO_TOTAL = "\n\n<!-- OCR truncated to the first {max_pages} pages -->"

# Page cap for OCR when the document page count is unknown (no pypdf):
# the range is sent unconditionally; the API returns fewer pages for
# shorter documents and a failed call falls back to unlimited OCR.
DEFAULT_MAX_PAGES = 12


def pdf_page_count(pdf_path: Path) -> int | None:
    """Number of pages in *pdf_path*, or None when it cannot be determined."""
    try:
        from pypdf import PdfReader
        with pdf_path.open("rb") as f:
            return len(PdfReader(f).pages)
    except Exception:  # noqa: BLE001 - malformed PDF: fall back to unlimited OCR
        return None


def ocr_pdf_to_markdown(pdf_path: Path, max_pages: int | None = DEFAULT_MAX_PAGES) -> str:
    """OCR *pdf_path* and return the joined page markdown.

    With *max_pages*, documents are OCR'd only up to that page and a
    truncation marker is appended. The page count (pypdf, optional) is
    used when available to skip the range for shorter documents and to
    render the document total in the marker; without it the range is sent
    unconditionally, and a rejected range falls back to unlimited OCR.
    """
    pages = None
    note = ""
    if max_pages is not None:
        total = pdf_page_count(pdf_path)
        if total is None:
            pages = f"0-{max_pages - 1}"
            note = _TRUNCATION_NOTE_NO_TOTAL.format(max_pages=max_pages)
        elif total > max_pages:
            pages = f"0-{max_pages - 1}"
            note = _TRUNCATION_NOTE.format(max_pages=max_pages, total=total)
    try:
        result = remote.ocr(str(pdf_path), pages=pages)
    except Exception:
        if pages is None:
            raise
        # range rejected (e.g. shorter document): retry unlimited
        result = remote.ocr(str(pdf_path))
        note = ""
    pages_md = result.get("pages", [])
    content = "\n\n".join(p.get("markdown", "") for p in pages_md).strip()
    return content + note if content else ""


def find_missing_window(window_pdfs: list[Path | str],
                        md_dir: Path) -> list[Path]:
    """Window-mode OCR candidacy (change: windowed-oparl-import
    follow-up, 2026-12-31): OCR only the PDFs written by THIS crawl —
    the shared cache is never enumerated (the 106k-file listing on the
    deployment share previously hung the phase for the full
    PHASE_TIMEOUT). Substitutes directly the same md-missingness /
    gate-aware filters, but over an explicit file list."""
    md_dir = Path(md_dir)
    return find_missing_files(
        [Path(str(p)) for p in window_pdfs], md_dir)


def find_missing_files(files: list[Path], md_dir: Path) -> list[Path]:
    """Gate-aware filter over an EXPLICIT file list (no directory scan):
    drops PDFs whose `<stem>.md` exists, then applies the gate skip set.
    Legacy semantics for filesystem-derived candidates, window
    semantics for the sync-capture list."""
    md_dir = Path(md_dir)
    candidates = [p for p in files if not (md_dir / (p.stem + ".md")).is_file()]
    if not candidates:
        return []
    try:
        from src.update.pgIngestGate import gate_enabled
        if not gate_enabled():
            return candidates
    except Exception:  # noqa: BLE001 — import issues keep folder behavior
        return candidates
    try:
        from src.update.pgIngestGate import load_gate_index
        index = load_gate_index()
    except Exception:  # noqa: BLE001 — single-digit-seconds readonly query
        return candidates
    skip_urls = {
        row["download_url"] for row in index.values()
        if row.get("mdate_class") == "past"
        and row.get("ingest_done")
        and row.get("download_url")
    }
    from src.update.oparlUpdate import sanitize_filename  # noqa: F401

    path_by_url = {
        Path(row["download_url"]).name: row["download_url"]
        for row in index.values() if row.get("download_url")
    }
    keep: list[Path] = []
    for p in candidates:
        url = path_by_url.get(p.name)
        if url and url in skip_urls:
            continue
        keep.append(p)
    return sorted(keep)


def find_missing(pdf_dir: Path, md_dir: Path) -> list[Path]:
    """PDFs in *pdf_dir* that have no ``<stem>.md`` in *md_dir*.

    Gate-aware (change: db-ingest-gate): past-classified, fully ingested
    files are never OCR candidates even when their ``.md`` cache was
    cleaned — the folder is a cache, not the ingest record; a straggler
    (not fully ingested) stays a candidate. Legacy mode reverts to the
    pure folder check. Gate failure degrades to the folder behavior."""
    candidates = [
        p for p in pdf_dir.glob("*.pdf")
        if not (md_dir / (p.stem + ".md")).is_file()
    ]
    try:
        from src.update.pgIngestGate import gate_enabled
        from src.db import get_engine

        if not gate_enabled() or not candidates:
            return candidates
    except Exception:  # noqa: BLE001 — import issues keep legacy behavior
        return candidates
    try:
        from src.update.pgIngestGate import load_gate_index

        index = load_gate_index()
    except Exception:  # noqa: BLE001 — single-digit-seconds readonly query
        return candidates
    mtime = {p.stat().st_mtime: p for p in candidates}
    skip_urls = {
        row["download_url"] for row in index.values()
        if row.get("mdate_class") == "past"
        and row.get("ingest_done")
        and row.get("download_url")
    }
    # resolve pdf paths back to download URLs through the gate index
    from src.update.oparlUpdate import sanitize_filename

    path_by_url = {
        Path(row["download_url"]).name: row["download_url"]
        for row in index.values() if row.get("download_url")
    }
    keep: list[Path] = []
    for p in candidates:
        url = path_by_url.get(p.name)
        if url and url in skip_urls:
            continue  # gate says done for this file
        if url is None:
            # folder-only name (pre-gate history): keep as candidate
            keep.append(p)
            continue
        keep.append(p)
    _ = mtime  # noqa: F841 — kept intentionally minimal
    return sorted(keep)


# ------------------------------------------------------------------
# PDF validity check (unified-update-pipeline, OCR poison handling):
# before retrying a failing document, determine whether the PDF itself
# is broken — invalid/empty PDFs are classified as terminal (empty)
# instead of failing every run. pdfinfo is preferred; the `file` command
# is the fallback (it is present where pdfinfo is not, e.g. the Ubuntu
# 22 deployment). A missing tool yields "unknown" — the failure then
# keeps its retry semantics.
# ------------------------------------------------------------------

def pdf_status(pdf_path: Path) -> str:
    """'ok' | 'invalid' | 'unknown' for a PDF file.

    - pdfinfo (preferred): rc != 0 → invalid; "Pages: 0" → invalid.
    - file (fallback): "empty"/"data"/no "PDF document" marker → invalid;
      "with 0 pages" → invalid.
    - neither tool installed → "unknown".
    """
    import shutil
    import subprocess

    pdfinfo = shutil.which("pdfinfo")
    if pdfinfo:
        res = subprocess.run([pdfinfo, str(pdf_path)],
                             capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            return "invalid"
        for line in res.stdout.splitlines():
            if line.startswith("Pages:"):
                return "ok" if line.split(":", 1)[1].strip() not in ("", "0")                     else "invalid"
        return "unknown"

    file_cmd = shutil.which("file")
    if file_cmd:
        res = subprocess.run([file_cmd, "-b", str(pdf_path)],
                             capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            return "unknown"
        out = res.stdout.lower()
        if "empty" in out or "0 pages" in out or "pdf document" not in out:
            return "invalid"
        return "ok"

    return "unknown"


def run(pdf_dir: Path, md_dir: Path, limit: int | None = None,
        dry_run: bool = False, out_dir: Path | None = None,
        max_pages: int | None = 12) -> dict:
    """OCR all PDFs missing from *md_dir*. Markdown is written to
    *out_dir* (defaults to *md_dir*, e.g. when the canonical markdown
    folder is read-only and new files must land elsewhere).
    Returns a stats dict."""
    out_dir = out_dir or md_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    missing = find_missing(pdf_dir, md_dir)
    if limit is not None:
        missing = missing[:limit]
    stats = {"missing": len(missing), "ocr_ok": 0, "ocr_failed": 0, "empty": 0}
    print(f"{stats['missing']} PDFs without markdown in {md_dir}")

    for i, pdf_path in enumerate(missing, 1):
        out_path = out_dir / (pdf_path.stem + ".md")
        if out_path.exists():
            # Already OCR'd in a previous run (e.g. into a separate out_dir).
            stats["missing"] -= 1
            continue
        if dry_run:
            print(f"[dry-run] would OCR {pdf_path.name} -> {out_path.name}")
            continue
        print(f"[{i}/{len(missing)}] OCR {pdf_path.name} ...", flush=True)
        try:
            markdown = ocr_pdf_to_markdown(pdf_path, max_pages=max_pages)
        except Exception as e:  # noqa: BLE001 - keep going on single failures
            print(f"  ERROR {pdf_path.name}: {e}", flush=True)
            stats["ocr_failed"] += 1
            continue
        if not markdown:
            print(f"  EMPTY result for {pdf_path.name}, not written", flush=True)
            stats["empty"] += 1
            continue
        out_path.write_text(markdown, encoding="utf-8")
        stats["ocr_ok"] += 1

    print("Summary:", stats)
    return stats


def main(argv: list[str] | None = None) -> int:
    from src.instanceConfig import section as _paths_section
    default_pdf_dir = _paths_section("paths")["pdf_dir"]
    default_md_dir = _paths_section("paths")["extracted_dir"]
    ap = argparse.ArgumentParser(description="OCR PDFs missing markdown via src.remote.ocr (Mistral)")
    ap.add_argument("--pdf-dir", default=default_pdf_dir)
    ap.add_argument("--md-dir", default=default_md_dir)
    ap.add_argument("--out-dir", default=None,
                    help="Write markdown here instead of --md-dir (read-only canonical dir)")
    ap.add_argument("--limit", type=int, default=None, help="Max PDFs to OCR (testing)")
    ap.add_argument("--max-pages", type=int, default=12,
                    help="OCR only the first N pages of larger documents (0 = no limit)")
    ap.add_argument("--dry-run", action="store_true", help="Only list what would be OCR'd")
    args = ap.parse_args(argv)

    pdf_dir = Path(args.pdf_dir).expanduser().resolve()
    md_dir = Path(args.md_dir).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else None
    if not pdf_dir.is_dir():
        raise SystemExit(f"pdf_dir is not a directory: {pdf_dir}")

    run(pdf_dir, md_dir, limit=args.limit, dry_run=args.dry_run, out_dir=out_dir,
        max_pages=args.max_pages or None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
