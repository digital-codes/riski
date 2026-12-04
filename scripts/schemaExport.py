"""Deterministic schema-server export bundle for ris-ki.de (remote host).

Renders the current vocabulary — 8 schemes across both projects — into
an upload bundle for the Apache schema server at
https://ris-ki.de/ris/<scheme> (server directory layout
/var/www/html/ris-schema/ris/<scheme>/, see utils/kg/apache_schema_config.md
and docs/schema-server-upload.md).

Sources and ownership:

- riski-owned schemes (file-tags, tag-qualifiers, paper-types): the
  ``src.schema.registry`` of this project.
- rismdl-owned schemes (doc-types, rel-types, access-levels,
  grounding-keys, organization-classes): the sibling checkout
  ``../rismdl/ris_schema/registry.py``, the same authority the shared
  ``ris`` database is seeded from. The live /ris/doc-types page carries
  a prototype-era predecessor scheme; this export replaces it with the
  current six doc-types concepts (Motion, Information, Agenda, Result,
  Decision, Report — the URIs the riski closeMatch bridges and the
  shared DB actually use).

Per scheme the bundle contains ``<scheme>/{index.php, <scheme>.ttl,
<scheme>.json, <scheme>.xml}`` (exactly the server layout, so bundle
directories can be rsynced per scheme); the bundle root additionally
holds a combined ``schema.ttl``. All renderers are stdlib-only and
byte-stable (registry declaration order, fixed attribute order); the
unit tests use rdflib to prove the three serializations are isomorphic
graphs.

Mapping policy: riski paper-types closeMatch bridges render as
``skos:closeMatch`` on the source concept (public vocabulary triples —
distinct from the shared DB's schema_mappings table, which rismdl
owns). rismdl concept-level type mappings render as ``rdfs:seeAlso``
with registry-resolved URIs (improvement over rismdl's naive
``{BASE_URI}/{source}`` export, which mis-anchors source URIs);
entity-class rows (Body, Document, ...) stay out — they are data-model
notes, not vocabulary triples.

Usage::

    .venv/bin/python scripts/schemaExport.py
    .venv/bin/python scripts/schemaExport.py --out PATH [--rismdl PATH]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # repo-root imports from scripts/ (kgTopicStory pattern)
    sys.path.insert(0, str(REPO_ROOT))
BASE_URI = "https://ris-ki.de/ris"
SKOS = "http://www.w3.org/2004/02/skos/core#"
DCTERMS = "http://purl.org/dc/terms/"
RDFS = "http://www.w3.org/2000/01/rdf-schema#"
OWL = "http://www.w3.org/2002/07/owl#"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XML_NS = "http://www.w3.org/XML/1998/namespace"

ONT_NAMESPACES = {  # prefix -> namespace (the five registered ontologies)
    "schema": "http://schema.org/",
    "skos": SKOS,
    "dcterms": DCTERMS,
    "dcat": "http://www.w3.org/ns/dcat#",
    "org": "http://www.w3.org/ns/org#",
}

for _prefix, _ns in ({"rdf": RDF, "skos": SKOS, "dcterms": DCTERMS,
                      "rdfs": RDFS, "owl": OWL, "xml": XML_NS}).items():
    ET.register_namespace(_prefix, _ns)


@dataclass(frozen=True)
class Concept:
    uri: str
    scheme_uri: str
    pref_label: str
    definition: str
    notation: str | None = None
    alt_labels: tuple[str, ...] = ()
    broader: str | None = None
    close_match: str | None = None
    see_also: str | None = None


@dataclass(frozen=True)
class SchemeRow:
    key: str
    uri: str
    title: str
    description: str
    language: str
    ownership: str  # "riski" | "rismdl"
    concepts: tuple[Concept, ...]


# ----------------------------------------------------------------------
# registry loading (importlib for the sibling checkout — same pattern as
# src.schema.sync / src/tests/test_tag_vocabulary.py, so the exporter
# never couples the src package to rismdl)
# ----------------------------------------------------------------------


def _load_rismdl_registry(path: Path):
    """Load the sibling rismdl registry module (None when absent)."""
    target = path / "ris_schema" / "registry.py" if path.is_dir() else path
    if not target.exists():
        return None
    spec = importlib.util.spec_from_file_location("rismdl_registry_export", target)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass annotations need module ns
    spec.loader.exec_module(module)
    return module


def _expand_prefix(term: str) -> str | None:
    """Expand ``schema:Foo`` with the registered ontology namespaces."""
    prefix, _, local = term.partition(":")
    namespace = ONT_NAMESPACES.get(prefix)
    if namespace is None or not local:
        return None
    return f"{namespace}{local}"


def _rismdl_see_also(module, name_to_uri: dict[str, str]) -> dict[str, str]:
    """rismdl concept-name type mappings -> source-concept target URI."""
    out: dict[str, str] = {}
    for m in getattr(module, "MAPPINGS", ()):
        if ":" in m.source:  # entity classes / prefixed entries stay out
            continue
        source_uri = name_to_uri.get(m.source)
        target_uri = _expand_prefix(m.target)
        if source_uri and target_uri:
            out[source_uri] = target_uri
    return out


def load_schemes(rismdl_path: Path) -> tuple[SchemeRow, ...]:
    """Both registries in stable order: riski-owned first, rismdl-owned
    second, each in their respective declaration order."""
    from src.schema.registry import CONCEPTS, MAPPINGS, SCHEMES, concept_uri

    close_match = {m.source: m.target for m in MAPPINGS}
    rows: list[SchemeRow] = []
    for s in SCHEMES:
        key = s.uri.rsplit("/", 1)[-1]
        concepts = tuple(
            Concept(uri=concept_uri(c), scheme_uri=s.uri,
                    pref_label=c.pref_label, definition=c.definition,
                    notation=c.notation, alt_labels=tuple(c.alt_labels),
                    broader=c.broader_concept_id,
                    close_match=close_match.get(concept_uri(c)))
            for c in CONCEPTS if c.scheme == key)
        rows.append(SchemeRow(key, s.uri, s.title, s.description,
                              s.language, "riski", concepts))
    module = _load_rismdl_registry(rismdl_path)
    if module is None:
        return tuple(rows)
    name_to_uri = {c.name: f"{s.uri}#{c.name}"
                   for s in module.SCHEMES for c in module.CONCEPTS
                   if f"{BASE_URI}/{c.scheme}" == s.uri}
    see_also = _rismdl_see_also(module, name_to_uri)
    for s in module.SCHEMES:
        key = s.uri.rsplit("/", 1)[-1]
        concepts = tuple(
            Concept(uri=f"{s.uri}#{c.name}", scheme_uri=s.uri,
                    pref_label=c.pref_label, definition=c.definition,
                    notation=c.notation, alt_labels=tuple(c.alt_labels),
                    see_also=see_also.get(f"{s.uri}#{c.name}"))
            for c in module.CONCEPTS if c.scheme == key)
        rows.append(SchemeRow(key, s.uri, s.title, s.description,
                              s.language, "rismdl", concepts))
    return tuple(rows)


def load_ontologies() -> list[tuple[str, str, str, str, str]]:
    """The five registered ontologies (riski registry = rismdl set)."""
    from src.schema.registry import ONTOLOGIES

    return [(o.uri, o.title, o.namespace, o.provider, o.status)
            for o in ONTOLOGIES]


# ----------------------------------------------------------------------
# renderers (byte-stable, utf-8 + trailing newline)
# ----------------------------------------------------------------------


def ttl_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def render_ttl(row: SchemeRow) -> str:
    ownership = (f"riski-owned scheme ({row.key})" if row.ownership == "riski"
                 else f"rismdl-owned scheme ({row.key})")
    lines = [
        f"# ris-ki schema server export — {row.key} (base URI: {BASE_URI})",
        "# Generated by scripts/schemaExport.py — deterministic, do not edit.",
        f"# Ownership: {ownership}",
        "# HTML renders this file verbatim; ?format=ttl serves it as text/turtle.",
        "@prefix skos: <http://www.w3.org/2004/02/skos/core#> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        "@prefix dcterms: <http://purl.org/dc/terms/> .",
        "",
        f"<{row.uri}> a skos:ConceptScheme ;",
        f'    dcterms:title "{ttl_escape(row.title)}"@{row.language} ;',
        f'    rdfs:label "{ttl_escape(row.title)}"@{row.language} ;',
        f'    skos:definition "{ttl_escape(row.description)}"@{row.language} .',
        "",
    ]
    for c in row.concepts:
        lines.append(f"<{c.uri}> a skos:Concept ;")
        lines.append(f'    skos:prefLabel "{ttl_escape(c.pref_label)}" ;')
        for alt in c.alt_labels:
            lines.append(f'    skos:altLabel "{ttl_escape(alt)}" ;')
        lines.append(f'    skos:definition "{ttl_escape(c.definition)}" ;')
        if c.notation:
            lines.append(f'    skos:notation "{ttl_escape(c.notation)}" ;')
        if c.broader:
            lines.append(f"    skos:broader <{c.broader}> ;")
        if c.close_match:
            lines.append(f"    skos:closeMatch <{c.close_match}> ;")
        if c.see_also:
            lines.append(f"    rdfs:seeAlso <{c.see_also}> ;")
        lines.append(f"    skos:inScheme <{row.uri}> .")
        lines.append("")
    return "\n".join(lines)


def render_jsonld(row: SchemeRow) -> str:
    def literal(value: str, language: str = "") -> dict:
        entry = {"@value": value}
        if language:
            entry["@language"] = language
        return entry

    graph = [{
        "@id": row.uri,
        "@type": "skos:ConceptScheme",
        "dcterms:title": literal(row.title, row.language),
        "rdfs:label": literal(row.title, row.language),
        "skos:definition": literal(row.description, row.language),
    }]
    for c in row.concepts:
        node: dict = {"@id": c.uri, "@type": "skos:Concept",
                      "skos:prefLabel": c.pref_label}
        if c.alt_labels:
            node["skos:altLabel"] = list(c.alt_labels)
        node["skos:definition"] = c.definition
        if c.notation:
            node["skos:notation"] = c.notation
        if c.broader:
            node["skos:broader"] = {"@id": c.broader}
        if c.close_match:
            node["skos:closeMatch"] = {"@id": c.close_match}
        if c.see_also:
            node["rdfs:seeAlso"] = {"@id": c.see_also}
        node["skos:inScheme"] = {"@id": row.uri}
        graph.append(node)
    document = {
        "@context": {"skos": SKOS, "dcterms": DCTERMS, "rdfs": RDFS},
        "@graph": graph,
    }
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def _rdf_ref(tag: str, uri: str, namespace: str = SKOS) -> ET.Element:
    el = ET.Element(f"{{{namespace}}}{tag}")
    el.set(f"{{{RDF}}}resource", uri)
    return el


def render_xml(row: SchemeRow) -> str:
    root = ET.Element(f"{{{RDF}}}RDF")
    scheme_el = ET.SubElement(root, f"{{{SKOS}}}ConceptScheme")
    scheme_el.set(f"{{{RDF}}}about", row.uri)
    for tag, value in ((f"{{{DCTERMS}}}title", row.title),
                       (f"{{{SKOS}}}definition", row.description)):
        el = ET.SubElement(scheme_el, tag)
        el.set(f"{{{XML_NS}}}lang", row.language)
        el.text = value
    label = ET.SubElement(scheme_el, f"{{{RDFS}}}label")
    label.set(f"{{{XML_NS}}}lang", row.language)
    label.text = row.title
    for c in row.concepts:
        node = ET.SubElement(root, f"{{{SKOS}}}Concept")
        node.set(f"{{{RDF}}}about", c.uri)
        pref = ET.SubElement(node, f"{{{SKOS}}}prefLabel")
        pref.text = c.pref_label
        for alt in c.alt_labels:
            alt_el = ET.SubElement(node, f"{{{SKOS}}}altLabel")
            alt_el.text = alt
        definition = ET.SubElement(node, f"{{{SKOS}}}definition")
        definition.text = c.definition
        if c.notation:
            notation = ET.SubElement(node, f"{{{SKOS}}}notation")
            notation.text = c.notation
        if c.broader:
            node.append(_rdf_ref("broader", c.broader))
        if c.close_match:
            node.append(_rdf_ref("closeMatch", c.close_match))
        if c.see_also:
            node.append(_rdf_ref("seeAlso", c.see_also, RDFS))
        node.append(_rdf_ref("inScheme", row.uri))
    ET.indent(root)
    body = ET.tostring(root, encoding="unicode", xml_declaration=False)
    return f"<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n{body}\n"


# ----------------------------------------------------------------------
# index.php per scheme (token replacement — no brace-format pitfalls)
# ----------------------------------------------------------------------


def _php_str(value: str) -> str:
    """PHP single-quoted string literal (backslash + quote escaped)."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


