#!/usr/bin/env python3
"""Deterministic stratified sampler for the pdf-layout type-identification eval.

Pools (the labels under test, non-Anlage classes):
  papertype-based   : Antrag, Beschlussvorlage, Anfrage,
                      Änderungs-/Ergänzungsantrag, Informationsvorlage
  name-marker-based : Niederschrift, Protokoll (papertype-NULL files, guarded),
                      Beschluss (standalone-word 'Beschluss' decision records)

Rules (riski-oparl skill): deterministic md5(oparlKey) pick order, per-class
quota fill gated on disk existence of ko_pdf, name-family caps, manifest +
pool_counts, duplicate-key assertion verified before reporting.

Usage: python3 pick.py --out-dir DIR [--total N] [--quota CLASS=N ...]
DB credentials come from src/private.py and are never printed.
"""
import argparse
import csv
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path("/home/agent/projects/riski")
sys.path.insert(0, str(ROOT))
from src import private  # noqa: E402

KO_PDF = Path("/mnt_ai/data/odd26/ris/ko_pdf")

PAPERTYPE_LABELS = [
    "Antrag", "Beschlussvorlage", "Anfrage",
    "Änderungs-/Ergänzungsantrag", "Informationsvorlage",
]

# Anlage-word exclusion: standalone 'Anlage'/'Anlagen' plus digit-suffixed forms;
# glued compounds (Anlagenverzeichnis) are not matched on purpose.
ANLAGE_RE = r"anlagen?[0-9]*\y"

NO_PT = (
    'NOT EXISTS (SELECT 1 FROM "File__paper__Paper" lx JOIN "Paper" px '
    'ON px."sid" = lx."tgtSid" WHERE lx."srcSid" = f."sid" '
    "AND px.papertype IN ('Antrag','Beschlussvorlage','Anfrage',"
    "'Informationsvorlage','Änderungs-/Ergänzungsantrag'))"
)

PDF_GATE = (r"(f.mimetype IS NULL OR f.mimetype = 'application/pdf' "
            r"OR f.filename ~* '\.pdf$')")

POOLS: dict[str, str] = {}
for _pt in PAPERTYPE_LABELS:
    POOLS[_pt] = rf"""
        SELECT f."oparlKey" k, f."name", f."filename", p."papertype", f."date" fdate
        FROM "File" f
        JOIN "File__paper__Paper" l ON l."srcSid" = f."sid"
        JOIN "Paper" p ON p."sid" = l."tgtSid"
        WHERE p."papertype" = %PT%
          AND f."deleted" IS NOT TRUE
          AND f."oparlKey" ~ '^[0-9]+$'
          AND {PDF_GATE}
    """

POOLS["Niederschrift"] = rf"""
    SELECT f."oparlKey" k, f."name", f."filename", p."papertype", f."date" fdate
    FROM "File" f
    LEFT JOIN "File__paper__Paper" l ON l."srcSid" = f."sid"
    LEFT JOIN "Paper" p ON p."sid" = l."tgtSid"
    WHERE f."name" ~* 'niederschrift\y'
      AND f."name" !~* '{ANLAGE_RE}'
      AND {NO_PT}
      AND f."deleted" IS NOT TRUE
      AND f."oparlKey" ~ '^[0-9]+$'
      AND {PDF_GATE}
"""

POOLS["Protokoll"] = rf"""
    SELECT f."oparlKey" k, f."name", f."filename", p."papertype", f."date" fdate
    FROM "File" f
    LEFT JOIN "File__paper__Paper" l ON l."srcSid" = f."sid"
    LEFT JOIN "Paper" p ON p."sid" = l."tgtSid"
    WHERE f."name" ~* 'protokoll\y'
      AND f."name" !~* 'niederschrift\y'
      AND f."name" !~* '{ANLAGE_RE}'
      AND {NO_PT}
      AND f."deleted" IS NOT TRUE
      AND f."oparlKey" ~ '^[0-9]+$'
      AND {PDF_GATE}
"""

