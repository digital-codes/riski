"""Vocabulary sync and drift check against the shared ``ris`` database.

rismdl owns the ``ris`` database vocabulary tables
(``concept_schemes``, ``concepts``, ``registered_ontologies``,
``schema_mappings``); riski adopts the same prototype table shape and
pushes ONLY its own local schemes/concepts plus the five ontology
registrations:

- additive idempotent upserts (``ON CONFLICT ... DO UPDATE``), never
  ``DELETE`` — rismdl's convergent seed prunes ``schema_mappings`` rows
  absent from its registry, so riski adds no mapping rows at all;
- rismdl-managed rows are compared and reported, not rewritten;
- all riski tag behaviour functions from the local registry alone when
  the shared database is unreachable (sync is optional at runtime).

Usage::

    python -m src.schema.sync push  [--url <engine-url>] [--json]
    python -m src.schema.sync check [--url <engine-url>] [--json]
                                    [--rismdl-registry ../rismdl]

Exit codes: ``check`` returns 0 on parity, 1 on drift or connection
failure. Credentials: environment ``RIS_DATABASE_URL`` (full engine
URL) or the default shared credentials with database ``ris``.
"""

from __future__ import annotations

import argparse
import json as jsonlib
import sys
from typing import Any, Sequence

from sqlalchemy import MetaData, Table

from src.schema.registry import (
    CONCEPTS,
    EXTERNAL_SCHEMES,
    ONTOLOGIES,
    SCHEMES,
    Concept,
    Ontology,
    concept_uri,
)

# ----------------------------------------------------------------------
# Target URL resolution (shared credentials, database `ris`)
# ----------------------------------------------------------------------


def target_url(url: str | None = None) -> str:
    """Engine URL for the shared ``ris`` database.

    Resolution order: explicit argument, ``RIS_DATABASE_URL`` env var,
    default ``<db user>:<pwd>@<host>/ris`` from ``src.db`` resolution.
    """
    if url:
        return url
    import os

    env = os.getenv("RIS_DATABASE_URL")
    if env:
        return env
    from src.db import DB_HOST, DB_NAME, DB_PWD, DB_USER, build_url

    return build_url(DB_USER, DB_PWD, DB_HOST, "ris")


# ----------------------------------------------------------------------
# Table objects (rismdl seed prototype shape, engine-agnostic)
# ----------------------------------------------------------------------

from sqlalchemy import Boolean, Column, Text  # noqa: E402

_METADATA = MetaData()

_SCHEMES_TABLE = Table("concept_schemes", _METADATA,
    Column("uri", Text, primary_key=True),
    Column("title", Text),
    Column("description", Text),
    Column("language", Text),
)
_CONCEPTS_TABLE = Table("concepts", _METADATA,
    Column("uri", Text, primary_key=True),
    Column("scheme_uri", Text),
    Column("pref_label", Text),
    Column("definition", Text),
    Column("broader_concept_id", Text),
    Column("in_scheme", Boolean),
    Column("deprecated", Boolean),
    Column("notation", Text),
)
_ONTOLOGIES_TABLE = Table("registered_ontologies", _METADATA,
    Column("uri", Text, primary_key=True),
    Column("title", Text),
    Column("namespace", Text),
    Column("provider", Text),
    Column("status", Text),
    Column("documentation_url", Text),
)
_MAPPINGS_TABLE = Table("schema_mappings", _METADATA,
    Column("source", Text, primary_key=True),
    Column("target", Text, primary_key=True),
    Column("note", Text),
)


