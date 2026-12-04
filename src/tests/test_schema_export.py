"""Schema-server export tests (scripts/schemaExport.py).

Verifies the deterministic renderers (Turtle / JSON-LD / RDF/XML /
index.php / combined schema.ttl) against both registries. rdflib-based
graph checks skip when rdflib is absent; rismdl-sourced scheme checks
skip without the sibling checkout (same pattern as test_tag_vocabulary).
"""

from __future__ import annotations

import importlib.util
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
RISMDL_REGISTRY = REPO_ROOT.parent / "rismdl" / "ris_schema" / "registry.py"

SKOS = "{http://www.w3.org/2004/02/skos/core#}"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
RDFS = "{http://www.w3.org/2000/01/rdf-schema#}"
DCTERMS = "{http://purl.org/dc/terms/}"


def _script():
    spec = importlib.util.spec_from_file_location(
        "schema_export_script", REPO_ROOT / "scripts" / "schemaExport.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass annotations need module ns
    spec.loader.exec_module(module)
    return module


def _rows_with_rismdl():
    if not RISMDL_REGISTRY.exists():
        pytest.skip("sibling rismdl checkout not available")
    module = _script()
    rows = {r.key: r for r in module.load_schemes(REPO_ROOT.parent / "rismdl")}
    return module, rows


# ------------------------------------------------------------------------
# riski-owned rendering (no rismdl dependency)
# ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def module_and_riski_rows():
    module = _script()
    rows = {r.key: r for r in module.load_schemes(REPO_ROOT.parent / "rismdl")
            if r.ownership == "riski"}
    return module, rows


def test_riski_scheme_counts(module_and_riski_rows):
    _, rows = module_and_riski_rows
    assert {k: len(r.concepts) for k, r in sorted(rows.items())} == {
        "file-tags": 23, "tag-qualifiers": 9, "paper-types": 34}


def test_paper_types_close_match_bridges(module_and_riski_rows):
    _, rows = module_and_riski_rows
    bridges = [(c.uri, c.close_match) for c in rows["paper-types"].concepts
               if c.close_match]
    assert len(bridges) == 12
    for source, target in bridges:
        assert source.startswith("https://ris-ki.de/ris/paper-types#")
        assert target.startswith("https://ris-ki.de/ris/doc-types#")
    targets = dict(bridges)
    assert (targets[
        "https://ris-ki.de/ris/paper-types#Tagesordnung"]
        == "https://ris-ki.de/ris/doc-types#Agenda")
    assert (targets["https://ris-ki.de/ris/paper-types#Protokolle"]
            == "https://ris-ki.de/ris/doc-types#Report")


def test_qualifiers_broader_links(module_and_riski_rows):
    _, rows = module_and_riski_rows
    concepts = rows["tag-qualifiers"].concepts
    assert all(c.broader and c.broader.startswith(
        "https://ris-ki.de/ris/file-tags#") for c in concepts)
    # same prefLabels exist under both parents; assert by parent fragment
    from collections import Counter

    parents = Counter(c.broader.rsplit("#", 1)[-1] for c in concepts)
    assert parents == {"BuildingConstruction": 4, "RoadConstruction": 5}


def test_ttl_content_verbatim(module_and_riski_rows):
    module, rows = module_and_riski_rows
    ttl = module.render_ttl(rows["file-tags"])
    assert 'skos:prefLabel "Building Construction" ;' in ttl
    assert "<https://ris-ki.de/ris/file-tags#BuildingConstruction> a " \
        "skos:Concept ;" in ttl
    assert "<https://ris-ki.de/ris/file-tags#WorkLabour>" \
        in ttl  # ascii_fragment folding of 'Work/Labour'
    assert ttl.count("skos:inScheme <https://ris-ki.de/ris/file-tags>") == 23
    paper_ttl = module.render_ttl(rows["paper-types"])
    assert "<https://ris-ki.de/ris/paper-types#AenderungsErgaenzungsantrag>" \
        in paper_ttl  # folded from 'Änderungs-/Ergänzungsantrag'


def test_renderers_deterministic(module_and_riski_rows):
    module, rows = module_and_riski_rows
    for row in rows.values():
        for name, fn in (("ttl", module.render_ttl),
                         ("json", module.render_jsonld),
                         ("xml", module.render_xml),
                         ("php", module.render_index_php)):
            assert fn(row) == fn(row), name
    overview = module.render_index_overview_php(tuple(rows.values()))
    assert overview == module.render_index_overview_php(tuple(rows.values()))


def test_index_overview_contract(module_and_riski_rows):
    module, rows = module_and_riski_rows
    php = module.render_index_overview_php(tuple(rows.values()))
    assert "$schemes = array(" in php
    for key in rows:
        assert f"array('{key}'," in php
    assert "schema.ttl" in php
    assert "htmlspecialchars" in php


def test_index_overview_lists_all_schemes():
    module, rows = _rows_with_rismdl()
    php = module.render_index_overview_php(tuple(rows.values()))
    assert len(rows) == 8
    for key in ("doc-types", "rel-types", "access-levels",
                "grounding-keys", "organization-classes",
                "file-tags", "tag-qualifiers", "paper-types"):
        assert f"array('{key}'," in php
    assert "'rismdl'" in php and "'riski'" in php


def test_jsonld_structure(module_and_riski_rows):
    module, rows = module_and_riski_rows
    doc = json.loads(module.render_jsonld(rows["paper-types"]))
    assert doc["@context"]["skos"] == "http://www.w3.org/2004/02/skos/core#"
    scheme_node, *concepts = doc["@graph"]
    assert scheme_node["@type"] == "skos:ConceptScheme"
    assert scheme_node["dcterms:title"]["@value"] == "ris-ki Dokumentarten"
    assert scheme_node["dcterms:title"]["@language"] == "de"
    assert len(concepts) == 34
    bridged = [c for c in concepts if "skos:closeMatch" in c]
    assert len(bridged) == 12


def test_xml_structure(module_and_riski_rows):
    module, rows = module_and_riski_rows
    root = ET.fromstring(module.render_xml(rows["tag-qualifiers"]))
    assert root.tag == f"{RDF}RDF"
    schemes = root.findall(f"{SKOS}ConceptScheme")
    assert len(schemes) == 1
    assert schemes[0].get(f"{RDF}about").endswith("/tag-qualifiers")
    concepts = root.findall(f"{SKOS}Concept")
    assert len(concepts) == 9
    assert all(c.find(f"{SKOS}broader") is not None for c in concepts)
    # scheme-level language tags: proper xml:lang (not rdf:lang)
    title = schemes[0].find(f"{DCTERMS}title")
    assert title.get("{http://www.w3.org/XML/1998/namespace}lang") == "de"


def test_index_php_contract(module_and_riski_rows):
    module, rows = module_and_riski_rows
    php = module.render_index_php(rows["paper-types"])
    assert "$uri = 'https://ris-ki.de/ris/paper-types';" in php
    assert "'paper-types.ttl'" in php and "'paper-types.json'" in php
    assert "'paper-types.xml'" in php
    assert "Content-Type: text/turtle" in php
    assert "Content-Type: application/ld+json" in php
    assert "Content-Type: application/rdf+xml" in php
    assert "htmlspecialchars" in php


# ------------------------------------------------------------------------
# rismdl-owned schemes + combined bundle
# ------------------------------------------------------------------------


def test_document_types_current_concepts():
    """The doc-types export carries the CURRENT six concepts (not the
    prototype-era lowercase scheme live on the old server page)."""
    module, rows = _rows_with_rismdl()
    doc = rows["doc-types"]
    names = [c.pref_label for c in doc.concepts]
    assert names == ["Motion", "Information", "Agenda", "Result",
                     "Decision", "Report"]
    uris = [c.uri for c in doc.concepts]
    assert "https://ris-ki.de/ris/doc-types#antrag" not in uris
    assert uris[0] == "https://ris-ki.de/ris/doc-types#Motion"


def test_see_also_resolutions():
    module, rows = _rows_with_rismdl()
    doc = rows["doc-types"]
    see = {c.uri: c.see_also for c in doc.concepts}
    assert see["https://ris-ki.de/ris/doc-types#Motion"] \
        == "http://schema.org/ProposedObject"
    assert see["https://ris-ki.de/ris/doc-types#Report"] \
        == "http://schema.org/Report"


def test_combined_totals():
    module, rows = _rows_with_rismdl()
    ontologies = module.load_ontologies()
    scheme_rows = tuple(rows.values())
    ttl = module.render_combined(scheme_rows, ontologies)
    assert len(scheme_rows) == 8
    assert ttl.count(" a skos:Concept ;") == 102
    assert ttl.count(" a skos:ConceptScheme ;") == 8
    assert ttl.count(" a owl:Ontology ;") == 5


# ------------------------------------------------------------------------
# rdflib cross-format isomorphism
# ------------------------------------------------------------------------


def test_three_formats_isomorphic():
    pytest.importorskip("rdflib")
    module, rows = _rows_with_rismdl()
    from rdflib import Graph
    from rdflib.compare import isomorphic

    checked = 0
    for row in rows.values():
        ttl = Graph().parse(data=module.render_ttl(row), format="turtle")
        jsonld = Graph().parse(data=module.render_jsonld(row),
                               format="json-ld")
        xml = Graph().parse(data=module.render_xml(row), format="xml")
        assert isomorphic(ttl, jsonld), row.key
        assert isomorphic(ttl, xml), row.key
        assert len(ttl) > 0
        checked += 1
    assert checked == 8


def test_combined_graph_parses():
    pytest.importorskip("rdflib")
    module, rows = _rows_with_rismdl()
    from rdflib import Graph

    ttl = module.render_combined(tuple(rows.values()),
                                 module.load_ontologies())
    graph = Graph().parse(data=ttl, format="turtle")
    from rdflib import RDF
    from rdflib.namespace import SKOS

    # explicit rdf:type counts (subjects() would also catch the
    # rdfs:seeAlso -> skos:Concept triple on organization-classes#Other)
    assert len(list(graph.subjects(RDF.type, SKOS.Concept))) == 102
    assert len(list(graph.subjects(RDF.type, SKOS.ConceptScheme))) == 8
