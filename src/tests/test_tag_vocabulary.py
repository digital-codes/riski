"""Registry tests (change: adopt-rismdl-tag-schema).

Pure unit tests: no database. Integration extras in
``test_integration_tag_vocabulary_db.py`` cover corpus checks.
"""

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
RISMDL_REGISTRY = REPO_ROOT.parent / "rismdl" / "ris_schema" / "registry.py"

# historical corpus tag strings -- continues below in the embedded checks
# ---------------------------------------------------------------------------
# Task 1.1: importable without a database, rismdl pattern shape
# ---------------------------------------------------------------------------


def test_import_without_database():
    from src.schema import BASE_URI, SCHEMES, CONCEPTS, ONTOLOGIES, MAPPINGS

    assert BASE_URI == "https://ris-ki.de/ris"
    assert {s.uri for s in SCHEMES} == {
        "https://ris-ki.de/ris/file-tags",
        "https://ris-ki.de/ris/tag-qualifiers",
        "https://ris-ki.de/ris/paper-types",
    }
    assert len(ONTOLOGIES) == 5
    assert len(MAPPINGS) == 12
    assert len(CONCEPTS) == 23 + 9 + 34


def test_concept_uri_pattern():
    from src.schema import CONCEPTS, concept_uri

    for concept in CONCEPTS:
        assert concept_uri(concept).startswith(f"https://ris-ki.de/ris/{concept.scheme}#")


def test_ascii_fragments_unique_and_round_trip_stable():
    """Tag/paper concepts fold their prefLabel; qualifier concepts embed
    their parent (fold rule asserted via validate_pair, see below)."""
    from src.schema import CONCEPTS, ascii_fragment

    names = [c.name for c in CONCEPTS]
    assert len(names) == len(set(names)), "concept URI fragments must be unique"
    for c in CONCEPTS:
        if c.scheme != "tag-qualifiers":
            assert ascii_fragment(c.pref_label) == c.name  # deterministic fold


def test_ascii_fold_examples():
    from src.schema import ascii_fragment

    assert ascii_fragment("Building Construction") == "BuildingConstruction"
    assert ascii_fragment("Work/Labour") == "WorkLabour"
    assert ascii_fragment("city development") == "CityDevelopment"
    assert ascii_fragment("smart city") == "SmartCity"
    assert ascii_fragment("Änderungs-/Ergänzungsantrag") == "AenderungsErgaenzungsantrag"


# ---------------------------------------------------------------------------
# Task 1.2: file-tags — 23 concepts, verbatim strings + German definitions
# ---------------------------------------------------------------------------


def test_file_tags_match_vocabulary_yaml():
    """prefLabel and definition equal the seeded vocabulary yaml entries."""
    from src.schema import concepts_of

    yaml_path = REPO_ROOT / "config" / "kg_vocabulary.yaml"
    vocab = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    expected = vocab["file_tags"]

    concepts = {c.pref_label: c for c in concepts_of("file-tags")}
    assert len(concepts) == len(expected)
    for tag, spec in expected.items():
        assert concepts[tag].definition == spec["description"]


def test_tag_strings_verbatim():
    """Odd-cased tags stay byte-identical (incl. slash, casing, spaces)."""
    from src.schema import concepts_of

    pref_labels = {c.pref_label for c in concepts_of("file-tags")}
    for required in (
        "Building Construction", "Road construction", "Work/Labour",
        "city development", "smart city",
    ):
        assert required in pref_labels


def test_scheme_language_field():
    from src.schema import scheme

    assert scheme("file-tags").language == "de"


# ---------------------------------------------------------------------------
# Task 1.3: tag-qualifiers — the 9 legal pairs as broader links
# ---------------------------------------------------------------------------


def test_legal_pairs_from_vocabulary_yaml():
    from src.schema import concepts_of, concept_uri, concepts_of as co

    yaml_path = REPO_ROOT / "config" / "kg_vocabulary.yaml"
    vocab = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    expected = {(tag, qual) for tag, quals in vocab["qualifiers"].items() for qual in quals}

    uri_of_tag = {c.pref_label: concept_uri(c) for c in co("file-tags")}
    encoded = {
        (next(t for t, u in uri_of_tag.items() if u == c.broader_concept_id),
         c.pref_label)
        for c in concepts_of("tag-qualifiers")
    }
    assert encoded == expected == {
        ("Building Construction", "Neubau"),
        ("Building Construction", "Sanierung"),
        ("Building Construction", "Erweiterung"),
        ("Building Construction", "Rückbau"),
        ("Road construction", "Neubau"),
        ("Road construction", "Sanierung"),
        ("Road construction", "Ausbau"),
        ("Road construction", "Erweiterung"),
        ("Road construction", "Rückbau"),
    }


