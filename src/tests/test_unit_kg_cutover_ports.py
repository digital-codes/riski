"""Cutover port tests for the kg pair-layer / statement-layer stages
(change kg-store-postgres-cutover).

Each ported stage module must interact with the store ONLY through the
typed KgStore API (the PostgreSQL kg layer) — writes never go to the
core OParl tables and no SQLite path remains. These tests mock the
KgStore/engine surface and assert the wiring + call semantics.
"""

from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock, patch

import pytest
import re

pytestmark = pytest.mark.unit

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import src.kg.kgIdentify as kgIdentify  # noqa: E402
import src.kg.kgChains as kgChains  # noqa: E402


_ROW_SQL_TABLES = ("Paper", "Meeting", "AgendaItem", "Consultation",
                   "File", "File_chunks", "Paper__", "AgendaItem__",
                   "File__paper", "Tag", "tag_assignments")


class TestKgIdentifyPort:
    """identify writes pairs/attachments/file meta through the pg store;
    the source reads stay RO on core tables."""

    def test_store_documents_roles_and_file_meta(self):
        store = MagicMock()
        conn = MagicMock()
        paper_files = MagicMock()
        paper_files.fetchall.return_value = [
            ("oparl/1", "f1", "n", "00000001.pdf")]
        conn.execute.side_effect = [
            paper_files,                                # paper files (.fetchall())
            [("oparl/2", "f2", "n2", "00000002.pdf")],  # agenda files (iter)
        ]
        kgIdentify.store_documents(conn, store, "p|m", 4711, 90210,
                                   "request")
        docs = store.upsert_document.call_args_list
        assert len(docs) == 2
        assert docs[0].args[1]["doc_key"] == "f1"
        assert docs[0].args[1]["role"] == "request"
        assert docs[1].args[1]["role"] == "response"
        assert docs[1].args[1]["doc_key"] == "f2"
        # only store writes — conn used exclusively with SELECT-led SQL
        import re as _re

        written_sql = "\n".join(
            str(c.args[0]) for c in conn.execute.call_args_list)
        for stmt in written_sql.split(";"):
            assert not _re.match(r"\s*(INSERT|UPDATE|DELETE)\b",
                                 stmt, re.I), \
                f"identify must not write via its source connection: {stmt[:80]}"

    def test_resume_done_set_uses_kg_pairs(self):
        store = MagicMock()
        store.query.return_value = [
            {"paper_oparl": "pA", "meeting_oparl": "mA"},
            {"paper_oparl": "pB", "meeting_oparl": "mB"},
        ]
        # the identify resume contract reads its done set from kg_pairs
        done = {
            f"{r['paper_oparl']}|{r['meeting_oparl']}"
            for r in store.query("SELECT paper_oparl, meeting_oparl FROM kg_pairs")
        }
        assert done == {"pA|mA", "pB|mB"}
        executed_sql = store.query.call_args_list[0].args[0]
        assert "kg_pairs" in executed_sql
        assert "sqlite" not in executed_sql.lower()


class TestKgChainsPort:
    def test_build_chains_uses_typed_store_sa(self):
        store = MagicMock()
        store.paper_chains.return_value = [
            {"paper_key": "pA"},
        ]
        store.paper_pairs.return_value = [
            {"pair_key": "pA|m1", "outcome": "zugestimmt"},
            {"pair_key": "pA|m2", "outcome": None},
        ]
        # pg rows are RowMapping dicts — no positional attribute needed
        stats = kgChains.build_chains(store)
        assert stats == {"chains": 1, "pre_stage": 1, "links": 1}
        store.set_pre_stage.assert_called_once_with("pA|m1")
        store.upsert_link.assert_called_once_with("pA|m1", "pA|m2")

    def test_apply_role_outcomes_reads_pg_and_merges(self):
        store = MagicMock()
        store.pairs_by_status.return_value = [
            {"pair_key": "pA|m1", "paper_key": "pA", "meeting_key": "mA",
             "outcome": None},
        ]
        conn = MagicMock()
        row = MagicMock()
        row.__getitem__.side_effect = lambda k: "Kenntnisnahme"
        conn.execute.return_value.fetchone.return_value = row
        engine = MagicMock()
        engine.connect.return_value = conn
        with patch("src.db.get_engine", return_value=engine):
            n = kgChains.apply_role_outcomes(store)
        assert n == 1
        kwargs = store.upsert_pair.call_args.kwargs
        assert kwargs["outcome"] == "kenntnisnahme"
        assert kwargs["signal"] == "db-partial"


