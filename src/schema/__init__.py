"""riski tag-vocabulary registry package (change: adopt-rismdl-tag-schema).

Public surface mirrors rismdl's ``ris_schema`` where applicable:

- dataclasses: ``Scheme``, ``Concept``, ``Ontology``, ``Mapping``
- data: ``SCHEMES`` (local), ``EXTERNAL_SCHEMES`` (rismdl references),
  ``CONCEPTS``, ``ONTOLOGIES``, ``MAPPINGS``, ``LEGACY_SCHEME_NAMES``,
  ``GROUNDING_KEYS``
- functions: ``scheme``, ``external_scheme``, ``concepts_of``,
  ``concept_uri``, ``concept_for_tag``, ``qualifier_concept_for``,
  ``validate_pair``, ``grounding_key_names``,
  ``validate_grounding_facts``, ``scheme_key_for``, ``ascii_fragment``
- sync commands: ``src.schema.sync`` (push/check against the shared
  ``ris`` database vocabulary tables)
"""

from src.schema.registry import (
    BASE_URI,
    CONCEPTS,
    EXTERNAL_SCHEMES,
    GROUNDING_KEYS,
    LEGACY_SCHEME_NAMES,
    MAPPINGS,
    ONTOLOGIES,
    SCHEMES,
    SHARED_MAPPING_REFS,
    Concept,
    Mapping,
    Ontology,
    Scheme,
    ascii_fragment,
    concept_for_tag,
    concept_uri,
    concepts_of,
    external_scheme,
    grounding_key_names,
    qualifier_concept_for,
    scheme,
    scheme_key_for,
    validate_grounding_facts,
    validate_pair,
)

__all__ = [
    "BASE_URI",
    "CONCEPTS",
    "EXTERNAL_SCHEMES",
    "GROUNDING_KEYS",
    "LEGACY_SCHEME_NAMES",
    "MAPPINGS",
    "ONTOLOGIES",
    "SCHEMES",
    "SHARED_MAPPING_REFS",
    "Concept",
    "Mapping",
    "Ontology",
    "Scheme",
    "ascii_fragment",
    "concept_for_tag",
    "concept_uri",
    "concepts_of",
    "external_scheme",
    "grounding_key_names",
    "qualifier_concept_for",
    "scheme",
    "scheme_key_for",
    "validate_grounding_facts",
    "validate_pair",
]