PHP_TEMPLATE = """<?php
// Generated by scripts/schemaExport.py — deterministic, do not edit.
// Serves the vocab page: ?format=ttl|json|xml|html (also via Accept header).
header('Access-Control-Allow-Origin: *');

$uri = @@URI@@;
$title = @@TITLE@@;
$description = @@DESC@@;
$files = array(
    'ttl' => __DIR__ . '/' . @@TTLFILE@@,
    'json' => __DIR__ . '/' . @@JSONFILE@@,
    'xml' => __DIR__ . '/' . @@XMLFILE@@,
);

function requestedFormat($files) {
    $param = isset($_GET['format']) ? $_GET['format'] : null;
    if ($param !== null && isset($files[$param])) {
        return $param;
    }
    $accept = isset($_SERVER['HTTP_ACCEPT']) ? $_SERVER['HTTP_ACCEPT'] : '';
    if (strpos($accept, 'application/rdf+xml') !== false) {
        return 'xml';
    }
    if (strpos($accept, 'application/ld+json') !== false) {
        return 'json';
    }
    if (strpos($accept, 'text/turtle') !== false
        || strpos($accept, 'text/n3') !== false) {
        return 'ttl';
    }
    return 'html';
}

function serveHtml($uri, $title, $description, $files) {
    $ttl = file_exists($files['ttl'])
        ? file_get_contents($files['ttl']) : '(turtle export missing)';
    // concept table (order-paired parse of the deterministic TTL export)
    $uris = array();
    preg_match_all('/<([^<>#]+#[^<>]+)> a skos:Concept ;/', $ttl, $u);
    preg_match_all('/skos:prefLabel "([^"]*)"/', $ttl, $l);
    $concepts = array();
    if (count($u[1]) === count($l[1]) && count($u[1]) > 0) {
        for ($i = 0; $i < count($u[1]); $i++) {
            $concepts[] = array($u[1][$i], $l[1][$i]);
        }
    }
    header('Content-Type: text/html; charset=utf-8');
    echo "<!DOCTYPE html>\\n<html lang=\\"de\\"><head>"
        . "<meta charset=\\"UTF-8\\"><title>" . htmlspecialchars($title)
        . "</title>"
        . "<style>body { font-family: system-ui, sans-serif; max-width: "
        . "860px; margin: 2em auto; padding: 0 1em; line-height: 1.6; } "
        . "h1 { border-bottom: 2px solid #6d4aff; padding-bottom: 0.5em; } "
        . "pre { background: #f5f5f5; padding: 1em; overflow-x: auto; } "
        . "table { border-collapse: collapse; width: 100%; } "
        . "td, th { border: 1px solid #ddd; padding: 0.35em 0.6em; "
        . "text-align: left; font-size: 0.92em; } "
        . "code { background: #eee; padding: 0.15em 0.35em; } "
        . ".formats a { margin-right: 1em; color: #5a3dd4; }</style>"
        . "</head><body>\\n";
    echo "<h1>" . htmlspecialchars($title) . "</h1>\\n";
    echo "<p><strong>URI:</strong> <code>"
        . htmlspecialchars($uri) . "</code></p>\\n";
    echo "<p>" . htmlspecialchars($description) . "</p>\\n";
    echo "<h2>Verf&uuml;gbare Formate</h2>\\n"
        . "<div class=\\"formats\\"><a href=\\"?format=ttl\\">Turtle</a> "
        . "<a href=\\"?format=json\\">JSON-LD</a> "
        . "<a href=\\"?format=xml\\">RDF/XML</a> "
        . "<a href=\\"?format=html\\">HTML</a></div>\\n";
    if ($concepts) {
        echo "<h2>Konzepte</h2>\\n<table><tr><th>prefLabel</th>"
            . "<th>URI</th></tr>\\n";
        foreach ($concepts as $c) {
            echo "<tr><td>" . htmlspecialchars($c[1])
                . "</td><td><code>" . htmlspecialchars($c[0])
                . "</code></td></tr>\\n";
        }
        echo "</table>\\n";
    }
    echo "<h2>RDF-Turtle Darstellung</h2>\\n<pre>"
        . htmlspecialchars($ttl) . "</pre>\\n</body></html>\\n";
    exit;
}

$format = requestedFormat($files);
if ($format === 'html') {
    serveHtml($uri, $title, $description, $files);
}
$path = $files[$format];
if (!file_exists($path)) {
    http_response_code(404);
    header('Content-Type: text/plain; charset=utf-8');
    echo 'export file missing: ' . basename($path);
    exit;
}
if ($format === 'ttl') {
    header('Content-Type: text/turtle; charset=utf-8');
} elseif ($format === 'json') {
    header('Content-Type: application/ld+json; charset=utf-8');
} else {
    header('Content-Type: application/rdf+xml; charset=utf-8');
}
echo file_get_contents($path);
"""


