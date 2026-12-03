#!/usr/bin/env python3
"""Manual inspection grep over the kg JSONB payload columns.

Searches ``kg_groundings.facts_json`` and/or ``kg_statements.fields_json``
for rows whose serialized JSON payload contains the given term(s)
(case-insensitive substring, ``<payload>::text ILIKE '%term%'``). Terms
match anywhere in the payload — keys and values alike — and multiple
terms are AND-combined. The tool connects via the readonly database
role and issues SELECT statements only; it never writes.

Usage::

    .venv/bin/python scripts/kgJsonbSearch.py nemotron          # both tables
    .venv/bin/python scripts/kgJsonbSearch.py --table statements Saarbrücken
    .venv/bin/python scripts/kgJsonbSearch.py --count foo        # totals only
    .venv/bin/python scripts/kgJsonbSearch.py --raw foo | jq .   # JSON Lines
    .venv/bin/python scripts/kgJsonbSearch.py --limit 10 a b     # terms ANDed

In raw mode summary lines go to stderr so stdout stays pipeable.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text  # noqa: E402

from src.db import get_engine  # noqa: E402

_TABLES: dict[str, dict[str, Any]] = {
    "groundings": {
        "table": "kg_groundings",
        "payload": "facts_json",
        "identity": ["pair_id", "file_sid", "updated_at"],
        "order": "pair_id",
    },
    "statements": {
        "table": "kg_statements",
        "payload": "fields_json",
        "identity": ["id", "pair_id", "stage", "doc_sid", "updated_at"],
        "order": "id",
    },
}

DEFAULT_LIMIT = 50


def escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_pattern(term: str) -> str:
    return f"%{escape_like(term)}%"


def build_predicate(table_key: str, terms: list[str]) -> str:
    col = _TABLES[table_key]["payload"]
    return " AND ".join(
        f"{col}::text ILIKE :t{i} ESCAPE '\\'" for i in range(len(terms))
    )


def render_header(table_key: str, row: Mapping[str, Any]) -> str:
    table = _TABLES[table_key]["table"]
    parts = [f"{key}={row[key]}" for key in _TABLES[table_key]["identity"]]
    return "--- " + table + " " + " ".join(parts) + " ---"


def render_block(table_key: str, row: Mapping[str, Any]) -> str:
    payload = row[_TABLES[table_key]["payload"]]
    body = json.dumps(payload, indent=2, ensure_ascii=False, default=str)
    return render_header(table_key, row) + "\n" + body


def render_raw(table_key: str, row: Mapping[str, Any]) -> dict[str, Any]:
    table = _TABLES[table_key]["table"]
    payload_col = _TABLES[table_key]["payload"]
    out: dict[str, Any] = {"table": table}
    for key in _TABLES[table_key]["identity"]:
        out[key] = row[key]
    out["payload"] = row[payload_col]
    return out


def fmt_summary(
    table_key: str, matched: int, scanned: int, truncated: bool = False,
    limit: int | None = None,
) -> str:
    table = _TABLES[table_key]["table"]
    shown = f">= {matched} matches (display capped at {limit})" if truncated \
        else f"{matched} matches"
    return f"{table}: {shown} / scanned {scanned} rows"


def _count_sql(table_key: str, terms: list[str]) -> str:
    table = _TABLES[table_key]["table"]
    pred = build_predicate(table_key, terms)
    return (f"SELECT COUNT(*) AS scanned, "
            f"COUNT(*) FILTER (WHERE {pred}) AS matched FROM {table}")


def _search_sql(
    table_key: str, terms: list[str], limit: int,
) -> str:
    spec = _TABLES[table_key]
    pred = build_predicate(table_key, terms)
    cols = ", ".join(list(spec["identity"]) + [spec["payload"]])
    return (f"SELECT {cols} FROM {spec['table']} WHERE {pred} "
            f"ORDER BY {spec['order']} LIMIT {limit + 1}")


def _params(terms: list[str]) -> dict[str, str]:
    return {f"t{i}": build_pattern(t) for i, t in enumerate(terms)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="grep-like search over kg_groundings.facts_json and "
                    "kg_statements.fields_json (read-only, JSONB via text "
                    "cast)",
    )
    parser.add_argument("terms", nargs="+", metavar="TERM",
                        help="substring(s) to find, AND-combined; matches "
                             "keys and values alike")
    parser.add_argument("--table", default="all",
                        choices=["all", "groundings", "statements"],
                        help="restrict the search to one table (default: "
                             "both)")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help="max rows displayed per table "
                             "(default: %(default)s)")
    parser.add_argument("--count", action="store_true",
                        help="print only exact match totals, no rows")
    parser.add_argument("--raw", action="store_true",
                        help="one JSON object per match on stdout "
                             "(summaries to stderr)")
    args = parser.parse_args(argv)

    if args.limit < 1:
        parser.error("--limit must be >= 1")

    table_keys = list(_TABLES) if args.table == "all" else [args.table]
    params = _params(args.terms)
    out = sys.stdout
    err = sys.stderr if args.raw else sys.stdout

    with get_engine(readonly=True).connect() as conn:
        for table_key in table_keys:
            scanned, matched = conn.execute(
                text(_count_sql(table_key, args.terms)), params
            ).mappings().first().values()
            if args.count:
                print(fmt_summary(table_key, matched, scanned), file=out)
                continue
            rows = conn.execute(
                text(_search_sql(table_key, args.terms, args.limit)), params
            ).mappings().all()
            truncated = len(rows) > args.limit
            shown = rows[:args.limit] if truncated else rows
            for row in shown:
                if args.raw:
                    line = json.dumps(render_raw(table_key, row),
                                      ensure_ascii=False, default=str)
                    print(line, file=out)
                else:
                    print(render_block(table_key, row), file=out)
            print(fmt_summary(table_key, len(rows), scanned, truncated,
                              args.limit), file=err)
            matched = len(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