# Standalone decision-word forms (corpus spells the stem in plain 'ss'
# ASCII only — see riski-oparl skill): 'beschluss[se]?\y' matches the word
# forms AND glued compounds ('Satzbeschluss'); exclude negations, protocol
# overlaps; motion-papertype links excluded via NO_PT.
POOLS["Beschluss"] = rf"""
    SELECT f."oparlKey" k, f."name", f."filename", p."papertype", f."date" fdate
    FROM "File" f
    LEFT JOIN "File__paper__Paper" l ON l."srcSid" = f."sid"
    LEFT JOIN "Paper" p ON p."sid" = l."tgtSid"
    WHERE (f."name" ~* 'beschluss[se]?\y'
           OR f."name" ~* 'beschluss\y')
      AND f."name" !~* '{ANLAGE_RE}'
      AND f."name" !~* 'ohne[[:space:]]+beschluss[se]?\y'
      AND f."name" !~* 'niederschrift\y'
      AND f."name" !~* 'protokoll\y'
      AND {NO_PT}
      AND f."deleted" IS NOT TRUE
      AND f."oparlKey" ~ '^[0-9]+$'
      AND {PDF_GATE}
"""

POOLS["BeschlussLink"] = rf"""
    SELECT f."oparlKey" k, f."name", f."filename", 'Entscheidung-chain' papertype, f."date" fdate
    FROM "File" f
    JOIN "AgendaItem__auxiliaryFile__File" lf ON lf."tgtSid" = f."sid"
    JOIN "AgendaItem" ai ON ai."sid" = lf."srcSid"
    JOIN "Consultation" c ON c."sid" = ai."consultationSid"
    WHERE c."role" = 'Entscheidung'
      AND ai."result" IS NOT NULL
      AND ai."result" ~* 'beschlossen|zugestimmt|abgelehnt|einverstanden|genehmigt|gew.hlt'
      AND f."name" !~* '{ANLAGE_RE}'
      AND f."name" !~* '^\s*test\y|blanko'
      AND f."name" !~* '^\d{{4}}-\d{{2}}-\d{{2}}$'
      AND f."name" !~* '(^|top[[:space:]]+[0-9.]*[[:space:]]*[:=]?[[:space:]]*)(antrag|anfrage|stellungnahme)\y'
      AND f."deleted" IS NOT TRUE
      AND f."oparlKey" ~ '^[0-9]+$'
      AND {PDF_GATE}
"""

DEFAULT_QUOTA = {
    "Antrag": 18,
    "Beschlussvorlage": 18,
    "Anfrage": 8,
    "Änderungs-/Ergänzungsantrag": 8,
    "Informationsvorlage": 10,
    "Niederschrift": 15,
    "Protokoll": 15,
    "Beschluss": 12,
}
NAME_FAMILY_CAP = 4  # max items sharing the same normalized name per class


def psql_rows(sql: str) -> list[tuple]:
    env = dict(os.environ)
    env["PGPASSWORD"] = private.DB_PWD
    env["PGCLIENTENCODING"] = "UTF8"
    cmd = [
        "psql", "-h", private.DB_HOST or "localhost", "-U", private.DB_USER,
        "-d", private.DB_NAME, "-AtF", "\t", "-v", "ON_ERROR_STOP=1",
    ]
    res = subprocess.run(cmd, input=sql, capture_output=True, text=True, env=env, check=True)
    rows = []
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        parts += [None] * (5 - len(parts))
        rows.append(tuple(parts))
    return rows


def pdf_path(key: str) -> Path:
    return KO_PDF / f"{int(key):08d}.pdf"


