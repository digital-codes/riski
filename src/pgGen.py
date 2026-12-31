
# Dual-mode import support: allow running this file directly as a script
# (``python src/<name>.py``) as well as importing it as ``src.<name>``.
try:
    import _bootstrap  # noqa: F401  (script mode: puts repo root on sys.path)
except ImportError:
    pass
#!/usr/bin/env python3
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    MetaData,
    String,
    Table,
    Text,
    Boolean,
    Float,
    Integer,
    LargeBinary,
    create_engine,
    inspect,
    Index,
    UniqueConstraint,
    text as sa_text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB as PGJSON, insert
#from sqlalchemy.dialects.postgresql import excluded
from sqlalchemy.orm import sessionmaker

# Read JSON files whose filename starts with an uppercase letter AND ends with .json
# change: geo-gating follow-up bug fix — the crawl names its output files
# by md5 hexdigest; older crawler versions wrote UPPERCASE hex, the current
# one lowercase. Matching only uppercase-first names silently dropped every
# lowercase-named crawl file (9,788 files / 2026-10-14..26 never imported).
# Accept any non-hidden .json.
READ_FILENAME_FILTER = lambda fn: fn.endswith('.json') and not fn.startswith('.')

# Do not drop existing tables by default – keep custom tables (e.g. vector tables) safe
DROP_ALL = False  # set True only for a clean rebuild

# Print insert progress every N entities
PROGRESS_EVERY = 500

# Parallelism for the import (JSON parsing and base upserts). Override with
# RISKI_IMPORT_WORKERS; upsert partitions use one connection per worker and
# never touch the same rows (entities are partitioned by oparlId).
from src.instanceConfig import setting as _ic_setting
IMPORT_WORKERS = max(1, int(_ic_setting(
    "update", "import_workers", env="RISKI_IMPORT_WORKERS")))

STRING_SIZE = 256

# ----------------------------
# PERSON PRIVACY (change: person-privacy-port)
# ----------------------------
# Legacy plaintext name columns exist only pre-cutover. In privacy mode
# (detected once per import via information_schema): the stored JSONB
# payload is name-redacted, the scalar name columns are skipped in row
# building / table creation / column convergence, and the display name is
# encrypted into "Person_meta" (RSA-OAEP-SHA256, see src/privacy.py).
PERSON_NAME_COLUMNS = frozenset({'name', 'givenname', 'familyname'})


def person_privacy_mode(engine) -> bool:
    """True when person names must NOT land in plaintext: the legacy
    ``"Person".name`` column is gone (post-cutover) or not yet created
    (fresh database) — capability person-privacy."""
    insp = inspect(engine)
    if not insp.has_table('Person'):
        return True  # fresh database: create name-free from the start
    cols = {c['name'] for c in insp.get_columns('Person')}
    return 'name' not in cols


def _upsert_person_meta(session, ent, env: Dict[str, str]) -> str:
    """Encrypt-and-upsert the display name into ``"Person_meta"`` — the
    ingest side of the person-privacy boundary (port of rismdl's
    ``upsert_person_name``; idempotent: same person converges to the
    current ciphertext/key_id).

    Returns 'encrypted' | 'no-name' | 'no-key' | 'missing-person'.
    """
    from src import privacy

    display = privacy.person_display_name(ent.raw)
    if not display:
        return 'no-name'
    result = privacy.encrypt_name(display, env)
    if result is None:
        return 'no-key'
    encrypted, kid = result
    sid = session.execute(sa_text(
        'SELECT sid FROM "Person" WHERE "oparlId" = :o'),
        {'o': ent.key.oparl_id}).scalar()
    if sid is None:
        return 'missing-person'
    session.execute(sa_text(
        'INSERT INTO "Person_meta" ("person_sid", name_encrypted, algo, '
        'key_id, access, modified) VALUES (:pid, :enc, :algo, :kid, 1, '
        'CURRENT_TIMESTAMP) '
        'ON CONFLICT ("person_sid") DO UPDATE SET '
        'name_encrypted = EXCLUDED.name_encrypted, algo = EXCLUDED.algo, '
        'key_id = EXCLUDED.key_id, modified = CURRENT_TIMESTAMP'),
        {'pid': sid, 'enc': encrypted, 'algo': privacy.ALGO, 'kid': kid})
    return 'encrypted'

# ----------------------------
# HELPERS
# ----------------------------
def parse_datetime_maybe(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    # ISO 8601 like: 2016-10-12T09:08:40+02:00  / 2016-10-12T09:08:40Z
    m = re.match(r'^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:[+-]\d{2}:\d{2}|Z)?$', s)
    if m:
        try:
            return datetime.strptime(f"{m.group(1)}T{m.group(2)}", "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            pass
    # YYYY-MM-DD
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        pass
    # DD.MM.YYYY
    try:
        return datetime.strptime(s, "%d.%m.%Y")
    except ValueError:
        pass
    return None


def table_name_from_type(type_url: str) -> str:
    # "https://schema.oparl.org/1.1/Meeting" -> "Meeting"
    return type_url.rstrip('/').split('/')[-1]


def trailing_id_from_oparl_id(oparl_id: str) -> str:
    # ".../meetings/961" -> "961", ".../system" -> "system"
    return oparl_id.rstrip('/').split('/')[-1]


def to_int_if_possible(s: str) -> Optional[int]:
    return int(s) if s.isdigit() else None


def is_entity_dict(x: Any) -> bool:
    return (
        isinstance(x, dict)
        and 'id' in x
        and 'type' in x
        and isinstance(x['id'], str)
        and isinstance(x['type'], str)
    )


def iter_json_files(directory: str) -> Iterable[str]:
    for fn in os.listdir(directory):
        if READ_FILENAME_FILTER(fn):
            yield os.path.join(directory, fn)

# --- NEW: column name sanitizing (keeps original keys where possible) ---
_RESERVED = {
    'order', 'group', 'user', 'select', 'from', 'where', 'table', 'key', 'index', 'constraint', 'start', 'end'
}

_RENAME_MAP = {
    'start': 'start_date',
    'end': 'end_date',
    'order': 'order_col',
}

def safe_col_name(key: str) -> Tuple[str, bool]:
    """Return (column_name, quote_flag). Quote if reserved or altered."""
    name = _RENAME_MAP.get(key, key).lower()
    name = re.sub(r'[^A-Za-z0-9_]', '_', name)
    if not name:
        name = 'k'
    if name[0].isdigit():
        name = 'k_' + name
    quote = (name.lower() in _RESERVED) or (name != key)
    return name, quote


def is_scalar(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool)) or value is None


def infer_scalar_type(values: List[Any]):
    # always return TypeEngine *instances* — bare classes (e.g. Boolean)
    # break `type.compile(dialect=...)` in add_missing_scalar_columns
    # (hit when a post-creation import adds a non-string scalar column,
    # e.g. Consultation.deleted from the 2026-10-26 update crawl)
    non_null = [v for v in values if v is not None]
    if not non_null:
        return String(STRING_SIZE)
    if all(isinstance(v, int) and not isinstance(v, bool) for v in non_null):
        return BigInteger()
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_null):
        return Float()
    if all(isinstance(v, bool) for v in non_null):
        return Boolean()
    if all(parse_datetime_maybe(v) is not None for v in non_null if isinstance(v, str)):
        return DateTime()
    return String(STRING_SIZE)


