"""Grounding fold tests (change: adopt-rismdl-tag-schema)."""

import json

from src.kg.kgStatements import grounding_facts_from_stages
from src.schema import GROUNDING_KEYS


def test_full_fold():
    facts = grounding_facts_from_stages(
        {"topic": "Rahmenplan 'Oberer Säuterich'",
         "requested_action": "Aufstellung des Bebauungsplans",
         "involved_cost": "ca. 30.000 €",
         "source_refs": ["2019/0382"]},
        {"response_type": "zugestimmt",
         "expected_cost": "",
         "action_executor": "Stadt Karlsruhe",
         "document_id": ["2019/0382"],
         "file_names": "nord.pdf, sued.pdf"},
        confidence=0.9,
    )
    assert set(facts) <= set(GROUNDING_KEYS)
    assert facts["action"] == "Aufstellung des Bebauungsplans"
    assert facts["outcome"] == "zugestimmt"
    assert facts["actor"] == "Stadt Karlsruhe"
    assert facts["cost"] == "ca. 30.000 €"
    assert facts["source_refs"] == ["2019/0382"]
    assert facts["related_documents"] == ["2019/0382", "nord.pdf", "sued.pdf"]
    provenance = json.loads(json.dumps(facts["provenance"]))
    assert provenance["method"] == "kg-grounding-fold-v1"
    assert provenance["confidence"] == 0.9
    assert provenance["stage"] == "kg-statements"


def test_request_type_is_not_a_grounding_key():
    facts = grounding_facts_from_stages(
        {"topic": "x", "request_type": "antrag"}, None, confidence=0.0)
    assert "request_type" not in facts
    assert "action" not in facts  # no requested_action: no invented facts


def test_empty_stays_empty():
    facts = grounding_facts_from_stages(
        {f: "" for f in ("topic", "requested_action")}, None, confidence=0.0)
    assert facts == {"provenance": facts["provenance"]}
    assert facts["provenance"]["confidence"] == 0.0


def test_both_stages_merge_into_flat_keys():
    facts = grounding_facts_from_stages(
        {"requested_action": "Bauantrag stellen",
         "action_actor": "CDU-Fraktion"},
        {"planned_action": "Bauantrag stellen",
         "action_executor": "Amt für Hochbau"},
        confidence=0.5,
    )
    assert facts["action"] == "Bauantrag stellen"  # dedup across stages
    assert facts["actor"] == "CDU-Fraktion | Amt für Hochbau"


def test_invented_keys_cannot_leak():
    facts = grounding_facts_from_stages(
        {"nonsense_key": "x"}, {"nonsense_key": "y"}, confidence=0.0)
    assert "nonsense_key" not in facts
