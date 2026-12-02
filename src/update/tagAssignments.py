"""Unified tag-assignment store (change: adopt-rismdl-tag-schema).

Single rismdl-style store for tag assignments on all tagged item tables
(Paper, AgendaItem, File, …): relation-style rows with a ``Tag`` or
``Qualifier`` reltype, the item endpoint as a ``{item_table}_{sid}`` uid
plus the item's ``oparlKey``, registry concept URIs, scheme reference,
and per-row provenance/confidence — the PostgreSQL consolidation of the
former ``{item}_tags_assoc`` scheme splits and the kg topic path.

Frauds nothing away: ``{item}_tags``/``{item}_tags_assoc`` remain as
per-item mirrors (write-through, see ``TagManager``) so the legacy
readers keep working during transition; ``file_tags_assoc_compat``
derives the legacy association shape from the store.

URI/label resolution: ``tag_concept_labels`` carries the registry
concepts (uri -> label/kind/parent) plus runtime-synthesized labels for
unknown tags (deterministic ``paper-types#{ascii_fragment}`` URIs), so
readers always resolve exact tag strings without importing the registry.

Schema (design D3):

    tag_assignments(
      id, uid UNIQUE, reltype CHECK('Tag','Qualifier'),
      from_uid, from_oparl_key, concept_uri,
      scheme_uri NULL, scheme_label NULL,
      source CHECK(_VALID_SOURCES), confidence DEFAULT 1.0,
      qualifier_uri NULL,        -- only on Tag rows (grounded qualifier)
      created_at)
    UNIQUE (from_uid, reltype, concept_uri, scheme_uri)
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlalchemy import inspect, text

from src.db import Base, table_exists

#: provenance sources accepted on assignment rows (single authority for
#: both the store CHECK and the legacy TagManager validation)
_VALID_SOURCES = {"papertype", "oparl-keyword", "name-regex", "llm", "manual", "sysone", "llm-kg"}

STORE_TABLE = "tag_assignments"
LABELS_TABLE = "tag_concept_labels"
COMPAT_VIEW = "file_tags_assoc_compat"

from src.schema import BASE_URI, CONCEPTS, ascii_fragment  # noqa: E402


# ----------------------------------------------------------------------
# schema creation
# ----------------------------------------------------------------------





def _create_store(engine) -> None:
    if engine.dialect.name == "sqlite":
        iid = "INTEGER PRIMARY KEY AUTOINCREMENT"
        timestamp_default = "CURRENT_TIMESTAMP"
    else:
        iid = "SERIAL PRIMARY KEY"
        timestamp_default = "now()"
    sources_sql = ", ".join(f"'{s}'" for s in sorted(_VALID_SOURCES))
    stmts = [
        f"""
        CREATE TABLE IF NOT EXISTS {STORE_TABLE} (
            id {iid},
            uid VARCHAR(300) NOT NULL UNIQUE,
            reltype VARCHAR(16) NOT NULL CHECK (reltype IN ('Tag', 'Qualifier')),
            from_uid VARCHAR(300) NOT NULL,
            from_oparl_key VARCHAR(500) NOT NULL,
            concept_uri VARCHAR(300) NOT NULL,
            scheme_uri VARCHAR(300),
            scheme_label VARCHAR(64),
            source VARCHAR(32) CHECK (source IN ({sources_sql})),
            confidence REAL NOT NULL DEFAULT 1.0,
            qualifier_uri VARCHAR(300),
            created_at TIMESTAMP NOT NULL DEFAULT {timestamp_default}
        )
        """,
        f"""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_tag_assignments_row
        ON {STORE_TABLE} (from_uid, reltype, concept_uri, scheme_uri)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {LABELS_TABLE} (
            uri VARCHAR(300) PRIMARY KEY,
            label VARCHAR(500) NOT NULL,
            kind VARCHAR(16) NOT NULL,
            parent_uri VARCHAR(300)
        )
        """,
    ]
    with engine.begin() as conn:
        for stmt in stmts:
            conn.execute(text(stmt))
        refresh_labels(conn)
        _create_compat_view(conn)


def _create_compat_view(conn) -> None:
    conn.execute(text(f"DROP VIEW IF EXISTS {COMPAT_VIEW}"))
    conn.execute(text(
        f"""
        CREATE VIEW {COMPAT_VIEW} AS
        SELECT a.from_oparl_key AS oparl_key,
               l.label AS tag,
               (SELECT ql.label FROM {LABELS_TABLE} ql
                WHERE ql.uri = a.qualifier_uri) AS qualifier,
               a.scheme_label AS scheme,
               a.source AS source,
               a.confidence AS confidence
        FROM {STORE_TABLE} a
        LEFT JOIN {LABELS_TABLE} l ON l.uri = a.concept_uri
        WHERE a.reltype = 'Tag'
        """
    ))


# ----------------------------------------------------------------------
# labels
# ----------------------------------------------------------------------


def concept_uri_for_label(label: str, scheme_key: str = "paper-types") -> str:
    """Deterministic URI for a tag label under *scheme_key*.

    Registered labels map to their registry concept URI; unknown labels
    get a synthesized ``{scheme}#{ascii_fragment}`` URI so writers never
    need a vocabulary write path (new vocabulary enters via the registry
    + sync, not at assignment time).
    """
    from src.schema import concept_uri as _concept_uri, concepts_of

    for c in concepts_of(scheme_key):
        if c.pref_label == label:
            return _concept_uri(c)
    return f"{BASE_URI}/{scheme_key}#{ascii_fragment(label)}"


def refresh_labels(conn) -> int:
    """Insert the registry concepts into the label map (idempotent).

    Returns the number of rows ensured. Never deletes; runtime labels
    stay. Returns 0 on sqlite/unsupported insert targets? No — portable
    ``INSERT OR IGNORE``-style upsert below handles both dialects.
    """
    n = 0
    for c in CONCEPTS:
        uri = concept_uri_for_label(c.pref_label, c.scheme) \
            if c.scheme == "paper-types" else _registry_uri(c)
        qual_parent = None
        kind = "tag"
        if c.scheme == "tag-qualifiers":
            kind = "qualifier"
            qual_parent = c.broader_concept_id
        conn.execute(text(
            f"""
            INSERT INTO {LABELS_TABLE} (uri, label, kind, parent_uri)
            VALUES (:uri, :label, :kind, :parent)
            ON CONFLICT (uri) DO UPDATE SET
                label = EXCLUDED.label, kind = EXCLUDED.kind,
                parent_uri = EXCLUDED.parent_uri
            """
        ).bindparams(uri=uri, label=c.pref_label, kind=kind,
                     parent=qual_parent))
        n += 1
    return n


def _registry_uri(c) -> str:
    from src.schema import concept_uri, scheme

    return f"{scheme(c.scheme).uri}#{c.name}"


def register_runtime_label(conn, label: str, scheme_key: str = "paper-types") -> str:
    """Ensure a label row exists for *label* (insert-only; registry rows
    are never overwritten). Returns the concept URI."""
    uri = concept_uri_for_label(label, scheme_key)
    row = conn.execute(text(
        f"SELECT kind FROM {LABELS_TABLE} WHERE uri = :u"
    ), {"u": uri}).first()
    if row is None:
        conn.execute(text(
            f"""
            INSERT INTO {LABELS_TABLE} (uri, label, kind, parent_uri)
            VALUES (:u, :label, 'tag', :parent)
            ON CONFLICT (uri) DO NOTHING
            """
        ), {"u": uri, "label": label, "parent": None})
    return uri


def label_for_uri(conn, uri: str | None) -> str | None:
    """The stored label for a concept URI (fold of the URI fragment as
    fallback for unknown uris)."""
    if uri is None:
        return None
    row = conn.execute(text(
        f"SELECT label FROM {LABELS_TABLE} WHERE uri = :u"
    ), {"u": uri}).first()
    if row is not None:
        return row[0]
    return uri.rsplit("#", 1)[-1] if "#" in uri else uri


def label_rows(conn) -> dict[str, dict[str, Any]]:
    out = {}
    for r in conn.execute(text(
        f"SELECT uri, label, kind, parent_uri FROM {LABELS_TABLE}"
    )).all():
        out[r[0]] = {"label": r[1], "kind": r[2], "parent_uri": r[3]}
    return out


# ----------------------------------------------------------------------
# item uid resolution
# ----------------------------------------------------------------------


def uid_for_item(engine, item_table: str, oparl_key: str) -> str:
    """``{item_table}_{sid}`` uid for an item endpoint (design D3).

    Resolution: the item table's ``sid`` column when present (production
    item tables), else its ``id`` primary key (synthetic tables), else a
    deterministic digest of the oparlKey — the legacy tag system has no
    FK, so unresolved keys still get a stable uid.
    """
    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns(item_table)}
    id_col = "sid" if "sid" in cols else ("id" if "id" in cols else None)
    value = None
    if id_col is not None:
        with engine.connect() as conn:
            value = conn.execute(text(
                f'SELECT "{id_col}" FROM "{item_table}" WHERE "oparlKey" = :k'
            ), {"k": oparl_key}).scalar()
        if value is not None:
            return f"{item_table}_{value}"
    digest = hashlib.sha1(oparl_key.encode("utf-8")).hexdigest()[:12]
    return f"{item_table}_k{digest}"


def ensure_tables_declared() -> None:
    """Register the store tables on ``src.db`` Base metadata so
    ``Base.metadata.create_all`` sees them (mirror tables use their own
    path). Kept minimal — DDL goes through ``ensure_store``."""
    Base.metadata  # noqa: B018 - touch to fail fast when src.db changed


__all__ = [
    "COMPAT_VIEW",
    "LABELS_TABLE",
    "STORE_TABLE",
    "concept_uri_for_label",
    "ensure_store",
    "label_for_uri",
    "label_rows",
    "register_runtime_label",
    "refresh_labels",
    "uid_for_item",
]

# give ensure_store a real body (kept after helpers for readability)


def ensure_store(engine) -> None:
    if not table_exists(STORE_TABLE, engine=engine):
        _create_store(engine)
    else:
        with engine.begin() as conn:
            refresh_labels(conn)
    ensure_document_ext_fields(engine)


def ensure_document_ext_fields(engine) -> None:
    """Optional external-counterpart fields on the File document table
    (change: adopt-rismdl-tag-schema, design D7).

    ``ext_name``/``ext_url`` hold externally related information (e.g. a
    city open-data-portal spreadsheet counterparting a Haushalt
    document). Nullable, no population source yet (empty by default),
    never touched by enrichment passes; external anchor:
    ``dcterms:relation``. See docs/tag_vocabulary.md.
    """
    if not table_exists("File", engine=engine):
        return
    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("File")}
    stmts = []
    if "ext_name" not in cols:
        stmts.append('ALTER TABLE "File" ADD COLUMN IF NOT EXISTS ext_name VARCHAR(500)')
    if "ext_url" not in cols:
        stmts.append('ALTER TABLE "File" ADD COLUMN IF NOT EXISTS ext_url TEXT')
    if stmts:
        with engine.begin() as conn:
            for stmt in stmts:
                conn.execute(text(stmt))