# ----------------------------
# IN-MEMORY MODEL
# ----------------------------
@dataclass(frozen=True)
class EntityKey:
    table: str
    oparl_id: str  # full URL, unique globally
    oparl_key: str  # trailing segment, may be numeric or not


@dataclass
class Entity:
    key: EntityKey
    raw: Dict[str, Any]
    sources: Set[str]      # filenames where it appeared
    first_path: str        # json-path-like pointer where first seen


# ----------------------------
# PASS 1: COLLECT ENTITIES (including embedded)
# ----------------------------
OPARL_URL_HOSTS = {
    "web1.karlsruhe.de": "web2.karlsruhe.de",
}


def normalize_host(obj: Any) -> Any:
    """Replace known legacy OParl hosts with the current one inside any
    string (URLs) of *obj* (recursively, dict/list containers updated in
    place, strings return values at the top level). Only URLs change —
    ingest-side consistency against third-party host drift."""
    if isinstance(obj, dict):
        for k in list(obj):
            obj[k] = normalize_host(obj[k])
        return obj
    if isinstance(obj, list):
        for i, v in enumerate(obj):
            obj[i] = normalize_host(v)
        return obj
    if isinstance(obj, str):
        for old, new in OPARL_URL_HOSTS.items():
            if old in obj:
                obj = obj.replace(old, new)
        return obj
    return obj


def collect_entities_from_obj(
    obj: Any,
    entities: Dict[EntityKey, Entity],
    url_to_key: Dict[str, EntityKey],
    source_file: str,
    path: str = '$',
) -> None:
    if is_entity_dict(obj):
        table = table_name_from_type(obj['type'])
        oparl_id = obj['id']
        oparl_key = trailing_id_from_oparl_id(oparl_id)
        key = EntityKey(table=table, oparl_id=oparl_id, oparl_key=oparl_key)
        if key not in entities:
            entities[key] = Entity(key=key, raw=obj, sources={source_file}, first_path=path)
            url_to_key[oparl_id] = key
        else:
            entities[key].sources.add(source_file)
        for k, v in obj.items():
            collect_entities_from_obj(v, entities, url_to_key, source_file, f"{path}.{k}")
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            collect_entities_from_obj(v, entities, url_to_key, source_file, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, it in enumerate(obj):
            collect_entities_from_obj(it, entities, url_to_key, source_file, f"{path}[{i}]")


def _modified_ts(raw: Dict[str, Any]) -> Optional[datetime]:
    """Best-effort `modified` timestamp of a raw entity dict (None if absent
    or unparsable). Used to merge duplicate entities deterministically."""
    val = raw.get('modified')
    if not isinstance(val, str):
        return None
    ts = val.rstrip('Z')
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def pass1_collect(directory: str,
                  files: Iterable[str] | None = None,
                  ) -> Tuple[Dict[EntityKey, Entity], Dict[str, EntityKey], Set[str]]:
    """Collect entities from the given file set (window mode) or from
    all JSON files in *directory* (legacy mode — the full enumeration).

    Files are read and parsed by a worker pool (IMPORT_WORKERS); the shared
    entity maps are merged in the main thread. Duplicate entities (same
    oparlId seen in several files, e.g. embedded in a listing and saved
    individually) are merged deterministically: the version with the newer
    `modified` timestamp wins.
    """
    entities: Dict[EntityKey, Entity] = {}
    url_to_key: Dict[str, EntityKey] = {}
    tables: Set[str] = set()
    files = files if files is not None else iter_json_files(directory)
    files = list(files)
    print(f"Found {len(files)} JSON files to process in '{directory}' "
          f"({IMPORT_WORKERS} workers)")

    def parse_file(path: str):
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # third-party host consistency: the OParl API still emits
        # web1.karlsruhe.de URLs inside payloads for historical entities
        # (seen 2026-11-26) — normalizing ingest-side prevents those
        # entities from forking into duplicate rows (oparlId would else
        # differ by host only). URL hosts only — content fields untouched.
        data = normalize_host(data)
        local_entities: Dict[EntityKey, Entity] = {}
        local_url_to_key: Dict[str, EntityKey] = {}
        collect_entities_from_obj(data, local_entities, local_url_to_key,
                                  source_file=os.path.basename(path), path='$')
        return local_entities, local_url_to_key

    with ThreadPoolExecutor(max_workers=IMPORT_WORKERS) as pool:
        for local_entities, local_url_to_key in pool.map(parse_file, files):
            tables.update(k.table for k in local_entities)
            for url, key in local_url_to_key.items():
                url_to_key.setdefault(url, key)
            for key, ent in local_entities.items():
                existing = entities.get(key)
                if existing is None:
                    entities[key] = ent
                    continue
                # deterministic duplicate merge: newer `modified` wins
                existing_ts = _modified_ts(existing.raw)
                incoming_ts = _modified_ts(ent.raw)
                if incoming_ts is not None and (existing_ts is None or incoming_ts > existing_ts):
                    existing.raw = ent.raw
                existing.sources |= ent.sources
    return entities, url_to_key, tables


# ----------------------------
# PASS 2: DETECT RELATIONSHIPS
# ----------------------------
def detect_relationships(
    entities: Dict[EntityKey, Entity],
    url_to_key: Dict[str, EntityKey],
) -> Tuple[Dict[str, Dict[str, str]], Dict[str, Dict[str, str]]]:
    single_fk_fields: Dict[str, Dict[str, str]] = {}
    many_fields: Dict[str, Dict[str, str]] = {}
    def ensure(d: Dict[str, Dict[str, str]], table: str) -> None:
        if table not in d:
            d[table] = {}
    for ent in entities.values():
        src_table = ent.key.table
        ensure(single_fk_fields, src_table)
        ensure(many_fields, src_table)
        for field, value in ent.raw.items():
            if field in ('id', 'type'):
                continue
            # single reference: URL string
            if isinstance(value, str) and value in url_to_key:
                tgt_table = url_to_key[value].table
                single_fk_fields[src_table][field] = tgt_table
                continue
            # many references: list of URLs or embedded entities
            if isinstance(value, dict):
                if 'id' in value:
                    if isinstance(value['id'], str):
                        tgt_table = table_name_from_type(value['type'])
                        single_fk_fields[src_table][field] = tgt_table
                        #print(f"  Detected single FK from dict: {src_table}.{field} -> {tgt_table}")
                        continue
            if isinstance(value, list) and value:
                if all(isinstance(x, str) for x in value):
                    resolved = [url_to_key[x] for x in value if x in url_to_key]
                    if resolved:
                        tgt_tables = {rk.table for rk in resolved}
                        if len(tgt_tables) == 1:
                            many_fields[src_table][field] = next(iter(tgt_tables))
                    continue
                if all(is_entity_dict(x) for x in value):
                    tgt_tables = {table_name_from_type(x['type']) for x in value}
                    if len(tgt_tables) == 1:
                        many_fields[src_table][field] = next(iter(tgt_tables))
                    continue
    return single_fk_fields, many_fields


def detect_scalar_columns(
    entities: Dict[EntityKey, Entity],
    single_fk_fields: Dict[str, Dict[str, str]],
    many_fields: Dict[str, Dict[str, str]],
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, str]], Dict[str, Dict[str, bool]]]:
    observed: Dict[str, Dict[str, List[Any]]] = {}
    def ensure(table: str, key: str):
        observed.setdefault(table, {}).setdefault(key, [])
    for ent in entities.values():
        t = ent.key.table
        for k, v in ent.raw.items():
            if k in ('id', 'type'):
                continue
            if k in ('created', 'modified'):
                continue
            if k in single_fk_fields.get(t, {}):
                continue
            if k in many_fields.get(t, {}):
                continue
            if is_scalar(v):
                ensure(t, k)
                observed[t][k].append(v)
    scalar_types: Dict[str, Dict[str, Any]] = {}
    scalar_colnames: Dict[str, Dict[str, str]] = {}
    scalar_quote: Dict[str, Dict[str, bool]] = {}
    for t, keys in observed.items():
        scalar_types[t] = {}
        scalar_colnames[t] = {}
        scalar_quote[t] = {}
        for orig_key, vals in keys.items():
            colname, quote = safe_col_name(orig_key)
            scalar_colnames[t][orig_key] = colname
            scalar_quote[t][orig_key] = quote
            scalar_types[t][orig_key] = infer_scalar_type(vals)
    return scalar_types, scalar_colnames, scalar_quote

