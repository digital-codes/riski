"""riski tag-vocabulary registry: schemes, concepts, ontologies, mappings.

riski-local adoption of the rismdl ``ris_schema`` registry pattern
(../rismdl/ris_schema/registry.py): plain data, no database and no rismdl
import required — the vocabulary stays usable by consumers that never
touch PostgreSQL, and drift between the two projects is guarded by the
sync/check commands (``src.schema.sync``) instead of a package coupling.

Structure mirrors rismdl:

- ``BASE_URI`` and the concept URI pattern ``{scheme_uri}#{name}``
- ``Ontology`` registrations for the five external ontologies rismdl
  registers (verbatim copies — same URIs, titles, namespaces)
- local ``Scheme``s (file-tags, tag-qualifiers, paper-types) plus
  references to rismdl's schemes as external entries (not owned here;
  resolved at the shared ``ris`` database)
- ``Mapping`` entries for closeMatch bridges (local concept -> rismdl
  doc-types concept). Mapping pairs rismdl already carries
  (``Tag -> dcterms:subject``, ``Qualifier -> skos:broader``) are NOT
  re-registered and never pushed — rismdl's convergent seed prunes
  ``schema_mappings`` rows absent from its registry.

Unicode rule: concept ``name`` fragments are ASCII-normalized
(``ascii_fragment``); ``pref_label`` carries the exact current tag
string byte for byte, so LLM prompt strings and stored tag values stay
unchanged (design D2).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

BASE_URI = "https://ris-ki.de/ris"

# -- legacy scheme-name -> registry scheme key (transition shim) ------------
# Consumers (TagManager, pgCategorise, kgMigrate) still speak the legacy
# facet scheme names; the registry maps them onto the owning scheme.
LEGACY_SCHEME_NAMES: dict[str, str] = {
    "document-type": "paper-types",
    "kg-topic": "file-tags",
}


def scheme_key_for(scheme: str | None) -> str | None:
    """Map a legacy facet scheme name onto the owning registry scheme key.

    ``None`` (legacy scheme-less rows) stays ``None`` unknown names are
    returned unchanged so arbitrary schemes keep working during
    transition (test suites use e.g. ``topic``).
    """
    if scheme is None:
        return None
    return LEGACY_SCHEME_NAMES.get(scheme, scheme)


# -- external ontology registry (rismdl pattern: registered_ontologies) -----


@dataclass(frozen=True)
class Ontology:
    uri: str
    title: str
    namespace: str
    provider: str
    status: str = "active"
    documentation_url: str | None = None


#: Verbatim from ../rismdl/ris_schema/registry.py (same five registrations).
ONTOLOGIES: tuple[Ontology, ...] = (
    Ontology("http://schema.org/", "Schema.org", "http://schema.org/",
             "Schema.org community"),
    Ontology("http://www.w3.org/2004/02/skos/core#", "SKOS",
             "http://www.w3.org/2004/02/skos/core#", "W3C"),
    Ontology("http://www.w3.org/ns/dcat#", "DCAT - Data Catalog Vocabulary",
             "http://www.w3.org/ns/dcat#", "W3C"),
    Ontology("http://purl.org/dc/terms/", "Dublin Core Terms",
             "http://purl.org/dc/terms/", "Dublin Core Metadata Initiative"),
    Ontology("http://www.w3.org/ns/org#", "W3C ORG",
             "http://www.w3.org/ns/org#", "W3C"),
)


# -- schemes ----------------------------------------------------------------


@dataclass(frozen=True)
class Scheme:
    uri: str
    title: str
    description: str
    language: str = "de"


def _scheme(name: str, title: str, description: str, language: str = "de") -> Scheme:
    return Scheme(f"{BASE_URI}/{name}", title, description, language)


#: riski-owned schemes (pushed to the shared ``ris`` DB vocabulary tables by
#: the sync; created here, never pruned by rismdl's seed).
SCHEMES: tuple[Scheme, ...] = (
    _scheme("file-tags", "ris-ki Datei-Tags",
            "Die 23 Themen-Tags des ris-ki Datei-Tag-Schemas als Konzepte "
            "(prefLabel = exakte Tag-Zeichenfolge)"),
    _scheme("tag-qualifiers", "ris-ki Tag-Qualifier",
            "Zulässige Qualifier je Themen-Tag; jedes Qualifier-Konzept "
            "hängt per skos:broader an seinem Themen-Tag-Konzept"),
    _scheme("paper-types", "ris-ki Dokumentarten",
            "Deutsche Dokumentarten und strukturelle Kategorien des "
            "Gemeinderatskorpus; closeMatch-Brücken zu Teilen der "
            "rismdl doc-types"),
)

#: rismdl's schemes, referenced externally (owned by ../rismdl, resolved at
#: the shared ``ris`` database; never written by the riski sync push).
EXTERNAL_SCHEMES: tuple[Scheme, ...] = (
    Scheme(f"{BASE_URI}/doc-types", "RIS Dokumententypen",
           "Fachliche Typen von Ratsdokumenten"),
    Scheme(f"{BASE_URI}/rel-types", "RIS Relationstypen",
           "Typen von Relationen zwischen RIS-Elementen"),
    Scheme(f"{BASE_URI}/access-levels", "RIS Zugriffsebenen",
           "Zugriffsschutz-Level (0 = öffentlich)"),
    Scheme(f"{BASE_URI}/grounding-keys", "RIS Grounding-Keys",
           "Key-Vokabular des Grounding-Fakten-JSONB (pro Dokument), "
           "abgeleitet aus dem riski kg_statements Prototyp", "en"),
    Scheme(f"{BASE_URI}/organization-classes", "RIS Organization Classes",
           "Classification of organizations: official bodies vs third "
           "parties (parties are NOT official organizations here)", "en"),
)


@dataclass(frozen=True)
class Concept:
    scheme: str  # scheme key (file-tags / tag-qualifiers / paper-types)
    name: str  # ASCII fragment after '#' (see ascii_fragment)
    pref_label: str  # the exact current tag string
    definition: str
    alt_labels: tuple[str, ...] = field(default_factory=tuple)
    notation: str | None = None
    broader_concept_id: str | None = None  # parent tag concept URI (skos:broader)


# -- ASCII fragment fold ----------------------------------------------------

_TRANS = str.maketrans({
    "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
    "Ä": "Ae", "Ö": "Oe", "Ü": "Ue",
})

_NON_ALNUM = re.compile(r"[^a-zA-Z0-9]+")


def ascii_fragment(label: str) -> str:
    """Deterministic ASCII name fragment for a prefLabel.

    Umlauts expand (ä→ae, ...), non-alphanumeric runs become word
    boundaries (CamelCase joins), so ``Building Construction`` →
    ``BuildingConstruction``, ``Work/Labour`` → ``WorkLabour``,
    ``Änderungs-/Ergänzungsantrag`` → ``AenderungsErgaenzungsantrag``.
    """
    cleaned = label.translate(_TRANS)
    words = [w for w in _NON_ALNUM.split(cleaned) if w]
    if not words:
        return cleaned or "Concept"
    return "".join(w[:1].upper() + w[1:] for w in words)


# -- file-tags: the 23 ris-ki topic tags (verbatim strings + descriptions) ---
# Descriptions sourced from src/kg/kgTagSchema.py TAGS / the seeded
# config/kg_vocabulary.yaml section file_tags (authoring origin moves to
# the registry; task 2.4 reverses the yaml derivation direction).

_FILE_TAG_SPECS: tuple[tuple[str, str], ...] = (
    ("Mobility",
     "Verkehr und Mobilität: ÖPNV, Straßenbahn, Buslinien, "
     "Fahrradverkehr, Fußverkehr, Verkehrsberuhigung, "
     "Verkehrsmanagement und neue Mobilitätsangebote."),
    ("Economy",
     "Wirtschaftsförderung, lokale Unternehmen, Handel, "
     "Gewerbe, Handwerk, Tourismus und Standortentwicklung."),
    ("Climate",
     "Klimaschutz und Klimaanpassung: CO2-Minderung, "
     "Klimawandelfolgen, Hitzevorsorge, kommunale "
     "Klimakonzepte."),
    ("Population",
     "Bevölkerung und Einwohnerentwicklung: Zuzug, "
     "Demografie und Einwohnerstatistik der Stadtgesellschaft."),
    ("Science",
     "Wissenschaft und Forschung: Hochschulen, "
     "Forschungseinrichtungen, Studienplätze und "
     "Technologietransfer."),
    ("Education",
     "Allgemeine Bildungs- und Schulthemen: Schulen, Schulbau "
     "oder -sanierung, schulische Angebote, "
     "Erwachsenenbildung (ohne Kita - siehe Childcare)."),
    ("Culture",
     "Kultur und Kulturveranstaltungen: Museen, Theater, "
     "Denkmalschutz und -pflege, Kulturförderung "
     "(zugehörige Bauvorhaben auch unter Building "
     "Construction)."),
    ("Politics",
     "Politische Verfahren des Gemeinderats: Anträge, "
     "Wahlen von Beigeordneten, Sitzungen, Gremien- und "
     "Organisationsfragen, Beschlussverfahren."),
    ("Energy",
     "Energie: Wärme- und Stromversorgung, Fernwärme, "
     "erneuerbare Energien (Solar- und Windkraft), "
     "Effizienzkonzepte und kommunale Energiekonzepte."),
    ("Health",
     "Gesundheit: Krankenhäuser, ärztliche Versorgung, "
     "Sucht- und Drogenhilfe, psychische Gesundheit, "
     "Gesundheitsschutz und Hygiene."),
    ("Building Construction",
     "Hochbau und bauliche Anlagen: Neubau, Sanierung, "
     "Erweiterung und Rückbau von Gebäuden und kommunalen "
     "Einrichtungen. Achtung: 'Sanierung' heißt im Deutschen "
     "reconstruction, nicht maintenance."),
    ("Housing",
     "Wohnen: Wohnungsbau, Wohnungswirtschaft, "
     "Mietspiegel- und Mietthemen, Wohnungslosenhilfe."),
    ("Road construction",
     "Straßenbau und Straßenraum: Neubau, Sanierung, "
     "Erweiterung, Rückbau und Instandsetzung von Straßen, "
     "Plätzen, Wegen und Radwegen."),
    ("city development",
     "Stadtentwicklung: Bebauungspläne, Planverfahren, "
     "Quartiersentwicklung, Städtebauförderung und "
     "Stadtteilmanagement."),
    ("smart city",
     "Smart City: Digitale Infrastruktur, "
     "Digitalisierungsprojekte, Datenplattformen und "
     "digitale Teilhabe (daneben oft Politics)."),
    ("Social",
     "Soziales: Sozialarbeit, Sozialleistungen, "
     "Wohnungslosenhilfe, Migrations- und Fluchtservices, "
     "Jugendhilfe (ohne Kita - eigener Tag Childcare)."),
    ("Childcare",
     "Kindertagesbetreuung: Kita-Plätze, Kita-Bau und "
     "-sanierung sowie Betreuungsqualität."),
    ("Seniors",
     "Senioren: Altenhilfe, Pflege, Seniorenangebote, "
     "Seniorenvertretung und Angebote für Ältere."),
    ("Sport",
     "Sport: Sportstätten, Sportangebote, Vereins- und "
     "Breitensportförderung (Bauvorhaben zusätzlich "
     "Building Construction)."),
    ("Funding",
     "Förderung und Zuwendungen: Förderprogramme, Mittel "
     "von Bund, Land, EU oder privaten Drittmittelgebern, "
     "Zuschüsse."),
    ("Volunteering",
     "Ehrenamt: Vereine, bürgerschaftliches Engagement, "
     "Projektförderung aus Bürgerinitiativen."),
    ("Elections",
     "Wahlen: Kommunal-, Bundestags- oder Landtagswahlen, "
     "Wahlorgane und Wahlgänge, Wahllokale und Wahlrecht."),
    ("Work/Labour",
     "Arbeit: Arbeitsförderung, Jobcenter, Stellen der "
     "Stadtverwaltung, Aus- und Weiterbildung, Arbeitsrecht."),
)

# -- tag-qualifiers: the 9 legal (tag, qualifier) pairs verbatim -------------
# (tag pref_label, qualifier pref_label, description) — sourced from
# config/kg_vocabulary.yaml section qualifiers.

_QUALIFIER_SPECS: tuple[tuple[str, str, str], ...] = (
    ("Building Construction", "Neubau",
     "Ersterrichtung eines Gebäudes auf neuem Grund (Neubau/Erstbau)."),
    ("Building Construction", "Sanierung",
     "Rekonstruktion/Erneuerung eines bestehenden Gebäudes (Achtung: "
     "'Sanierung' heißt reconstruction, NICHT laufende Instandhaltung)."),
    ("Building Construction", "Erweiterung",
     "Anbau/Aufstockung/Erweiterung eines bestehenden Gebäudes."),
    ("Building Construction", "Rückbau",
     "Abriss oder Rückbau eines Gebäudes."),
    ("Road construction", "Neubau",
     "Straßen-Neubau auf neuer Trasse."),
    ("Road construction", "Sanierung",
     "Erneuerung/Rekonstruktion der bestehenden Straße."),
    ("Road construction", "Ausbau",
     "Ausbau einer bestehenden Straße (z.B. Radweg, Querschnitt)."),
    ("Road construction", "Erweiterung",
     "Trassen- oder Querschnittserweiterung."),
    ("Road construction", "Rückbau",
     "Rückbau/Abriss einer Straße oder Platzfläche."),
)

# -- paper-types: German document types + structural categories --------------
# Every distinct ``document-type`` scheme tag string of the corpus is
# accepted; singular AND plural forms both register (design D4) and no
# corpus tag is dropped. closeMatch bridges below mark the genre mapping
# onto rismdl's doc-types concepts. Ungated LLM singletons (Spam,
# unverständlich, Wirtschaft, Umwelt, Projekte, Bildungspolitik) are NOT
# registered — the llm pass gates on this allowlist.

_PAPER_TYPE_SPECS: tuple[tuple[str, str], ...] = (
    ("Antrag", "Formeller Antrag eines Gremiums/ einer Fraktion an den Gemeinderat."),
    ("Anträge", "Mehrzahlform von Antrag: formelle Anträge im Sitzungskontext."),
    ("Anfrage", "Anfrage eines Gremiums/ einer Fraktion, oft mit Kenntnisnahme."),
    ("Anfragen", "Mehrzahlform von Anfrage: Anfragen im Sitzungskontext."),
    ("Änderungs-/Ergänzungsantrag",
     "Änderungs- oder Ergänzungsantrag zu einer Vorlage."),
    ("Änderungsanträge", "Mehrzahlform: Änderungsanträge im Sitzungskontext."),
    ("Beschlussvorlage", "Vorlage mit Beschlusscharakter für den Gemeinderat."),
    ("Informationsvorlage", "Informationsvorlage ohne Beschlusscharakter."),
    ("Haushalt",
     "Haushaltsplanung und Titelinventar (Titelhaushalt THH); Genre: "
     "informationale Unterrichtung, Gegenstand: Budgetplanung."),
    ("Offenlage",
     "Veröffentlichung der Beschlussergebnisse aus nichtöffentlichen "
     "Sitzungen."),
    ("Tagesordnung", "Tagesordnung einer Sitzung."),
    ("TOP", "Tagesordnungspunkt (strukturale Kategorie aus Dokumentnamen)."),
    ("Protokolle", "Protokolle und Niederschriften von Sitzungen."),
    ("Vorlagen", "Vorlagen (strukturelle Kategorie aus Dokumentnamen)."),
    ("Anlagen", "Anlagen zu Vorlagen oder Tagesordnungen."),
    ("Beschlüsse", "Beschlussdokumente und -ausgänge."),
    ("Bekanntgaben", "Bekanntgaben und Veröffentlichungen im Rat."),
    ("Mitteilungen", "Mitteilungen des OB / der Verwaltung."),
    ("Bebauungspläne", "Bebauungsplan-Verfahren und -dokumente."),
    ("Bauanträge", "Bauanträge und bauordnungsrechtliche Verfahren."),
    ("Abstimmungen", "Abstimmungen und Abstimmungsergebnisse."),
    ("Prüfung", "Prüfungen, Prüfberichte und Controlling-Themen."),
    ("Jahresabschluss",
     "Jahresabschlüsse von Eigenbetrieben und Gesellschaften."),
    ("Bürgerfragestunden", "Bürgerfragestunden in Sitzungen."),
    ("Finanzen", "Finanzielle Themen und Zielvereinbarungen (Budget)."),
    ("Bericht", "Bericht eines Referats oder Gremiums."),
    ("Berichte", "Mehrzahlform von Bericht."),
    ("Satzungen", "Satzungsdokumente der Stadt."),
    ("Satzung", "Eine einzelne Satzung."),
    ("Satzungsvorlage", "Vorlage einer Satzung zur Beschlussfassung."),
    ("Satzungsänderung", "Änderung einer bestehenden Satzung."),
    ("Verträge", "Vertragsdokumente der Stadt."),
    ("Vergabe", "Vergaben und Vergabeverfahren."),
    ("Vereinbarungen", "Vereinbarungen der Stadt mit Dritten."),
)


# -- concept assembly --------------------------------------------------------


def _file_tags() -> tuple[Concept, ...]:
    return tuple(
        Concept("file-tags", ascii_fragment(tag), tag, definition)
        for tag, definition in _FILE_TAG_SPECS
    )


def _tag_qualifiers() -> tuple[Concept, ...]:
    parent_uris = {
        c.pref_label: f"{BASE_URI}/file-tags#{c.name}"
        for c in _file_tags()
    }
    seen: set[tuple[str, str]] = set()
    out: list[Concept] = []
    for tag, qualifier, desc in _QUALIFIER_SPECS:
        key = (tag, qualifier)
        if key in seen:  # (tag, qualifier) pairs are unique; keep first
            continue
        seen.add(key)
        # Qualifier concept names embed the parent: without it, `Neubau`
        # under Building Construction and under Road construction would
        # share one URI and one broader link.
        out.append(Concept(
            "tag-qualifiers",
            ascii_fragment(f"{tag} {qualifier}"),
            qualifier, desc,
            broader_concept_id=parent_uris[tag],
        ))
    return tuple(out)


def _paper_types() -> tuple[Concept, ...]:
    return tuple(
        Concept("paper-types", ascii_fragment(tag), tag, definition)
        for tag, definition in _PAPER_TYPE_SPECS
    )


CONCEPTS: tuple[Concept, ...] = (
    _file_tags() + _tag_qualifiers() + _paper_types()
)


# -- mappings ---------------------------------------------------------------


@dataclass(frozen=True)
class Mapping:
    source: str  # local concept URI
    target: str  # external/remote concept URI (full form)
    note: str = ""


#: closeMatch bridges local paper-types -> rismdl doc-types concepts.
#: Deliberately NOT pushed to the shared ``ris`` schema_mappings table
#: (rismdl's convergent seed would prune them) — the shared table keeps
#: only rismdl's own rows; the bridges live in this registry and resolve
#: via concept URIs.
MAPPINGS: tuple[Mapping, ...] = (
    Mapping(f"{BASE_URI}/paper-types#Antrag", f"{BASE_URI}/doc-types#Motion",
            "closeMatch: papertype pass"),
    Mapping(f"{BASE_URI}/paper-types#Antraege", f"{BASE_URI}/doc-types#Motion",
            "closeMatch: plural form of Antrag (both forms accepted, D4)"),
    Mapping(f"{BASE_URI}/paper-types#Anfrage", f"{BASE_URI}/doc-types#Motion",
            "closeMatch: request genre"),
    Mapping(f"{BASE_URI}/paper-types#Anfragen", f"{BASE_URI}/doc-types#Motion",
            "closeMatch: plural form of Anfrage (both forms accepted, D4)"),
    Mapping(f"{BASE_URI}/paper-types#AenderungsErgaenzungsantrag",
            f"{BASE_URI}/doc-types#Motion",
            "closeMatch: amendment genre"),
    Mapping(f"{BASE_URI}/paper-types#Aenderungsantraege",
            f"{BASE_URI}/doc-types#Motion",
            "closeMatch: plural form (both forms accepted, D4)"),
    Mapping(f"{BASE_URI}/paper-types#Beschlussvorlage",
            f"{BASE_URI}/doc-types#Motion",
            "closeMatch: decision-request genre"),
    Mapping(f"{BASE_URI}/paper-types#Informationsvorlage",
            f"{BASE_URI}/doc-types#Information",
            "closeMatch: informational genre"),
    Mapping(f"{BASE_URI}/paper-types#Haushalt", f"{BASE_URI}/doc-types#Information",
            "closeMatch: genre = information, subject = budgetary planning; "
            "recurring budget-cycle semantics belong to rismdl's Recurrent "
            "reltype (future scope)"),
    Mapping(f"{BASE_URI}/paper-types#Offenlage", f"{BASE_URI}/doc-types#Result",
            "closeMatch: publication of results from non-public meetings"),
    Mapping(f"{BASE_URI}/paper-types#Tagesordnung", f"{BASE_URI}/doc-types#Agenda",
            "closeMatch: meeting agenda"),
    Mapping(f"{BASE_URI}/paper-types#Protokolle", f"{BASE_URI}/doc-types#Report",
            "closeMatch: session protocols are reports (confirmed)"),
)

#: Pairs rismdl's registry already carries — documented for the shared
#: vocabulary, never pushed by the riski sync (the seed would prune them).
SHARED_MAPPING_REFS: tuple[Mapping, ...] = (
    Mapping(f"{BASE_URI}/rel-types#Tag", "dcterms:subject",
            "content category; owned by rismdl's registry"),
    Mapping(f"{BASE_URI}/rel-types#Qualifier", "skos:broader",
            "subcategory of a tag; owned by rismdl's registry"),
)


# -- lookups and validation --------------------------------------------------


def scheme(name: str) -> Scheme:
    """Resolve a scheme by its trailing key (e.g. ``file-tags``)."""
    for entry in SCHEMES:
        if entry.uri.endswith(f"/{name}"):
            return entry
    raise KeyError(name)


def external_scheme(name: str) -> Scheme:
    """Resolve one of rismdl's referenced schemes by trailing key."""
    for entry in EXTERNAL_SCHEMES:
        if entry.uri.endswith(f"/{name}"):
            return entry
    raise KeyError(name)


