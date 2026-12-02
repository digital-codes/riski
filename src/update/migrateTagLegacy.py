"""Legacy tag-data migration into the unified assignment store
(change: adopt-rismdl-tag-schema).

Moves association data into ``tag_assignments``:

- ``File_tags_assoc`` rows of both schemes: ``document-type`` rows land
  under the registry ``paper-types`` scheme URI, ``kg-topic`` rows under
  ``file-tags``; per-row ``source``/``confidence`` preserved;
- grounded kg qualifiers (``kg_doc_qualifiers``): the strongest-confidence
  qualifier per (file, tag) grounds the Tag row's ``qualifier_uri``;
  remaining rows persist as ``Qualifier``-reltype evidence rows — no
  evidence is dropped.

Contract (spec: legacy migration mapping + execution contract):

- dry-run by default, apply only with the explicit flag,
- upsert on a stable key ``(from_uid, reltype, concept_uri, scheme_uri)`` —
  re-runs never duplicate,
- item identifiers resolved before writing; apply-mode aborts listing
  unresolved items,
- per-source row counts verified against the legacy tables.

Usage::

    python -m src.update.migrateTagLegacy            # dry run, prints plan
    python -m src.update.migrateTagLegacy --apply    # write + verify
    python -m src.update.migrateTagLegacy --limit 50 [--apply]
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from typing import Any, Sequence

from sqlalchemy import MetaData, Table, inspect, select, text
from sqlalchemy.engine import Engine

from src.db import get_engine
from src.schema import (
    concept_for_tag,
    concept_uri,
    concepts_of,
    validate_pair,
)
from src.update.tagAssignments import (
    LABELS_TABLE,
    STORE_TABLE,
)

#: legacy scheme value -> registry scheme key (migration scope)
LEGACY_SCHEME_MAP = {
    "document-type": "paper-types",
    "kg-topic": "file-tags",
}


# ----------------------------------------------------------------------
# strict item resolution (spec: abort apply-mode on unresolved items)
# ----------------------------------------------------------------------


def _legacy_table(engine, name: str):
    """Load a legacy table from public, falling back to the retirement
    schema (``tag_retired``) after the tables have been moved there."""
    if inspect(engine).has_table(name):
        return Table(name, MetaData(), autoload_with=engine)
    if inspect(engine).has_table(name, schema="tag_retired"):
        return Table(name, MetaData(), schema="tag_retired",
                     autoload_with=engine)
    raise ValueError(f"legacy table {name!r} not found (public/tag_retired)")


def resolve_sids(engine: Engine, item_table: str) -> dict[str, Any]:
    """oparlKey -> sid for one item table (full table read)."""
    tbl = Table(item_table, MetaData(), autoload_with=engine)
    out = {}
    with engine.connect() as conn:
        for row in conn.execute(select(tbl.c.sid, tbl.c.oparlKey)):
            out[row[1]] = row[0]
    return out


# ----------------------------------------------------------------------
# planning: association rows
# ----------------------------------------------------------------------


def plan_assoc_rows(engine: Engine, item_table: str = "File") -> dict:
    """Build store-row plans from ``{item}_tags_assoc`` (both schemes)."""
    tbl = _legacy_table(engine, f"{item_table}_tags")
    assoc = _legacy_table(engine, f"{item_table}_tags_assoc")

    label_maps = {
        "paper-types": {c.pref_label: concept_uri(c)
                        for c in concepts_of("paper-types")},
        "file-tags": {c.pref_label: concept_uri(c)
                      for c in concepts_of("file-tags")},
    }
    sids = resolve_sids(engine, item_table)
    plans, misses, excluded = [], [], []
    counts = {}
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                assoc.c.oparl_key, assoc.c.scheme, assoc.c.source,
                assoc.c.confidence, tbl.c.tag,
            ).select_from(assoc.join(tbl, assoc.c.tag_id == tbl.c.id))
        ).all()
    for oparl_key, scheme, source, confidence, tag in rows:
        counts[scheme or "(none)"] = counts.get(scheme or "(none)", 0) + 1
        if oparl_key not in sids:
            misses.append({"oparl_key": oparl_key, "tag": tag,
                           "scheme": scheme, "reason": "item unresolved"})
            continue
        scheme_key = LEGACY_SCHEME_MAP.get(scheme)
        if scheme_key is None:
            excluded.append({"oparl_key": oparl_key, "tag": tag,
                             "scheme": scheme, "reason": "unknown scheme"})
            continue
        if tag not in label_maps[scheme_key]:
            # not registry vocabulary (historical un-gated LLM singletons
            # like Spam/unverstaendlich) — excluded, never blocking
            excluded.append({"oparl_key": oparl_key, "tag": tag,
                             "scheme": scheme, "reason": "tag not in registry"})
            continue
        plans.append({
            "uid": f"tagassignment_{uuid.uuid4().hex[:16]}",
            "reltype": "Tag",
            "from_uid": f"{item_table}_{sids[oparl_key]}",
            "from_oparl_key": oparl_key,
            "concept_uri": label_maps[scheme_key][tag],
            "scheme_uri": f"https://ris-ki.de/ris/{scheme_key}",
            "scheme_label": scheme_key,  # canonical registry label
            "source": source,
            "confidence": float(confidence if confidence is not None else 1.0),
        })
    return {"plans": plans, "misses": misses, "excluded": excluded,
            "counts": counts}


# ----------------------------------------------------------------------
# planning: kg grounded qualifiers -> qualifier grounding + evidence
# ----------------------------------------------------------------------


def plan_kg_qualifiers(engine: Engine,
                       qualifier_table: str = "kg_doc_qualifiers",
                       item_table: str = "File") -> dict:
    """Ground qualifiers per (file, tag); extras become evidence rows.

    ``item_table`` is parametrizable for fixture tests (production:
    ``File``); ``from_uid`` therefore follows that table."""

    from src.update.pgTagMgr import _VALID_SOURCES

    qual_by_pair = {}
    for c in concepts_of("tag-qualifiers"):
        qual_by_pair[(c.broader_concept_id, c.pref_label)] = concept_uri(c)

    sids = resolve_sids(engine, item_table)
    sid_to_key = {v: k for k, v in sids.items()}

    # change kg-tuning-import: kg_doc_qualifiers is retired to schema
    # tag_retired — resolve through the schema-aware fallback (public first)
    qual_name = _legacy_table(engine, qualifier_table).fullname
    with engine.connect() as conn:
        rows = conn.execute(text(
            f"""
            SELECT file_sid, tag, qualifier, confidence
            FROM {qual_name}
            ORDER BY file_sid, tag, confidence DESC, file_sid
            """
        )).all()

    per_pair: dict[tuple, list] = {}
    counts: dict[str, int] = {"kg_doc_qualifiers": len(rows)}
    misses: list[dict] = []
    for file_sid, tag, qualifier, confidence in rows:
        if file_sid is None or file_sid not in sid_to_key:
            misses.append({"file_sid": str(file_sid), "tag": tag,
                           "qualifier": qualifier, "reason": "item unresolved"})
            continue
        per_pair.setdefault((file_sid, tag), []).append(
            (qualifier, float(confidence if confidence is not None else 0.0)))

    plans: list[dict] = []
    evidence: list[dict] = []
    for (file_sid, tag), entries in per_pair.items():
        oparl_key = sid_to_key[file_sid]
        try:
            tag_uri = concept_uri(concept_for_tag(tag))
        except KeyError:
            misses.append({"file_sid": str(file_sid), "tag": tag,
                           "qualifier": entries[0][0],
                           "reason": "tag not in registry"})
            continue
        for qualifier, conf in entries:
            if (tag_uri, qualifier) not in qual_by_pair:
                misses.append({"file_sid": str(file_sid), "tag": tag,
                               "qualifier": qualifier,
                               "reason": "illegal pair (registry broader links)"})
        strongest = entries[0]
        if (tag_uri, strongest[0]) not in qual_by_pair:
            continue
        plans.append({
            "action": "ground",
            "from_uid": f"{item_table}_{file_sid}",
            "from_oparl_key": oparl_key,
            "tag_uri": tag_uri,
            "qualifier_uri": qual_by_pair[(tag_uri, strongest[0])],
            "confidence": strongest[1],
        })
        for qualifier, conf in entries[1:]:
            if (tag_uri, qualifier) not in qual_by_pair:
                continue
            evidence.append({
                "uid": f"tagassignment_{uuid.uuid4().hex[:16]}",
                "reltype": "Qualifier",
                "from_uid": f"{item_table}_{file_sid}",
                "from_oparl_key": oparl_key,
                "concept_uri": qual_by_pair[(tag_uri, qualifier)],
                "scheme_uri": None,
                "scheme_label": "file-tags",
                "source": "llm-kg",
                "confidence": conf,
            })
    return {"plans": plans, "evidence": evidence, "misses": misses,
            "counts": counts}


# ----------------------------------------------------------------------
# apply + verification
# ----------------------------------------------------------------------


def apply_assoc_plans(engine: Engine, plans: list[dict]) -> int:
    """Upsert Tag rows on the stable key; returns rows written."""
    written = 0
    with engine.begin() as conn:
        for p in plans:
            res = conn.execute(text(
                f"""
                INSERT INTO {STORE_TABLE}
                    (uid, reltype, from_uid, from_oparl_key, concept_uri,
                     scheme_uri, scheme_label, source, confidence)
                VALUES (:uid, :reltype, :fuid, :okey, :curi,
                        :suri, :slabel, :src, :conf)
                ON CONFLICT (from_uid, reltype, concept_uri, scheme_uri)
                DO NOTHING
                """
            ).bindparams(
                uid=p["uid"], reltype=p["reltype"], fuid=p["from_uid"],
                okey=p["from_oparl_key"], curi=p["concept_uri"],
                suri=p["scheme_uri"], slabel=p["scheme_label"],
                src=p["source"], conf=p["confidence"],
            ))
            written += res.rowcount
    return written


def ground_qualifiers(engine: Engine, plans: list[dict]) -> int:
    """Set ``qualifier_uri`` on existing Tag rows (first strongest wins)."""
    grounded = 0
    with engine.begin() as conn:
        for p in plans:
            res = conn.execute(text(
                f"""
                UPDATE {STORE_TABLE}
                SET qualifier_uri = :quri
                WHERE from_uid = :fuid AND reltype = 'Tag'
                  AND concept_uri = :curi
                  AND qualifier_uri IS NULL
                """
            ).bindparams(fuid=p["from_uid"], curi=p["tag_uri"],
                         quri=p["qualifier_uri"]))
            grounded += res.rowcount
    return grounded


def apply_evidence_rows(engine: Engine, evidence: list[dict]) -> int:
    written = 0
    with engine.begin() as conn:
        for p in evidence:
            res = conn.execute(text(
                f"""
                INSERT INTO {STORE_TABLE}
                    (uid, reltype, from_uid, from_oparl_key, concept_uri,
                     scheme_uri, scheme_label, source, confidence)
                VALUES (:uid, :reltype, :fuid, :okey, :curi,
                        :suri, :slabel, :src, :conf)
                ON CONFLICT (from_uid, reltype, concept_uri, scheme_uri)
                DO NOTHING
                """
            ).bindparams(
                uid=p["uid"], reltype=p["reltype"], fuid=p["from_uid"],
                okey=p["from_oparl_key"], curi=p["concept_uri"],
                suri=p["scheme_uri"], slabel=p["scheme_label"],
                src=p["source"], conf=p["confidence"],
            ))
            written += res.rowcount
    return written


_NO_QUALIFIER = object()


def verify_counts(engine: Engine, item_table: str = "File",
                  qualifier_table: str | object = "kg_doc_qualifiers") -> dict:
    """Per-source row counts: legacy tables vs store rows for the scope."""
    out: dict[str, dict] = {}
    pfx = f"{item_table}_%"
    with engine.connect() as conn:
        total = conn.execute(text(
            f"SELECT count(*) FROM {STORE_TABLE} WHERE reltype = 'Tag' "
            "AND scheme_label = 'paper-types' AND from_uid LIKE :pfx"
        ), {"pfx": pfx}).scalar_one()
        legacy_tbl = f"{item_table}_tags_assoc" if inspect(engine).has_table(
            f"{item_table}_tags_assoc") else f"tag_retired.{item_table}_tags_assoc"
        src_total = conn.execute(text(
            f'SELECT count(*) FROM "{legacy_tbl}" '
            "WHERE scheme = 'document-type'"
        )).scalar_one()
        out["document-type -> paper-types"] = {"legacy": src_total, "store": total}
        total = conn.execute(text(
            f"SELECT count(*) FROM {STORE_TABLE} WHERE reltype = 'Tag' "
            "AND scheme_label = 'file-tags' AND from_uid LIKE :pfx"
        ), {"pfx": pfx}).scalar_one()
        legacy_tbl = f"{item_table}_tags_assoc" if inspect(engine).has_table(
            f"{item_table}_tags_assoc") else f"tag_retired.{item_table}_tags_assoc"
        src_total = conn.execute(text(
            f'SELECT count(*) FROM "{legacy_tbl}" '
            "WHERE scheme = 'kg-topic'"
        )).scalar_one()
        out["kg-topic -> file-tags"] = {"legacy": src_total, "store": total}
        if isinstance(qualifier_table, str):
            out["kg_doc_qualifiers"] = {
                "legacy": conn.execute(text(
                    f"SELECT count(*) FROM {qualifier_table}")).scalar_one(),
                "store": conn.execute(text(
                    f"SELECT count(*) FROM {STORE_TABLE}"
                    " WHERE reltype = 'Qualifier' AND scheme_label = 'file-tags'"
                    " AND from_uid LIKE :pfx"
                ), {"pfx": pfx}).scalar_one(),
            }
    return out


# ----------------------------------------------------------------------
# post-apply verification (spec: byte-identical facet comparison)
# ----------------------------------------------------------------------


def verify_facet_parity(engine: Engine, item_table: str = "File") -> dict:
    """Compare the legacy association content with the compat view content
    (freeze boundary check): every legacy row must be representable in
    the store; sets are compared, not multiset order."""
    from src.schema import concepts_of

    label_maps = {
        "paper-types": {c.pref_label: concept_uri(c)
                        for c in concepts_of("paper-types")},
        "file-tags": {c.pref_label: concept_uri(c)
                      for c in concepts_of("file-tags")},
    }
    legacy = _legacy_table(engine, f"{item_table}_tags")
    assoc = _legacy_table(engine, f"{item_table}_tags_assoc")
    with engine.connect() as conn:
        legacy_rows = {
            (k, t, {"kg-topic": "file-tags", "document-type": "paper-types"}.get(sc, sc))
            for k, sc, t in conn.execute(
                select(assoc.c.oparl_key, assoc.c.scheme, legacy.c.tag)
                .select_from(assoc.join(legacy, assoc.c.tag_id == legacy.c.id))
            ).all()
        }
        view_rows = {
            (k, t, sc) for k, t, sc in conn.execute(text(
                "SELECT oparl_key, tag, scheme FROM file_tags_assoc_compat"
            )).all()
        }
    # set semantics on (oparl_key, tag, scheme) — rows for unregistered
    # tags never migrate (excluded, counted, not blocking parity)
    store_view = {(k, t, sc) for (k, t, sc) in view_rows
                  if sc in ("paper-types", "file-tags")}
    registered_tags = set(label_maps["paper-types"]) | set(label_maps["file-tags"])
    missing = legacy_rows - store_view
    excluded = {(k, t, sc) for k, t, sc in missing if t not in registered_tags}
    truly_missing = {(k, t, sc) for k, t, sc in missing if t in registered_tags}
    return {
        "legacy_rows": len(legacy_rows),
        "view_tag_rows": len([r for r in view_rows
                              if r[2] in ("paper-types", "file-tags")]),
        "excluded_expected": sorted({t for _, t, _ in excluded}),
        "missing_in_store": sorted(truly_missing)[:20],
        "parity": not truly_missing,
    }


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true",
                    help="Write (default: dry run, prints plan)")
    ap.add_argument("--limit", type=int, default=None,
                    help="Cap planned rows per source (testing)")
    ap.add_argument("--qualifier-table", default="kg_doc_qualifiers",
                    help="kg qualifier source table override (fixtures)")
    ap.add_argument("--item-table", action="append", default=None,
                    help="legacy item table(s) to migrate (repeatable; "
                         "default: File). Combine with --apply to run "
                         "several, e.g. --item-table Paper --item-table AgendaItem")
    ap.add_argument("--verify", action="store_true",
                    help="post-apply parity check (legacy vs compat view)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    item_tables = args.item_table or ["File"]
    engine = get_engine()
    if args.verify:
        report = verify_facet_parity(engine)
        print(json.dumps(report, ensure_ascii=False, indent=1)
              if args.json else
              f"parity: {report['parity']} legacy={report['legacy_rows']} "
              f"view_tag_rows={report['view_tag_rows']} "
              f"excluded={report['excluded_expected']} "
              f"missing={report['missing_in_store']}")
        return 0 if report["parity"] else 1
    plans_all, counts_all, excluded_all, misses_all = [], {}, [], []
    for it in item_tables:
        planned = plan_assoc_rows(engine, item_table=it)
        plans_all += [
            {**pl, "from_uid": f"{it}_{pl['from_uid'].split('_', 1)[-1]}"}
            for pl in planned["plans"]
        ]
        # plan rows already carry the item-table prefix in from_uid
        plans_all = plans_all[:len(plans_all)]
        for k, v in planned["counts"].items():
            counts_all[f"{it}/{k}"] = v
        excluded_all += [{**e, "table": it} for e in planned.get("excluded", [])]
        misses_all += [{**m, "table": it} for m in planned["misses"]]
    assoc = {"plans": plans_all, "misses": misses_all,
             "excluded": excluded_all, "counts": counts_all}
    kg = plan_kg_qualifiers(engine, qualifier_table=args.qualifier_table,
                            item_table="File")  # kg_doc_qualifiers is File-scoped

    if args.limit:
        assoc["plans"] = assoc["plans"][:args.limit]
        kg["plans"] = kg["plans"][:args.limit]
        kg["evidence"] = kg["evidence"][:args.limit]

    summary = {
        "item_tables": item_tables,
        "assoc_planned": len(assoc["plans"]),
        "assoc_misses": assoc["misses"],
        "assoc_excluded": len(assoc.get("excluded", [])),
        "excluded_tags": sorted({e["tag"] for e in assoc.get("excluded", [])}),
        "assoc_counts": assoc["counts"],
        "kg_grounded_planned": len(kg["plans"]),
        "kg_evidence_planned": len(kg["evidence"]),
        "kg_misses": kg["misses"],
        "mode": "apply" if args.apply else "dry-run",
    }

    if not args.apply:
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=1))
        else:
            print(f"DRY RUN: {summary['assoc_planned']} assoc rows, "
                  f"{summary['kg_grounded_planned']} qualifier grounds, "
                  f"{summary['kg_evidence_planned']} evidence rows planned")
            if summary["assoc_misses"] or summary["kg_misses"]:
                for m in (summary["assoc_misses"] + summary["kg_misses"])[:20]:
                    print("  miss:", m)
            if summary["assoc_excluded"]:
                print(f"  excluded (not registry vocabulary): "
                      f"{summary['assoc_excluded']} rows, tags: "
                      f"{summary['excluded_tags']}")
        return 1 if (assoc["misses"] or kg["misses"]) else 0

    # apply-mode gate: unresolved items abort (spec contract)
    misses = assoc["misses"] + kg["misses"]
    if misses:
        for m in misses[:50]:
            print("MISS:", m, file=sys.stderr)
        raise SystemExit(
            f"migration aborted: {len(misses)} unresolved/nonconforming rows")

    written = apply_assoc_plans(engine, assoc["plans"])
    grounded = ground_qualifiers(engine, kg["plans"])
    evidence = apply_evidence_rows(engine, kg["evidence"])
    counts = {}
    for it in item_tables:
        for key, val in verify_counts(engine, item_table=it,
                                      qualifier_table=args.qualifier_table
                                      if it == "File" else _NO_QUALIFIER).items():
            counts[f"{it}/{key}"] = val
    summary.update({"assoc_written": written,
                    "qualifier_grounded": grounded,
                    "evidence_written": evidence,
                    "verification": counts})
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=1, default=str))
    else:
        print(f"APPLIED: ${written} assoc rows grounded=${grounded} evidence=${evidence}")
        for key, val in counts.items():
            print(f"  {key}: legacy={val['legacy']} store={val['store']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