# ----------------------------
# SCHEMA BUILD
# ----------------------------
def drop_all_tables(engine) -> None:
    md = MetaData()
    md.reflect(bind=engine)
    md.drop_all(bind=engine)


def assoc_table_name(src: str, field: str, tgt: str) -> str:
    return f"{src}__{field}__{tgt}"


def make_main_tables(
    metadata: MetaData,
    all_tables: Set[str],
    single_fk_fields: Dict[str, Dict[str, str]],
    scalar_types: Dict[str, Dict[str, Any]],
    scalar_colnames: Dict[str, Dict[str, str]],
    scalar_quote: Dict[str, Dict[str, bool]],
    person_privacy: bool = False,
) -> Dict[str, Table]:
    tables: Dict[str, Table] = {}
    for t in sorted(all_tables):
        cols = [
            Column('sid', BigInteger, primary_key=True, autoincrement=True),
            Column('id', BigInteger, nullable=True, index=True),
            Column('oparlKey', String(255), nullable=False, index=True),
            Column('oparlId', String(512), nullable=False, unique=True, index=True),
            Column('type', String(255), nullable=False),
            Column('created', DateTime, nullable=True),
            Column('modified', DateTime, nullable=True),
            Column('data', PGJSON, nullable=False),
        ]
        # scalar columns
        for orig_key, sa_type in sorted(scalar_types.get(t, {}).items()):
            colname = scalar_colnames[t][orig_key]
            if person_privacy and t == 'Person' and \
                    colname in PERSON_NAME_COLUMNS:
                # person-privacy: a plaintext name column must never exist
                # (fresh databases are created name-free from the start)
                continue
            quote = scalar_quote[t][orig_key]
            cols.append(Column(colname, sa_type, nullable=True, quote=quote))
        # special content and teaser columns for File
        # (change: unify-file-content-in-chunks — text lives in File_chunks;
        # the legacy File.content/contentKind columns are no longer created)
        if t == 'File':
            cols.append(Column('content', Text, nullable=True))
            cols.append(Column('teaser', Text, nullable=True))
        # for "party" relation we would rather introduce it later as a concept with start and end date, 
        # so we don't create a direct FK column here 
        for field, tgt_table in sorted(single_fk_fields.get(t, {}).items()):
            fk_col = f"{field}Sid"
            cols.append(Column(fk_col, BigInteger, ForeignKey(f"{tgt_table}.sid"), nullable=True, index=True))
        tables[t] = Table(t, metadata, *cols)
    return tables


def make_assoc_tables(
    metadata: MetaData,
    many_fields: Dict[str, Dict[str, str]],
    single_fk_fields: Dict[str, Dict[str, str]],
) -> Dict[str, Table]:
    assoc: Dict[str, Table] = {}
    for src_table, fields in many_fields.items():
        for field, tgt_table in fields.items():
            name = assoc_table_name(src_table, field, tgt_table)
            print(f"Creating association table for many FK: {name}")
            assoc[name] = Table(
                name,
                metadata,
                Column('srcSid', BigInteger, ForeignKey(f"{src_table}.sid"), primary_key=True),
                Column('tgtSid', BigInteger, ForeignKey(f"{tgt_table}.sid"), primary_key=True),
            )
    for src_table, fields in single_fk_fields.items():
        for field, tgt_table in fields.items():
            name = assoc_table_name(src_table, field, tgt_table)
            print(f"Creating association table for single FK: {name}")
            assoc[name] = Table(
                name,
                metadata,
                Column('srcSid', BigInteger, ForeignKey(f"{src_table}.sid"), primary_key=True),
                Column('tgtSid', BigInteger, ForeignKey(f"{tgt_table}.sid"), primary_key=True),
            )
    return assoc