def _ensure_tables(engine) -> None:
    """Create the four vocabulary tables when missing (rismdl seed shape).

    Plain column shapes without dialect-specific defaults — rismdl's own
    seed owns the richer defaults on its database; riski always writes
    explicit values. ``schema_mappings`` is created too (shape parity)
    but never written by the push.
    """
    meta = MetaData()
    Table("concept_schemes", meta,
          Column("uri", Text, primary_key=True),
          Column("title", Text, nullable=False),
          Column("description", Text),
          Column("language", Text))
    Table("concepts", meta,
          Column("uri", Text, primary_key=True),
          Column("scheme_uri", Text, nullable=False),
          Column("pref_label", Text, nullable=False),
          Column("alt_labels", Text),
          Column("definition", Text),
          Column("broader_concept_id", Text),
          Column("in_scheme", Boolean, nullable=False),
          Column("deprecated", Boolean, nullable=False),
          Column("notation", Text))
    Table("registered_ontologies", meta,
          Column("uri", Text, primary_key=True),
          Column("title", Text, nullable=False),
          Column("namespace", Text, nullable=False),
          Column("provider", Text),
          Column("status", Text),
          Column("documentation_url", Text))
    Table("schema_mappings", meta,
          Column("source", Text, primary_key=True),
          Column("target", Text, primary_key=True),
          Column("note", Text))
    meta.create_all(engine, checkfirst=True)


def _upsert(engine, table: Table, row: dict[str, Any]) -> None:
    """Dialect-portable ``INSERT ... ON CONFLICT (pk) DO UPDATE``.

    The real target is PostgreSQL; sqlite engines (used by the fixture
    fakes) accept the same construct through their dialect.
    """
    if engine.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        from sqlalchemy.dialects.postgresql import insert

    pk = [c.name for c in table.primary_key.columns]
    stmt = insert(table).values(**row)
    updates = {
        c.name: stmt.excluded[c.name]
        for c in table.columns
        if c.name not in pk
    }
    stmt = stmt.on_conflict_do_update(index_elements=pk, set_=updates)
    with engine.begin() as conn:
        conn.execute(stmt)


# ----------------------------------------------------------------------
# row access
# ----------------------------------------------------------------------


def _scheme_rows(engine) -> dict[str, dict]:
    with engine.connect() as conn:
        rows = conn.execute(_SCHEMES_TABLE.select()).all()
    return {r._mapping["uri"]: dict(r._mapping) for r in rows}


def _concept_rows(engine) -> dict[str, dict]:
    with engine.connect() as conn:
        rows = conn.execute(_CONCEPTS_TABLE.select()).all()
    return {r._mapping["uri"]: dict(r._mapping) for r in rows}


def _ontology_rows(engine) -> dict[str, dict]:
    with engine.connect() as conn:
        rows = conn.execute(_ONTOLOGIES_TABLE.select()).all()
    return {r._mapping["uri"]: dict(r._mapping) for r in rows}


def _mapping_pairs(engine) -> set[tuple[str, str]]:
    from sqlalchemy import inspect as sa_inspect

    with engine.connect() as conn:
        if not sa_inspect(conn).has_table("schema_mappings"):
            return set()
        return {
            (r[0], r[1]) for r in conn.execute(_MAPPINGS_TABLE.select()).all()
        }


def _present_uris(engine, table_name: str) -> list[str]:
    from sqlalchemy import inspect as sa_inspect, text

    with engine.connect() as conn:
        if not sa_inspect(conn).has_table(table_name):
            return []
        return sorted(
            r[0] for r in conn.execute(
                text(f"SELECT DISTINCT uri FROM {table_name}")
            ).all()
        )


def _concept_row(c: Concept) -> dict[str, Any]:
    from src.schema.registry import scheme

    return {
        "uri": concept_uri(c),
        "scheme_uri": scheme(c.scheme).uri,
        "pref_label": c.pref_label,
        "definition": c.definition,
        "broader_concept_id": c.broader_concept_id,
        "in_scheme": True,
        "deprecated": False,
        "notation": c.notation,
    }


def _ontology_row(o: Ontology) -> dict[str, Any]:
    return {
        "uri": o.uri,
        "title": o.title,
        "namespace": o.namespace,
        "provider": o.provider,
        "status": o.status,
        "documentation_url": o.documentation_url,
    }


# ----------------------------------------------------------------------
# push
# ----------------------------------------------------------------------


