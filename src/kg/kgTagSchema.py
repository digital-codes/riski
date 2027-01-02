"""Author and seed the ris-ki file-tag schema.

The schema identifier ``https://ris-ki.de/ris/file-tags`` is an opaque
namespace (no content served — verified 2026-11-17: 404/403 on all
paths), so the tag descriptions are authored in the local registry
(``src/schema/registry.py``, change: adopt-rismdl-tag-schema) as SKOS
concepts. The seed does two things on one run:

1. writes/updates ``config/kg_vocabulary.yaml`` section ``file_tags``
   FROM the registry (registry = source of truth, yaml = derived
   extract for the extraction pipeline)
2. seeds the SQLite ``tags`` table

Qualifier definitions live in the registry ``tag-qualifiers`` scheme
and reach the extractors via ``config/kg_vocabulary.yaml`` section
``qualifiers`` (synced by ``src.kg.kgVocab`` consumers).

Usage::

    python -m src.kg.kgTagSchema              # seed yaml + sqlite
    python -m src.kg.kgTagSchema --list       # print tag descriptions
"""

from __future__ import annotations

try:  # script-mode import bootstrap
    import _bootstrap  # noqa: F401
except ImportError:
    pass

import argparse
import textwrap

from src.kg.kgStore import KgStore
from src.kg.kgStatus import StatusTicker
from src.kg.kgVocab import DEFAULT_PATH
from src.schema import concepts_of

# Qualifier hints describe sub-distinctions the tag supports (careful:
# "Sanierung" means reconstruction, NOT maintenance) — authored prompt
# annotations keyed on tag; the tag/qualifier definitions themselves
# come from the registry.
_QUALIFIER_HINTS: dict[str, str | None] = {
    "Building Construction": "Neubau | Sanierung (reconstruction) | Erweiterung | Rückbau",
    "Road construction": "Neubau | Sanierung (reconstruction) | Erweiterung | Ausbau | Rückbau",
}


def _tags_from_registry() -> dict[str, dict[str, str | None]]:
    """Build the tag spec dict from the registry file-tags concepts."""
    return {
        c.pref_label: {
            "description": c.definition,
            "qualifier_hint": _QUALIFIER_HINTS.get(c.pref_label),
        }
        for c in concepts_of("file-tags")
    }


TAGS: dict[str, dict[str, str | None]] = _tags_from_registry()


def seed(store: KgStore | None = None, yaml_path: str | None = None) -> int:
    """Write the TAGS set into the vocabulary YAML (single source of the
    kg file-tags scheme; registry is the concept authority so the store
    upserts are no-ops on the pg layer)."""
    import yaml

    with open(yaml_path or DEFAULT_PATH, encoding="utf-8") as fh:
        vocab = yaml.safe_load(fh) or {}
    vocab["file_tags"] = {
        tag: {"description": spec["description"], "qualifier_hint": spec["qualifier_hint"]}
        for tag, spec in TAGS.items()
    }
    with open(yaml_path or DEFAULT_PATH, "w", encoding="utf-8") as fh:
        yaml.safe_dump(vocab, fh, allow_unicode=True, sort_keys=True)
    if store is None:
        return len(TAGS)
    for tag, spec in TAGS.items():
        store.upsert_tag(tag, spec["description"])
    store.commit()
    return len(TAGS)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", default=None,
                        help="deprecated: store is the PostgreSQL kg layer "
                             "(path argument ignored)")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()

    if args.list:
        for tag, spec in TAGS.items():
            print(tag)
            print(textwrap.indent(str(spec["description"]), "    "))
            if spec["qualifier_hint"]:
                print(textwrap.indent(f"qualifiers: {spec['qualifier_hint']}", "    "))
        return 0

    store = KgStore()  # PostgreSQL kg layer (path argument inert)
    n = seed(store=store)
    ticker = StatusTicker()
    ticker.tick(f"seeded {n} tags", force=True)
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
