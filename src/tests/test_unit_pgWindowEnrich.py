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
        assert "sid_file empty — nothing to classify" in src

    def test_riskiupdate_phase_wiring(self):
        import inspect

        import src.riskiUpdate as ru

        assert "--stems-file=" in inspect.getsource(ru._phase_content)
        assert "--sid-file=" in inspect.getsource(ru._phase_protocols)
