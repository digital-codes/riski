# ollama-embedding-preload Specification

## Purpose
Restart-time residency contract for the embedding model when it is served
by a local ollama instance: the API restart flow leaves the configured
model resident before uvicorn starts — without changing any endpoint, hot
path, or non-ollama backend behavior.

## Requirements

### Requirement: Warmup acts only on locally served ollama endpoints
The warmup SHALL resolve the active embedding endpoint and model exactly as
the serving client does (private.py → env → template anchor) and SHALL act
only when that URL points at a LOCAL host (loopback origin) serving the
ollama native API. A non-local origin — remote/shared ollama server or
cloud embeddings backend — SHALL be skipped with one printed line BEFORE
any network request; a loopback origin that is not ollama SHALL be skipped
after the version probe.

#### Scenario: Local ollama endpoint is detected
- **WHEN** the embedding endpoint resolves to a loopback origin whose
  native version endpoint answers
- **THEN** the warmup proceeds to the residency check for the configured
  model

#### Scenario: Remote embedding endpoint is skipped without any request
- **WHEN** the embedding origin host is not loopback (cloud embeddings
  API, or a remote/shared ollama server)
- **THEN** the warmup prints one skip line, sends no HTTP request of any
  kind, and exits 0 (a remote server's model residency is never the
  restart's business)

#### Scenario: Local non-ollama endpoint is skipped after the probe
- **WHEN** the embedding endpoint resolves to a loopback host that does
  not serve the ollama native API (e.g. the legacy local embeddings
  service)
- **THEN** the warmup prints one skip line, issues no load request, and
  exits 0

#### Scenario: Config degrades to the anchor
- **WHEN** private.py cannot be loaded and no environment override is set
- **THEN** the endpoint resolves to the shipped-template anchor value (a
  localhost legacy service by default) and the warmup prints the local
  non-ollama skip line — never a crash and never a wrong-server load

### Requirement: Resident models are left untouched
The warmup SHALL query the ollama server's resident-model list and SHALL
consider the configured model resident when it is listed (matching either
exactly or after a `:latest` normalization). A resident model SHALL NOT
receive a load request; the warmup prints one line naming the resident
model. If the resident-model listing is not available on the server, the
warmup SHALL fall back to an idempotent load (loading a resident model only
refreshes it).

#### Scenario: Already resident
- **WHEN** the server's resident list contains the configured embedding
  model
- **THEN** the warmup prints an already-loaded confirmation line and sends
  no load request

#### Scenario: Listing endpoint not offered
- **WHEN** the server does not offer the resident-model listing
- **THEN** the warmup issues the idempotent load request instead of
  treating the unknown state as loaded

### Requirement: Non-resident model is loaded and pinned via the native embedding endpoint
For a detected ollama endpoint whose model is not resident, the warmup
SHALL load it via a native embedding request carrying the model, a minimal
input, and a keep-alive value. The keep-alive value and the load timeout
SHALL resolve from the warmup knobs; the keep-alive default pins the model
in memory. Success SHALL print one loaded/pinned line; a failed load SHALL
print a named warning.

#### Scenario: Cold model loads and pins
- **WHEN** the model is served by the detected ollama endpoint but not
  resident
- **THEN** the native embedding load request carries the model and the
  configured keep-alive value (`remote.ollama_keep_alive`, timeout knob
  `remote.ollama_preload_timeout`), and the warmup prints a loaded/pinned
  line

#### Scenario: Model missing from the server
- **WHEN** the load request answers that the model does not exist on the
  server (after the configured timeout)
- **THEN** the warmup prints a named warning line mentioning the load
  failure by name and exits 0 (the runbook step is the operator's
  `ollama pull`)

### Requirement: Warmup failures never block the API restart
The warmup SHALL treat every failure mode — unreachable ollama server,
detection probe timeout, load failure — as a printed diagnostic with a zero
exit status. The restart script SHALL continue into the uvicorn start
whether the warmup succeeded, skipped, or failed.

#### Scenario: Ollama unreachable
- **WHEN** the detection probe cannot reach the server within its short
  probe timeout
- **THEN** the warmup prints an unreachable warning and exits 0, and the
  restart continues with the API start (cold-load-on-first-use remains the
  fallback)

### Requirement: Warmup is config-anchored and kill-switched
The warmup knobs SHALL be anchored in the shipped defaults template under
the `remote` section with legacy environment aliases
(`RISKI_OLLAMA_PRELOAD`, `RISKI_OLLAMA_PRELOAD_TIMEOUT`,
`RISKI_OLLAMA_KEEP_ALIVE`), resolving through the standard helpers with no
verbatim defaults in module code. `remote.ollama_preload: false` (or its
environment form) SHALL disable the warmup entirely — one printed disabled
line, no HTTP traffic.

#### Scenario: Kill switch disables the warmup
- **WHEN** the preload knob is set to false via config file or environment
- **THEN** the warmup prints a single disabled line and issues no HTTP
  requests

#### Scenario: Knobs resolve per the standard order
- **WHEN** an environment alias and a config-file value disagree
- **THEN** the environment value wins, and with neither set the
  shipped-template default applies (never a call-site literal)

### Requirement: Restart script runs the warmup before the API start
`scripts/restart-api.sh` SHALL run the warmup with the script's resolved
Python interpreter after stopping the previous process and before starting
uvicorn from the repository root, and the warmup's decision line SHALL be
visible in the script output ahead of the API start line. On non-ollama
instances the script's behavior SHALL remain a normal restart with only one
additional printed line.

#### Scenario: Restart preloads the ollama embedding model
- **WHEN** the restart script runs on an instance embedding through local
  ollama and the model is not resident
- **THEN** the script output shows the warmup's loaded/pinned line before
  the API start line, and the model is resident afterwards

#### Scenario: Restart on a non-local embedding instance
- **WHEN** the restart script runs on an instance whose embedding endpoint
  is not local (cloud backend or remote/shared ollama), or is local but
  not an ollama server
- **THEN** the API starts exactly as before and the only script-output
  difference is the skip line