def test_qualifier_descriptions_verbatim():
    from src.schema import concepts_of

    yaml_path = REPO_ROOT / "config" / "kg_vocabulary.yaml"
    vocab = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    expected = {
        (tag, qual): descr
        for tag, quals in vocab["qualifiers"].items()
        for qual, descr in quals.items()
    }
    concepts = {(c.broader_concept_id, c.pref_label): c for c in concepts_of("tag-qualifiers")}
    for (tag, qual), descr in expected.items():
        from src.schema import concept_uri, concept_for_tag

        assert concepts[(concept_uri(concept_for_tag(tag)), qual)].definition == descr


def test_qualifier_fragments_unique_per_parent():
    """Neubau under two parents must resolve to two distinct concept URIs."""
    from src.schema import concepts_of, validate_pair

    uris = {validate_pair("Building Construction", "Neubau"),
            validate_pair("Road construction", "Neubau")}
    assert len(uris) == 2


# ---------------------------------------------------------------------------
# Task 1.5: lookup and pair validation helpers
# ---------------------------------------------------------------------------


def test_concept_for_tag_lookup():
    from src.schema import concept_for_tag, concept_uri

    assert concept_uri(concept_for_tag("Building Construction")) \
        == "https://ris-ki.de/ris/file-tags#BuildingConstruction"
    with pytest.raises(KeyError, match="unknown file-tags concept"):
        concept_for_tag("Not A Tag")


def test_validate_pair_defined():
    from src.schema import validate_pair

    assert validate_pair("Building Construction", "Sanierung") \
        == "https://ris-ki.de/ris/tag-qualifiers#BuildingConstructionSanierung"
    assert validate_pair("Road construction", "Ausbau") \
        == "https://ris-ki.de/ris/tag-qualifiers#RoadConstructionAusbau"


def test_validate_pair_undefined_rejected():
    from src.schema import validate_pair

    with pytest.raises(ValueError, match="Ausbau.*Building Construction|Building Construction.*Ausbau"):
        validate_pair("Building Construction", "Ausbau")
    with pytest.raises(ValueError):
        validate_pair("Mobility", "Neubau")  # Mobility has no qualifiers


# ---------------------------------------------------------------------------
# Task 1.4: external scheme/ontology references + paper-types completeness
# ---------------------------------------------------------------------------