# ----------------------------
# PROJECT-OWNED ADDITIVE SCHEMA
# ----------------------------
def ensure_project_schema(engine) -> None:
    """Add RIS-KI-owned OParl extensions/tables/indexes without destructive rebuilds."""
    md = MetaData()

    # OParl crawl run tracking tables (additive; see src/oparlRunLog.py).
    from src.update.oparlRunLog import ensure_tables as ensure_run_log_tables

    ensure_run_log_tables(engine)

    # Local geography tables are part of the canonical schema but populated separately.
    street = Table(
        "Street", md,
        Column("id", Integer, primary_key=True),
        Column("name", String(255), nullable=False, unique=True),
        Column("text", String(255), nullable=False, unique=True),
        Column("year", Integer, nullable=True),
        Column("description", String(4096), nullable=True),
        Column("timestamp", DateTime, nullable=True),
        Column("districtName", String(255), nullable=True),
        Column("geo", LargeBinary, nullable=True),
        extend_existing=True,
    )
    district = Table(
        "District", md,
        Column("id", Integer, primary_key=True),
        Column("name", String(255), nullable=False, unique=True),
        Column("number", Integer, nullable=True),
        Column("timestamp", DateTime, nullable=True),
        Column("geo", LargeBinary, nullable=True),
        extend_existing=True,
    )
    street_refs = Table(
        "Streets_items_AgendaItems", md,
        Column("id", Integer, primary_key=True),
        Column("street_id", Integer, nullable=False),
        Column("agendaitem_id", Integer, nullable=False),
        Column("name_match", String(255), nullable=False),
        Column("created_at", DateTime, nullable=True),
        UniqueConstraint("street_id", "agendaitem_id", name="uq_street_agendaitem"),
        extend_existing=True,
    )
    district_refs = Table(
        "Districts_items_AgendaItems", md,
        Column("id", Integer, primary_key=True),
        Column("district_id", Integer, nullable=False),
        Column("agendaitem_id", Integer, nullable=False),
        Column("name_match", String(255), nullable=False),
        Column("created_at", DateTime, nullable=True),
        UniqueConstraint("district_id", "agendaitem_id", name="uq_district_agendaitem"),
        extend_existing=True,
    )
    md.create_all(engine)

    # Existing databases may predate explicit File derived columns.
    insp = inspect(engine)
    if "File" in insp.get_table_names():
        existing = {c["name"] for c in insp.get_columns("File")}
        with engine.begin() as conn:
            if "content" not in existing:
                conn.execute(text('ALTER TABLE "File" ADD COLUMN content TEXT'))
            if "teaser" not in existing:
                conn.execute(text('ALTER TABLE "File" ADD COLUMN teaser TEXT'))
            # change: unify-file-content-in-chunks — the contentKind column
            # (storage-mode provenance) is retired: not created for fresh
            # databases and dropped with its index for existing ones
            if "contentKind" in existing:
                conn.execute(text('DROP INDEX IF EXISTS idx_file_contentkind'))
                conn.execute(text('ALTER TABLE "File" DROP COLUMN IF EXISTS "contentKind"'))

    # Search support. These are deliberately the only FAST trigram text indexes.
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        trigram_indexes = {
            "Paper": "idx_paper_name_trgm",
            "File": "idx_file_name_trgm",
            "AgendaItem": "idx_agendaitem_name_trgm",
            "Meeting": "idx_meeting_name_trgm",
        }
        for table_name, idx in trigram_indexes.items():
            if table_name not in inspect(engine).get_table_names():
                continue
            cols = {c["name"] for c in inspect(engine).get_columns(table_name)}
            if "name" in cols:
                conn.execute(text(
                    f'CREATE INDEX IF NOT EXISTS "{idx}" ON "{table_name}" '
                    'USING gin ("name" gin_trgm_ops)'
                ))
        if "Paper" in inspect(engine).get_table_names():
            cols = {c["name"] for c in inspect(engine).get_columns("Paper")}
            if "papertype" in {c.lower() for c in cols}:
                actual = next(c for c in cols if c.lower() == "papertype")
                conn.execute(text(
                    f'CREATE INDEX IF NOT EXISTS idx_paper_papertype ON "Paper" ("{actual}")'
                ))
        # Body-text trigram index for quoted-phrase recall
        # (change: phrase-recall-chunk-text): File_chunks.text carries the
        # stored document text; the wildcard ILIKE containment queries are
        # index-accelerated by gin_trgm_ops. Maintained automatically by
        # every chunk INSERT (GIN fastupdate) — no update phase required.
        if "File_chunks" in inspect(engine).get_table_names():
            conn.execute(text(
                'CREATE INDEX IF NOT EXISTS idx_file_chunks_text_trgm '
                'ON "File_chunks" USING gin (text gin_trgm_ops)'
            ))

    # Existing relation tables may lack uniqueness. Add only when current data validates.
    with engine.begin() as conn:
        for table_name, left in (
            ("Streets_items_AgendaItems", "street_id"),
            ("Districts_items_AgendaItems", "district_id"),
        ):
            if table_name not in inspect(engine).get_table_names():
                continue
            duplicate = conn.execute(text(
                f'SELECT 1 FROM "{table_name}" GROUP BY {left}, agendaitem_id '
                'HAVING count(*) > 1 LIMIT 1'
            )).fetchone()
            if not duplicate:
                idx = "uq_street_agendaitem" if left == "street_id" else "uq_district_agendaitem"
                conn.execute(text(
                    f'CREATE UNIQUE INDEX IF NOT EXISTS "{idx}" '
                    f'ON "{table_name}" ({left}, agendaitem_id)'
                ))


def migration_preservation_snapshot(engine) -> Dict[str, Any]:
    """Cheap preservation snapshot for generated/expensive OParl data."""
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    snap: Dict[str, Any] = {"tables": {}, "generated": {}}
    with engine.connect() as conn:
        for table_name in sorted(tables):
            try:
                snap["tables"][table_name] = int(
                    conn.execute(text(f'SELECT count(*) FROM "{table_name}"')).scalar_one()
                )
            except Exception:
                pass
        if "File" in tables:
            cols = {c["name"] for c in insp.get_columns("File")}
            for col in ("content", "teaser"):
                if col in cols:
                    row = conn.execute(text(
                        f'SELECT count(*) FILTER (WHERE "{col}" IS NOT NULL), '
                        f'count(*) FILTER (WHERE "{col}" IS NOT NULL AND length("{col}") > 0) '
                        f'FROM "File"'
                    )).one()
                    snap["generated"][f"File.{col}"] = {
                        "non_null": int(row[0]), "non_empty": int(row[1])
                    }
    return snap


def verify_preservation(before: Dict[str, Any], after: Dict[str, Any]) -> None:
    """Fail if preservation-critical generated counts decrease."""
    for key, old in before.get("generated", {}).items():
        new = after.get("generated", {}).get(key, {})
        for metric in ("non_null", "non_empty"):
            if int(new.get(metric, 0)) < int(old.get(metric, 0)):
                raise RuntimeError(
                    f"lossless migration check failed: {key} {metric} "
                    f"{old.get(metric)} -> {new.get(metric)}"
                )


