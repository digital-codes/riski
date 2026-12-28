"""Audit person-name exposure outside the privacy boundary.

Scans the stores that feed public/LLM surfaces for occurrences of the
decrypted person display-name vocabulary (exact word-boundary matches,
same lookaround discipline as the mirroring code):

- kg_statements.fields_json  (LLM-extracted statement fields)
- kg_groundings.facts_json   (grounded per-file facts)

The result feeds the residual decisions documented in
``docs/dataprotection.md`` (§ Exposure audit) — re-run at every
data-protection review. The JSON artifact carries the matched name
strings: PII-internal, local-only under tmp/, never git/public. Stdout
prints totals only, so console transcripts stay paste-safe.

Usage::

    PERSON_NAME_PRIVATE_KEY=~/.ris-keys/person_names_private.pem \
        python scripts/audit_pii_surfaces.py [--json-out PATH]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text

from src.db import get_engine
from src.db.rls import MAINTENANCE_ACCESS_LEVEL, person_display_names

DEFAULT_JSON_OUT = REPO_ROOT / "tmp" / "pii_redact" / "audit_kg_fields.json"

SCAN_TABLES = {"kg_statements": "fields_json", "kg_groundings": "facts_json"}

TOKEN_RX = re.compile(r"[A-Za-zÄÖÜäöüß]+")
_LOOKBEHIND = r"(?<![A-Za-zÄÖÜäöüß])"
_LOOKAHEAD = r"(?![A-Za-zÄÖÜäöüß])"


def _hits_in(blob, vocab, tokens_of) -> list[str]:
    s = blob if isinstance(blob, str) else json.dumps(blob, ensure_ascii=False)
    present = set(TOKEN_RX.findall(s))
    return [name for name in vocab
            if tokens_of[name] and tokens_of[name] <= present
            and re.search(_LOOKBEHIND + re.escape(name) + _LOOKAHEAD, s)]


def audit(json_out: Path) -> dict:
    engine = get_engine(access_level=MAINTENANCE_ACCESS_LEVEL)
    with engine.connect() as conn:
        vocab = person_display_names(conn)
    if not vocab:
        raise SystemExit(
            "empty masking vocabulary — is PERSON_NAME_PRIVATE_KEY set?")
    tokens_of = {n: set(TOKEN_RX.findall(n)) for n in vocab}
    result = {}
    with engine.connect() as conn:
        for table, column in SCAN_TABLES.items():
            rows = conn.execute(
                text(f'SELECT "{column}" FROM "{table}"')).fetchall()
            counts: dict[str, int] = {}
            rows_with_hits = 0
            for (blob,) in rows:
                names = _hits_in(blob, vocab, tokens_of)
                if names:
                    rows_with_hits += 1
                    for name in names:
                        counts[name] = counts.get(name, 0) + 1
            result[table] = {"rows": len(rows),
                             "rows_with_hits": rows_with_hits,
                             "hits_by_name": counts}
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(result, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    for table in SCAN_TABLES:
        counts = result[table]["hits_by_name"]
        print(f"[audit] {table}: {result[table]['rows']} rows scanned, "
              f"{result[table]['rows_with_hits']} rows with vocabulary hits "
              f"({sum(counts.values())} matches, {len(counts)} distinct "
              f"names) -> {json_out}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json-out", default=str(DEFAULT_JSON_OUT),
                        help="local-only artifact path (PII-internal)")
    args = parser.parse_args()
    audit(Path(args.json_out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
