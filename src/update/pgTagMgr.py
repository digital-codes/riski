"""
TagManager — unified PostgreSQL helper (migrated to src).

Original implementation lived in ``src/pgTagMgr.py`` and instantiated its own
SQLAlchemy engine per instance.  The refactored version uses the shared
``src.db`` module for engine creation, session handling and table existence
checks.  The public API is identical to the original; only the constructor
gained an optional ``engine`` argument (defaulting to the shared engine).

Change ``adopt-rismdl-tag-schema``: the authoritative store is the unified
rismdl-style assignment table ``tag_assignments`` (relation-style rows over
registry concept URIs, single table for all item types, per-row
scheme/source/confidence, write-time (tag, qualifier) pair validation via
the local registry).  The per-item ``{item}_tags``/``{item}_tags_assoc``
tables remain as write-through mirrors for the legacy table contract
(created on demand; the freeze step in the rollout excludes production
item tables from mirroring).  Readers query the store — the compat view
``file_tags_assoc_compat`` exposes the legacy association shape.
"""

from __future__ import annotations

# Dual-mode import support: allow running this file directly as a script
# (``python src/<name>.py``) as well as importing it as ``src.<name>``.
try:
    import _bootstrap  # noqa: F401  (script mode: puts repo root on sys.path)
except ImportError:
    pass

from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import (
    Column,
    ForeignKey,
    Integer,
    Float,
    String,
    Table,
    delete,
    exists,
    inspect,
    select,
    text,
)
from sqlalchemy.orm import sessionmaker

# ----------------------------------------------------------------------
# Shared DB utilities
# ----------------------------------------------------------------------
from src.db import get_engine, Base, table_exists
from src.schema import BASE_URI, scheme_key_for, validate_pair
from src.update import tagAssignments as TA
from src.update.tagAssignments import _VALID_SOURCES

# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------
_ID_COL = Column("id", Integer, primary_key=True, autoincrement=True)
_TAG_NAME_COL = Column("tag", String(255), nullable=False, unique=True)
_OPAL_KEY_COL = "oparlKey"

# Provenance columns on association rows (additive on-demand migration):
# facet scheme, derivation source, confidence.
_VALID_SOURCES = {"papertype", "oparl-keyword", "name-regex", "llm", "manual", "sysone", "llm-kg"}


def _make_tag_table(name: str) -> Table:
    """Build a ``Table`` for the tag entity.

    Columns are created fresh per call: module-level ``Column`` objects can
    only be assigned to a single ``Table``, which breaks constructing tag
    tables for multiple item tables in one process.
    """
    return Table(
        name,
        Base.metadata,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("tag", String(255), nullable=False, unique=True),
        extend_existing=True,
    )


def _make_assoc_table(tag_table_name: str, item_table_name: str) -> Table:
    """Build the many-to-many association mirror table.

    The item's ``oparlKey`` column is *not* a foreign key because the item
    table is external and is never touched by the tag manager.
    """
    assoc_name = f"{tag_table_name}_assoc"
    return Table(
        assoc_name,
        Base.metadata,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column(
            "tag_id",
            Integer,
            ForeignKey(f"{tag_table_name}.id", ondelete="CASCADE"),
            nullable=False,
        ),
        Column("oparl_key", String(500), nullable=False),
        # Fresh Column objects per call — see _make_tag_table.
        Column("scheme", String(64), nullable=True),
        Column("source", String(32), nullable=True),
        Column("confidence", Float, nullable=False, server_default="1.0"),
        extend_existing=True,
    )