# ----------------------------
# INSERT LOGIC
# ----------------------------
def build_base_row(
    ent: Entity,
    scalar_types: Dict[str, Dict[str, Any]],
    scalar_colnames: Dict[str, Dict[str, str]],
    non_text_db_cols: Optional[Dict[str, set]] = None,
    skip_scalar_cols: Optional[frozenset] = None,
    redact_person: bool = False,
) -> Dict[str, Any]:
    raw = ent.raw
    oparl_key = ent.key.oparl_key
    numeric_id = to_int_if_possible(oparl_key)
    row = {
        'id': numeric_id,
        'oparlKey': oparl_key,
        'oparlId': ent.key.oparl_id,
        'type': raw.get('type', ''),
        'created': parse_datetime_maybe(raw.get('created')),
        'modified': parse_datetime_maybe(raw.get('modified')),
        'data': raw,
    }
    t = ent.key.table
    for orig_key, sa_type in scalar_types.get(t, {}).items():
        colname = scalar_colnames[t][orig_key]
        if skip_scalar_cols and t == 'Person' and colname in skip_scalar_cols:
            continue  # legacy name columns do not exist post-cutover
        v = ent.raw.get(orig_key)
        if v is None:
            row[colname] = None
        elif isinstance(v, str) and not v.strip() and non_text_db_cols and \
                colname in non_text_db_cols.get(t, ()):
            # OParl deleted-stub entities carry "" for structured fields
            # (e.g. meetings with start/end = ""). Binding "" into a
            # non-textual DB column (timestamp/int/bool/float, per
            # information_schema — the declared type can drift) is a hard
            # failure; such empties mean ABSENT, bind NULL. Textual
            # columns keep "" verbatim (raw reconstruction principle).
            row[colname] = None
        elif sa_type is DateTime and isinstance(v, str):
            row[colname] = parse_datetime_maybe(v)
        else:
            row[colname] = v
    if redact_person:
        from src import privacy
        row['data'] = privacy.redact_person_data_keys(row['data'])
    return row


def _non_text_db_columns(engine, table_name: str) -> set:
    """Column names whose DB data type is NOT textual (per
    information_schema — the declared inference type can drift from the
    physically existing column, so the DB is the source of truth)."""
    cache = _non_text_db_columns._cache or {}
    if table_name not in cache:
        from sqlalchemy import text as _t
        with engine.connect() as conn:
            rows = conn.execute(_t(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t "
                "AND data_type NOT LIKE 'char%' AND data_type NOT LIKE 'text%' "
                "AND data_type NOT LIKE 'json%'"),
                {"t": table_name}).scalars().all()
        cache[table_name] = set(rows)
    _non_text_db_columns._cache = cache
    return cache[table_name]


_non_text_db_columns._cache = {}