def push(engine, report: dict | None = None) -> dict:
    """Upsert riski-local schemes/concepts/ontologies into the ``ris`` DB.

    Returns a report dict: counts (inserts+updates are indistinguishable
    additive upserts), the rismdl-managed inventory compared (not
    rewritten), and the ``schema_mappings`` row count observed. Never
    deletes, never writes ``schema_mappings``.
    """
    _ensure_tables(engine)
    report = report if report is not None else {}
    diagnostics = {"schemes": 0, "concepts": 0, "ontologies": 0}
    report["counts"] = diagnostics

    for scheme_row in SCHEMES:
        _upsert(engine, _SCHEMES_TABLE, {
            "uri": scheme_row.uri,
            "title": scheme_row.title,
            "description": scheme_row.description,
            "language": scheme_row.language,
        })
        diagnostics["schemes"] += 1

    for concept in CONCEPTS:
        _upsert(engine, _CONCEPTS_TABLE, _concept_row(concept))
        diagnostics["concepts"] += 1

    for ontology in ONTOLOGIES:
        _upsert(engine, _ONTOLOGIES_TABLE, _ontology_row(ontology))
        diagnostics["ontologies"] += 1

    # External scheme + rismdl inventory: compare and report only.
    report["external_schemes_expected"] = [s.uri for s in EXTERNAL_SCHEMES]
    report["external_schemes_present"] = _present_uris(engine, "concept_schemes")
    report["schema_mappings_rows"] = len(_mapping_pairs(engine))
    report["note"] = (
        "additive upserts only; no DELETE; schema_mappings untouched "
        "(rismdl's convergent seed owns that table)"
    )
    return report


# ----------------------------------------------------------------------
# check (drift report)
# ----------------------------------------------------------------------


def check(engine, rismdl_registry: str | None = None,
          report: dict | None = None) -> tuple[bool, dict]:
    """Compare the local registry with the ``ris`` DB vocabulary tables.

    Returns ``(ok, report)`` — ``ok`` False when local rows are missing,
    differ, unrepresentable rows appear under a local scheme, or an
    external scheme reference vanished. With ``rismdl_registry`` (path
    to the ../rismdl checkout), repo-level parity is also verified:
    rismdl's registry must match the database rows (catches seed pruning).
    """
    _ensure_tables(engine)
    drift: list[dict] = []
    report = report if report is not None else {}
    report["drift"] = drift

    present_schemes = set(_present_uris(engine, "concept_schemes"))

    # schemes: local rows present with local title/description
    rows = _scheme_rows(engine)
    for s in SCHEMES:
        row = rows.get(s.uri)
        if row is None:
            drift.append({"table": "concept_schemes", "uri": s.uri,
                          "problem": "missing", "expected_title": s.title})
        elif row["title"] != s.title or row["description"] != s.description:
            drift.append({"table": "concept_schemes", "uri": s.uri,
                          "problem": "differing definition",
                          "expected_title": s.title,
                          "actual_title": row["title"]})

    # external schemes: referenced, may be absent only when noted
    for s in EXTERNAL_SCHEMES:
        if s.uri not in present_schemes:
            drift.append({"table": "concept_schemes", "uri": s.uri,
                          "problem": "external scheme missing in ris DB"})

    # concepts: identical content
    expected = {concept_uri(c): c for c in CONCEPTS}
    actual = _concept_rows(engine)
    for uri, c in expected.items():
        row = actual.get(uri)
        if row is None:
            drift.append({"table": "concepts", "uri": uri, "problem": "missing",
                          "pref_label": c.pref_label})
        elif (row["pref_label"] != c.pref_label
              or row["definition"] != c.definition
              or row["broader_concept_id"] != c.broader_concept_id):
            drift.append({"table": "concepts", "uri": uri,
                          "problem": "differing definition",
                          "expected_pref_label": c.pref_label,
                          "actual_pref_label": row["pref_label"]})
    local_scheme_uris = {s.uri for s in SCHEMES}
    for uri, row in actual.items():
        if row["scheme_uri"] in local_scheme_uris and uri not in expected:
            drift.append({"table": "concepts", "uri": uri,
                          "problem": "unexpected row under a local scheme"})

    # ontologies: exact parity (registrations are shared with rismdl)
    expected_ont = {o.uri: o for o in ONTOLOGIES}
    actual_ont = _ontology_rows(engine)
    for uri, o in expected_ont.items():
        row = actual_ont.get(uri)
        if row is None:
            drift.append({"table": "registered_ontologies", "uri": uri,
                          "problem": "missing", "title": o.title})
        elif row["title"] != o.title or row["namespace"] != o.namespace:
            drift.append({"table": "registered_ontologies", "uri": uri,
                          "problem": "differing definition",
                          "expected_title": o.title,
                          "actual_title": row["title"]})

    if rismdl_registry:
        drift.extend(_rismdl_parity_drift(engine, rismdl_registry))

    ok = not drift
    report["ok"] = ok
    report["drift_count"] = len(drift)
    return ok, report


