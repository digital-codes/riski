#!/usr/bin/env python3
"""Render first 2 pages of every manifest PDF to PNG + stage hardlink dirs.

Outputs (under the feature dir given by --workdir):
  pages/<oparlKey>_p1.png, <oparlKey>_p2.png   (150 dpi, pdftoppm)
  pages_manifest.csv                            (key, class, page, path, bytes)
  hidrive_stage/pdf/<class>/<pdf_name>          hard links to ko_pdf sources
"""
import argparse
import csv
import os
import subprocess
import sys
from pathlib import Path

MANIFEST_FIELDS = ["class", "oparlKey", "pdf_name", "name", "filename",
                   "papertype", "file_date", "identification", "pdf_bytes",
                   "name_family"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    args = ap.parse_args()
    work = Path(args.workdir).expanduser()
    pages_dir = work / "pages"
    stage_dir = work / "hidrive_stage" / "pdf"
    pages_dir.mkdir(parents=True, exist_ok=True)

    with (work / "manifest.csv").open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert rows, "empty manifest"
    print(f"manifest rows: {len(rows)}")

    out_rows, failures = [], []
    for r in rows:
        key = r["oparlKey"]
        prefix = pages_dir / f"{key}"
        for stale in pages_dir.glob(f"{key}-*.png"):
            stale.unlink()
        if not (pages_dir / f"{key}_p1.png").is_file():
            res = subprocess.run(
                ["pdftoppm", "-f", "1", "-l", "2", "-r", "150", "-png",
                 str(Path("/mnt_ai/data/odd26/ris/ko_pdf") / r["pdf_name"]),
                 str(prefix)],
                capture_output=True, text=True)
            if res.returncode != 0:
                failures.append((key, res.stderr.strip()[:200]))
                continue
        # pdftoppm names: <prefix>-1.png / <prefix>-2.png
        page_pngs = sorted(pages_dir.glob(f"{key}-*.png"))
        if not page_pngs:
            failures.append((key, "no pages produced"))
            continue
        for idx, png in enumerate(page_pngs, start=1):
            canonical = pages_dir / f"{key}_p{idx}.png"
            if png != canonical:
                png.rename(canonical)
            out_rows.append({"oparlKey": key, "class": r["class"],
                             "page": idx, "png": str(canonical),
                             "bytes": canonical.stat().st_size})
        # stage hardlink for upload
        link = stage_dir / r["class"] / r["pdf_name"]
        link.parent.mkdir(parents=True, exist_ok=True)
        src = Path("/mnt_ai/data/odd26/ris/ko_pdf") / r["pdf_name"]
        if not link.exists():
            os_link(src, link)

    with (work / "pages_manifest.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["oparlKey", "class", "page", "png", "bytes"])
        w.writeheader()
        w.writerows(out_rows)

    png_bytes = sum(r["bytes"] for r in out_rows)
    n_docs = len({r["oparlKey"] for r in out_rows})
    p1_only = sum(1 for k in {r["oparlKey"] for r in out_rows}
                  if not any(r["oparlKey"] == k and r["page"] == 2 for r in out_rows))
    print(f"rendered: {n_docs} docs -> {len(out_rows)} PNGs "
          f"({png_bytes / 1e6:.1f} MB), single-page docs: {p1_only}")
    print(f"failures: {len(failures)}")
    for key, err in failures[:10]:
        print(f"  {key}: {err}")
    staged = sum(1 for _ in stage_dir.rglob("*.pdf"))
    print(f"staged pdfs: {staged}")
    return 1 if failures else 0


def os_link(src: Path, dst: Path) -> None:
    if dst.exists() and dst.stat().st_size == src.stat().st_size:
        return
    if dst.exists():
        dst.unlink()
    os.link(src, dst)


if __name__ == "__main__":
    sys.exit(main())