def insert_all(
    engine,
    main_tables: Dict[str, Table],
    assoc_tables: Dict[str, Table],
    entities: Dict[EntityKey, Entity],
    url_to_key: Dict[str, EntityKey],
    single_fk_fields: Dict[str, Dict[str, str]],
    many_fields: Dict[str, Dict[str, str]],
    scalar_types: Dict[str, Dict[str, Any]],
    scalar_colnames: Dict[str, Dict[str, str]],
) -> None:
    Session = sessionmaker(bind=engine)
    session = Session()
    total = len(entities)
    # DB ground truth per table: which scalar columns are non-textual
    # (information_schema — used to coerce OParl "" stubs to NULL)
    non_text_db_cols = {tn: _non_text_db_columns(engine, tn)
                        for tn in main_tables}
    # person-privacy mode: legacy name columns gone (post-cutover) or fresh
    # database — names are redacted and encrypted into "Person_meta"
    privacy_mode = person_privacy_mode(engine)
    print(f'  Person privacy: {"ENCRYPTED (privacy mode)" if privacy_mode else "LEGACY plaintext (pre-cutover)"}')
    if privacy_mode:
        # the meta table must exist before the first person upsert
        ensure_person_privacy_schema(engine)
    env = dict(os.environ)

    progress_lock = threading.Lock()
    progress_count = [0]

    def _track_progress(count: int) -> None:
        with progress_lock:
            progress_count[0] += count
            done = progress_count[0]
        if done % PROGRESS_EVERY < count or done >= total:
            print(f"  Base upsert {min(done, total)}/{total} ...")

    # 1) Base insert / upsert — partitioned across workers (one connection
    # per worker, disjoint oparlIds, so partitions never conflict).
    def _upsert_partition(partition: List[Tuple[int, Entity]]) -> None:
        worker_session = Session()
        try:
            for _, ent in partition:
                t = main_tables[ent.key.table]
                skip_name_cols = PERSON_NAME_COLUMNS \
                    if privacy_mode and ent.key.table == 'Person' else None
                row = build_base_row(
                    ent, scalar_types, scalar_colnames,
                    non_text_db_cols=non_text_db_cols,
                    skip_scalar_cols=skip_name_cols,
                    redact_person=skip_name_cols is not None)
                stmt = insert(t).values(**row)
                # On conflict on oparlId, update when incoming modified is newer
                stmt = stmt.on_conflict_do_update(
                    index_elements=['oparlId'],
                    set_={
                        'id': row['id'],
                        'oparlKey': row['oparlKey'],
                        'type': row['type'],
                        'created': row['created'],
                        'modified': row['modified'],
                        'data': row['data'],
                        # include scalar columns dynamically
                        **{col: row[col] for col in row if col not in {'id', 'oparlKey', 'oparlId', 'type', 'created', 'modified', 'data'}},
                    },
                    where=(t.c.modified < row['modified']) if row['modified'] is not None else True,
                )
                try:
                    worker_session.execute(stmt)
                except Exception as e:
                    worker_session.rollback()
                    raise RuntimeError(
                        f"Base upsert failed for table={ent.key.table} oparlId={ent.key.oparl_id}"
                    ) from e
                if skip_name_cols is not None:
                    meta_state = _upsert_person_meta(worker_session, ent, env)
                    if meta_state == 'no-key':
                        worker_session.rollback()
                        raise RuntimeError(
                            "person-privacy: PERSON_NAME_PUBLIC_KEY is not "
                            "configured — refusing to import name-bearing "
                            f"person {ent.key.oparl_id} in privacy mode; set "
                            "the env var (public PEM path or inline PEM, see "
                            "docs/dataprotection.md) before re-running the "
                            "import")
                _track_progress(1)
            worker_session.commit()
        finally:
            worker_session.close()

    indexed = list(enumerate(entities.values(), 1))
    partitions: List[List[Tuple[int, Entity]]] = [[] for _ in range(IMPORT_WORKERS)]
    for item in indexed:
        partitions[item[0] % IMPORT_WORKERS].append(item)

    if IMPORT_WORKERS == 1:
        _upsert_partition(partitions[0])
    else:
        with ThreadPoolExecutor(max_workers=IMPORT_WORKERS) as pool:
            for fut in [pool.submit(_upsert_partition, part) for part in partitions if part]:
                fut.result()
    session.commit()
    # 2) Build oparlId -> sid map
    print('  Building oparlId->sid map ...')
    oparlid_to_sid: Dict[str, int] = {}
    for table_name, t in main_tables.items():
        print(f"    Scanning table '{table_name}' ...")
        rows = session.execute(t.select().with_only_columns(t.c.oparlId, t.c.sid)).all()
        for oparlId, sid in rows:
            if oparlId and sid:
                oparlid_to_sid[oparlId] = int(sid)
    # 3) Populate FK columns
    # One UPDATE ... FROM (VALUES ...) statement per table instead of one
    # UPDATE per entity (~107k round trips on every import).
    print('  Populating FK columns ...')
    fk_rows_by_table: Dict[str, List[Dict[str, Any]]] = {}
    for ent in entities.values():
        fields = single_fk_fields.get(ent.key.table) or {}
        if not fields:
            continue
        src_sid = oparlid_to_sid.get(ent.key.oparl_id)
        if not src_sid:
            continue
        row: Dict[str, Any] = {'sid': src_sid}
        for field in fields:
            v = ent.raw.get(field)
            row[f"{field}Sid"] = oparlid_to_sid.get(v) if isinstance(v, str) else None
        fk_rows_by_table.setdefault(ent.key.table, []).append(row)

    for table_name, rows in fk_rows_by_table.items():
        fk_cols = [f"{field}Sid" for field in single_fk_fields[table_name]]
        cols = ['sid'] + fk_cols
        # stay below PostgreSQL's 65535 bind-parameter limit per statement
        chunk_size = max(1, 60000 // len(cols))
        # explicit casts: psycopg2 sends untyped NULLs and PostgreSQL could
        # not infer the VALUES column types otherwise
        set_clause = ', '.join(f'"{c}" = v."{c}"::bigint' for c in fk_cols)
        for i in range(0, len(rows), chunk_size):
            chunk = rows[i:i + chunk_size]
            values_parts = []
            params: Dict[str, Any] = {}
            for j, row in enumerate(chunk):
                placeholders = []
                for c in cols:
                    key = f"{c}_{j}"
                    placeholders.append(f":{key}")
                    params[key] = row[c]
                values_parts.append(f"({', '.join(placeholders)})")
            v_cols = ', '.join(f'"{c}"' for c in cols)
            stmt = sa_text(
                f'UPDATE "{table_name}" AS t SET {set_clause} '
                f'FROM (VALUES {", ".join(values_parts)}) AS v({v_cols}) '
                f'WHERE t.sid = v."sid"::bigint'
            )
            session.execute(stmt, params)
    session.commit()
    # 4) Association rows
    # Collect deduped (src, tgt) pairs per association table and insert in
    # batches (execute_values) instead of one INSERT per pair.
    print('  Inserting association rows ...')
    pairs_by_table: Dict[str, set] = {}
    for ent in entities.values():
        src_sid = oparlid_to_sid.get(ent.key.oparl_id)
        if not src_sid:
            continue
        src_table = ent.key.table
        for field, tgt_table in many_fields.get(src_table, {}).items():
            value = ent.raw.get(field)
            if value is None or value is False:
                continue
            assoc_name = assoc_table_name(src_table, field, tgt_table)
            at = assoc_tables.get(assoc_name)
            if at is None or at is False:
                continue
            pairs = pairs_by_table.setdefault(assoc_name, set())
            if isinstance(value, list) and all(isinstance(x, str) for x in value):
                for url in value:
                    tgt_sid = oparlid_to_sid.get(url)
                    if tgt_sid:
                        pairs.add((src_sid, tgt_sid))
            elif isinstance(value, list) and all(is_entity_dict(x) for x in value):
                for obj in value:
                    url = obj.get('id')
                    if isinstance(url, str):
                        tgt_sid = oparlid_to_sid.get(url)
                        if tgt_sid:
                            pairs.add((src_sid, tgt_sid))
        # single-FK dict objects (invitation, location, verbatimProtocol,
        # resultProtocol etc.) become associations when they carry an id
        for field, tgt_table in single_fk_fields.get(src_table, {}).items():
            value = ent.raw.get(field)
            if value is None or value is False:
                continue
            assoc_name = assoc_table_name(src_table, field, tgt_table)
            at = assoc_tables.get(assoc_name)
            if at is None or at is False:
                continue
            if isinstance(value, dict):
                url = value.get('id')
                if isinstance(url, str):
                    tgt_sid = oparlid_to_sid.get(url)
                    if tgt_sid:
                        pairs_by_table.setdefault(assoc_name, set()).add((src_sid, tgt_sid))
                    else:
                        print(f"  Warning: URL in single FK dict not found in oparlId->sid map: {url}")

    from psycopg2.extras import execute_values
    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        for assoc_name, pairs in pairs_by_table.items():
            rows = list(pairs)
            execute_values(
                cur,
                f'INSERT INTO "{assoc_name}" ("srcSid", "tgtSid") VALUES %s ON CONFLICT DO NOTHING',
                rows,
                page_size=10000,
            )
            print(f"    {assoc_name}: {len(rows)} pairs")
        raw.commit()
    finally:
        raw.close()

# ----------------------------
# POST-CREATION MIGRATION (add missing scalar columns)
# ----------------------------
def add_missing_scalar_columns(engine, metadata, scalar_colnames, scalar_types, scalar_quote,
                               person_privacy: bool = False):
    insp = inspect(engine)
    for table_name, table in metadata.tables.items():
        existing_cols = {col['name'] for col in insp.get_columns(table_name)}
        print(f"Checking table '{table_name}' for missing scalar columns ...")
        print(f"  Existing columns: {existing_cols}")
        print(f"  Expected scalar columns: {set(scalar_colnames.get(table_name, {}).values())}")
        for orig_key, colname in scalar_colnames.get(table_name, {}).items():
            if person_privacy and table_name == 'Person' and \
                    colname in PERSON_NAME_COLUMNS:
                # person-privacy: never re-add dropped name columns
                continue
            if colname not in existing_cols:
                print(f"  Adding missing column '{colname}' (original key: '{orig_key}') to table '{table_name}'")
                sa_type = scalar_types[table_name][orig_key]
                ddl = text(
                    f'ALTER TABLE "{table_name}" ADD COLUMN '
                    f'"{colname}" {sa_type.compile(dialect=engine.dialect)}'
                )
                with engine.begin() as conn:
                    conn.execute(ddl)

# ----------------------------
# MAIN

# pgGen root — two scopes (change: windowed-oparl-import, 2026-12-31):
#   window (default; update pipeline): PASS 1 parses ONLY the crawl
#     window files passed by sync; every reference not in the window is
#     resolved from the ingested `data` JSONB state (pgGenUrlResolver
#     materializes entities verbatim, recursively) — the shared crawl
#     cache is NEVER enumerated. A window-scope run without window
#     files (plain CLI) falls back to the full listing without DB
#     seeding (bulk import path).
#   legacy (kill switch RISKI_PGEN_IMPORT_SCOPE=legacy or explicit
#     `scope='legacy'`): the historical full-directory scan with
#     today's byte-equal behavior (initial bulk import / DROP_ALL
#     rebuild).# ----------------------------
def main(directory: str, window_files: Iterable[str] | None = None,
         scope: str | None = None):
    # Shared engine from the centralised DB layer (config: private.py/env).
    # Maintenance credential: FORCE RLS on "Person_meta" binds the owner
    # too, so the ingest path presents app.access_level=999 like every
    # other maintenance consumer (person-privacy trust matrix,
    # docs/dataprotection.md).
    from src.db import get_engine, CONNECT_TIMEOUT  # noqa: F401
    from src.db.rls import MAINTENANCE_ACCESS_LEVEL
    from src.instanceConfig import flag, setting as _ic_setting

    engine = get_engine(access_level=MAINTENANCE_ACCESS_LEVEL)
    metadata = MetaData()
    if DROP_ALL:
        print('Dropping existing tables ...')
        drop_all_tables(engine)
        print('PASS 1: Collecting entities ...')
    # Import scope (change: windowed-oparl-import). The update pipeline
    # passes `window_files` — scope 'window' is then implied. The CLI
    # default follows the instance-config knob
    # (default window): legacy = the historical full-directory scan.
    if window_files is not None:
        scope = scope or 'window'
    if scope is None:
        scope = _ic_setting('import', 'scope') or 'window'
        explicit = _ic_setting('import', 'scope', env='RISKI_PGEN_IMPORT_SCOPE')
        if explicit:
            scope = explicit
    scope = str(scope).lower()
    if scope not in ('window', 'legacy'):
        scope = 'window'
    resolver_stats = None
    if scope == 'window':
        if window_files is not None:
            print(f'Scope: window ({len(list(window_files))} window '
                  'files; fallback seed from DB `data` payloads)')
            print('PASS 1: Collecting entities (window) ...')
            entities, url_to_key, all_tables = pass1_collect(
                directory, files=window_files)
            # DB-anchored resolution: every reference not in the window
            # parse is pulled from the ingested `data` JSONB state — the
            # crawl cache is only touched for explicit misses (spec
            # scenarios).
            from src.pgGenUrlResolver import WindowResolver
            resolver = WindowResolver(
                engine, miss_budget=int(_ic_setting(
                    'import', 'miss_budget', env='RISKI_PGEN_MISS_BUDGET',
                    cast=float) or 200))
            resolver_stats = resolver.seed_unresolved(entities, url_to_key)
            print(f"  Resolver: db_hits={resolver_stats['db_hits']} "
                  f"db_misses={resolver_stats['db_misses']} "
                  f"(probed {resolver_stats['probed']})")
        else:
            # window scope without a window file list = the CLI bulk
            # import path: full listing (no window to import), NO DB
            # seeding (the corpus already resolves its references from
            # the files — seeding would only add DB chatter)
            print('Scope: window WITHOUT window files — bulk import '
                  'path, full listing (no DB seeding)')
            entities, url_to_key, all_tables = pass1_collect(directory)
        # window tables include the DB-seeded closure (entities from
        # `data` payloads may reference tables the window files never
        # carried, e.g. Body) — otherwise make_main_tables does not
        # build them and insert_all walks into a KeyError
        all_tables |= {e.key.table for e in entities.values()}
        person_privacy = _enforce_window_privacy_mode(engine)
    else:
        print('PASS 1: Collecting entities ...')
        entities, url_to_key, all_tables = pass1_collect(directory)
    print(f'  -> Found {len(entities)} entities in {len(all_tables)} tables')
    print('PASS 2: Detecting relationships ...')
    single_fk_fields, many_fields = detect_relationships(entities, url_to_key)
    print('  -> Relationships detected')    #print(f"Single FKs: {sum(len(f) for f in single_fk_fields.values())} fields across {len(single_fk_fields)} tables")
    #print("Sing values: ", {t: list(f.keys()) for t, f in single_fk_fields.items()})
    #print(f"Many FKs: {sum(len(f) for f in many_fields.values())} fields across {len(many_fields)} tables")
    #print("Many values: ", {t: list(f.keys()) for t, f in many_fields.items()})
    scalar_types, scalar_colnames, scalar_quote = detect_scalar_columns(entities, single_fk_fields, many_fields)
    #print('  -> Scalar columns detected',scalar_colnames)
    if scope == 'window':
        # geometry anti-shrink (change: windowed-oparl-import): the
        # window's join of scalars/FKs is derived from a NARROW corpus —
        # the realized ingestion DDL dominates. A field that the legacy
        # full corpus classified as a link (its `*Sid` column exists)
        # but the window failed to resolve (DB miss) must NOT fabricate
        # a same-named scalar column: drop it here with a counter so
        # the phase report shows why the FK refresh was skipped.
        scalar_types, scalar_colnames, scalar_quote = \
            _drop_conflicting_window_scalars(
                engine, single_fk_fields, many_fields,
                scalar_types, scalar_colnames, scalar_quote)

    before_snapshot = migration_preservation_snapshot(engine)
    if scope != 'window':
        # legacy scope: the historical semantics (window scope already
        # resolved privacy via _enforce_window_privacy_mode above)
        person_privacy = person_privacy_mode(engine)
    print('Building schema ...')
    main_tables = make_main_tables(metadata, all_tables, single_fk_fields, scalar_types, scalar_colnames, scalar_quote,
                                   person_privacy=person_privacy)
    # create also assoc tables for single FKs to allow later migration from single to many without downtime
    assoc_tables = make_assoc_tables(metadata, many_fields, single_fk_fields)
    metadata.create_all(engine)  # creates only missing tables
    # Add any scalar columns that were not present at creation time
    add_missing_scalar_columns(engine, metadata, scalar_colnames, scalar_types, scalar_quote,
                               person_privacy=person_privacy)
    ensure_project_schema(engine)
    ensure_person_privacy_schema(engine)
    after_schema_snapshot = migration_preservation_snapshot(engine)
    verify_preservation(before_snapshot, after_schema_snapshot)
    print('Inserting data ...')
    insert_all(engine, main_tables, assoc_tables, entities, url_to_key, single_fk_fields, many_fields, scalar_types, scalar_colnames)
    after_import_snapshot = migration_preservation_snapshot(engine)
    verify_preservation(before_snapshot, after_import_snapshot)
    insp = inspect(engine)
    print('Created tables:')
    for t in insp.get_table_names():
        print(' -', t)
    print('Done.')


def _drop_conflicting_window_scalars(
    engine,
    single_fk_fields: Dict[str, Dict[str, str]],
    many_fields: Dict[str, Dict[str, str]],
    scalar_types: Dict[str, Dict[str, Any]],
    scalar_colnames: Dict[str, Dict[str, str]],
    scalar_quote: Dict[str, Dict[str, bool]],
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, str]],
           Dict[str, Dict[str, bool]]]:
    """Window-mode geometry guard (change: windowed-oparl-import).

    For every (table, field) the window classified as a SCALAR column
    while the live ingestion DDL already carries the relational twin
    (`<field>Sid` column or an association table) the scalar candidate
    is DROPPED — the field belongs to the realized link geometry and a
    same-named text column would fork the schema (behavior the full
    corpus could never produce). Returns the cleaned triple +
    counters; never raises (best-effort DDI read)."""
    from sqlalchemy import text

    dropped: list[str] = []
    try:
        with engine.connect() as conn:
            db_cols: Dict[str, set] = {}
            for t in set(scalar_types) | set(single_fk_fields):
                rows = conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = :t"), {"t": t}).fetchall()
                db_cols[t] = {r[0] for r in rows}
        for t, cols in list(scalar_colnames.items()):
            live = db_cols.get(t, set())
            for orig_key, colname in list(cols.items()):
                # conflict detector: field f with an already-wired
                # relational twin f'{f}Sid' (the realized single-FK
                # object column) — drop the scalar twin so window
                # misses cannot fabricate a text column beside the FK
                if f"{orig_key}Sid" in live:
                    dropped.append(f"{t}.{orig_key}")
                    scalar_types.get(t, {}).pop(orig_key, None)
                    cols.pop(orig_key, None)
                    scalar_quote.get(t, {}).pop(orig_key, None)
    except Exception as exc:  # noqa: BLE001 - guard is best-effort
        print(f"  Warning: window geometry guard degraded: {exc}")
        return scalar_types, scalar_colnames, scalar_quote
    if dropped:
        print(f"  Window geometry guard dropped conflicting window "
              f"scalars (DB link columns win): {sorted(dropped)}")
    return scalar_types, scalar_colnames, scalar_quote