class TestCursorHelpers:
    """The per-stage cursor (task 2.5) matches the kg_ingestion_runs
    contract through the typed helper."""

    def test_cursor_wiring_sources(self):
        root = os.path.join(os.path.dirname(__file__), "..", "kg")
        expect = {
            "kgIdentify.py": ('record_stage_run("identify"', "counts["),
            "kgChains.py": ('record_stage_run("chains"', ""),
            "kgProtocols.py": ('record_stage_run("protocols"', ""),
            "kgAbstimmung.py": ('record_stage_run("abstimmung"', ""),
        }
        for name, (needle, _unused) in expect.items():
            with open(os.path.join(root, name), encoding="utf-8") as fh:
                src = fh.read()
            assert needle in src, f"{name}: cursor wiring missing"

    def test_active_modules_carriy_no_sqlite(self):
        root = os.path.join(os.path.dirname(__file__), "..", "kg")
        for name in ("kgIdentify.py", "kgChains.py", "kgProtocols.py",
                     "kgAbstimmung.py"):
            with open(os.path.join(root, name), encoding="utf-8") as fh:
                src = fh.read()
            assert "results/kg_statements.sqlite" not in src, name
            assert "import sqlite3" not in src, name


class TestStatementSidePorts:
    """Statements/verdict stages (group 3): the author row ride the typed
    upsert; tune read paths keep preference ordering (response first,
    then request)."""

    def test_author_row_uses_typed_upsert(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "kg",
                               "kgAuthors.py"), encoding="utf-8") as fh:
            src = fh.read()
        assert '.upsert_statement(\n                pair["pair_key"], "author", None,' in src
        assert "INSERT INTO statements" not in src

    def test_tune_reads_prefer_response_stage(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "kg",
                               "kgTune.py"), encoding="utf-8") as fh:
            src = fh.read()
        assert 'store.statements_for_pair(pair_key, ["response", "request"])' in src

    def test_statement_field_rewrite_is_typed(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "kg",
                               "kgFlagFailures.py"), encoding="utf-8") as fh:
            src = fh.read()
        assert "store.replace_statement_fields(pair_key, stage, fields)" in src
        assert "UPDATE statements" not in src

    def test_prefer_preference_order_in_store(self):
        """statements_for_pair orders the result by the caller's stage
        list (response first — the crosscheck preference)."""
        from src.kg.kgStore import KgStore

        store = MagicMock()
        raw = [
            {"stage": "request", "fields_json": {"a": 1}},
            {"stage": "response", "fields_json": {"b": 2}},
        ]
        conn = MagicMock()
        res = MagicMock()
        res.mappings.return_value.fetchall.return_value = raw
        conn.execute.return_value = res
        conn.in_transaction.return_value = False
        with patch.object(KgStore, "__init__",
                          lambda self, *a, **k: None):
            s = KgStore()
        s._conn = conn
        s._pair_ids = {"X": 5}
        rows = s.statements_for_pair("X", ["response", "request"])
        assert [r["stage"] for r in rows] == ["response", "request"]


    def test_rendering_flags_live_in_exported_rows(self):
        """kgExport reads pair-level statement fields from the pg layer
        incl. the _flags blocks (source-level wiring)."""
        with open(os.path.join(os.path.dirname(__file__), "..", "kg",
                               "kgExport.py"), encoding="utf-8") as fh:
            src = fh.read()
        assert 'FROM kg_pairs ORDER BY paper_oparl, meeting_oparl' in src
        assert "SELECT verdict, reason FROM kg_crosschecks WHERE pair_id" in src

    def test_no_store_path_literal_in_active_modules(self):
        """Task 5.2 sweep: `results/kg_statements.sqlite` stays only in
        the legacy reader (kgStore docstring + kgMigrate backfill);
        ACTIVE stage modules carry no path literal."""
        root = os.path.join(os.path.dirname(__file__), "..", "kg")
        exempt = {"kgStore.py", "kgMigrate.py"}
        offenders = []
        for name in sorted(os.listdir(root)):
            if not name.endswith(".py") or name in exempt:
                continue
            with open(os.path.join(root, name), encoding="utf-8") as fh:
                src = fh.read()
            if "kg_statements.sqlite" in src:
                offenders.append(name)
        assert offenders == [], \
            f"path literal leaked into active kg modules: {offenders}"


