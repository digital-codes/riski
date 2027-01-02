"""Export the kg layer (PostgreSQL kg_* tables) to JSON (task 8.1; the
store is the pg layer since change kg-store-postgres-cutover).

One JSON per export unit:
* ``pairs``          — full pair records with documents, tags, authors,
                       request/response statements and cross-check verdicts
* ``tags``           — tag vocabulary + distribution

Usage::

    python -m src.kg.kgExport                         # results/kg_export.json
    python -m src.kg.kgExport --only pairs
"""

from __future__ import annotations

try:  # script-mode import bootstrap
    import _bootstrap  # noqa: F401
except ImportError:
    pass

import argparse
import json
from collections import defaultdict

from src.kg.kgStore import KgStore

DEFAULT_OUT = "results/kg_export.json"


def export(store: KgStore, out_path: str, only: str | None) -> dict:
    data: dict = {}

    if only in (None, "tags"):
        # vocabulary sits with the registry (store.tags()/qualifiers()
        # expose no pg tables anymore); distribution reads the unified
        # assignment store (scheme file-tags, File_* uid scope)
        from src.update import tagAssignments as _TA
        from src.schema import BASE_URI as _BASE_URI

        data["tag_vocabulary"] = [
            {"tag": r["tag"], "description": r["description"]} for r in store.tags()
        ]
        data["qualifier_vocabulary"] = [
            {"tag": r["tag"], "qualifier": r["qualifier"], "description": r["description"]}
            for r in store.qualifiers()
        ]
        rows = store.query(
            "SELECT l.label AS tag, a.confidence FROM "
            + _TA.STORE_TABLE + " a "
            "LEFT JOIN " + _TA.LABELS_TABLE + " l ON l.uri = a.concept_uri "
            "WHERE a.reltype = 'Tag' AND a.scheme_uri = :du "
            "AND a.from_uid LIKE :pfx",
            {"du": f"{_BASE_URI}/file-tags", "pfx": "File_%"})
        acc = defaultdict(list)
        for r in rows:
            acc[r["tag"]].append(r["confidence"])
        data["tag_distribution"] = {
            t: {"n": len(v), "avg_conf": round(sum(v) / len(v), 3)}
            for t, v in acc.items()
        }

    if only in (None, "pairs"):
        pairs = []
        for p in store.query(
            """
            SELECT pair_id, paper_oparl || '|' || meeting_oparl AS pair_key,
                   paper_oparl AS paper_key, meeting_oparl AS meeting_key,
                   session_date::text AS meeting_date, request_type, outcome,
                   outcome_confidence AS confidence,
                   outcome_signal AS signal, pre_stage, status
            FROM kg_pairs ORDER BY paper_oparl, meeting_oparl
            """):
            key = p["pair_key"]
            doc = [
                {
                    "doc_id": d["doc_id"],
                    "filename": d["filename"],
                    "name": d["name"],
                    "role": d["role"],
                }
                for d in store.documents_for_pair(key)
            ]
            stmt = defaultdict(dict)
            for r in store.query(
                "SELECT ks.stage, ks.fields_json FROM kg_statements ks "
                "WHERE ks.pair_id = :pid", {"pid": p["pair_id"]}
            ):
                stmt[r["stage"]] = (r["fields_json"]
                                    if isinstance(r["fields_json"], dict)
                                    else json.loads(r["fields_json"]))
            cc = store.query_one(
                "SELECT verdict, reason FROM kg_crosschecks WHERE pair_id = :pid",
                {"pid": p["pair_id"]})
            pairs.append(
                {
                    "pair_key": key,
                    "paper": p["paper_key"],
                    "meeting": p["meeting_key"],
                    "meeting_date": p["meeting_date"],
                    "request_type": p["request_type"],
                    "outcome": p["outcome"],
                    "confidence": p["confidence"],
                    "signal": p["signal"],
                    "pre_stage": bool(p["pre_stage"]) if p["pre_stage"] is not None else False,
                    "status": p["status"],
                    "documents": doc,
                    "author": stmt.get("author"),
                    "request": stmt.get("request"),
                    "response": stmt.get("response"),
                    "modification_link": stmt.get("link"),
                    # field-level failure flags (kgFlagFailures 2026-11-20):
                    # _flags = {field: mode}, _flagged = {field: {value,
                    # reason, origin}} — suspect values are blanked in the
                    # plain fields and live only here
                    "flags": {
                        "request": stmt.get("request", {}).get("_flags"),
                        "response": stmt.get("response", {}).get("_flags"),
                        "request_flagged": stmt.get("request", {}).get("_flagged"),
                        "response_flagged": stmt.get("response", {}).get("_flagged"),
                    },
                    "crosscheck": {"verdict": cc["verdict"], "reason": cc["reason"]}
                    if cc
                    else None,
                }
            )
        data["pairs"] = pairs
        data["counts"] = {
            "pairs": len(pairs),
            "with_statements": sum(1 for p in pairs if p["request"] or p["response"]),
            "crosscheck_passed": sum(
                1 for p in pairs if p["crosscheck"] and p["crosscheck"]["verdict"] == "passed"
            ),
            "crosscheck_failed": sum(
                1 for p in pairs if p["crosscheck"] and p["crosscheck"]["verdict"] == "failed"
            ),
        }

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1, default=str)
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", default=None,
                        help="deprecated: store is the PostgreSQL kg layer "
                             "(path argument ignored)")
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--only", choices=["pairs", "tags"])
    args = parser.parse_args()

    store = KgStore()  # PostgreSQL kg layer (path argument inert)
    data = export(store, args.out, args.only)
    if "counts" in data:
        print(json.dumps(data["counts"], ensure_ascii=False))
    print(f"export written: {args.out} ({len(str(data))} chars)")
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