def _enforce_window_privacy_mode(engine,
                                 _insp=None):
    """Window-mode privacy hardening (change: windowed-oparl-import,
    deployment finding 2026-12-31).

    person_privacy_mode() keys on the logal decision endpoint: a
    ``"Person"`` table WITH a ``name`` column ⇒ LEGACY plaintext path.
    On the ka-ris DB that column still exists while the privacy facade
    IS provisioned (``Person_meta`` table — `db.rls ensured` line in
    the update report) — an inconsistency produced by the historical
    cutover path on a different database. Writing plaintext names
    behind a provisioned facade would defeat the person-privacy
    boundary, so window-scope imports RESOLVE to:

      * privacy mode OFF only when BOTH the facade is absent AND the
        name column exists (a genuine pre-cutover database — bulk
        legacy import path); otherwise ON (fresh databases and
        facade-provisioned DBs alike).
    """
    from sqlalchemy import inspect as _inspect
    insp = _insp or _inspect(engine)
    has_name = False
    if insp.has_table('Person'):
        has_name = 'name' in {c['name'] for c in insp.get_columns('Person')}
    facade = insp.has_table('Person_meta')
    if not has_name:
        return True                       # fresh / post-cutover: name-free
    if facade:
        # a provisioned facade beside a legacy name column: the cutover
        # migration was never finished on THIS database — refuse the
        # plaintext path, keep the encrypted one
        print('  Person privacy: ENFORCED for window import — the privacy '
              'facade (Person_meta) is provisioned but "Person".name still '
              'exists (pre-cutover artifact on this DB); plaintext name '
              'writing is refused. Run the person-privacy cutover on THIS '
              'database to retire the legacy column '
              '(scripts/person_privacy_migrate.py).')
        return True
    return False                          # genuine pre-cutover DB (legacy)