class TagManager:
    """Manage tags for an external item table over PostgreSQL.

    Backed by the unified assignment store (``tag_assignments``) with a
    write-through mirror into the per-item association tables for the
    legacy contract.  ``engine`` is optional – if omitted the singleton
    engine from ``src.db`` is used.  The public API is unchanged from the
    original ``src/pgTagMgr.py``.
    """

    #: production freeze (rollout task 5.2): legacy ``{item}_tags(_assoc)``
    #: tables are read-only after the migration — item tables listed here
    #: reject mirror writes (legacy writes raise, store writes continue).
    _MIRROR_EXCLUDED: set[str] = {"File", "Paper", "AgendaItem"}

    def __init__(
        self,
        item_table: str,
        tags: Optional[List[str]] = None,
        engine=None,
    ) -> None:
        self._engine = engine or get_engine()
        self._session_factory = sessionmaker(bind=self._engine)
        self._item_table_name = item_table

        # Derive table names from the item table name.
        self._tag_table_name = f"{item_table}_tags"
        self._assoc_table_name = f"{self._tag_table_name}_assoc"
        self._uid_prefix = f"{item_table}_"

        # ---- Validate that the item table exists -------------------------
        if not table_exists(item_table, engine=self._engine):
            raise ValueError(
                f"Item table {item_table!r} does not exist in the database."
            )

        # ---- Build (or reflect) tag + assoc tables -----------------------
        # Frozen item tables carry NO mirror: the store is authoritative
        # and the legacy tables may have been retired (schema tag_retired)
        if self._item_table_name in self._MIRROR_EXCLUDED:
            self._tag_table = None
            self._assoc_table = None
            TA.ensure_store(self._engine)
            return
        if tags is not None:
            # Create tables and seed them with the provided tags.
            self._tag_table = _make_tag_table(self._tag_table_name)
            self._assoc_table = _make_assoc_table(
                self._tag_table_name, item_table
            )
            Base.metadata.create_all(self._engine, checkfirst=True)
            self._ensure_tags_exist(tags)
        else:
            # Reflect existing tables.
            if not table_exists(self._tag_table_name, engine=self._engine):
                raise ValueError(
                    f"Tag table {self._tag_table_name!r} not found; "
                    "provide a tag list to create it."
                )
            if not table_exists(self._assoc_table_name, engine=self._engine):
                raise ValueError(
                    f"Association table {self._assoc_table_name!r} not found; "
                    "provide a tag list to create it."
                )
            self._tag_table = _make_tag_table(self._tag_table_name)
            self._assoc_table = _make_assoc_table(
                self._tag_table_name, item_table
            )
            Base.metadata.create_all(self._engine, checkfirst=True)

        self._migrate_assoc_columns()
        TA.ensure_store(self._engine)

    def _migrate_assoc_columns(self) -> None:
        """Add the provenance columns to existing association tables.

        ``create_all`` never alters existing tables, so previously created
        ``*_tags_assoc`` tables are migrated on demand with additive
        ``ADD COLUMN IF NOT EXISTS`` statements. New tables already carry
        the columns; the guard keeps that case a cheap no-op.
        """
        insp = inspect(self._engine)
        cols = {c["name"] for c in insp.get_columns(self._assoc_table_name)}
        stmts = []
        if "scheme" not in cols:
            stmts.append(f'ALTER TABLE "{self._assoc_table_name}" ADD COLUMN IF NOT EXISTS scheme VARCHAR(64)')
        if "source" not in cols:
            stmts.append(f'ALTER TABLE "{self._assoc_table_name}" ADD COLUMN IF NOT EXISTS source VARCHAR(32)')
        if "confidence" not in cols:
            stmts.append(
                f'ALTER TABLE "{self._assoc_table_name}" ADD COLUMN IF NOT EXISTS confidence REAL NOT NULL DEFAULT 1.0'
            )
        if stmts:
            with self._engine.begin() as conn:
                for stmt in stmts:
                    conn.execute(text(stmt))

    # ------------------------------------------------------------------
    # scheme handling
    # ------------------------------------------------------------------

    def _scheme_triple(self, scheme: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
        """(scheme_uri, scheme_label, scheme_key) for an API-level scheme.

        ``scheme_label`` preserves the caller's name byte for byte (legacy
        names like ``document-type`` or new registry names like
        ``paper-types``); ``scheme_uri`` is set only for registry-known
        scheme keys.
        """
        if scheme is None:
            return None, None, None
        key = scheme_key_for(scheme)
        try:
            uri = f"{BASE_URI}/{key}"
            from src.schema import scheme as _scheme

            _scheme(key)  # raises KeyError for unknown local schemes
        except KeyError:
            return None, scheme, None
        return uri, scheme, key

    @staticmethod
    def _scheme_filter(scheme_column, scheme: Optional[str]):
        """No-op for ``scheme=None`` (all associations); equality otherwise.

        Matches either the stored label (caller-level name) or the
        registry scheme URI, so queries in both vocabularies work.
        """
        if scheme is None:
            return []
        from src.schema import BASE_URI as _B

        return [
            (scheme_column == scheme)
            | (scheme_column == f"{_B}/{scheme_key_for(scheme)}")
        ]

    def _item_exists_sql(self) -> str:
        """Clause restricting rows to items that still exist in the bound
        item table (the store is global and never pruned when an item
        table is recreated — this reproduces the per-table legacy scope)."""
        return (
            f" AND EXISTS (SELECT 1 FROM \"{self._item_table_name}\" it "
            "WHERE it.\"oparlKey\" = a.from_oparl_key)"
        )

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    def add_tags(
        self,
        oparl_key: str,
        tags: List[str],
        scheme: Optional[str] = None,
        source: Optional[str] = None,
        confidence: float = 1.0,
        qualifier: Optional[str] = None,
        store_only: bool = False,
        refresh: bool = False,
    ) -> None:
        """Associate one or more tags with an item identified by *oparl_key*.

        Tags that are not already in the tag table are inserted first.
        Duplicate associations (one stable row per item/concept/scheme)
        are silently ignored *unless* *refresh* is set — with
        ``refresh=True`` the existing row's ``source``/``confidence``/
        ``qualifier`` values update in place (change:
        kg-store-postgres-cutover — the legacy backfill re-publishes the
        SQLite source's fresh values over historical ones). When *scheme*
        is given, the association is scheme-scoped: the same tag name may
        exist under several schemes as separate associations.

        *source* must be one of ``_VALID_SOURCES`` (papertype, oparl-keyword,
        name-regex, llm, manual, sysone, llm-kg) or None; *confidence*
        defaults to 1.0. *qualifier* (optional) is written onto the tag
        assignment; under the file-tags scheme it MUST form a legal
        (tag, qualifier) pair validated against the registry broader links —
        undefined pairs are rejected (value error naming the pair).

        For a frozen item table (legacy tables read-only), *store_only*
        MUST be passed True explicitly — otherwise the call raises, so
        unnoticed legacy writers fail loudly (rollout freeze contract).
        """
        if source is not None and source not in _VALID_SOURCES:
            raise ValueError(
                f"Invalid tag source {source!r}; expected one of {sorted(_VALID_SOURCES)}"
            )
        if not 0.0 <= confidence <= 1.0:
            raise ValueError(f"confidence must be within [0, 1], got {confidence!r}")

        scheme_uri, scheme_label, scheme_key = self._scheme_triple(scheme)
        # canonical label: the registry scheme key when mapped (kg-topic ->
        # file-tags, document-type -> paper-types); uniqueness lives on
        # (from_uid, reltype, concept_uri, scheme_uri), so mixed labels
        # would split rows - canonical labels keep one row per concept.
        canonical_label = scheme_key if scheme_key in ("paper-types", "file-tags") else scheme_label
        frozen = self._item_table_name in self._MIRROR_EXCLUDED
        if frozen and not store_only:
            raise RuntimeError(
                f"legacy tag tables for {self._item_table_name!r} are frozen "
                "read-only (change: adopt-rismdl-tag-schema); pass "
                "store_only=True for assignment-store writes")
        if not frozen:  # frozen tables: catalog is read-only, labels only
            self._ensure_tags_exist(tags)
        tag_ids = [] if frozen else self._resolve_tag_ids(tags)
        row_sources = tag_ids if tag_ids else [None] * len(tags)
        with self._session_factory() as session:
            item_uid = TA.uid_for_item(self._engine, self._item_table_name, oparl_key)
            for tag, tid in zip(tags, row_sources):
                # resolve the concept + validate the pair (registry authority);
                # register_runtime_label returns the concept URI in all cases
                # (registered labels resolve, unknown labels synthesize
                #  deterministically and enter the label map insert-only)
                if scheme_key == "file-tags":
                    concept_uri = TA.concept_uri_for_label(tag, "file-tags")
                    qualifier_uri = validate_pair(tag, qualifier) if qualifier else None
                else:
                    concept_uri = TA.register_runtime_label(
                        session, tag, scheme_key or "paper-types")
                    qualifier_uri = TA.register_runtime_label(
                        session, qualifier, scheme_key or "paper-types") \
                        if qualifier else None
                # mirror write (legacy contract) unless frozen; frozen
                # tables carry no tag_id (catalog read-only) — store only
                if tid is not None:
                    dup_filter = [
                        self._assoc_table.c.tag_id == tid,
                        self._assoc_table.c.oparl_key == oparl_key,
                    ]
                    if scheme is None:
                        dup_filter.append(self._assoc_table.c.scheme.is_(None))
                    else:
                        dup_filter.append(self._assoc_table.c.scheme == scheme)
                    already = session.execute(
                        select(exists().where(*dup_filter))
                    ).scalar()
                    if not already:
                        session.execute(
                            self._assoc_table.insert().values(
                                tag_id=tid,
                                oparl_key=oparl_key,
                                scheme=scheme,
                                source=source,
                                confidence=confidence,
                            )
                        )
                # authoritative store write (relation-style, first-wins)
                existing = session.execute(
                    text(
                        f"""
                        SELECT 1 FROM {TA.STORE_TABLE}
                        WHERE from_uid = :uid AND reltype = 'Tag'
                          AND concept_uri = :curi
                          AND ((:suri IS NOT NULL AND "scheme_uri" = :suri)
                               OR (:suri IS NULL AND "scheme_uri" IS NULL
                                   AND "scheme_label" IS NOT DISTINCT FROM :clabel))
                        LIMIT 1
                        """
                    ),
                    {"uid": item_uid, "curi": concept_uri,
                     "suri": scheme_uri, "clabel": canonical_label},
                ).first()
                if existing is None:
                    session.execute(
                        text(
                            f"""
                            INSERT INTO {TA.STORE_TABLE}
                                (uid, reltype, from_uid, from_oparl_key, concept_uri,
                                 scheme_uri, scheme_label, source, confidence, qualifier_uri)
                            VALUES (:rowid_uid, 'Tag', :fuid, :okey, :curi,
                                    :suri, :clabel, :source, :conf, :quri)
                            """
                        ),
                        {
                            "rowid_uid": f"tag_assignment_{uuid4hex()}",
                            "fuid": item_uid,
                            "okey": oparl_key,
                            "curi": concept_uri,
                            "suri": scheme_uri,
                            "clabel": canonical_label,
                            "source": source,
                            "conf": confidence,
                            "quri": qualifier_uri,
                        },
                    )
                elif refresh:
                    # value refresh on the SAME stable row (one row per
                    # (item, concept, scheme); the source value updates
                    # in place — change kg-store-postgres-cutover: the
                    # legacy backfill re-publishes the SQLite source's
                    # fresh values over historical ones)
                    session.execute(
                        text(
                            f"""
                            UPDATE {TA.STORE_TABLE}
                            SET source = :source, confidence = :conf,
                                qualifier_uri = :quri
                            WHERE from_uid = :uid AND reltype = 'Tag'
                              AND concept_uri = :curi
                              AND ((:suri IS NOT NULL AND "scheme_uri" = :suri)
                                   OR (:suri IS NULL AND "scheme_uri" IS NULL
                                       AND "scheme_label" IS NOT DISTINCT FROM :clabel))
                            """
                        ),
                        {
                            "uid": item_uid,
                            "curi": concept_uri,
                            "suri": scheme_uri,
                            "clabel": canonical_label,
                            "source": source,
                            "conf": confidence,
                            "quri": qualifier_uri,
                        },
                    )
            session.commit()

    def find_items_with_all_tags(
        self, tags: List[str], scheme: Optional[str] = None
    ) -> List[str]:
        """Return ``oparlKey`` values of items that have **every** tag listed.

        Uses ``GROUP BY`` / ``HAVING`` counting for correctness. With
        *scheme* set, only associations under that scheme count.
        """
        if not tags:
            return []
        ITEM_EXISTS = self._item_exists_sql()
        labels = list(dict.fromkeys(tags))
        placeholders = ", ".join(f":l{i}" for i in range(len(labels)))
        params: dict[str, Any] = {f"l{i}": lbl for i, lbl in enumerate(labels)}
        params["pfx"] = self._uid_prefix + "%"
        params["ntags"] = len(labels)
        extra = ""
        if scheme is not None:
            extra = " AND (a.scheme_label = :scm OR a.scheme_uri = :suri)"
            params["scm"] = scheme
            params["suri"] = f"{BASE_URI}/{scheme_key_for(scheme)}"
        stmt = text(
            f"""
            SELECT a.from_oparl_key
            FROM {TA.STORE_TABLE} a
            LEFT JOIN {TA.LABELS_TABLE} l ON l.uri = a.concept_uri
            WHERE a.reltype = 'Tag'
              AND a.from_uid LIKE :pfx
              {ITEM_EXISTS}
              AND l.label IN ({placeholders}){extra}
            GROUP BY a.from_oparl_key
            HAVING count(DISTINCT l.label) = :ntags
            """
        )
        with self._session_factory() as session:
            return [row[0] for row in session.execute(stmt, params).all()]

    def find_items_with_any_tag(
        self, tags: List[str], scheme: Optional[str] = None
    ) -> List[str]:
        """Return ``oparlKey`` values of items that have **any** of the tags.

        With *scheme* set, only associations under that scheme count.
        """
        if not tags:
            return []
        ITEM_EXISTS = self._item_exists_sql()
        labels = list(dict.fromkeys(tags))
        placeholders = ", ".join(f":l{i}" for i in range(len(labels)))
        params = {f"l{i}": lbl for i, lbl in enumerate(labels)}
        params["pfx"] = self._uid_prefix + "%"
        extra = ""
        if scheme is not None:
            extra = " AND (a.scheme_label = :scm OR a.scheme_uri = :suri)"
            params["scm"] = scheme
            params["suri"] = f"{BASE_URI}/{scheme_key_for(scheme)}"
        stmt = text(
            f"""
            SELECT DISTINCT a.from_oparl_key
            FROM {TA.STORE_TABLE} a
            LEFT JOIN {TA.LABELS_TABLE} l ON l.uri = a.concept_uri
            WHERE a.reltype = 'Tag'
              AND a.from_uid LIKE :pfx
              {ITEM_EXISTS}
              AND l.label IN ({placeholders}){extra}
            """
        )
        with self._session_factory() as session:
            return [row[0] for row in session.execute(stmt, params).all()]

    def get_tags_for_item(
        self, oparl_key: str, scheme: Optional[str] = None
    ) -> List[str]:
        """Return all tag names associated with the given item (sorted).

        With *scheme* set, only tags associated under that scheme are
        returned.
        """
        with self._session_factory() as session:
            labels = self._labels_for_item(session, oparl_key, scheme)
        return sorted(labels)

    def _labels_for_item(
        self, session, oparl_key: str, scheme: Optional[str]
    ) -> list[str]:
        ITEM_EXISTS = self._item_exists_sql()
        params: dict[str, Any] = {"uid": self._uid_prefix + "%", "ok": oparl_key}
        extra = ""
        if scheme is not None:
            extra = " AND (a.scheme_label = :scm OR a.scheme_uri = :suri)"
            params["scm"] = scheme
            params["suri"] = f"{BASE_URI}/{scheme_key_for(scheme)}"
        rows = session.execute(
            text(
                f"""
                SELECT COALESCE(l.label, a.concept_uri) AS label
                FROM {TA.STORE_TABLE} a
                LEFT JOIN {TA.LABELS_TABLE} l ON l.uri = a.concept_uri
                WHERE a.reltype = 'Tag'
                  AND a.from_uid LIKE :uid
                  AND a.from_oparl_key = :ok
                  {ITEM_EXISTS}{extra}
                ORDER BY 1
                """
            ),
            params,
        ).all()
        return [r[0] for r in rows]

    def get_tag_details_for_item(
        self, oparl_key: str, scheme: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Return association metadata for the item's tags.

        Each entry has ``tag``, ``scheme``, ``source`` and ``confidence``;
        legacy rows yield ``scheme=None``, ``source=None``, ``confidence=1.0``.
        """
        ITEM_EXISTS = self._item_exists_sql()
        params: dict[str, Any] = {"uid": self._uid_prefix + "%", "ok": oparl_key}
        extra = ""
        if scheme is not None:
            extra = " AND (a.scheme_label = :scm OR a.scheme_uri = :suri)"
            params["scm"] = scheme
            params["suri"] = f"{BASE_URI}/{scheme_key_for(scheme)}"
        with self._session_factory() as session:
            rows = session.execute(
                text(
                    f"""
                    SELECT COALESCE(l.label, a.concept_uri) AS tag,
                           a.scheme_label AS scheme,
                           a.source AS source,
                           a.confidence AS confidence
                    FROM {TA.STORE_TABLE} a
                    LEFT JOIN {TA.LABELS_TABLE} l ON l.uri = a.concept_uri
                    WHERE a.reltype = 'Tag'
                      AND a.from_uid LIKE :uid
                      AND a.from_oparl_key = :ok{extra}
                    {ITEM_EXISTS}
                    ORDER BY 1
                    """
                ),
                params,
            ).all()
        # legacy name round-trip: when the caller queried a legacy scheme
        # name (e.g. document-type) rows carrying its canonical label
        # (paper-types) display under the caller's name
        from src.schema import LEGACY_SCHEME_NAMES as _LSN

        legacy_of = {v: k for k, v in _LSN.items()}
        if scheme is not None:
            rows = [
                (t, scheme if legacy_of.get(sc) == scheme else sc,
                 src, conf)
                for t, sc, src, conf in rows
            ]
        return [
            {"tag": r[0], "scheme": r[1], "source": r[2], "confidence": r[3]}
            for r in rows
        ]

    def add_tags_to_catalog(self, tags: List[str]) -> None:
        """Add new tag names to the tag catalog (if not already present).

        Frozen tables: registry label registration only (no catalog DML).
        """
        if self._item_table_name in self._MIRROR_EXCLUDED:
            with self._session_factory() as session:
                for tag in tags:
                    TA.register_runtime_label(session, tag, "paper-types")
                session.commit()
            return
        self._ensure_tags_exist(tags)
        with self._session_factory() as session:
            for tag in tags:
                TA.register_runtime_label(session, tag, "paper-types")
            session.commit()

    def remove_tags_from_catalog(self, tags: List[str]) -> None:
        """Remove tag names **and** all their associations from the database."""
        frozen = self._item_table_name in self._MIRROR_EXCLUDED
        tag_ids = [] if frozen else self._resolve_tag_ids(tags)
        with self._session_factory() as session:
            if tag_ids:
                # Remove associations first (FK cascade should handle this, but
                # we are explicit to support databases without FK enforcement).
                session.execute(
                    delete(self._assoc_table).where(
                        self._assoc_table.c.tag_id.in_(tag_ids)
                    )
                )
                session.execute(
                    delete(self._tag_table).where(
                        self._tag_table.c.id.in_(tag_ids)
                    )
                )
            # authoritative store: drop Tag rows (either scheme) for these
            # labels plus Qualifier evidence rows hanging off them
            labels = list(dict.fromkeys(tags))
            ph = ", ".join(f":t{i}" for i in range(len(labels)))
            params = {f"t{i}": lbl for i, lbl in enumerate(labels)}
            params["pfx"] = self._uid_prefix + "%"
            session.execute(
                text(
                    f"""
                    DELETE FROM {TA.STORE_TABLE}
                    WHERE from_uid LIKE :pfx
                      AND reltype = 'Tag'
                      AND concept_uri IN (
                          SELECT uri FROM {TA.LABELS_TABLE}
                          WHERE label IN ({ph}) AND kind = 'tag')
                    """
                ),
                params,
            )
            session.execute(
                text(
                    f"""
                    DELETE FROM {TA.STORE_TABLE}
                    WHERE from_uid LIKE :pfx
                      AND reltype = 'Qualifier'
                      AND concept_uri IN (
                          SELECT uri FROM {TA.LABELS_TABLE}
                          WHERE parent_uri IN (
                              SELECT uri FROM {TA.LABELS_TABLE}
                              WHERE label IN ({ph}) AND kind = 'tag'))
                    """
                ),
                params,
            )
            session.commit()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _ensure_tags_exist(self, tags: Sequence[str]) -> None:
        """Insert tags that are not yet in the tag table (idempotent)."""
        with self._session_factory() as session:
            for tag in tags:
                already = session.execute(
                    select(exists().where(self._tag_table.c.tag == tag))
                ).scalar()
                if not already:
                    session.execute(self._tag_table.insert().values(tag=tag))
            session.commit()

    def _resolve_tag_ids(self, tags: Sequence[str]) -> List[int]:
        """Return the primary key values for the given tag names."""
        if not tags:
            return []
        stmt = (
            select(self._tag_table.c.id)
            .where(self._tag_table.c.tag.in_(tags))
        )
        with self._session_factory() as session:
            return [row[0] for row in session.execute(stmt).all()]


def uuid4hex() -> str:
    """Short unique suffix for store row uids (python-generated so the DDL
    stays portable across engines)."""
    import uuid as _uuid

    return _uuid.uuid4().hex[:16]
