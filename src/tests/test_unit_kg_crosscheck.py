"""Unit tests for cross-check rendering and mismatch classes (no network)."""

import os
import sys

import pytest

pytestmark = pytest.mark.unit

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from src.kg.kgCrossCheck import classify_mismatch, render_response_text  # noqa: E402


class TestRender:
    def test_render_skips_empty(self):
        txt = render_response_text(
            {"response_type": "kenntnisnahme", "result": "", "expected_cost": ""}
        )
        assert txt == "Art der Antwort: kenntnisnahme"

    def test_render_orders_fields(self):
        txt = render_response_text(
            {"planned_action": "Sanierung prüfen", "response_type": "zugestimmt"}
        )
        assert txt.index("Art der Antwort") < txt.index("Geplante Maßnahme")


class TestClassify:
    def test_english_leakage(self):
        assert classify_mismatch("Antwort contains English the and of") == "english-leakage"

    def test_invented_cost(self):
        assert classify_mismatch("Kosten 5000 € nicht im Originaltext") == "invented-cost"

    def test_wrong_executor(self):
        assert classify_mismatch("falsche ausführende Stelle genannt") == "wrong-executor"

    def test_other(self):
        assert classify_mismatch("inhaltlich abweichend") == "other"


class TestSystemOneVerdict:
    def test_noul_threshold_mapping(self):
        from src.kg import kgCrossCheck as cc

        assert cc.NOUL_CONTRADICTION_THRESHOLD == 0.5
        questions = cc.contradiction_questions()
        assert "contradicts" in questions
        assert questions["contradicts"]["type"] == "noul"
        # change: centralize-llm-instruction-prompts — the instruction part
        # resolves from the prompt registry
        assert questions["contradicts"]["instructions"] == cc.get_prompt(
            "kg-contradiction-question")

    def test_remote_has_systemone(self):
        from src.kg.kgRemote import KgRemote

        assert hasattr(KgRemote, "systemone")


class TestDecisionEndpointRename:
    """2027-01-02 owner refactor: the crosscheck/decision config block
    renamed 'olc' -> 'decision' (llm 'decision' = the kg
    knowledgeGrounding verdict route), with olc kept as a deprecated
    ALIAS resolving to the same block."""

    def test_decision_block_carries_the_metis_pins(self):
        from src.kg.kgRemote import KgRemote
        r = KgRemote("decision")
        import src.private as pr
        assert r._sysone_url == getattr(pr, "SYSONE_URL")
        assert r._sysone_model == getattr(pr, "SYSONE_MDL")

    def test_olc_alias_resolves_to_the_decision_block(self):
        from src.kg.kgRemote import CLOUD_CONFIG_ATTRS, KgRemote
        assert "olc" in CLOUD_CONFIG_ATTRS          # alias documented
        a = KgRemote("olc")
        b = KgRemote("decision")
        assert a._sysone_url == b._sysone_url
        assert a._sysone_model == b._sysone_model