def test_ontology_registrations_match_rismdl():
    """The five registered ontologies equal rismdl's registry exactly."""
    from src.schema import ONTOLOGIES

    if not RISMDL_REGISTRY.exists():
        pytest.skip("sibling rismdl checkout not available")
    import importlib.util

    spec = importlib.util.spec_from_file_location("rismdl_registry_ref", RISMDL_REGISTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ours = {(o.uri, o.title, o.namespace, o.provider) for o in ONTOLOGIES}
    theirs = {(o.uri, o.title, o.namespace, o.provider) for o in module.ONTOLOGIES}
    assert ours == theirs


def test_external_schemes_cover_rismdl_scheme_set():
    from src.schema import EXTERNAL_SCHEMES

    if not RISMDL_REGISTRY.exists():
        pytest.skip("sibling rismdl checkout not available")
    import importlib.util

    spec = importlib.util.spec_from_file_location("rismdl_registry_ref2", RISMDL_REGISTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert {s.uri for s in EXTERNAL_SCHEMES} == {s.uri for s in module.SCHEMES}


def test_paper_types_cover_corpus_tags():
    """Every distinct document-type tag string of the legacy corpus is a
    paper-types concept (singular AND plural accepted — design D4)."""
    from src.schema import concepts_of

    pref_labels = {c.pref_label for c in concepts_of("paper-types")}
    legacy_corpus = {
        # papertype pass (canonicalized paperType values)
        "Antrag", "Anfrage", "Beschlussvorlage",
        "Änderungs-/Ergänzungsantrag", "Informationsvorlage",
        "Haushalt", "Offenlage",
        # name-regex + llm structural categories (File / AgendaItem)
        "TOP", "Protokolle", "Vorlagen", "Anlagen", "Anträge", "Tagesordnung",
        "Beschlüsse", "Bebauungspläne", "Anfragen", "Finanzen", "Bekanntgaben",
        "Änderungsanträge", "Abstimmungen", "Bauanträge", "Mitteilungen",
        "Prüfung", "Satzungsänderung", "Jahresabschluss", "Bericht", "Berichte",
        "Satzungen", "Satzung", "Satzungsvorlage", "Bürgerfragestunden",
        "Verträge", "Vergabe", "Vereinbarungen",
    }
    missing = legacy_corpus - pref_labels
    assert missing == set(), f"unregistered corpus tags: {missing}"


def test_ungated_llm_singletons_not_registered():
    from src.schema import concept_for_tag

    for junk in ("unverständlich", "Spam", "Wirtschaft", "Umwelt",
                 "Projekte", "Bildungspolitik"):
        with pytest.raises(KeyError):
            concept_for_tag(junk)
    from src.schema import concepts_of

    assert "Spam" not in {c.pref_label for c in concepts_of("paper-types")}


def test_closematch_bridges_present():
    from src.schema import MAPPINGS, BASE_URI

    bridges = {(m.source.rsplit("#", 1)[1], m.target) for m in MAPPINGS}
    expected = {
        ("Antrag", "https://ris-ki.de/ris/doc-types#Motion"),
        ("Antraege", "https://ris-ki.de/ris/doc-types#Motion"),
        ("Anfrage", "https://ris-ki.de/ris/doc-types#Motion"),
        ("Anfragen", "https://ris-ki.de/ris/doc-types#Motion"),
        ("AenderungsErgaenzungsantrag", "https://ris-ki.de/ris/doc-types#Motion"),
        ("Aenderungsantraege", "https://ris-ki.de/ris/doc-types#Motion"),
        ("Beschlussvorlage", "https://ris-ki.de/ris/doc-types#Motion"),
        ("Informationsvorlage", "https://ris-ki.de/ris/doc-types#Information"),
        ("Haushalt", "https://ris-ki.de/ris/doc-types#Information"),
        ("Offenlage", "https://ris-ki.de/ris/doc-types#Result"),
        ("Tagesordnung", "https://ris-ki.de/ris/doc-types#Agenda"),
        ("Protokolle", "https://ris-ki.de/ris/doc-types#Report"),
    }
    assert bridges == expected


def test_no_new_schema_mappings_pushed():
    """Mappings with local sources must not be prefixed targets that the
    shared schema_mappings receives (riski pushes no mappings at all —
    sync contract tested separately); here we pin the design invariant."""
    from src.schema import MAPPINGS

    for m in MAPPINGS:
        assert m.source.startswith("https://ris-ki.de/ris/paper-types#")
        assert m.target.startswith("https://ris-ki.de/ris/doc-types#")


# ---------------------------------------------------------------------------
# Grounding alignment references (task 5.3 groundwork)
# ---------------------------------------------------------------------------


def test_grounding_keys_closed_set():
    from src.schema import GROUNDING_KEYS, grounding_key_names

    assert len(grounding_key_names()) == 15
    assert set(GROUNDING_KEYS) == {
        "topic", "audience", "author", "action", "outcome", "actor", "cost",
        "impact", "constraints", "start_date", "end_date", "meeting_date",
        "source_refs", "related_documents", "provenance",
    }


def test_validate_grounding_facts_drops_and_strict():
    from src.schema import validate_grounding_facts

    facts = {"topic": "x", "invented": 1}
    assert validate_grounding_facts(facts) == {"topic": "x"}
    with pytest.raises(ValueError, match="invented grounding keys"):
        validate_grounding_facts(facts, strict=True)


def test_legacy_scheme_key_mapping():
    from src.schema import scheme_key_for

    assert scheme_key_for("document-type") == "paper-types"
    assert scheme_key_for("kg-topic") == "file-tags"
    assert scheme_key_for("topic") == "topic"  # unknown names pass through
    assert scheme_key_for(None) is None