def render_index_php(row: SchemeRow) -> str:
    return (PHP_TEMPLATE
            .replace("@@URI@@", _php_str(row.uri))
            .replace("@@TITLE@@", _php_str(row.title))
            .replace("@@DESC@@", _php_str(row.description))
            .replace("@@TTLFILE@@", _php_str(f"{row.key}.ttl"))
            .replace("@@JSONFILE@@", _php_str(f"{row.key}.json"))
            .replace("@@XMLFILE@@", _php_str(f"{row.key}.xml")))


SCHEME_OVERVIEW_TEMPLATE = """<?php
// Generated by scripts/schemaExport.py — deterministic, do not edit.
// Serves https://ris-ki.de/ris/ (scheme overview; Apache needs
// DirectoryIndex index.php in the /ris Directory block — see
// docs/schema-server-upload.md §3).
header('Access-Control-Allow-Origin: *');

$schemes = array(
@@SCHEME_ROWS@@
);

header('Content-Type: text/html; charset=utf-8');
echo "<!DOCTYPE html>\\n<html lang=\\"de\\"><head>"
    . "<meta charset=\\"UTF-8\\"><title>ris-ki RIS Schemata</title>"
    . "<style>body { font-family: system-ui, sans-serif; max-width: "
    . "860px; margin: 2em auto; padding: 0 1em; line-height: 1.6; } "
    . "h1 { border-bottom: 2px solid #6d4aff; padding-bottom: 0.5em; } "
    . "table { border-collapse: collapse; width: 100%; } "
    . "td, th { border: 1px solid #ddd; padding: 0.35em 0.6em; "
    . "text-align: left; font-size: 0.92em; vertical-align: top; } "
    . "code { background: #eee; padding: 0.15em 0.35em; } "
    . ".muted { color: #777; font-size: 0.85em; }</style>"
    . "</head><body>\\n";
echo "<h1>ris-ki RIS Schemata</h1>\\n";
echo "<p>SKOS-Vokabulare des Ratsinformationssystems "
    . "(<a href=\\"schema.ttl\\">schema.ttl</a>, kombiniert; "
    . "je Schema Turtle / JSON-LD / RDF/XML über <code>?format=</code>)"
    . "</p>\\n";
echo "<table><tr><th>Schema</th><th>Konzepte</th><th>Basis</th>"
    . "<th>Beschreibung</th></tr>\\n";
foreach ($schemes as $s) {
    list($key, $uri, $title, $description, $owner, $count) = $s;
    echo "<tr>"
        . "<td><a href=\\"" . htmlspecialchars($key) . "/\\">"
        . htmlspecialchars($key) . "</a><br>"
        . "<span class=\\"muted\\">" . htmlspecialchars($title)
        . "</span></td>"
        . "<td>" . htmlspecialchars(strval($count)) . "</td>"
        . "<td><span class=\\"muted\\">" . htmlspecialchars($owner)
        . "</span></td>"
        . "<td>" . htmlspecialchars($description) . "</td>"
        . "</tr>\\n";
}
echo "</table>\\n</body></html>\\n";
"""