def concepts_of(name: str) -> tuple[Concept, ...]:
    return tuple(c for c in CONCEPTS if c.scheme == name)


def concept_uri(concept: Concept) -> str:
    return f"{scheme(concept.scheme).uri}#{concept.name}"


def concept_for_tag(tag: str) -> Concept:
    """The file-tags concept with this exact prefLabel (KeyError otherwise)."""
    for c in concepts_of("file-tags"):
        if c.pref_label == tag:
            return c
    raise KeyError(
        f"unknown file-tags concept {tag!r}; known: "
        f"{sorted(c.pref_label for c in concepts_of('file-tags'))}"
    )


def _qualifier_concepts() -> tuple[Concept, ...]:
    return concepts_of("tag-qualifiers")


def qualifier_concept_for(tag: str, qualifier: str) -> Concept:
    """The qualifier concept with this prefLabel whose broader link points
    at the tag's concept (KeyError otherwise)."""
    try:
        parent_uri = concept_uri(concept_for_tag(tag))
    except KeyError as exc:  # unknown tag: fail with the pair, not the tag
        raise KeyError(str(exc.args[0])) from None
    for c in _qualifier_concepts():
        if c.pref_label == qualifier and c.broader_concept_id == parent_uri:
            return c
    raise KeyError(
        f"no qualifier concept {qualifier!r} for tag {tag!r}; legal pairs: "
        f"{sorted((c.broader_concept_id, c.pref_label) for c in _qualifier_concepts())}"
    )


