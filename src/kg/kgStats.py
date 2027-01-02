"""Statistics report over the kg identification stage.

Verifies the plan assumptions from docs/kg_building.md against the
identified pair set (spec: pair statistics):

* documents per pair (request / modification / response counts),
* chunk-count distribution (expected: up to 5 chunks per document),
* number of modification chains (papers of class modification linked to
  originals) — reported as separate request-pair keys.

The store is the PostgreSQL kg layer (kg-store-postgres-cutover).

Usage::

    python -m src.kg.kgStats    # default store
"""

from __future__ import annotations

import argparse
import json

from src.kg.kgStore import KgStore


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", default=None,
                        help="deprecated: store is the PostgreSQL kg layer "
                             "(path argument ignored)")
    args = parser.parse_args()

    store = KgStore()  # PostgreSQL kg layer (path argument inert)

    pairs = store.query_one("SELECT COUNT(*) AS n FROM kg_pairs")["n"]
    docs = store.query(
        "SELECT role, COUNT(*) AS n FROM kg_pair_documents GROUP BY role")
    per_pair = store.query(
        """
        SELECT bucket, COUNT(*) AS n FROM (
            SELECT kd.pair_id AS pk, COUNT(*) AS c,
                   CASE WHEN COUNT(*) <= 5 THEN '<=5' ELSE '>5' END AS bucket
            FROM kg_pair_documents kd
            JOIN kg_file_meta fm ON fm.file_sid = kd.file_sid
            GROUP BY kd.pair_id
        ) q GROUP BY bucket
        """)
    outcome = store.query(
        "SELECT outcome, COUNT(*) AS n FROM kg_pairs GROUP BY outcome "
        "ORDER BY n DESC")
    request_type = store.query(
        "SELECT request_type, COUNT(*) AS n FROM kg_pairs "
        "GROUP BY request_type ORDER BY n DESC")
    chain_keys = store.query_one(
        """
        SELECT COUNT(DISTINCT pair_id) AS n FROM kg_pair_documents
        WHERE role = 'modification'
        """)["n"]

    report = {
        "pairs": pairs,
        "documents_by_role": {r["role"]: r["n"] for r in docs},
        "pairs_by_document_bucket": {r["bucket"]: r["n"] for r in per_pair},
        "pairs_by_outcome": {r["outcome"]: r["n"] for r in outcome},
        "pairs_by_request_type": {r["request_type"]: r["n"] for r in request_type},
        "pairs_with_modifications": chain_keys,
        "chunk_distribution": store.chunk_distribution(),
    }
    print(json.dumps(report, indent=2, sort_keys=False))
    with open("results/kg_identification_stats.json", "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=False)
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
