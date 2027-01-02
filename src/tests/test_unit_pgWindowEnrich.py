"""Unit tests for the windowed enrichment phases (change:
windowed-oparl-import follow-up, 2026-12-31): pgAddSummaries.run stems
filter + embed-missing early skip; wiring guards for protocol classify
--sid-file. No live DB."""

from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit


class TestPgAddSummariesWindow:
    def test_run_signature_has_stems(self):
        """The window parameter exists (early-skip + filtered File scan
        are contract surfaces, see change 2026-12-31)."""
        import inspect

        from src.update import pgAddSummaries as pas

        assert "stems" in inspect.signature(pas.run).parameters

    def test_window_implied_by_scan_filter_source(self):
        """Source-level wiring guard: run() filters the File scan through
        filename.in_(stems) and the embed-missing path SKIPS before the
        md read."""
        import inspect

        from src.update import pgAddSummaries as pas

        src = inspect.getsource(pas.run)
        assert "file_tbl.c.filename.in_(sorted(stems))" in src
        assert "skipped_no_work += 1" in src
        # the skip must precede both prints (read-before-write guard)
        assert src.find("skipped_no_work") < src.find("Reading from file")

    def test_protocol_classify_sid_file_wiring(self):
        """Source-level guard via file read — importing the module pulls
        in pii_person_mask's spaCy bootstrap (not available in the
        system python unit envs)."""
        from pathlib import Path

        src = Path("src/update/pgProtocolClassify.py").read_text(
            encoding="utf-8")
        assert "--sid-file" in src
        assert "sid_file=sid_file" in src
        assert "sid-file empty" in src

    def test_riskiupdate_phase_wiring(self):
        import inspect

        import src.riskiUpdate as ru

        assert "--stems-file=" in inspect.getsource(ru._phase_content)
        assert "--sid-file=" in inspect.getsource(ru._phase_protocols)



class TestCategoriseWindow:
    def test_tags_sid_file_wiring(self):
        """pgCategorise gains --sid-file across the 3 passes; the
        riskiUpdate tags phase passes the window sid file as soon as a
        sync window exists."""
        from pathlib import Path
        src = Path("src/update/pgCategorise.py").read_text(encoding="utf-8")
        assert "--sid-file" in src
        assert "sid_file" in src
        assert 'pass_name' in src
        ru = Path("src/riskiUpdate.py").read_text(encoding="utf-8")
        phased = ru[ru.index("def _phase_tags"):ru.index("def _phase_pii_masks")]
        assert "--sid-file=" in phased
        assert "RISKI_TAGS_SCOPE" in phased or "tags_scope" in phased

    def test_store_self_migrates_verify_note(self):
        """The retired SQLite store opens with ensure_verify_note
        (idempotent additive column) — the legacy backfill must not
        crash on a pre-migration store (deployment finding 2027-01-01).
        On the pg store the column is native DDL (see test_unit_kg_store
        TestKgStorePg)."""
        import tempfile
        import sqlite3
        from src.kg.kgStore import SqliteStore
        import os
        p = os.path.join(tempfile.mkdtemp(dir="/tmp/opencode"), "t.sqlite")
        store = SqliteStore(p)
        note = "True: the unchanged rubric confirms"
        store.conn.execute(
            "INSERT INTO pair_documents (pair_key, doc_key) VALUES (?, ?)",
            ("k|1", "1"),
        )
        store.set_verify_note("k|1", "1", note)
        val = store.conn.execute(
            "SELECT verify_note FROM pair_documents WHERE pair_key='k|1' "
            "AND doc_key='1'").fetchone()[0]
        assert val == note
        store.close()