def _rismdl_parity_drift(engine, rismdl_registry: str) -> list[dict]:
    """Compare DB rows against a rismdl registry module (catches pruning
    of rismdl-managed rows/mappings by a foreign seed)."""
    import importlib.util
    from pathlib import Path

    path = Path(rismdl_registry)
    target = path / "ris_schema" / "registry.py" if path.is_dir() else path
    if not target.exists():
        return [{"table": "rismdl-registry", "uri": str(target),
                 "problem": "registry file not found"}]
    spec = importlib.util.spec_from_file_location("rismdl_registry_parity", target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    drift: list[dict] = []
    rscheme_uris = {s.uri for s in module.SCHEMES}
    actual_schemes = _scheme_rows(engine)
    for s in module.SCHEMES:
        if s.uri not in actual_schemes:
            drift.append({"table": "concept_schemes", "uri": s.uri,
                          "problem": "rismdl scheme pruned from ris DB"})

    expected_concepts = {module.concept_uri(c): c for c in module.CONCEPTS}
    actual = _concept_rows(engine)
    for uri, c in expected_concepts.items():
        row = actual.get(uri)
        if row is None:
            drift.append({"table": "concepts", "uri": uri,
                          "problem": "rismdl concept pruned from ris DB",
                          "pref_label": c.pref_label})
        elif row["pref_label"] != c.pref_label:
            drift.append({"table": "concepts", "uri": uri,
                          "problem": "rismdl concept drifted",
                          "actual_pref_label": row["pref_label"]})
    for uri, row in actual.items():
        if row["scheme_uri"] in rscheme_uris and uri not in expected_concepts:
            drift.append({"table": "concepts", "uri": uri,
                          "problem": "unknown concept under a rismdl scheme"})

    if not _mapping_pairs(engine) >= {(m.source, m.target) for m in module.MAPPINGS}:
        missing = {(m.source, m.target) for m in module.MAPPINGS} \
            - _mapping_pairs(engine)
        for source, target in sorted(missing):
            drift.append({"table": "schema_mappings",
                          "uri": f"{source}->{target}",
                          "problem": "rismdl mapping pruned from ris DB"})

    expected_ont = {o.uri: o for o in module.ONTOLOGIES}
    actual_ont = _ontology_rows(engine)
    for uri, o in expected_ont.items():
        if uri not in actual_ont:
            drift.append({"table": "registered_ontologies", "uri": uri,
                          "problem": "rismdl ontology pruned from ris DB"})
    return drift


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    push_p = sub.add_parser("push", help="upsert local vocabulary into the ris DB")
    check_p = sub.add_parser("check", help="drift report (exit 1 on drift)")
    check_p.add_argument("--rismdl-registry", default=None,
                         help="rismdl checkout or registry module for "
                              "repo-level parity")
    for p in (push_p, check_p):
        p.add_argument("--url", default=None, help="engine URL override")
        p.add_argument("--json", action="store_true", help="json output")
    args = parser.parse_args(argv)

    from sqlalchemy import create_engine

    engine = create_engine(target_url(args.url))
    try:
        if args.command == "push":
            report = push(engine)
            ok = True
        else:
            ok, report = check(engine, rismdl_registry=args.rismdl_registry)
    except Exception as exc:  # unreachable shared DB — fail loudly
        message = jsonlib.dumps({"ok": False, "error": str(exc)},
                                ensure_ascii=False)
        print(message if args.json else f"sync error: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    if args.json:
        print(jsonlib.dumps(report, ensure_ascii=False, indent=1, default=str))
    elif args.command == "push":
        counts = report["counts"]
        print(f"push: schemes={counts['schemes']} concepts={counts['concepts']} "
              f"ontologies={counts['ontologies']} (additive upserts, no delete)")
    else:
        for d in report.get("drift", []):
            print("DRIFT:", d)
        print("check:", ok)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
