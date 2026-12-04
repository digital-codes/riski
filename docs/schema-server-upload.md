# Publishing the ris-ki schema to ris-ki.de (schema-server upload)

> Status 2026-12-04: the export bundle `exports/schema-server/` is
> prepared, byte-deterministic and test-validated in this repo; the
> upload itself is an operator action on the remote ris-ki.de host
> (Apache + PHP, AlmaLinux — not on this dev machine). This document
> records what is live today, what replaces it, and how to upload.

## 1. Situation analysis

### What the live server shows today

`https://ris-ki.de/ris/doc-types` serves a **prototype-era scheme**
(v0): one `skos:ConceptScheme` with five lowercase German concepts —
`#antrag`, `#protokoll`, `#informationsvorlage`, `#beschlussvorlage`,
`#abstimmung` — plus a comment header from the old kg prototype. `utils/kg/02_initial_data.sql` carries yet another
predecessor generation (21 capitalized German concepts: Vorlage,
Antrag, Niederschrift, ...). Neither matches the vocabulary that the
current riski/rismdl projects and the shared `ris` database actually
use — those live-page URIs are dead weights from the prototype period.

Hosting layout (from `utils/kg/apache_schema_config.md`):

- DocumentRoot `/var/www/html/ris-schema`, scheme pages under
  `/var/www/html/ris-schema/ris/<scheme>/` — each a directory with
  `index.php` (format negotiation) + `<scheme>.ttl` (the actual data
  the page prints).
- Only `doc-types` exists on the server; all probe requests for the
  other schemes return 404.
- PHP behavior observed on the live page: `?format=ttl` and the HTML
  view reflect the uploaded `.ttl` verbatim, but `?format=json` emits
  a hardcoded scheme skeleton and `?format=xml` an empty RDF stub —
  the deployed `index.php` never parses the Turtle for those formats.

### What the current schema is (both projects)

The publishing authority is the two registries, which for the shared
schemes are byte-identical by construction (sync/check commands,
`src/schema/sync.py`; repo-level parity via
`python -m src.schema.sync check --rismdl-registry ../rismdl`):

| Scheme | Owner | Concepts | Used by |
|---|---|---|---|
| `file-tags` | riski | 23 topic tags | kg tagging, `/ask` |
| `tag-qualifiers` | riski | 9 (`skos:broader` children of tags) | tag + qualifier pairs |
| `paper-types` | riski | 34 corpus paper types + 12 `skos:closeMatch` bridges | papertype pass, tag corpus |
| `doc-types` | rismdl | 6: Motion, Information, Agenda, Result, Decision, Report | `Document.doctype`, closeMatch targets |
| `rel-types` | rismdl | 6: Sequence, Topic, Recurrent, Tag, Qualifier, Story | relation modeling |
| `access-levels` | rismdl | 3 | RLS access gate |
| `grounding-keys` | rismdl | 15 | `Grounding.facts` JSONB vocabulary |
| `organization-classes` | rismdl | 6 | organization classification |

Total: 8 schemes, 102 concepts, 5 registered external ontologies
(Schema.org, SKOS, DCAT, Dublin Core Terms, ORG).

Key consequence for the stale page: **the current `doc-types` scheme
uses English concept fragments** (`doc-types#Motion`, `#Information`,
`#Agenda`, `#Result`, `#Decision`, `#Report`) — the URIs the riski
closeMatch bridges (`paper-types#Antrag → doc-types#Motion` etc.) and
the shared DB rows reference. Publishing the current scheme therefore
changes the public concept URIs of the page (`#antrag` → `#Motion`).
That is the intent: it aligns the published page with the URIs the
data already mints. Nothing in the current projects consumes the old
lowercase URIs.

## 2. The prepared export bundle

`exports/schema-server/` (committed in this repo):

```
exports/schema-server/
├── index.php               # /ris/ overview page (scheme listing)
├── schema.ttl              # combined graph: 8 schemes, 102 concepts, 5 ontologies
└── <scheme>/               # one directory per scheme, in server layout
    ├── index.php           # generated page script (see below)
    ├── <scheme>.ttl        # SKOS Turtle (canonical)
    ├── <scheme>.json       # JSON-LD (@graph: scheme + concepts)
    └── <scheme>.xml        # RDF/XML
```

Facts about the bundle:

