# Spec Delta

## ADDED Requirements

### Requirement: Access-level session credential
The database layer SHALL support creating engines and connections that stamp an
access-level credential onto every fresh pooled connection via a per-session
Postgres setting (`app.access_level`) applied by a connect-time hook — never
part of the connection URL or DSN. Engines created without the option SHALL
behave exactly as before (no credential stamped). The stamping SHALL be
idempotent per connection and survive connection recycling and pool reuse.

#### Scenario: Credentialed engine stamps every connection
- **WHEN** an engine is created with an access-level credential and a fresh
  connection is obtained (or recycled) from its pool
- **THEN** `current_setting('app.access_level', true)` returns the requested
  value on that connection

#### Scenario: Credentials do not leak into the DSN
- **WHEN** the credentialed engine's connection URL is inspected or logged
- **THEN** it is identical to the non-credentialed URL for the same
  credentials (the credential lives only in a session setting)

#### Scenario: Non-credentialed callers unchanged
- **WHEN** existing modules request engines without the new option
- **THEN** connections carry no credential and all prior behavior is preserved
