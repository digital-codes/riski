"""Unit tests: provenance stamping + grounding backfill (nemotron-import).

The grounding-backfill fixtures exercise the retired SQLite store
class — changing kg-store-postgres-cutover keeps these semantics for
the legacy backfill while the pg store additionally materializes
``kg_groundings`` (covered in test_unit_kg_store.py)."""

import json
import sqlite3
from unittest import mock

import pytest

from src.kg.kgStatements import (
    grounding_backfill,
    grounding_facts_from_stages,
)
from src.kg.kgStore import SqliteStore


# ----------------------------------------------------------------------
# provenance (task 2.2)
# ----------------------------------------------------------------------

def test_provenance_carries_model_and_provider():
    facts = grounding_facts_from_stages(
        {"topic": "A"}, {"response_type": "zugestimmt"},
        confidence=0.8, model="nvidia/NVIDIA-Nemotron-3-Super-120B-A12B",
        provider="deepinfra",
    )
    p = facts["provenance"]
    assert p["model"] == "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"
    assert p["provider"] == "deepinfra"
    assert p["stage"] == "kg-statements"
    assert p["method"] == "kg-grounding-fold-v1"
    assert p["confidence"] == 0.8
    assert "updated_at" in p


def test_provenance_without_model_keeps_old_shape():
    facts = grounding_facts_from_stages(
        {"topic": "A"}, None, confidence=0.0)
    assert "model" not in facts["provenance"]
    assert "provider" not in facts["provenance"]
    assert set(facts["provenance"]) == {
        "stage", "method", "confidence", "updated_at"}


# ----------------------------------------------------------------------
# extraction_meta (task 2.1): sanitizer merges meta-owned fields
# ----------------------------------------------------------------------

def test_sanitizer_carries_extraction_meta(tmp_path):
    from src.kg.kgStatements import StatementExtractor

    remote = mock.Mock(**{"endpoint_name": "deepinfra"})
    extr = StatementExtractor(remote, "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B")
    out = {
        "topic": "B", "requested_action": "x", "source_refs": ["1"],
        "bogus_field": "drop me",
    }
    clean = extr.sanitize(
        "request", out,
        {"meeting_date": "2026-01-01",
         "extraction_meta": {"model": "m", "endpoint": "deepinfra"}},
    )
    assert "bogus_field" not in clean
    assert clean["extraction_meta"] == {"model": "m", "endpoint": "deepinfra"}
    # meta-owned fields survive into the stored dict
    assert clean["meeting_date"] == "2026-01-01"


# ----------------------------------------------------------------------
# grounding backfill (task 3.1)
# ----------------------------------------------------------------------

@pytest.fixture()
def store(tmp_path):
    """Fixture staging store: pair A with stmts (no grounding), pair B with
    grounding row already there, pair C statement-free."""
    s = SqliteStore(str(tmp_path / "fixture.sqlite"))
    for pair, status in (("A|2026|1", "identified"), ("B|2026|1", "statements")):
        s.upsert_pair(pair_key=pair, paper_key=pair, meeting_key="2026")
        s.set_pair_status(pair, status)
    s.upsert_statement("A|2026|1", "request", None, json.dumps(
        {"topic": "A-topic", "requested_action": "Bau",
         "extraction_meta": {"model": "gpt-oss:20b-cloud", "endpoint": "decision"}},
        ensure_ascii=False))
    s.upsert_statement("A|2026|1", "response", None, json.dumps(
        {"response_type": "zugestimmt", "outcome_db": "zugestimmt"},
        ensure_ascii=False))
    s.upsert_statement("B|2026|1", "request", None, json.dumps(
        {"topic": "B-topic"}, ensure_ascii=False))
    s.upsert_statement("B|2026|1", "grounding", None,
                       json.dumps({"topic": "B-topic", "provenance": {}}))
    s.commit()
    yield s
    s.close()


def test_backfill_emits_for_statement_pairs_without_grounding(store):
    stats = grounding_backfill(store)
    assert stats["pairs"] == 1  # only pair A
    assert stats["emitted"] == 1
    row = store.conn.execute(
        "SELECT fields_json FROM statements WHERE pair_key='A|2026|1' "
        "AND stage='grounding'").fetchone()
    facts = json.loads(row[0])
    assert facts["topic"] == "A-topic"
    # provenance: model + endpoint from the statement's extraction_meta
    assert facts["provenance"]["model"] == "gpt-oss:20b-cloud"
    assert facts["provenance"]["provider"] == "decision"


def test_backfill_never_overwrites_existing_grounding(store):
    facts_b_before = store.conn.execute(
        "SELECT fields_json FROM statements WHERE pair_key='B|2026|1' "
        "AND stage='grounding'").fetchone()[0]
    stats = grounding_backfill(store)
    stats2 = grounding_backfill(store)  # idempotent: second run is a no-op
    assert stats["emitted"] == 1 and stats2["pairs"] == 0
    facts_b_after = store.conn.execute(
        "SELECT fields_json FROM statements WHERE pair_key='B|2026|1' "
        "AND stage='grounding'").fetchone()[0]
    assert facts_b_before == facts_b_after


def test_backfill_falls_back_to_backfill_marker_without_meta(store):
    store.conn.execute(
        "DELETE FROM statements WHERE pair_key='A|2026|1' AND stage='response'")
    store.conn.execute(
        """UPDATE statements SET fields_json = ?
           WHERE pair_key='A|2026|1' AND stage='request'""",
        (json.dumps({"topic": "A-topic", "requested_action": "Bau"}),))
    grounding_backfill(store)
    row = store.conn.execute(
        "SELECT fields_json FROM statements WHERE pair_key='A|2026|1' "
        "AND stage='grounding'").fetchone()
    assert json.loads(row[0])["provenance"]["model"] == "backfill"
    assert json.loads(row[0])["provenance"]["provider"] == "backfill"


def test_pair_confidence_row_safe():
    import sqlite3

    from src.kg.kgStatements import _pair_confidence

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT 0.7 AS confidence, 'x' AS other").fetchone()
    assert _pair_confidence(r) == 0.7
    none_row = conn.execute("SELECT NULL AS confidence").fetchone()
    assert _pair_confidence(none_row) == 0.0
    assert _pair_confidence({}) == 0.0