- **Deterministic**: byte-identical re-runs (sha256-verified); render
  with the project venv:
  `.venv/bin/python scripts/schemaExport.py` (options `--out`,
  `--rismdl`; default rismdl source: sibling checkout
  `../rismdl/ris_schema/registry.py`).
- **Sources**: riski-owned schemes from `src/schema/registry.py`
  (including the verbatim tag strings and the closeMatch bridges as
  `skos:closeMatch` triples on paper-types concepts); rismdl-owned
  schemes from rismdl's registry including their concept-level type
  mappings (`rdfs:seeAlso` to Schema.org terms, e.g. Motion →
  `schema:ProposedObject`).
- **Validated**: `src/tests/test_schema_export.py` (part of the unit
  suite) checks counts, verbatim labels, URI folding, PHP contract and
  — with rdflib (added to the venv, `requirements.txt` regenerated,
  `rdflib==7.6.0`) — that **Turtle, JSON-LD and RDF/XML are isomorphic
  graphs** per scheme and for the combined file.
- **index.php per scheme**: serves `?format=ttl|json|xml|html` plus
  Accept-header negotiation, CORS `*`, correct content types; the HTML
  view renders scheme metadata and a concept list parsed from the
  `.ttl` (the live doc-types page's URL contract, but all formats now
  reflect the data). Files are read from the scheme directory only;
  missing export files yield a 404 message.
- One deliberate difference from rismdl's own committed export
  (`../rismdl/docs/schema.ttl`): source URIs of concept-level type
  mappings resolve through the scheme registry (rismdl's export
  anchors them at `{BASE_URI}/{source}` which is scheme-less and
  wrong for e.g. Motion → `doc-types#Motion`).

## 3. Upload to the remote server (operator steps)

Prerequisites: SSH access to ris-ki.de (below: `sshuser@ris-ki.de` —
use your actual login/alias), root (sudo) for Apache config; the
webroot owner is typically `apache`.

### Option A — minimal fix (doc-types only, no Apache changes)

Replaces the stale scheme under the existing URL. Fixes the native
`?format=ttl` and HTML views immediately; JSON/XML keep the deployed
PHP's skeleton behavior (they ignore the TTL there anyway).

```bash
scp exports/schema-server/doc-types/doc-types.ttl \
    sshuser@ris-ki.de:/var/www/html/ris-schema/ris/doc-types/doc-types.ttl
```

Verify: `curl -s 'https://ris-ki.de/ris/doc-types?format=ttl'` now
shows the six current concepts.

### Option B — full update (recommended): all 8 schemes, all formats

```bash
# 1. upload each scheme directory (index.php + ttl/json/xml)
for s in doc-types rel-types access-levels grounding-keys \
         organization-classes file-tags tag-qualifiers paper-types; do
  ssh sshuser@ris-ki.de "mkdir -p /var/www/html/ris-schema/ris/$s"
  rsync -av --delete exports/schema-server/$s/ \
      "sshuser@ris-ki.de:/var/www/html/ris-schema/ris/$s/"
done

# 1b. upload the /ris/ overview page and the combined graph
scp exports/schema-server/index.php exports/schema-server/schema.ttl \
    sshuser@ris-ki.de:/var/www/html/ris-schema/ris/
```

`--delete` keeps a scheme dir exactly equal to the bundle. Skip
`--delete` on the very first doc-types sync if you want to keep the
old `.ttl` as `doc-types.ttl.prototype` for reference — otherwise the
old content is history (it is reproducible from the prototype repo's
`utils/kg/02_initial_data.sql` era, i.e. throwaway).

```bash
# 2. fix ownership/SELinux context on the new directories (AlmaLinux)
ssh sshuser@ris-ki.de 'sudo chown -R apache:apache /var/www/html/ris-schema/ris \
  && sudo find /var/www/html/ris-schema/ris -type d -exec chmod 755 {} + \
  && sudo find /var/www/html/ris-schema/ris -type f -exec chmod 644 {} + \
  && sudo restorecon -Rv /var/www/html/ris-schema/ris'
```

(The server runs SELinux — `restorecon` prevents the classic silent
403/500 on freshly uploaded files under enforcing policy.)

### Apache wiring for the 7 new schemes and the /ris/ overview

