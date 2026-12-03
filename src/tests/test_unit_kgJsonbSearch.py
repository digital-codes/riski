"""Unit tests for scripts/kgJsonbSearch.py (change: manual-jsonb-search-script).

Pure-function tests only: SQL/pattern construction, block/raw rendering and
summary formatting. Cases that would touch the database (search execution)
are covered by the live smoke run in the change's task list, not here.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_SCRIPT = (Path(__file__).resolve().parents[2] / "scripts" / "kgJsonbSearch.py")
_spec = importlib.util.spec_from_file_location("kgJsonbSearch", _SCRIPT)
kgJsonbSearch = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(kgJsonbSearch)

pytestmark = pytest.mark.unit


def test_pattern_escapes_like_metacharacters():
    assert kgJsonbSearch.build_pattern("a_b") == "%a\\_b%"
    assert kgJsonbSearch.build_pattern("100%") == "%100\\%%"
    assert kgJsonbSearch.build_pattern("back\\slash") == "%back\\\\slash%"
    assert kgJsonbSearch.build_pattern("plain") == "%plain%"


def test_predicate_pins_payload_cast_and_terms():
    ground = kgJsonbSearch.build_predicate("groundings", ["foo"])
    assert "kg_groundings" not in ground
    assert "facts_json::text ILIKE :t0 ESCAPE '\\'" in ground
    two = kgJsonbSearch.build_predicate("statements", ["a", "b"])
    assert two.count("fields_json::text ILIKE") == 2
    assert " AND " in two


def test_search_sql_selects_identity_and_payload():
    sql = kgJsonbSearch._search_sql("statements", ["x"], 50)
    for fragment in ("SELECT id, pair_id, stage, doc_sid, updated_at, "
                    "fields_json", "FROM kg_statements", "ORDER BY id",
                    "LIMIT 51"):
        assert fragment in sql
    ground = kgJsonbSearch._search_sql("groundings", ["x"], 10)
    assert "SELECT pair_id, file_sid, updated_at, facts_json" in ground
    assert "LIMIT 11" in ground


def test_count_sql_counts_scanned_and_matched():
    sql = kgJsonbSearch._count_sql("groundings", ["x", "y"])
    assert "COUNT(*) AS scanned" in sql
    assert "COUNT(*) FILTER (WHERE" in sql
    assert "ILIKE :t0" in sql and "ILIKE :t1" in sql


def test_params_bind_all_terms():
    params = kgJsonbSearch._params(["Foo", "Bar_Baz"])
    assert params == {"t0": "%Foo%", "t1": "%Bar\\_Baz%"}


def test_render_block_is_readable():
    row = {"pair_id": 12, "file_sid": 34, "updated_at": "2026-12-01",
           "facts_json": {"method": "nemotron", "note": "Zuschuss könnte"}}
    block = kgJsonbSearch.render_block("groundings", row)
    assert block.startswith("--- kg_groundings pair_id=12 file_sid=34")
    payload = block.split("\n", 1)[1]
    assert json.loads(payload)["note"] == "Zuschuss könnte"


def test_render_raw_is_flat_and_serializable():
    row = {"id": 9, "pair_id": 12, "stage": "grounding", "doc_sid": None,
           "updated_at": "2026-12-01",
           "fields_json": {"confidence": 0.9}}
    raw = kgJsonbSearch.render_raw("statements", row)
    assert raw["table"] == "kg_statements"
    assert raw["stage"] == "grounding"
    assert raw["payload"] == {"confidence": 0.9}
    rendered = json.loads(json.dumps(raw, ensure_ascii=False, default=str))
    assert rendered["payload"] == {"confidence": 0.9}


def test_summary_exact_vs_capped():
    assert kgJsonbSearch.fmt_summary("groundings", 3, 8314) == \
        "kg_groundings: 3 matches / scanned 8314 rows"
    capped = kgJsonbSearch.fmt_summary("statements", 51, 900, True, 50)
    assert capped == ("kg_statements: >= 51 matches (display capped at 50) "
                      "/ scanned 900 rows")


@pytest.mark.parametrize("argv", [[], ["--table", "bogus", "x"], ["--table",
                                    "groundings"]])
def test_argparse_rejects_bad_invocations_before_db_use(argv):
    with pytest.raises(SystemExit) as exc:
        kgJsonbSearch.main(argv)
    assert exc.value.code == 2