def render_index_overview_php(schemes: tuple[SchemeRow, ...]) -> str:
    rows = ",\n".join(
        f"    array({_php_str(r.key)}, {_php_str(r.uri)}, "
        f"{_php_str(r.title)}, {_php_str(r.description)}, "
        f"{_php_str(r.ownership)}, {len(r.concepts)})"
        for r in schemes)
    return SCHEME_OVERVIEW_TEMPLATE.replace("@@SCHEME_ROWS@@", rows)


# ----------------------------------------------------------------------
# combined export (all schemes + concepts + ontology registrations)
# ----------------------------------------------------------------------


def render_combined(rows: tuple[SchemeRow, ...],
                    ontologies: list[tuple[str, str, str, str, str]]) -> str:
    lines = [
        f"# ris-ki schema Turtle export (base URI: {BASE_URI})",
        "# Generated by scripts/schemaExport.py — deterministic, do not edit.",
        "# Vocabulary: SKOS concept schemes/concepts (riski-owned and",
        "# rismdl-owned schemes), registered external ontologies, the",
        "# paper-types closeMatch bridges and rismdl type mappings.",
        "@prefix skos: <http://www.w3.org/2004/02/skos/core#> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .",
        "@prefix dcterms: <http://purl.org/dc/terms/> .",
        "",
    ]
    for row in rows:
        lines.append(f"<{row.uri}> a skos:ConceptScheme ;")
        lines.append(f'    dcterms:title "{ttl_escape(row.title)}"'
                     f"@{row.language} ;")
        lines.append(f'    rdfs:label "{ttl_escape(row.title)}"'
                     f"@{row.language} ;")
        lines.append(f'    skos:definition "{ttl_escape(row.description)}"'
                     f"@{row.language} .")
        lines.append("")
    for row in rows:
        for c in row.concepts:
            lines.append(f"<{c.uri}> a skos:Concept ;")
            lines.append(f'    skos:prefLabel "{ttl_escape(c.pref_label)}" ;')
            for alt in c.alt_labels:
                lines.append(f'    skos:altLabel "{ttl_escape(alt)}" ;')
            lines.append(f'    skos:definition "{ttl_escape(c.definition)}" ;')
            if c.notation:
                lines.append(f'    skos:notation "{ttl_escape(c.notation)}" ;')
            if c.broader:
                lines.append(f"    skos:broader <{c.broader}> ;")
            if c.close_match:
                lines.append(f"    skos:closeMatch <{c.close_match}> ;")
            if c.see_also:
                lines.append(f"    rdfs:seeAlso <{c.see_also}> ;")
            lines.append(f"    skos:inScheme <{row.uri}> .")
            lines.append("")
    for uri, title, _ns, provider, status in ontologies:
        lines.append(f"<{uri}> a owl:Ontology ;")
        lines.append(f'    rdfs:label "{ttl_escape(title)}" ;')
        lines.append(f'    dcterms:publisher "{ttl_escape(provider)}" ;')
        lines.append(f'    dcterms:status "{ttl_escape(status)}" .')
        lines.append("")
    return "\n".join(lines)


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render the schema-server export bundle "
                    "(exports/schema-server)")
    parser.add_argument("--out", default=str(REPO_ROOT / "exports"
                                              / "schema-server"),
                        help="output bundle directory")
    parser.add_argument("--rismdl", default=str(REPO_ROOT.parent / "rismdl"),
                        help="sibling rismdl checkout (registry source for "
                             "the five rismdl-owned schemes)")
    args = parser.parse_args(argv)

    schemes = load_schemes(Path(args.rismdl))
    ontologies = load_ontologies()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    print(f"{'scheme':<24} {'owner':<7} {'concepts':>8}  uri")
    for row in schemes:
        scheme_dir = out / row.key
        scheme_dir.mkdir(parents=True, exist_ok=True)
        (scheme_dir / f"{row.key}.ttl").write_text(render_ttl(row),
                                                   encoding="utf-8")
        (scheme_dir / f"{row.key}.json").write_text(render_jsonld(row),
                                                    encoding="utf-8")
        (scheme_dir / f"{row.key}.xml").write_text(render_xml(row),
                                                   encoding="utf-8")
        (scheme_dir / "index.php").write_text(render_index_php(row),
                                              encoding="utf-8")
        print(f"{row.key:<24} {row.ownership:<7} {len(row.concepts):>8}"
              f"  {row.uri}")
    (out / "index.php").write_text(render_index_overview_php(
        tuple(schemes)), encoding="utf-8")
    (out / "schema.ttl").write_text(render_combined(schemes, ontologies),
                                    encoding="utf-8")
    total = sum(len(r.concepts) for r in schemes)
    print(f"\n{schemes and ''}"
          f"bundle: {out} — {len(schemes)} schemes, {total} concepts, "
          f"{len(ontologies)} ontologies; per-scheme dirs (index.php, "
          f"*.ttl, *.json, *.xml) + /ris overview index.php + combined "
          f"schema.ttl")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
