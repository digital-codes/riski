"""DB-anchored reference resolution for the windowed OParl import
(change: windowed-oparl-import).

Legacy import contracts (pgGen):
  * ``url_to_key`` only ever gained entries from entity objects that
    were literally parsed in this run's file set — a windowed run
    misses every reference to an entity crawled months earlier.
  * ``detect_relationships`` uses ``url_to_key`` to classify fields as
    single-FK / association links; an unregistered URL falls back to a
    scalar column, which would silently drop the FK refresh of
    window entities and (re)derive shrink-prone geometry.

This module closes that gap from the DATABASE: every main-table row
carries the FULL raw OParl payload in its ``data`` JSONB column
(pgGen.py writes it verbatim; Person payloads only carry the
name-redaction restriction inside ``Person_meta`` — resolution
irrelevant). A window reference to an already-ingested entity is
therefore materialized back into the in-memory ``Entity`` model
recursively (embedded sub-entities register through the SAME
``collect_entities_from_obj`` path as file parsing), keeping:

  * window files → DB ``data`` payload → (rare) loud counted miss

Steady-state guarantee (spec): the crawl cache is never enumerated;
the update reads only its window files plus DB state.

Owner decision 2026-12-31: pgGen runs windowed by default and touches
``RISKI_DATA_DIR`` only for items that do not resolve from the DB.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Set, Tuple

logger = logging.getLogger(__name__)


class WindowResolver:
    """Collects window references that the file pass could not resolve
    and seeds them from the DB. One instance per import run."""

    def __init__(self, engine, miss_budget: int = 200):
        self.engine = engine
        self.miss_budget = miss_budget
        # distinct reference URLs probed against the DB
        self.probed: Set[str] = set()
        self.db_hits: Set[str] = set()
        self.db_misses: Set[str] = set()
        # URLs that mirror an entity Id but no row exists (counted, loud)
        self.lazy_candidates: Set[str] = set()
        self._tables: list[str] | None = None

    def _all_tables(self) -> list[str]:
        """Main-import tables (deterministic; the ones with an
        ``oparlId`` column). Cached per run."""
        if self._tables is None:
            from sqlalchemy import text

            with self.engine.connect() as conn:
                rows = conn.execute(text(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE column_name = 'oparlId'")).fetchall()
            self._tables = sorted(r[0] for r in rows)
        return self._tables

    def _lookup(self, table: str, url: str) -> Dict[str, Any] | None:
        """Raw payload row for ``url`` on ``table`` (oparlId unique
        index) — None when absent. Never raises into the walk."""
        from sqlalchemy import text

        try:
            with self.engine.connect() as conn:
                row = conn.execute(
                    text(
                        f'SELECT "data" FROM "{table}" '
                        'WHERE "oparlId" = :u LIMIT 1'
                    ),
                    {"u": url},
                ).mappings().first()
            return dict(row) if row else None
        except Exception as exc:  # noqa: BLE001 - resolution is best-effort
            logger.warning(
                "window-resolver: lookup failed on %s for %s: %s",
                table, url, exc)
            return None

    def seed_unresolved(self, entities: Dict, url_to_key: Dict) -> Dict[str, Any]:
        """Scan the window entities for reference URLs that PASS 1 could
        not register and pull their payloads from the DB.

        URLs whose path does NOT resolve to any ingested oparlId behave
        exactly like under the legacy full scan (url_to_key unset — describes
        a non-entity URL or an entity never ingested; the field falls back to
        a scalar column, which is intended). Only genuinely missing entity
        references that the resolver could NOT snapshot get counted in
        ``db_misses``/``lazy_candidates``.
        """
        from src.pgGen import (
            Entity, EntityKey, collect_entities_from_obj, _modified_ts,
        )

        candidates = self._candidate_urls(entities, url_to_key)
        for url in sorted(candidates):
            if url in self.probed:
                continue
            self.probed.add(url)
            table, row = self._table_lookup(url)
            if row is None:
                self.db_misses.add(url)
                continue
            self.db_hits.add(url)
            source = f"db:{url}"
            local_entities: Dict[EntityKey, Entity] = {}
            local_url_to_key: Dict[str, EntityKey] = {}
            collect_entities_from_obj(
                row["data"], local_entities, local_url_to_key,
                source_file=source, path="$")
            # same merge rule as pass1_collect (newer ``modified`` wins)
            for key, ent in local_entities.items():
                existing = entities.get(key)
                if existing is None:
                    entities[key] = ent
                else:
                    existing.sources.add(source)
                    existing_ts = _modified_ts(existing.raw)
                    incoming_ts = _modified_ts(ent.raw)
                    if incoming_ts is not None and (
                            existing_ts is None or incoming_ts > existing_ts):
                        existing.raw = ent.raw
                for url2, key2 in local_url_to_key.items():
                    url_to_key.setdefault(url2, key2)
            # the reference itself must classify as a link target even when
            # its payload embeds nothing: the entity's OWN id is registered
            # by collect above — assert + repair to be robust against odd
            # payload shapes lacking their self-id
            table_name = self._table_for_url(url)
            if url not in url_to_key and table_name is not None:
                oparl_key = url.rsplit("/", 1)[-1]
                fk_key = EntityKey(table=table_name, oparl_id=url,
                                   oparl_key=oparl_key)
                url_to_key[url] = fk_key
        miss_rate_note = ""
        if len(self.db_misses) > self.miss_budget:
            # escalation only — the import itself is unaffected: URLs
            # without a DB row behave like under the legacy scan (field
            # falls back to scalar classification; the raw stays in the
            # `data` payload)
            miss_rate_note = (
                f"window-resolver: {len(self.db_misses)} distinct reference "
                "URLs have no DB row (budget "
                f"{self.miss_budget}); sample: "
                f"{sorted(self.db_misses)[:5]} — consider a legacy full "
                "import (RISKI_PGEN_IMPORT_SCOPE=legacy) to backfill")
            logger.warning(miss_rate_note)
        return {
            "probed": len(self.probed),
            "db_hits": len(self.db_hits),
            "db_misses": len(self.db_misses),
            "miss_note": miss_rate_note,
        }

    def _candidate_urls(self, entities: Dict, url_to_key: Dict) -> Set[str]:
        """URL-shaped values mentioned inside window raws that PASS 1
        left unresolved (i.e. every reference to a NOT-in-window
        entity). Embedded objects are already covered by ``url_to_key``.
        """
        out: Set[str] = set()

        def _visit(value: Any) -> None:
            if isinstance(value, str):
                if value.startswith(("http://", "https://")) and \
                        value not in url_to_key and \
                        value not in self.probed:
                    out.add(value)
            elif isinstance(value, dict):
                for k, v in value.items():
                    if k in ("id", "type"):
                        # ids ARE registered by the pass-1 collector
                        continue
                    _visit(v)
            elif isinstance(value, (list, tuple)):
                for v in value:
                    _visit(v)

        for ent in entities.values():
            _visit(ent.raw)
        return out

    # ------------------------------------------------------------------
    # table mapping for a URL: the ingestion tables carry ``oparlId``
    # indexes — probe them in a deterministic order derived from the URL
    # path segments (collection hint first, main-table fallback).
    # ------------------------------------------------------------------
    def _table_lookup(self, url: str) -> Tuple[str | None, Dict[str, Any] | None]:
        from sqlalchemy import text as _t

        # fast path: probe the table whose name is IN the URL path
        # (e.g. .../papers/vo/55263 → Paper). The mapping below keeps
        # URL collection names → main-table names.
        _URL_COLUMN_HINT = {
            "papers": "Paper", "meetings": "Meeting", "agendaitems": "AgendaItem",
            "consultations": "Consultation", "files": "File", "people": "Person",
            "memberships": "Membership", "organizations": "Organization",
            "locations": "Location", "system": None, "bodies": None,
        }
        segs = [s.strip().lower() for s in url.split("/") if s.strip()]
        hint = None
        for s in segs:
            if s in _URL_COLUMN_HINT:
                hint = _URL_COLUMN_HINT[s]
                break
        order = ([hint] if hint else []) + self._all_tables()
        for table in order:
            if not table:
                continue
            row = self._lookup(table, url)
            if row is not None:
                return table, row
        return None, None

    def _table_for_url(self, url: str) -> str | None:
        table, _ = self._table_lookup(url)
        return table


共享 = None