def validate_pair(tag: str, qualifier: str) -> str:
    """Validate a (tag, qualifier) pair against the broader links.

    Returns the qualifier concept URI; raises ValueError naming the
    rejected pair (strict — matching rismdl's
    ``validate_grounding_facts`` strictness).
    """
    try:
        return concept_uri(qualifier_concept_for(tag, qualifier))
    except KeyError as exc:
        raise ValueError(str(exc.args[0])) from None


# -- grounding alignment (external grounding-keys reference; task 5.3) ------

#: The closed 15-key vocabulary of rismdl's grounding-keys scheme, with
#: the value-type notations. Referenced, not owned: the scheme itself
#: lives in rismdl's registry; riski mirrors the key set so kg statements
#: emission can validate against it without importing rismdl.
GROUNDING_KEYS: dict[str, str] = {
    "topic": "string",
    "audience": "string",
    "author": "string",
    "action": "string",
    "outcome": "string",
    "actor": "string",
    "cost": "string",
    "impact": "string",
    "constraints": "string",
    "start_date": "date",
    "end_date": "date",
    "meeting_date": "date",
    "source_refs": "list",
    "related_documents": "list",
    "provenance": "object",
}


def grounding_key_names() -> set[str]:
    """Allowed top-level keys of a Grounding.facts JSONB."""
    return set(GROUNDING_KEYS)


def validate_grounding_facts(facts: dict, *, strict: bool = False) -> dict:
    """Enforce the grounding-keys vocabulary on a facts dict: unknown
    top-level keys are dropped (logged) or raise when strict (rismdl
    semantics)."""
    allowed = grounding_key_names()
    unknown = [k for k in facts if k not in allowed]
    if not unknown:
        return facts
    if strict:
        raise ValueError(
            f"invented grounding keys not in the vocabulary: {unknown}; "
            f"allowed: {sorted(allowed)}"
        )
    logging.getLogger(__name__).warning(
        "dropping invented grounding keys %s (vocabulary: %s)",
        unknown, sorted(allowed))
    return {k: v for k, v in facts.items() if k in allowed}
