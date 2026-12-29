"""Hybrid multi-signal recall for RIS-KI search (change: categorization-indexing).

Combines three candidate signals over the OParl tables:
  L  = trigram lexical similarity over indexed `name` columns
       (GIN indexes created by pgGen)
  Vn = name vectors from `{item}_name_vecs` (pgvector cosine)
  Vc = content vectors from `contentEmbeddings` (pgvector cosine, File only)

Quoted spans in the query (change: quoted-phrase-search, "die Anstoß")
add phrase-scoped candidates to the lexical slot: names (every table) and
— for the File table — stored TEXT that contains the phrase verbatim
(ILIKE, wildcard-escaped, trgm-GIN-indexed on File_chunks.text by
phrase-recall-chunk-text). Name hits score by pg_trgm `word_similarity`
(≈1 for verbatim containment); body-text hits normalize at lexical 1.0
(containment IS the guarantee) with newest-meeting-date tie-break, carry
`phrase_match` + shortest-containing-chunk (`phrase_chunk`) provenance
(refine input) and full lexical override participation. Kill switch
`RISKI_PHRASE_RECALL=0`; parser/rules in `src/search/queryPhrase.py`
(prompt-facing surfaces always receive the quote-free form).

Signals are fused per item table by **weighted fusion** (change:
fix-hybrid-search-ranking) and then handed to the reranker (pgTimeline),
which remains the final ranking step — note: reranking is currently
dropped in favour of the SystemOne decision model (``RERANK_URL`` unset →
pass-through at 1.0), so in production the fusion weights and the lexical
override are the active reordering signals.

Fusion modes (``search.fusion_mode``):
  "scores" (default) — per-signal normalized score blending; absolute
  calibration anchors in ``search.fusion_score_calibration`` keep
  within-signal strength (a 0.35-distance chunk beats a 0.47 one) weighted
  by the same weights; ties broken on oparlKey.
  "rrf" — original rank-only reciprocal-rank fusion (kill switch).

> Sync rule: this docstring and ``docs/search-weights.md`` document the
> same behaviour — any change here MUST be mirrored there in the same
> commit. The code is the source of truth.

RRF mode reference: ``score(id) = Σ_s w_s / (k + rank_s)`` over the signals
that contributed the id (rank starts at 1, k = RRF_K = 60). Weights are
instance-configurable via the ``search`` section (env
``RISKI_SEARCH__*`` > config/instance.yaml > code defaults in
src/instanceConfig.DEFAULTS); ``search.weighted_fusion: false`` reverts to
plain unweighted RRF.

Structured filters are applied pre-fusion as WHERE clauses / key sets, so
they reduce candidate volume before reranking. Lexical candidates carry
their trigram similarity in the candidate provenance (``lexical_sim``),
exposed in ``top_files[].match``; ``search_stage`` (pgTimeline) uses it to
keep lexically-matching Files that the rerank cutoff would otherwise drop
(``search.lexical_rerank_override``). Recall depth is instance-configurable
(``search.per_signal``, default 100) and the rerank gate runs over a
wider-than-top_k window (``search.rerank_max_candidates``, default 60)
before the final ``top_k`` cut — deep content matches (e.g. Gemeinderat
minutes) can survive into ``top_files``. See docs/search-weights.md.

Note on identity: all query builders within one ``hybrid_candidates`` call
share a single ``MetaData``/``Table`` per item table — SQLAlchemy emits a
duplicate-alias FROM when two ``Table`` objects of the same name appear in
one statement.
"""

# Dual-mode import support: allow running directly as a script.
try:
    import _bootstrap  # noqa: F401  (script mode: puts repo root on sys.path)
except ImportError:
    pass

from typing import Any, Dict, List, Optional, Sequence, Tuple

import re

import sqlalchemy as sa
from sqlalchemy import Column, MetaData, Table, select, text
from pgvector.sqlalchemy import Vector

from src.search.apiTrace import trace
from src.db import _load_private
from src.timing import timed, timed_block
import os

# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------
RRF_K = 60
DEFAULT_CANDIDATES_PER_SIGNAL = 50
LEXICAL_SIMILARITY_THRESHOLD = 0.30
# Quoted-phrase body-text containment score (change: phrase-recall-chunk-
# text): verbatim hits normalize at the top of the lexical scale —
# word_similarity(saturating) against chunks cannot discriminate, and the
# containment IS the guarantee.
_PHRASE_CONTAINMENT_SCORE = 1.0

# table -> (name column, date column) used for lexical recall and year filters
TABLE_NAME_COL = {
    "Paper": "name",
    "File": "name",
    "AgendaItem": "name",
    "Meeting": "name",
}
TABLE_DATE_COL = {
    "Paper": "date",
    "File": "date",
    "AgendaItem": "start_date",
    "Meeting": "start_date",
}
CANDIDATE_TABLES = ("Paper", "File", "AgendaItem", "Meeting")

DEFAULT_STOP_TERMS_FILE = "config/lexical_stop_terms.txt"


def load_stop_terms() -> List[str]:
    """Load the lexical stop-term list (design decision 6).

    Resolution order: path from private.py ``LEXICAL_STOP_TERMS_FILE`` or
    env ``LEXICAL_STOP_TERMS_FILE``, else the shipped
    ``config/lexical_stop_terms.txt``. A missing/unset file yields an empty
    list (no stripping). The list itself lives in a separate file —
    private.py only references it — so deployments differ without code
    changes.
    """
    pr = _load_private()
    path = None
    if pr is not None:
        path = getattr(pr, "LEXICAL_STOP_TERMS_FILE", None)
    from src.instanceConfig import setting
    path = path or setting(
        "paths", "lexical_stop_terms_file", env="LEXICAL_STOP_TERMS_FILE"
    ) or DEFAULT_STOP_TERMS_FILE
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def _pg_regex_escape(term: str) -> str:
    """Escape a stop term for use inside a PostgreSQL regex alternation."""
    return re.sub(r"([\\.^$|(){}\[\]*+?])", r"\\\1", term)


def _strip_terms_py(text: str, terms: Sequence[str]) -> str:
    """Remove stop terms from a query string (case-insensitive, word bounds)."""
    if not terms:
        return text
    pattern = re.compile(r"\b(" + "|".join(_pg_regex_escape(t) for t in terms) + r")\b", re.IGNORECASE)
    return re.sub(r"\s+", " ", pattern.sub("", text)).strip()


def _strip_expr(name_col, terms: Sequence[str]):
    """SQL expression stripping stop terms from a name column."""
    pattern = r"\m(" + "|".join(_pg_regex_escape(t) for t in terms) + r")\M"
    return sa.func.regexp_replace(sa.func.lower(name_col), pattern, "", "gi")


# ----------------------------------------------------------------------
# Structured filters (task 4.4)
# ----------------------------------------------------------------------
_FACETS = {
    "paperType", "year", "result", "role", "authoritative", "tag", "district",
    "organization",
}
_OPS = {"in", "eq", "range"}
_YEAR_BASES = {"paper", "meeting", "file"}


class FilterError(ValueError):
    """Raised for structurally invalid filter specifications."""