For each NEW scheme directory Apache needs a routing rule and a
`<Directory>` block (doc-types already has both in
`/etc/httpd/conf.d/ris-schema.conf`). Per scheme `<key>`:

```apache
# Route vocabulary URIs to their index.php (no trailing slash)
RewriteRule "^/ris/<key>$" "/ris/<key>/index.php" [L,QSA]

<Directory /var/www/html/ris-schema/ris/<key>>
    AllowOverride None
    Options -Indexes +FollowSymLinks
    DirectorySlash Off
    DirectoryIndex index.php
    FallbackResource /ris/<key>/index.php
</Directory>
```

Add the `RewriteRule` lines next to the existing doc-types rule and
the `<Directory>` blocks next to the doc-types block; repeat for
`rel-types`, `access-levels`, `grounding-keys`,
`organization-classes`, `file-tags`, `tag-qualifiers`, `paper-types`.

**The bare `https://ris-ki.de/ris/` path (currently 403 Forbidden)**
also needs the overview index: add one line inside the EXISTING
parent block `<Directory /var/www/html/ris-schema/ris>` (the one with
the `mod_expires`/CORS settings):

```apache
    <Directory /var/www/html/ris-schema/ris>
        AllowOverride None
        Options -Indexes +FollowSymLinks
        DirectoryIndex index.php        # <-- add this line
        ...
    </Directory>
```

Notes:

- With `AllowOverride None` a `.htaccess` in that directory is
  ignored — this line MUST go into the vhost conf
  (`/etc/httpd/conf.d/ris-schema.conf`), not an override file.
- No extra `RewriteRule` is needed for `/ris` (no trailing slash):
  `mod_dir` `DirectorySlash` (default On) redirects `/ris` → `/ris/`
  and `DirectoryIndex` then serves `index.php` → the generated overview
  listing all schemes. `Options -Indexes` stays — the explicit index
  page replaces the forbidden auto-listing.

Then apply and test:

```bash
ssh sshuser@ris-ki.de 'sudo apachectl configtest && sudo systemctl reload httpd'

# overview page now answers (was 403 / 301-into-403 before)
curl -s -o /dev/null -w "%{http_code}\n" "https://ris-ki.de/ris/"       # 200
curl -s -o /dev/null -w "%{http_code}\n" "https://ris-ki.de/ris"        # 301 -> 200
curl -s "https://ris-ki.de/ris/" | grep -c 'href="'                     # 8 scheme links + schema.ttl
```

## 4. Verification matrix (from this machine, against the live server)

```bash
for s in doc-types rel-types access-levels grounding-keys \
         organization-classes file-tags tag-qualifiers paper-types; do
  echo "== $s"
  curl -s "https://ris-ki.de/ris/$s?format=ttl" | grep -c 'a skos:Concept ;'
  curl -s "https://ris-ki.de/ris/$s?format=json" | .venv/bin/python -c \
      'import json,sys; print(len(json.load(sys.stdin)["@graph"]) - 1, "concepts")'
  curl -s "https://ris-ki.de/ris/$s?format=xml" | grep -c '<skos:Concept>'
done
```

Expected concept counts: doc-types 6, rel-types 6, access-levels 3,
grounding-keys 15, organization-classes 6, file-tags 23,
tag-qualifiers 9, paper-types 34 (102 total). Content-Length/ETag
headers come from Apache's `mod_expires` (1 h turtle cache) — after a
re-upload always verify with a curl, not a browser cache.

## 5. Keeping page and data in sync (regeneration loop)

After any registry change (riski `src/schema/registry.py` or rismdl
`ris_schema/registry.py`):

1. `.venv/bin/python scripts/schemaExport.py` — regenerate the bundle.
2. `.venv/bin/python -m pytest src/tests/test_schema_export.py -q` —
   all renderers + cross-format isomorphism must stay green.
3. Optional crosscheck against the shared DB:
   `.venv/bin/python -m src.schema.sync check --rismdl-registry ../rismdl`.
4. Re-run the Option B rsync (only changed scheme dirs).

Ownership reminder: the five rismdl-owned schemes are *referenced* by
this project — never edit their concept content on this side; a
registry change belongs in `../rismdl`, and the riski sync test
`test_ontology_registrations_match_rismdl` /
`test_external_schemes_cover_rismdl_scheme_set` guard the parity.