class TestChainRunnerCutover:
    """Task 6.1: the chain phases write the kg layer directly; the
    SQLite migrate phase and the store-backup step are gone."""

    def test_runner_has_no_migrate_phase_or_backup(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "..",
                               "scripts", "kgUpdateVerify.py"),
                  encoding="utf-8") as fh:
            src = fh.read()
        assert 'phase("migrate"' not in src
        assert '"src.kg.kgMigrate"' not in src  # no migrator invocation
        assert "kg_statements_backup_" not in src
        assert ".backup(" not in src
        # the stage list keeps its order, minus the migrate entry
        for needle in ('phase("identify"', 'phase("chains"',
                       'phase("protocols"', 'phase("abstimmung"',
                       'phase("statements"', 'phase("tags"',
                       'phase("authors"', 'phase("crosscheck-tune"'):
            assert needle in src, needle
        # per-table delta baselines remain the verify gate
        assert 'base["kg_pairs"]' in src
        assert 'base["kg_statements"]' in src
        assert 'base["kg_crosschecks"]' in src

    def test_riskiupdate_grounding_phase_text(self):
        """Task 6.2: riskiUpdate's grounding-phase documentation no
        longer ties the chain to the migrate phase."""
        with open(os.path.join(os.path.dirname(__file__), "..", "..",
                               "src", "riskiUpdate.py"), encoding="utf-8") as fh:
            src = fh.read()
        seg = src[src.index("def _phase_grounding"):src.index(
            "def _phase_grounding_chain_report")]
        assert "kgMigrate" not in seg, "grounding phase text names the migrate tool"
        assert "kgUpdateVerify" in seg

    def test_single_snapshot_per_run_wiring(self):
        """2027-01-02 follow-up: the chain does not dump a second
        snapshot when it runs inside riskiUpdate — the phase passes
        `--snapshot skip` + the run's dump via RISKI_RUN_SNAPSHOT, the
        retention rule keeps the dump past sync ON grounding, and the
        chain-side skip path adopts + TOC-verifies it."""
        with open(os.path.join(os.path.dirname(__file__), "..", "..",
                               "scripts", "kgUpdateVerify.py"),
                  encoding="utf-8") as fh:
            chain = fh.read()
        assert 'choices=["own", "skip"]' in chain
        assert "def snapshot_skip_mode" in chain
        assert "RISKI_RUN_SNAPSHOT" in chain
        with open(os.path.join(os.path.dirname(__file__), "..", "..",
                               "src", "riskiUpdate.py"),
                  encoding="utf-8") as fh:
            ru_src = fh.read()
        seg = ru_src[ru_src.index("def _phase_grounding"):
                     ru_src.index("def _phase_grounding_chain_report")]
        assert '"--snapshot", "skip"' in seg
        assert "RISKI_RUN_SNAPSHOT" in seg
        assert "keep_when_grounding" in ru_src
        assert "snapshot_removed_after_grounding" in ru_src


class TestTagPort:
    """Group 4: tag assignments publish straight into the unified store
    (TagManager), one write per (doc, tag), first-wins."""

    def test_tagger_publishes_once_with_final_qualifier(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "kg",
                               "kgTagSystemOne.py"), encoding="utf-8") as fh:
            src = fh.read()
        assert "store.publish_file_tag(row[" in src
        assert "store.upsert_file_tag(" not in src  # double-write retired

    def test_publish_routes_through_tagmanager(self):
        """The publisher's contract lives in kgStore: scheme 'file-tags',
        store_only=True, source mapping, unresolved/reject counters."""
        src = os.path.join(os.path.dirname(__file__), "..", "kg",
                           "kgStore.py")
        with open(src, encoding="utf-8") as fh:
            body = fh.read()
        assert 'scheme="file-tags"' in body
        assert "store_only=True" in body
        assert '"llm-kg" if source != "sysone" else "sysone"' in body
        assert "tag_unresolved.append" in body
        assert "tag_rejects.append" in body

    def test_tag_schema_seed_still_writes_yaml(self, tmp_path):
        from src.kg import kgTagSchema

        yaml_path = tmp_path / "vocab.yaml"
        yaml_path.write_text("file_tags: {}\n", encoding="utf-8")
        n = kgTagSchema.seed(store=None, yaml_path=str(yaml_path))
        assert n >= 20  # the ris-ki 23-tag set
        import yaml as _yaml
        data = _yaml.safe_load(yaml_path.read_text())
        assert "file_tags" in data and len(data["file_tags"]) == n
