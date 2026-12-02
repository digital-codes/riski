# search-api Specification

## Purpose

Exposes the RISKI search pipeline to interactive clients: hybrid search
with structured filters and full result contract (timeline, graph,
matched_entities, facets), depth-1 graph expansion for client-side
merge-by-id exploration, and facet listings for filter UIs.

Implemented by `src/apiServer.py` (FastAPI); the expand engine lives in
`src/graphModel.py` (declarative `ADJACENCY` map, canonical edge
directions).

## Requirements

### Requirement: Search Endpoint

The API SHALL expose `POST /search` accepting a query, structured filters,
candidate limits, per-signal toggles, and a summarize flag. The query SHALL
be sanitized before execution: only letters (German alphabet including
umlauts and ß), digits, whitespace, and common punctuation are allowed; the
query SHALL be at most 250 characters and non-empty after trimming; a query
violating these rules SHALL be rejected with HTTP 400 and a clear,
user-readable German error message — not 422 and not a server error — and
no pipeline stage SHALL run. The straight double quote (`"`) SHALL be
allowed exclusively as a phrase delimiter: a query MAY contain up to three
balanced, non-empty quoted spans (e.g. `"die Anstoß"`), each at
most 150 characters; malformed quoting (unbalanced quotes or empty spans)
SHALL be rejected with HTTP 400 and a German message. With a single
delimiter scanned as a toggle, apparent nesting parses deterministically
into sequential spans (parser contract in `src/search/queryPhrase.py`).
All other quote characters (single quotes, typographic quotes, backticks)
remain rejected. The endpoint SHALL run the first pipeline stage (recall)
and return the first-stage result contract (top_files, matched_entities,
facets, applied_filters) plus a sessionId. The timeline and graph SHALL NOT
be part of this response; clients retrieve them via the staged follow-up
endpoints using the returned sessionId.

#### Scenario: Search returns full contract

- **WHEN** a search request with a query is posted
- **THEN** the response contains top_files, matched_entities, facets, and an
  echoed applied_filters list, plus a sessionId; timeline and graph arrive
  via the staged follow-up endpoints, not in this response

#### Scenario: Invalid filters are rejected

- **WHEN** a structurally invalid filter is posted
- **THEN** the API responds 422 with the validation message

#### Scenario: Timeline and graph retrievable via session

- **WHEN** the client calls the staged follow-up endpoints with the returned
  sessionId
- **THEN** the timeline and graph for the search are returned

#### Scenario: Disallowed characters rejected

- **WHEN** a query contains control characters, HTML/script markup, or
  other characters outside the allowed classes
- **THEN** the endpoint responds 400 with a German message naming the
  problem and no pipeline stage runs

#### Scenario: Over-length query rejected

- **WHEN** a query exceeds 250 characters (after trimming)
- **THEN** the endpoint responds 400 with a message asking to shorten the
  query

#### Scenario: Empty query rejected

- **WHEN** a query is empty or consists only of whitespace
- **THEN** the endpoint responds 400

#### Scenario: Quoted phrase accepted

- **WHEN** a query contains one or more balanced double-quoted spans, e.g.
  `"die Anstoß"` or `Digitales "Beteiligungsplattform Karlsruhe"`
- **THEN** the endpoint accepts it and the pipeline runs with the quoted
  spans interpreted as exact phrases

#### Scenario: Malformed quoting rejected

- **WHEN** a query contains an unbalanced quote or an empty quoted span
  (`""`), or more than three quoted spans
- **THEN** the endpoint responds 400 with a German message about the
  malformed quotation and no pipeline stage runs

#### Scenario: Other quote characters stay rejected

- **WHEN** a query contains a single quote, a typographic quote („ “ « »)
  or a backtick
- **THEN** the endpoint responds 400 with the disallowed-character message

### Requirement: Expand Endpoint
The API SHALL expose `POST /expand` accepting a node id and returning the
depth-1 neighborhood as additive graph nodes and typed edges, with edges in
canonical direction so client-side merge-by-id never duplicates.

#### Scenario: Expanding a file yields its papers
- **WHEN** `/expand` is called for a File node that belongs to a paper
- **THEN** the response contains the paper node and an edge
  `Paper --auxiliaryFile--> File`

#### Scenario: Unknown node
- **WHEN** `/expand` is called with an unknown or malformed node id
- **THEN** the API responds 404

### Requirement: Expand File nodes carry grounding facts
The `/expand` response SHALL attach grounding data to File nodes: a File node whose pair has response-stage statements carries a `grounding` field with the pair id and the extracted fields (same non-null, unflagged values as the summarizer grounding); File nodes without grounding carry no such field.

#### Scenario: File node with response statements
- **WHEN** `/expand` is called for a File node whose pair has usable response statements
- **THEN** the returned File node contains `grounding` with the pair id and the response fields

#### Scenario: File node without grounding
- **WHEN** `/expand` is called for a File node without response-stage grounding
- **THEN** its node object carries no `grounding` field

### Requirement: Facets Endpoint
The API SHALL expose `GET /facets` returning the facet listing (paperType,
years, result, organization, tag counts per scheme).

#### Scenario: Facets drive filter UIs
- **WHEN** `/facets` is fetched
- **THEN** paperType values, result values, years, and per-scheme tag
  counts are present