def ensure_person_privacy_schema(engine) -> None:
    """Best-effort idempotent provisioning of the person-privacy boundary
    (`"Person_meta"` DDL + FORCE RLS + RO-role REVOKE — change:
    person-privacy-port). Re-run on every import/self-heals the RO role
    grant state (default privileges would re-grant SELECT to wiski)."""
    from src.db.rls import ensure_person_privacy

    try:
        ensure_person_privacy(engine)
    except Exception as exc:  # noqa: BLE001 - never block the import run
        print(f"  Warning: person-privacy provisioning failed: {exc}")


def migrate_project_schema_only() -> None:
    """Apply only additive RIS-KI-owned OParl schema/index changes.

    This is the recommended upgrade path for an already populated OParl DB when
    raw OParl JSON does not need to be re-imported.
    """
    from src.db import get_engine

    engine = get_engine()
    before = migration_preservation_snapshot(engine)
    ensure_project_schema(engine)
    ensure_person_privacy_schema(engine)
    after = migration_preservation_snapshot(engine)
    verify_preservation(before, after)
    print(json.dumps({
        "status": "ok",
        "mode": "schema-only",
        "preservation_before": before.get("generated", {}),
        "preservation_after": after.get("generated", {}),
    }, ensure_ascii=False))


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(
        description="Create/update OParl provider DB without destroying generated RIS-KI data."
    )
    parser.add_argument("directory", nargs="?", help="Directory containing OParl JSON files")
    parser.add_argument(
        "--schema-only", action="store_true",
        help="Only add project-owned tables/indexes; do not import OParl JSON"
    )
    args = parser.parse_args()
    if args.schema_only:
        migrate_project_schema_only()
    else:
        if not args.directory:
            parser.error("directory is required unless --schema-only is used")
        main(args.directory)