def parse_filters(filters: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Validate and normalize the structured filter list.

    Supported shapes (see change design decision 5):
      {"facet": "paperType",     "op": "in", "values": [...]}
      {"facet": "year",          "op": "range", "from": "2021", "to": "2022",
       "basis": "meeting"}                                     # default: paper
      {"facet": "result",        "op": "in", "values": [...]}
      {"facet": "role",          "op": "in", "values": [...]}
      {"facet": "authoritative", "op": "eq", "value": true}
      {"facet": "tag", "scheme": "district", "op": "in", "values": [...]}
      {"facet": "district",      "op": "in", "values": [...]}
    """
    if not filters:
        return []
    normalized: List[Dict[str, Any]] = []
    for f in filters:
        if not isinstance(f, dict):
            raise FilterError(f"Filter must be an object, got {f!r}")
        facet = f.get("facet")
        if facet not in _FACETS:
            raise FilterError(f"Unknown facet {facet!r}; expected one of {sorted(_FACETS)}")
        op = f.get("op", "in")
        if op not in _OPS:
            raise FilterError(f"Unknown filter op {op!r}; expected one of {sorted(_OPS)}")

        norm: Dict[str, Any] = {"facet": facet, "op": op}
        if op == "in":
            values = f.get("values")
            if not isinstance(values, (list, tuple)) or not values:
                raise FilterError(f"'in' filter for {facet!r} requires a non-empty 'values' list")
            norm["values"] = [str(v) for v in values]
        elif op == "eq":
            if "value" not in f:
                raise FilterError(f"'eq' filter for {facet!r} requires 'value'")
            norm["value"] = f["value"]
        else:  # range
            if facet != "year":
                raise FilterError(f"'range' op is only supported for facet 'year', got {facet!r}")
            norm["from"] = f.get("from")
            norm["to"] = f.get("to")
            if norm["from"] is None and norm["to"] is None:
                raise FilterError("year range filter requires 'from' and/or 'to'")
            basis = f.get("basis", "paper")
            if basis not in _YEAR_BASES:
                raise FilterError(f"year basis must be one of {sorted(_YEAR_BASES)}, got {basis!r}")
            norm["basis"] = basis
        if facet == "tag":
            scheme = f.get("scheme")
            if not scheme:
                raise FilterError("tag filter requires a 'scheme' (e.g. 'document-type', 'topic')")
            norm["scheme"] = str(scheme)
        if facet == "organization" and op != "in":
            raise FilterError("organization filter supports op 'in' (names) only")
        normalized.append(norm)
    return normalized


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


# ----------------------------------------------------------------------
# Candidate signals (task 4.2)
# ----------------------------------------------------------------------
@timed
def lexical_candidates(
    conn,
    query: str,
    tbl,
    limit: int = DEFAULT_CANDIDATES_PER_SIGNAL,
    threshold: float = LEXICAL_SIMILARITY_THRESHOLD,
    extra_where: Optional[List] = None,
    stop_terms: Optional[Sequence[str]] = None,
) -> List[Tuple[str, str, float]]:
    """Trigram lexical candidates over the indexed name column.

    ``tbl`` is a shared Table object. Both the query and the name column
    are stripped of the configured stop terms (e.g. the city name) before
    similarity — see design decision 6. Returns ``(oparlKey, name,
    similarity)`` ordered by descending similarity. At current corpus sizes
    an ordered scan is fast enough despite the GIN index only accelerating
    the % operator.
    """
    terms = load_stop_terms() if stop_terms is None else list(stop_terms)
    name_col = getattr(tbl.c, TABLE_NAME_COL[tbl.name])
    if terms:
        compared = _strip_expr(name_col, terms)
        compared_query = _strip_terms_py(query, terms)
    else:
        compared = sa.func.lower(name_col)
        compared_query = query.lower()
    stmt = (
        select(tbl.c.oparlKey, name_col, sa.func.similarity(compared, compared_query).label("sim"))
        .where(sa.func.similarity(compared, compared_query) > threshold)
    )
    for f in extra_where or []:
        stmt = stmt.where(f)
    # deterministic tie-break on oparlKey: identical scores (duplicate
    # names / identical vectors) must order identically across runs and
    # connections (change: api-latency-optimization, parity requirement)
    stmt = stmt.order_by(sa.desc("sim"), sa.asc(tbl.c.oparlKey)).limit(limit)
    return [(row.oparlKey, row[1], float(row.sim)) for row in conn.execute(stmt)]


# ----------------------------------------------------------------------
# Quoted-phrase candidates (change: quoted-phrase-search)
# ----------------------------------------------------------------------
def phrase_recall_enabled() -> bool:
    """Kill switch for quoted-phrase recall (change: quoted-phrase-search).
    Default ON; ``RISKI_PHRASE_RECALL=0`` treats quoted spans as plain text
    (pre-change behaviour — the sanitizer still accepts the quote char).
    Default anchored in ``search.phrase_recall`` (change:
    config-anchored-env-defaults)."""
    from src.instanceConfig import flag
    return flag("search", "phrase_recall", env="RISKI_PHRASE_RECALL")


def _ilike_escape(phrase: str) -> str:
    """Escape LIKE/ILIKE wildcards inside a phrase parameter (backslash is
    the LIKE default escape character)."""
    return (phrase.replace("\\", "\\\\")
                  .replace("%", "\\%")
                  .replace("_", "\\_"))


@timed
def phrase_candidates(
    conn,
    phrases: Sequence[str],
    tbl,
    limit: int = DEFAULT_CANDIDATES_PER_SIGNAL,
    extra_where: Optional[List] = None,
) -> List[Tuple[str, str, float, str, Optional[int]]]:
    """Quoted-phrase candidates: names / stored text that CONTAIN the phrase.

    ``phrases`` are the parsed quoted spans (raw text, whitespace-normalized)
    — compared case-insensitively as contiguous substrings, exempt from
    stop-term stripping (the user explicitly marked the words as one term;
    design D2). Matching is driven by ILIKE — the trgm-GIN-accelerated
    indexed containment semantics a user's manual ``ILIKE '%phrase%'``
    probe reproduces.

    Two arms (change: phrase-recall-chunk-text):

    - **name arm** (every table): the name column contains the phrase,
      scored by ``word_similarity`` (tightest extent wins).
    - **body-text arm** (File only): ``File_chunks.text`` contains the
      phrase — the primary surface for exact terms in protocols/Anträge
      whose file names don't mention them. Scored as a verbatim hit
      (``_PHRASE_CONTAINMENT_SCORE``: word_similarity saturates against
      long chunks and cannot discriminate). Best chunk = shortest
      containing chunk (tie → lowest ``chunk_index``), carried as
      provenance and reused by the summary refine.

    Returns ``(oparlKey, name, score, phrase, phrase_chunk)`` ordered by
    descending score; the FINAL tie-break is newest attached-meeting date
    first, then ``oparlKey`` (location-intent broad-hit convention). The
    score flows into the lexical fusion slot, so weighting/override
    mechanics are shared with the lexical signal."""
    if not phrases or not phrase_recall_enabled():
        return []
    name_col = getattr(tbl.c, TABLE_NAME_COL[tbl.name])
    date_col = getattr(tbl.c, TABLE_DATE_COL[tbl.name]).label("date")
    rows: List[Tuple[float, Any, str, str, str, Optional[int]]] = []

    # name arm (entity names — Paper/AgendaItem/Meeting/File titles)
    for phrase in phrases:
        wsim = sa.func.word_similarity(
            sa.func.lower(phrase), sa.func.lower(name_col))
        stmt = (
            select(tbl.c.oparlKey, name_col, date_col, wsim.label("sim"))
            .where(name_col.ilike(f"%{_ilike_escape(phrase)}%"))
        )
        for f in extra_where or []:
            stmt = stmt.where(f)
        stmt = (stmt.order_by(sa.desc("sim"), sa.asc(tbl.c.oparlKey))
                    .limit(limit))
        for row in conn.execute(stmt):
            rows.append((float(row.sim), row.date, row.oparlKey, row[1],
                         phrase, None))

    # body-text arm (change: phrase-recall-chunk-text) — File chunks carry
    # the phrase verbatim where names don't ("die Anstoß" case: 19 files)
    if tbl.name == "File":
        chunks = Table("File_chunks", MetaData(), autoload_with=conn)
        clen = sa.func.char_length(chunks.c.text)
        for phrase in phrases:
            inner = (
                select(tbl.c.oparlKey, tbl.c.name, date_col,
                       chunks.c.chunk_index.label("chunk_index"))
                .select_from(tbl.join(chunks, chunks.c.file_sid == tbl.c.sid))
                .where(chunks.c.text.ilike(f"%{_ilike_escape(phrase)}%"))
            )
            for f in extra_where or []:
                inner = inner.where(f)
            # best chunk per file: shortest containing chunk, tie on index;
            # then newest attached-meeting date first (broad-hit convention)
            inner = (
                inner.order_by(tbl.c.oparlKey, clen.asc(),
                               chunks.c.chunk_index.asc())
                .distinct(tbl.c.oparlKey)
            ).subquery()
            outer = (
                select(inner.c.oparlKey, inner.c.name, inner.c.date,
                       inner.c.chunk_index)
                .order_by(sa.desc(inner.c.date), sa.asc(inner.c.oparlKey))
                .limit(limit)
            )
            for row in conn.execute(outer):
                rows.append((_PHRASE_CONTAINMENT_SCORE, row.date,
                             row.oparlKey, row[1], phrase,
                             int(row.chunk_index)))

    def _date_ts(d) -> float:
        try:
            return d.timestamp() if d is not None else 0.0
        except Exception:  # pragma: no cover - date objects lack .timestamp
            return 0.0

    def _sortkey(r):
        return (-r[0], -_date_ts(r[1]), r[2])

    # dedup across phrases/arms: keep the best row per key (score desc,
    # newest date, key); at full equality prefer the row carrying chunk
    # provenance (containment in body text beats a bare name hit)
    best: Dict[str, Any] = {}
    for r in rows:
        k = r[2]
        cur = best.get(k)
        if cur is None or _sortkey(r) < _sortkey(cur) or (
                _sortkey(r) == _sortkey(cur) and r[5] is not None
                and cur[5] is None):
            best[k] = r
    final = sorted(best.values(), key=_sortkey)
    return [(k, n, s, p, ch) for s, _d, k, n, p, ch in final]


@timed
def name_vector_candidates(
    conn,
    query_embedding: Sequence[float],
    tbl,
    limit: int = DEFAULT_CANDIDATES_PER_SIGNAL,
    extra_where: Optional[List] = None,
) -> List[Tuple[str, float]]:
    """Name-vector nearest neighbors from ``{table}_name_vecs``.

    Returns ``(oparlKey, cosine_distance)``. Missing table yields [] so
    fusion degrades gracefully (design decision 4).
    """
    vec_table = f"{tbl.name}_name_vecs"
    if not _has_table(conn, vec_table):
        return []
    # Declared explicitly: reflection would drop the pgvector comparator.
    vec = Table(
        vec_table, MetaData(),
        Column("oparl_key", sa.String(500), primary_key=True),
        Column("embedding", Vector(1024)),
    )
    name_col = getattr(tbl.c, TABLE_NAME_COL[tbl.name])
    dist = vec.c.embedding.cosine_distance(query_embedding).label("distance")
    stmt = (
        select(vec.c.oparl_key, dist)
        .select_from(vec)
        .where(dist < 0.9)  # keep only plausibly related items
    )
    # constrain via subquery on the item table's keys
    item_keys = select(tbl.c.oparlKey)
    for f in extra_where or []:
        item_keys = item_keys.where(f)
    stmt = stmt.where(vec.c.oparl_key.in_(item_keys.scalar_subquery()))
    stmt = stmt.order_by(sa.asc("distance"), sa.asc(vec.c.oparl_key)).limit(limit)
    return [(row.oparl_key, float(row.distance)) for row in conn.execute(stmt)]


@timed
def _chunk_recall_enabled() -> bool:
    """Kill switch for chunk-level content recall (change: content-chunking).
    Default ON; ``RISKI_CHUNK_RECALL=0`` restricts the content signal to
    single/head vectors (chunk_index = 0) — the pre-chunking behaviour — for
    emergency rollback. Note: files whose oversized documents were backfilled
    have their legacy vector replaced, so they drop out of the content signal
    in that mode until the switch is re-enabled. Default anchored in
    ``search.chunk_recall`` (change: config-anchored-env-defaults)."""
    from src.instanceConfig import flag

    return flag("search", "chunk_recall", env="RISKI_CHUNK_RECALL")


def _bm25_recall_enabled() -> bool:
    """Kill switch + adoption gate for the term-rank signal (change:
    add-bm25-hybrid-search). Default OFF — enabling is a measured operator
    decision (golden-set gate, design D4). Resolution: config
    ``search.bm25_recall`` (env overlay ``RISKI_SEARCH__BM25_RECALL`` > config
    file > default false), additionally hard-blocked by the conventional
    in-module kill switch ``RISKI_BM25_RECALL=0`` (same set of falsy values as
    the other two signal switches) for instant rollback."""
    if os.getenv("RISKI_BM25_RECALL", "").strip().lower() in {
        "0", "false", "no", "off",
    }:
        return False
    try:
        from src.instanceConfig import section
        return bool(section("search").get("bm25_recall", False))
    except Exception:  # noqa: BLE001 - config failure keeps signal off
        return False


def bm25_candidates(
    conn,
    query: str,
    tbl,
    limit: int = DEFAULT_CANDIDATES_PER_SIGNAL,
    extra_where: Optional[List] = None,
    stop_terms: Optional[Sequence[str]] = None,
) -> List[Tuple[str, float, Optional[int]]]:
    """Term-rank candidates over stored chunk text (File only; change:
    add-bm25-hybrid-search).

    bm25-style ranking where trigram similarity saturates: a german-config
    generated ``tsvector`` over the PII-masked ``File_chunks.text_pii``
    matched against ``websearch_to_tsquery('german', …)`` and scored with
    ``ts_rank_cd`` (term-frequency + IDF-style ranking with length
    normalization). Unquoted multi-term queries get ranked discrimination
    among all-terms vs partial matches — ranked order, not containment.

    Query build: quoted spans are excluded (they are the phrase arm's job);
    stop terms are stripped on the query side like the lexical signal. An
    empty parsed query (pure stopwords/quotes) yields NO candidates and, in
    particular, never a table-wide scan (spec scenario).

    Chunk grain, one line per file (collapse mirrors the vector arm):
    oversampled chunk matches, deduped per file keeping the BEST
    ``ts_rank_cd`` (tie → lowest ``chunk_index``), then ranked and truncated
    to ``limit``. Returns ``(oparlKey, ts_rank_cd, chunk_index)`` ordered by
    descending rank; deterministic tie-break on ``oparlKey``."""
    from src.search.queryPhrase import bare_query

    text = _strip_terms_py(bare_query(query).lower(),
                           list(load_stop_terms() if stop_terms is None
                                else stop_terms))
    if not text.strip():
        return []
    tsq = sa.func.websearch_to_tsquery("german", text.replace('"', " ").strip())
    chunks = Table("File_chunks", MetaData(), autoload_with=conn)
    rank = sa.func.ts_rank_cd(chunks.c.text_tsv, tsq).label("rank")
    stmt = (
        select(tbl.c.oparlKey, rank, chunks.c.chunk_index)
        .select_from(tbl.join(chunks, chunks.c.file_sid == tbl.c.sid))
        .where(chunks.c.text_tsv.op("@@")(tsq))
    )
    for f in extra_where or []:
        stmt = stmt.where(f)
    # oversample chunk matches so enough DISTINCT files survive the dedup
    oversample = min(max(limit * 3, 150), 600)
    stmt = (
        stmt.order_by(sa.desc("rank"), sa.asc(tbl.c.oparlKey),
                      sa.asc(chunks.c.chunk_index))
        .limit(oversample)
    )

    best: Dict[str, Tuple[float, Optional[int]]] = {}
    for oparl_key, rk, chunk_index in conn.execute(stmt):
        cur = best.get(oparl_key)
        # best-rank wins; ties keep the LOWEST chunk (explicit rule, not
        # accidental input order)
        if cur is None or rk > cur[0] or (rk == cur[0]
                                          and chunk_index is not None
                                          and (cur[1] is None
                                               or chunk_index < cur[1])):
            best[oparl_key] = (float(rk), chunk_index)
    ranked = sorted(
        best.items(),
        key=lambda kv: (-kv[1][0], kv[0]),
    )[:limit]
    return [(k, r, c) for k, (r, c) in ranked]


def content_vector_candidates(
    conn,
    query_embedding: Sequence[float],
    limit: int = DEFAULT_CANDIDATES_PER_SIGNAL,
    extra_where: Optional[List] = None,
    file_tbl=None,
) -> List[Tuple[str, float, Optional[int]]]:
    """Content-vector nearest neighbors from ``contentEmbeddings`` (File only).

    Chunk granularity (change: content-chunking): a file is represented by
    its best-matching chunk. Implementation: an HNSW top-N over *vectors*
    (oversampled — a file has ~1–70 chunks) followed by per-file dedup in
    the application; a ``DISTINCT ON (oparlKey)`` aggregation would force an
    oparlKey-first sort that the HNSW index cannot serve (8.5s vs 0.02s).
    Returns ``(oparlKey, cosine_distance, chunk_index)``; legacy single
    vectors carry ``chunk_index = 0``. When ``file_tbl`` is given (shared
    Table object), filters referencing File columns are applied via a join —
    the embeddings table itself carries no metadata.
    """
    # Declared explicitly: reflection would drop the pgvector comparator.
    emb = Table(
        "contentEmbeddings", MetaData(),
        Column("oparlKey", sa.String(500)),
        Column("value", Vector(1024)),
        Column("chunk_index", sa.Integer),
    )
    if not _chunk_recall_enabled():
        # legacy mode: single/head vectors only (exact old behaviour)
        emb = Table(
            "contentEmbeddings", MetaData(),
            Column("oparlKey", sa.String(500)),
            Column("value", Vector(1024)),
            Column("chunk_index", sa.Integer),
        )
        dist = emb.c.value.cosine_distance(query_embedding).label("distance")
        stmt = select(emb.c.oparlKey, dist, emb.c.chunk_index)
        if file_tbl is not None:
            stmt = stmt.join(file_tbl, emb.c.oparlKey == file_tbl.c.oparlKey)
        for f in extra_where or []:
            stmt = stmt.where(f)
        stmt = stmt.where(emb.c.chunk_index == 0)
        stmt = stmt.order_by(sa.asc(dist), sa.asc(emb.c.oparlKey)).limit(limit)
        return [
            (row.oparlKey, float(row.distance), row.chunk_index)
            for row in conn.execute(stmt)
        ]

    # chunk mode: oversample the HNSW window (a file contributes up to
    # dozens of chunk vectors) so enough DISTINCT files survive the dedup;
    # widen ef_search accordingly for the scan
    oversample = min(max(limit * 6, 300), 1000)
    conn.execute(text(f"SET hnsw.ef_search = {oversample}"))
    dist = emb.c.value.cosine_distance(query_embedding).label("distance")
    stmt = select(emb.c.oparlKey, dist, emb.c.chunk_index)
    if file_tbl is not None:
        stmt = stmt.join(file_tbl, emb.c.oparlKey == file_tbl.c.oparlKey)
    for f in extra_where or []:
        stmt = stmt.where(f)
    stmt = stmt.order_by(sa.asc(dist)).limit(oversample)

    best: Dict[str, Tuple[float, Optional[int]]] = {}
    for oparl_key, distance, chunk_index in conn.execute(stmt):
        if oparl_key not in best or distance < best[oparl_key][0]:
            best[oparl_key] = (float(distance), chunk_index)
    ranked = sorted(best.items(), key=lambda kv: kv[1][0])[:limit]
    return [(k, d, c) for k, (d, c) in ranked]


# ----------------------------------------------------------------------
# Fusion (task 4.3 + change: fix-hybrid-search-ranking score blending)
# ----------------------------------------------------------------------
DEFAULT_CALIBRATION = {
    "lex_floor": 0.4, "vec_near": 0.30, "vec_far": 0.90,
    "bm25_floor": 0.02, "bm25_ceiling": 0.25,  # change: add-bm25-hybrid-search
}


def _fusion_mode() -> str:
    """Configured fusion mode ("scores" | "rrf")."""
    try:
        from src.instanceConfig import section
        return str(section("search").get("fusion_mode", "scores") or "scores")
    except Exception:  # noqa: BLE001 - config failure keeps old behaviour
        return "scores"


def _calibration() -> Dict[str, float]:
    try:
        from src.instanceConfig import section
        cfg = (section("search").get("fusion_score_calibration") or {})
        return {
            "lex_floor": float(cfg.get("lex_floor", DEFAULT_CALIBRATION["lex_floor"])),
            "vec_near": float(cfg.get("vec_near", DEFAULT_CALIBRATION["vec_near"])),
            "vec_far": float(cfg.get("vec_far", DEFAULT_CALIBRATION["vec_far"])),
            "bm25_floor": float(cfg.get("bm25_floor", DEFAULT_CALIBRATION["bm25_floor"])),
            "bm25_ceiling": float(cfg.get("bm25_ceiling", DEFAULT_CALIBRATION["bm25_ceiling"])),
        }
    except Exception:  # noqa: BLE001
        return dict(DEFAULT_CALIBRATION)


def _norm_lex(sim: float, cal: Dict[str, float]) -> float:
    """Trigram similarity → [0,1]: 0 below lex_floor, 1.0 at sim 1."""
    floor = max(0.0, min(cal["lex_floor"], 0.99))
    return max(0.0, min(1.0, (sim - floor) / (1.0 - floor)))


def _norm_vec(distance: float, cal: Dict[str, float]) -> float:
    """Cosine distance → [0,1]: 1.0 at ≤ vec_near, 0.0 at ≥ vec_far."""
    near, far = cal["vec_near"], cal["vec_far"]
    return max(0.0, min(1.0, (far - distance) / (far - near)))


def _norm_b25(rank: float, cal: Dict[str, float]) -> float:
    """ts_rank_cd → [0,1]: 0 below bm25_floor, 1.0 at ≥ bm25_ceiling
    (change: add-bm25-hybrid-search; spans on 7k-char chunks — anchors are
    initial values, recalibrate with the golden set)."""
    floor, ceiling = cal["bm25_floor"], cal["bm25_ceiling"]
    if ceiling <= floor:
        ceiling = floor + 0.01
    return max(0.0, min(1.0, (rank - floor) / (ceiling - floor)))


def rrf_fuse(
    ranked_lists: Sequence[Sequence[str]],
    k: int = RRF_K,
    weights: Optional[Sequence[float]] = None,
) -> Dict[str, float]:
    """Reciprocal-rank fusion over candidate id lists.

    score(id) = sum over lists of 1 / (k + rank), rank starting at 1. With
    ``weights`` (change: fix-hybrid-search-ranking) each list's contribution
    is scaled by its signal weight: ``score(id) = Σ_s w_s / (k + rank_s)``.
    ``weights``, when given, is a sequence of floats parallel to
    ``ranked_lists`` (must have the same length; the caller maps signal
    names to positions, e.g. ``[w_lex, w_nv, w_vc]`` for ``(lex, nv, vc)``).
    ``None`` (the default) yields plain RRF — all weights 1.0. Weights do not replace the
    rank term: a weight of 2.0 on rank 1 (1/61 × 2 = 0.0328) beats a weight
    of 1.0 on rank 1 but a weight of 1.5 cannot pull rank 10 above rank 1
    of an equally weighted list — weights re-scale within the same k window.

    Worked example (k=60): list A ["a", "b"] weight 1.5, list B ["b"] weight
    1.0 → score("a") = 1.5/61 = 0.0246, score("b") = 1.5/62 + 1/61 = 0.0405,
    so "b" (hit by both signals) outranks "a" despite a's better rank.

    See ``docs/search-weights.md`` for the full explanation — it must be
    updated in the same commit whenever this behaviour changes. Returns
    ``{id: fused_score}`` ordered by descending score.
    """
    scores: Dict[str, float] = {}
    if weights is not None and len(list(weights)) != len(ranked_lists):
        raise ValueError(
            f"rrf_fuse: got {len(ranked_lists)} ranked lists but "
            f"{len(list(weights))} weights")
    for i, lst in enumerate(ranked_lists):
        w = 1.0 if weights is None else weights[i]
        for rank, ident in enumerate(lst, start=1):
            scores[ident] = scores.get(ident, 0.0) + w / (k + rank)
    return dict(sorted(scores.items(), key=lambda kv: kv[1], reverse=True))


def _names_for(conn, tbl, oparl_keys: Sequence[str]) -> Dict[str, str]:
    if not oparl_keys:
        return {}
    name_col = getattr(tbl.c, TABLE_NAME_COL[tbl.name])
    rows = conn.execute(
        select(tbl.c.oparlKey, name_col).where(tbl.c.oparlKey.in_(list(oparl_keys)))
    ).all()
    return {r[0]: r[1] for r in rows}


# ----------------------------------------------------------------------
# Filters applied pre-fusion (task 4.4)
# ----------------------------------------------------------------------
def build_candidate_filters(tbl, filters: List[Dict[str, Any]], conn):
    """Translate normalized filters into constraints for *tbl* candidates.

    Returns ``(extra_where, required_keys)``:
      extra_where   list of SQLAlchemy clauses for this table
      required_keys set of oparlKeys the candidates must belong to (from
                    tag/district filters), or None
    """
    import datetime

    table = tbl.name
    extra: List = []
    required: Optional[set] = None

    def _require(keys):
        nonlocal required
        required = keys if required is None else (required & keys)

    for f in filters:
        facet, op = f["facet"], f["op"]
        if facet == "paperType" and table == "Paper":
            col = tbl.c.papertype if hasattr(tbl.c, "papertype") else tbl.c.paperType
            extra.append(col.in_(f["values"]))
        elif facet == "result" and table == "AgendaItem":
            extra.append(tbl.c.result.in_(f["values"]))
        elif facet == "role" and table == "Consultation":
            extra.append(tbl.c.role.in_(f["values"]))
        elif facet == "authoritative" and table == "Consultation":
            extra.append(tbl.c.authoritative.is_(bool(f["value"])))
        elif facet == "year":
            basis_map = {"paper": "Paper", "meeting": "Meeting", "file": "File"}
            if basis_map.get(f["basis"]) != table:
                continue
            col = getattr(tbl.c, TABLE_DATE_COL[table])
            for bound, lo in (("from", True), ("to", False)):
                year = f.get(bound)
                if year is None:
                    continue
                if lo:
                    extra.append(col >= datetime.datetime(int(year), 1, 1))
                else:
                    extra.append(col <= datetime.datetime(int(year), 12, 31, 23, 59, 59))
        elif facet in ("tag", "district", "organization"):
            keys = _keys_for_facet(conn, table, f)
            if keys is None:
                # Facet does not apply to this table (e.g. district only
                # links agenda items) — leave the table unconstrained.
                continue
            _require(keys)
    return extra, required


def _keys_for_facet(conn, table: str, f: Dict[str, Any]) -> Optional[set]:
    """Resolve tag/district filters to oparlKey sets for *table*.

    Returns None when the facet cannot constrain *table* at all.
    """
    metadata = MetaData()
    if f["facet"] == "tag":
        assoc = f"{table}_tags_assoc"
        if not _has_table(conn, assoc):
            return None
        assoc_tbl = Table(assoc, metadata, autoload_with=conn)
        tagt = Table(f"{table}_tags", metadata, autoload_with=conn)
        stmt = (
            select(assoc_tbl.c.oparl_key)
            .select_from(assoc_tbl.join(tagt, assoc_tbl.c.tag_id == tagt.c.id))
            .where(assoc_tbl.c.scheme == f["scheme"])
            .where(tagt.c.tag.in_(f["values"]))
        )
        return {r[0] for r in conn.execute(stmt)}
    # district facet: only AgendaItems are district-linked (existing table)
    if f["facet"] == "district":
        if table != "AgendaItem":
            return None
        assoc_name = "Districts_items_AgendaItems"
        if not _has_table(conn, assoc_name):
            return None
        assoc = Table(assoc_name, metadata, autoload_with=conn)
        district = Table("District", metadata, autoload_with=conn)
        agenda = Table("AgendaItem", metadata, autoload_with=conn)
        stmt = (
            select(agenda.c.oparlKey)
            .select_from(
                assoc.join(district, assoc.c.district_id == district.c.id)
                .join(agenda, assoc.c.agendaitem_id == agenda.c.sid)
            )
            .where(district.c.name.in_(f["values"]))
        )
        return {r[0] for r in conn.execute(stmt)}
    # organization facet: entities directly associated with the named
    # organizations via their junction tables (committee membership etc.)
    if f["facet"] == "organization":
        org = Table("Organization", metadata, autoload_with=conn)
        if table == "File":
            # two-hop path: File -File__meeting__Meeting-> Meeting
            #   -Meeting__organization__Organization-> Organization
            assoc_name = "File__meeting__Meeting"
            if not _has_table(conn, assoc_name):
                return None
            assoc = Table(assoc_name, metadata, autoload_with=conn)
            meeting = Table("Meeting", metadata, autoload_with=conn)
            morg = Table("Meeting__organization__Organization", metadata, autoload_with=conn)
            item = Table(table, metadata, autoload_with=conn)
            stmt = (
                select(item.c.oparlKey)
                .select_from(
                    assoc.join(meeting, assoc.c.tgtSid == meeting.c.sid)
                    .join(morg, morg.c.srcSid == meeting.c.sid)
                    .join(org, morg.c.tgtSid == org.c.sid)
                    .join(item, assoc.c.srcSid == item.c.sid)
                )
                .where(org.c.name.in_(f["values"]))
            )
            return {r[0] for r in conn.execute(stmt)}
        org_links = {
            "Meeting": "Meeting__organization__Organization",
            "Paper": "Paper__underDirectionOf__Organization",
        }
        assoc_name = org_links.get(table)
        if assoc_name is None or not _has_table(conn, assoc_name):
            return None
        assoc = Table(assoc_name, metadata, autoload_with=conn)
        org = Table("Organization", metadata, autoload_with=conn)
        item = Table(table, metadata, autoload_with=conn)
        stmt = (
            select(item.c.oparlKey)
            .select_from(
                assoc.join(org, assoc.c.tgtSid == org.c.sid)
                .join(item, assoc.c.srcSid == item.c.sid)
            )
            .where(org.c.name.in_(f["values"]))
        )
        return {r[0] for r in conn.execute(stmt)}
    return None


# ----------------------------------------------------------------------
# Facet listing (task 4.5) + TTL cache (change: api-latency-optimization)
# ----------------------------------------------------------------------
_FACET_CACHE: Dict[str, Any] = {"ts": 0.0, "payload": None}
FACET_TTL_DEFAULT = 600.0  # seconds


def facet_ttl() -> float:
    """TTL for the facet cache (env ``RISKI_FACET_TTL``, 0 disables)."""
    try:
        from src.instanceConfig import setting
        return float(setting("search", "facet_ttl", env="RISKI_FACET_TTL",
                             cast=float))
    except ValueError:
        return FACET_TTL_DEFAULT


def invalidate_facet_cache() -> None:
    """Drop the cached facet listing (called after data syncs)."""
    _FACET_CACHE["ts"] = 0.0
    _FACET_CACHE["payload"] = None


@timed
def facets(conn) -> Dict[str, Any]:
    """Available filter values with counts, to drive UI dropdowns.

    Cached with a TTL (``RISKI_FACET_TTL``, default 10 min, 0 disables):
    /facets and the per-search facet block share the cache; invalidated
    by :func:`invalidate_facet_cache` after pipeline imports."""
    ttl = facet_ttl()
    if ttl <= 0:
        return _facets_uncached(conn)
    import copy
    import time as _time

    now = _time.time()
    payload = _FACET_CACHE["payload"]
    if payload is not None and now - _FACET_CACHE["ts"] < ttl:
        return copy.deepcopy(payload)
    payload = _facets_uncached(conn)
    _FACET_CACHE["ts"] = now
    _FACET_CACHE["payload"] = payload
    return copy.deepcopy(payload)


def _facets_uncached(conn) -> Dict[str, Any]:
    """Available filter values with counts, to drive UI dropdowns."""
    out: Dict[str, Any] = {}
    meta = MetaData()
    if _has_table(conn, "Paper"):
        paper = Table("Paper", meta, autoload_with=conn)
        col = paper.c.papertype if hasattr(paper.c, "papertype") else paper.c.paperType
        rows = conn.execute(
            select(col, sa.func.count()).where(col.isnot(None)).group_by(col).order_by(sa.func.count().desc())
        ).all()
        out["paperType"] = {r[0]: r[1] for r in rows}
        years = conn.execute(
            select(sa.func.distinct(sa.func.extract("year", paper.c.date)))
            .where(paper.c.date.isnot(None))
            .order_by(sa.func.extract("year", paper.c.date))
        ).scalars().all()
        out["years"] = [int(y) for y in years if y is not None]
    if _has_table(conn, "AgendaItem"):
        agenda = Table("AgendaItem", meta, autoload_with=conn)
        rows = conn.execute(
            select(agenda.c.result, sa.func.count())
            .where(agenda.c.result.isnot(None) & (agenda.c.result != ""))
            .group_by(agenda.c.result)
            .order_by(sa.func.count().desc())
        ).all()
        out["result"] = {r[0]: r[1] for r in rows}
    # tag counts per scheme (union over item tables).
    # change: adopt-rismdl-tag-schema — authoritative source is the unified
    # assignment store (scheme_label; canonical registry names); the legacy
    # per-table mirrors remain a fallback for non-retired setups.
    tag_schemes: Dict[str, int] = {}
    if _has_table(conn, "tag_assignments"):
        rows = conn.execute(sa.text(
            "SELECT COALESCE(scheme_label, '(none)'), "
            "count(DISTINCT from_oparl_key) FROM tag_assignments "
            "WHERE reltype = 'Tag' GROUP BY 1"
        )).all()
        for scheme, n in rows:
            tag_schemes[scheme] = tag_schemes.get(scheme, 0) + n
    if not tag_schemes:
        for table in ("Paper", "File", "AgendaItem", "Meeting", "Organization"):
            assoc = f"{table}_tags_assoc"
            if not _has_table(conn, assoc):
                continue
            tbl = Table(assoc, meta, autoload_with=conn)
            rows = conn.execute(
                select(sa.func.coalesce(tbl.c.scheme, "(none)"), sa.func.count(sa.func.distinct(tbl.c.oparl_key)))
                .group_by(sa.func.coalesce(tbl.c.scheme, "(none)"))
            ).all()
            for scheme, n in rows:
                tag_schemes[scheme] = tag_schemes.get(scheme, 0) + n
    out["tags"] = tag_schemes
    # organizations (committee filter): item counts across direct links
    org_counts: Dict[str, int] = {}
    if _has_table(conn, "Organization"):
        for assoc_name in ("Meeting__organization__Organization",
                           "Paper__underDirectionOf__Organization"):
            if not _has_table(conn, assoc_name):
                continue
            assoc = Table(assoc_name, meta, autoload_with=conn)
            org = Table("Organization", meta, autoload_with=conn)
            rows = conn.execute(
                select(org.c.name, sa.func.count(sa.func.distinct(assoc.c.srcSid)))
                .select_from(assoc.join(org, assoc.c.tgtSid == org.c.sid))
                .group_by(org.c.name)
            ).all()
            for name, n in rows:
                if name:
                    org_counts[name] = org_counts.get(name, 0) + n
    out["organization"] = dict(sorted(org_counts.items(), key=lambda kv: kv[1], reverse=True))
    return out


# ----------------------------------------------------------------------
# Hybrid candidate generation (tasks 4.2/4.3 wiring)
# ----------------------------------------------------------------------
# change: api-latency-optimization — the per-table/per-signal recall
# queries are independent read-only waits and run concurrently on a
# bounded pool; results merge in the same deterministic table order as
# the sequential path (parity is asserted by the integration test).
# Kill switch: RISKI_PARALLEL_SIGNALS=0 restores the sequential path.
_HYBRID_EXECUTOR = None


def _hybrid_executor():
    global _HYBRID_EXECUTOR
    if _HYBRID_EXECUTOR is None:
        from concurrent.futures import ThreadPoolExecutor

        _HYBRID_EXECUTOR = ThreadPoolExecutor(
            max_workers=12, thread_name_prefix="hybrid"
        )
    return _HYBRID_EXECUTOR


def _parallel_signals_enabled() -> bool:
    # default anchored in ``search.parallel_signals`` (change:
    # config-anchored-env-defaults)
    from src.instanceConfig import flag

    return flag("search", "parallel_signals", env="RISKI_PARALLEL_SIGNALS")


def _run_all(tasks: List):
    """Run (name, callable) tasks; returns results in submission order.
    Concurrent on the bounded pool, or sequentially when disabled. A
    failing task yields None for its slot instead of failing the batch."""
    tasks = [(name, fn) for name, fn in tasks]
    if _parallel_signals_enabled():
        futures = [(name, _hybrid_executor().submit(fn)) for name, fn in tasks]
        out = []
        for _name, fut in futures:
            try:
                out.append(fut.result())
            except Exception as exc:  # noqa: BLE001 - degrade per task
                import logging

                logging.getLogger("riski.hybrid").warning(
                    "hybrid task %s failed: %s", _name, exc
                )
                out.append(None)
        return out
    out = []
    for name, fn in tasks:
        try:
            out.append(fn())
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger("riski.hybrid").warning(
                "hybrid task %s failed: %s", name, exc
            )
            out.append(None)
    return out


def _search_weights() -> Optional[List[float]]:
    """Configured fusion weights as ``[w_lex, w_nv, w_vc, w_bm25]`` (parallel
    to the non-empty-list order in ``_table_recall``), or ``None`` (plain RRF)
    when ``search.weighted_fusion`` is false. Values come from the instance
    config ``search`` section (env ``RISKI_SEARCH__*`` > config file >
    defaults) — see docs/search-weights.md. The bm25 slot (change:
    add-bm25-hybrid-search) defaults to the medium weight also for legacy
    config files that predate the key."""
    try:
        from src.instanceConfig import section
        cfg = section("search")
    except Exception:  # noqa: BLE001 - config failure degrades to plain RRF
        return None
    if not cfg.get("weighted_fusion", True):
        return None
    try:
        fw = cfg.get("fusion_weights") or {}
        return [
            float(fw.get("lex", 1.5)),
            float(fw.get("nv", 1.2)),
            float(fw.get("vc", 1.0)),
            float(fw.get("bm25", 0.8)),
        ]
    except (ValueError, TypeError):
        return None


def _table_recall(conn, table, query, nv_embedding, query_embedding,
                  per_signal, parsed, stop_terms,
                  use_lexical, use_name_vecs, use_content,
                  use_bm25: bool = False,
                  phrases: Sequence[str] = ()):
    """Per-table recall task: own connection, filters, signals, fusion and
    provenance assembly. Returns (table, fused, required, lex, nv, vc,
    nv_dist, vc_dist, names, phrase_map, phrase_chunk_map) or raises."""
    tbl = Table(table, MetaData(), autoload_with=conn)
    extra, required = build_candidate_filters(tbl, parsed, conn)

    lex: List[str] = []
    lex_sim: Dict[str, float] = {}
    phrase_map: Dict[str, str] = {}
    phrase_chunk_map: Dict[str, int] = {}
    if use_lexical:
        with timed_block(f"hybrid.lexical[{table}]"):
            triples = lexical_candidates(
                conn, query, tbl, per_signal, extra_where=extra,
                stop_terms=stop_terms)
            lex = [k for k, _n, _s in triples]
            lex_sim = {k: float(s) for k, _n, s in triples}
            # change: quoted-phrase-search — quoted spans add phrase-scoped
            # candidates to the lexical slot (name containment via ILIKE +
            # chunk-text containment since phrase-recall-chunk-text);
            # verbatim comparison, stop-term exempt
            if phrases:
                ptriples = phrase_candidates(
                    conn, phrases, tbl, per_signal, extra_where=extra)
                for k, _n, s, p, pch in ptriples:
                    phrase_map[k] = p
                    if pch is not None:
                        phrase_chunk_map[k] = pch
                    lex.append(k)
                    lex_sim[k] = max(lex_sim.get(k, 0.0), s)
    nv: List[str] = []
    nv_dist: Dict[str, float] = {}
    if use_name_vecs:
        with timed_block(f"hybrid.name_vecs[{table}]"):
            pairs = name_vector_candidates(conn, nv_embedding, tbl, per_signal, extra_where=None)
            nv = [k for k, _d in pairs]
            nv_dist = dict(pairs)
    vc: List[str] = []
    vc_dist: Dict[str, float] = {}
    vc_chunk: Dict[str, Optional[int]] = {}
    if use_content and table == "File":
        with timed_block(f"hybrid.content_vecs[{table}]"):
            triples = content_vector_candidates(
                conn, query_embedding, per_signal, extra_where=extra, file_tbl=tbl
            )
            vc = [k for k, _d, _c in triples]
            vc_dist = {k: d for k, d, _c in triples}
            vc_chunk = {k: c for k, _d, c in triples if c}
    # change: add-bm25-hybrid-search — term-rank signal over stored chunk
    # text (File only, like the content vectors). Scores via ts_rank_cd
    # calibrated into the same [0,1] blend scale as the other signals.
    b25: List[str] = []
    b25_rk: Dict[str, float] = {}
    b25_chunk: Dict[str, Optional[int]] = {}
    if use_bm25 and table == "File":
        with timed_block(f"hybrid.bm25[{table}]"):
            triples = bm25_candidates(
                conn, query, tbl, per_signal, extra_where=extra,
                stop_terms=stop_terms)
            b25 = [k for k, _r, _c in triples]
            b25_rk = {k: r for k, r, _c in triples}
            b25_chunk = {k: c for k, _r, c in triples if c is not None}

    # Fusion: "scores" (change: fix-hybrid-search-ranking) — per-signal
    # absolute-normalized score blending weighted by the instance config
    # weights, preserving within-signal strength; "rrf" — original rank-only
    # RRF (kill switch). Both are deterministic (tie-break on oparlKey).
    base_weights = _search_weights()
    weighted = base_weights is not None
    if not weighted:
        base_weights = (1.0, 1.0, 1.0, 1.0)
    if _fusion_mode() == "scores":
        cal = _calibration()
        fused: Dict[str, float] = {}
        for k, s in lex_sim.items():
            fused[k] = fused.get(k, 0.0) + base_weights[0] * _norm_lex(s, cal)
        for k, d in nv_dist.items():
            fused[k] = fused.get(k, 0.0) + base_weights[1] * _norm_vec(d, cal)
        for k, d in vc_dist.items():
            fused[k] = fused.get(k, 0.0) + base_weights[2] * _norm_vec(d, cal)
        for k, r in b25_rk.items():
            fused[k] = fused.get(k, 0.0) + base_weights[3] * _norm_b25(r, cal)
        fused = dict(sorted(fused.items(), key=lambda kv: (-kv[1], kv[0])))
    else:
        sig: List[Tuple[float, List[str]]] = []
        for w, lst in zip(base_weights, (lex, nv, vc, b25)):
            if lst:
                sig.append((w, lst))
        fused = rrf_fuse(
            [lst for _w, lst in sig],
            weights=[w for w, _ in sig] if weighted else None)
    names = _names_for(conn, tbl, list(fused)[: per_signal * 2])
    return (table, fused, required, lex_sim, nv, vc, nv_dist, vc_dist,
            vc_chunk, b25, b25_rk, b25_chunk, names, phrase_map,
            phrase_chunk_map)


@timed
def hybrid_candidates(
    conn,
    query: str,
    query_embedding: Sequence[float],
    top_k: int,
    filters: Optional[List[Dict[str, Any]]] = None,
    signals: Optional[Dict[str, bool]] = None,
    per_signal: Optional[int] = None,
    query_embedding_stripped: Optional[Sequence[float]] = None,
) -> Dict[str, Any]:
    """Generate fused candidates per item table.

    ``query_embedding_stripped`` is an embedding of the stop-term-stripped
    query, used for the name-vector signal so both sides of the comparison
    exclude the same non-discriminative terms (design decision 6). When
    omitted, the main ``query_embedding`` is used as-is.

    Returns ``{
      "matched_entities": [{"id": "{Type}_{oparlKey}", "type": ..., "oparlKey": ...,
                            "name": ..., "score": rrf}],
      "file_candidates":  [(oparlKey, fused_score, content_distance_or_None)],
    }``. ``file_candidates`` is ordered by fused score, capped at
    ``max(top_k, per_signal)`` — the final ``top_k`` cut happens in
    ``search_stage`` after reranking (recall-depth extension).
    """
    signals = signals or {}
    use_lexical = signals.get("lexical", True)
    use_name_vecs = signals.get("name_vectors", True)
    use_content = signals.get("content_vectors", True)
    # change: fix-hybrid-search-ranking extension — per-signal recall depth
    # is instance-configurable (default 100); an explicit ``per_signal``
    # argument still wins (tests). file_candidates exposes up to
    # max(top_k, per_signal) fused entries so deep-but-relevant matches
    # reach the rerank stage before the top_k cut.
    if per_signal is None:
        try:
            from src.instanceConfig import section as _sec
            per_signal = int(_sec("search").get("per_signal", 100))
        except Exception:  # noqa: BLE001 - config failure keeps old depth
            per_signal = DEFAULT_CANDIDATES_PER_SIGNAL
    parsed = parse_filters(filters)
    # api-debug-logging: hybrid recall entry — the query every signal sees
    trace("recall", stage="hybrid_candidates", query=query, top_k=top_k,
          signals=signals, filter_count=len(parsed or []))
    stop_terms = load_stop_terms()
    nv_embedding = query_embedding_stripped if query_embedding_stripped is not None else query_embedding
    # change: add-bm25-hybrid-search — explicit signals entry wins; None
    # falls back to the adoption gate (config search.bm25_recall, default
    # OFF); the RISKI_BM25_RECALL=0 kill switch is checked inside the gate
    use_bm25 = signals.get("bm25", None)
    if use_bm25 is None:
        use_bm25 = _bm25_recall_enabled()
    # change: quoted-phrase-search — quoted spans parse once here (tolerant:
    # stored/concatenated thread queries bypass re-validation) and ride the
    # lexical slot; the kill switch is checked inside phrase_candidates
    phrases: Tuple[str, ...] = ()
    if use_lexical:
        from src.search.queryPhrase import split_quoted
        phrases = tuple(split_quoted(query, strict=False).phrases)
        if phrases:
            trace("recall", stage="phrase_parse", phrases=list(phrases))

    matched: List[Dict[str, Any]] = []
    file_fused: Dict[str, float] = {}
    file_signals: Dict[str, Dict[str, Any]] = {}

    engine = conn.engine
    tasks = []
    for table in CANDIDATE_TABLES:
        def _task(table=table):
            with engine.connect() as task_conn:
                return _table_recall(
                    task_conn, table, query, nv_embedding, query_embedding,
                    per_signal, parsed, stop_terms,
                    use_lexical, use_name_vecs, use_content,
                    use_bm25=use_bm25,
                    phrases=phrases,
                )
        tasks.append((f"recall[{table}]", _task))

    results = _run_all(tasks)

    for result in results:  # submission order == CANDIDATE_TABLES order
        if result is None:
            continue  # task failed: that table contributes nothing
        (table, fused, required, lex_sim, nv, vc, nv_dist, vc_dist, vc_chunk,
         b25, b25_rk, b25_chunk, names, phrase_map, phrase_chunk_map) = result
        if required is not None:
            fused = {k: v for k, v in fused.items() if k in required}
        if not fused:
            continue

        # per-candidate signal provenance: which signals found it, with the
        # distance where the signal provides one (lower = better). Lexical
        # provenance also carries `lexical_sim` (higher = better) — used by
        # the rerank override in search_stage (change: fix-hybrid-search-
        # ranking).
        lex_set, nv_set, vc_set = set(lex_sim), set(nv), set(vc)
        b25_set = set(b25)
        for oparl_key, score in fused.items():
            signals_hit: Dict[str, Any] = {}
            if oparl_key in lex_set:
                signals_hit["lexical"] = True
                signals_hit["lexical_sim"] = round(lex_sim[oparl_key], 4)
            if oparl_key in phrase_map:
                # change: quoted-phrase-search — name the matched phrase
                signals_hit["phrase_match"] = phrase_map[oparl_key]
            if oparl_key in phrase_chunk_map:
                # change: phrase-recall-chunk-text — shortest containing
                # chunk; refine input (same channel as content_chunk)
                signals_hit["phrase_chunk"] = phrase_chunk_map[oparl_key]
            if oparl_key in nv_set:
                signals_hit["name"] = round(nv_dist[oparl_key], 4)
            if oparl_key in vc_set:
                signals_hit["content"] = round(vc_dist[oparl_key], 4)
                chunk_index = vc_chunk.get(oparl_key)
                if chunk_index:
                    signals_hit["content_chunk"] = int(chunk_index)
            if oparl_key in b25_set:
                # change: add-bm25-hybrid-search — term-rank provenance
                # (best matching chunk; chunk_index 0 is real, use is-not-None)
                signals_hit["bm25"] = round(b25_rk[oparl_key], 4)
                chunk_index = b25_chunk.get(oparl_key)
                if chunk_index is not None:
                    signals_hit["bm25_chunk"] = int(chunk_index)
            if table == "File":
                file_fused[oparl_key] = score
                file_signals[oparl_key] = signals_hit
            if oparl_key in names or table == "File":
                matched.append({
                    "id": f"{table}_{oparl_key}",
                    "type": table,
                    "oparlKey": oparl_key,
                    "name": names.get(oparl_key),
                    "score": round(score, 5),
                    "signals": signals_hit,
                })

    matched.sort(key=lambda m: m["score"], reverse=True)
    # extension: expose up to max(top_k, per_signal) so deep matches survive
    # into the rerank stage — the top_k cut happens after reranking
    file_candidates = sorted(
        file_fused.items(), key=lambda kv: kv[1], reverse=True
    )[:max(top_k, per_signal)]
    return {
        "matched_entities": matched,
        "file_candidates": [
            {"oparlKey": k, "score": s, "signals": file_signals.get(k, {})}
            for k, s in file_candidates
        ],
    }