def name_family(name: str) -> str:
    """Lowercased name stripped of leading date/'TOP n'/number prefixes."""
    fam = (name or "").lower()
    while True:
        new = re.sub(r"^\d{4}-\d{2}-\d{2}[_ ]", "", fam)
        new = re.sub(r"^top[ _]?[0-9]+(\.[0-9]+)?[:_\-.]?", "", new)
        new = re.sub(r"^\d+\.", "", new).lstrip(" _:.-")
        if new == fam:
            break
        fam = new
    return fam[:80]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--total", type=int, default=None,
                    help="scale quotas proportionally to this total")
    ap.add_argument("--quota", action="append", default=[],
                    help="CLASS=N quota overrides")
    ap.add_argument("--salt", default="",
                    help="string prepended to oparlKey for deterministic "
                         "md5 ordering (use a different salt per round)")
    ap.add_argument("--exclude-keys", default=None,
                    help="CSV with an oparlKey column to EXCLUDE from "
                         "picking (round-1 manifest)")
    args = ap.parse_args()

    out_dir = Path(args.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    quotas = dict(DEFAULT_QUOTA)
    for q in args.quota:
        cls, n = q.split("=", 1)
        quotas[cls.strip()] = int(n)
    if args.total:
        base = sum(quotas.values())
        quotas = {c: max(1, round(n * args.total / base)) for c, n in quotas.items()}

    excluded: set[str] = set()
    if args.exclude_keys:
        with open(args.exclude_keys, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("oparlKey"):
                    excluded.add(row["oparlKey"])
        print(f"excluded (previous rounds): {len(excluded)} keys")

    manifest_rows = []
    pool_stats = {}
    taken_keys: set[str] = set()
    for cls, sql in POOLS.items():
        sql_ = sql.replace("%PT%", "'" + cls + "'")
        if args.salt:
            salt_sql = args.salt.replace("'", "''")
            sql_ += f"\n ORDER BY md5('{salt_sql}' || f.\"oparlKey\")"
        try:
            cand = psql_rows(sql_)
        except subprocess.CalledProcessError as exc:
            err = exc.stderr or ""
            print(f"[{cls}] SQL ERROR:\n{err[:500]}")
            raise
        pool_stats[cls] = len(cand)
        picked, families = [], Counter()
        skipped_no_pdf = 0
        for k, name, filename, papertype, fdate in cand:
            if len(picked) >= quotas[cls]:
                break
            if k is None or not (k or "").isdigit() or k in taken_keys:
                continue
            if k in excluded:
                continue
            pdf = pdf_path(k)
            if not pdf.is_file() or pdf.stat().st_size == 0:
                skipped_no_pdf += 1
                continue
            fam = name_family(name)
            if families[fam] >= NAME_FAMILY_CAP:
                continue
            families[fam] += 1
            taken_keys.add(k)
            picked.append({
                "class": cls,
                "oparlKey": k,
                "pdf_name": pdf.name,
                "name": name or "",
                "filename": filename or "",
                "papertype": papertype or "",
                "file_date": fdate or "",
                "identification": ("papertype=" + (papertype or "?"))
                                  if cls in PAPERTYPE_LABELS else "name-marker",
                "pdf_bytes": pdf.stat().st_size,
                "name_family": fam,
            })
        manifest_rows.extend(picked)
        mb = sum(r["pdf_bytes"] for r in picked) / 1e6
        print(f"[{cls}] pool={len(cand)} quota={quotas[cls]} picked={len(picked)} "
              f"no_pdf_skipped={skipped_no_pdf} families={len(families)} {mb:.1f} MB")

    dupes = Counter(r["oparlKey"] for r in manifest_rows)
    assert all(v == 1 for v in dupes.values()), f"duplicate oparlKeys: {dupes}"
    total_bytes = sum(r["pdf_bytes"] for r in manifest_rows)

    with (out_dir / "manifest.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[
            "class", "oparlKey", "pdf_name", "name", "filename", "papertype",
            "file_date", "identification", "pdf_bytes", "name_family"])
        w.writeheader()
        w.writerows(manifest_rows)

    with (out_dir / "pool_counts.tsv").open("w", encoding="utf-8") as fh:
        fh.write("class\tpool_rows\tquota\tpicked\tselected_pdf_mb\n")
        for cls, n in pool_stats.items():
            mb = sum(r["pdf_bytes"] for r in manifest_rows
                     if r["class"] == cls) / 1e6
            fh.write(f"{cls}\t{n}\t{quotas[cls]}\t"
                     f"{sum(1 for r in manifest_rows if r['class'] == cls)}\t{mb:.1f}\n")

    print(f"\ntotal picked: {len(manifest_rows)} files, {total_bytes / 1e6:.1f} MB "
          f"(unique oparlKeys: {len(dupes)})")
    print(f"manifest: {out_dir / 'manifest.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
