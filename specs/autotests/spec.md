# Autotests Specification

## Purpose
Provide end-to-end test coverage for all project services (web server, auth service, bot).
Currently testing web server and auth service APIs.

## Architecture Overview
- Tests run in isolated Docker environment
- Each test suite has its own database schema
- Fixtures in `tests/fixtures/` (JWT, db, rabbitmq, vault)
- API clients in `src/api_clients/`

## Test Categories

Service repositories own unit and component integration tests for their adapters, storage formats, CLI tools, migrations and embedded policies. Pytests exercises the public interfaces of the standard service image, including failures of real dependencies. Tests may inspect storage and logs to confirm an externally initiated operation and its side effects. Testkit owns the environment lifecycle and isolation.

### API Tests
- HTTP requests to services
- Validate status codes, response bodies, headers
- Test happy path and error cases

### Integration Tests
- Multiple services together (web server + auth service)
- Database + application
- Message queue + application

## Requirements

REQ-001: The system SHALL provide API tests for all public endpoints.
REQ-002: WHEN a new endpoint is added, tests SHALL be added in the same PR.
REQ-003: The system SHALL clean up each test's temporary data and isolated test messaging state after the test. Per-test cleanup SHALL preserve the shared auth-service SQL baseline for repeated runs and IDE debugging and SHALL NOT remove unrelated data.
REQ-004: All tests SHALL be independent (can run in any order).
REQ-005: The system SHALL use fixtures for all setup (no hardcoded credentials).
REQ-006: IF a test fails, it SHALL provide a clear error message with redacted request/response details and SHALL mask all secrets and tokens.
REQ-007: The system SHALL report test coverage in CI.

## RabbitMQ Integration Testing Requirements

Tests that verify publication of domain events to RabbitMQ SHALL validate message identity and isolate test data.

### Queue Cleanup

Before each test that consumes messages from a RabbitMQ queue, the test fixture SHALL purge the queue to ensure it is empty.

Tests SHALL NOT rely on messages from previous tests.

### Message Identity Validation

Tests that verify published events SHALL:

- Include a unique identifier in the published message payload (for example, `event_id`).
- Assert that the received message `event_id` matches the expected value.
- Compare the full message payload with the expected payload.

### Acknowledgement Policy

Tests SHALL acknowledge messages only after successful payload validation.

Tests SHALL NOT use `auto_ack=True` when validating message content.

### Requirements

REQ-RABBITMQ-TEST-001: Before each test that consumes messages from a RabbitMQ queue, the test fixture SHALL purge the queue.

REQ-RABBITMQ-TEST-002: Tests verifying event publication SHALL include a unique identifier in the published message payload.

REQ-RABBITMQ-TEST-003: Tests verifying event publication SHALL assert that the received message identifier matches the expected value.

REQ-RABBITMQ-TEST-004: Tests verifying event publication SHALL compare the full message payload with the expected payload.

REQ-RABBITMQ-TEST-005: Tests SHALL acknowledge messages only after successful payload validation.

REQ-RABBITMQ-TEST-006: Tests SHALL NOT use `auto_ack=True` when validating message content.

## Scenarios

### Scenario: Auth service health check - allowed
- GIVEN auth service is running
- WHEN GET /health is called
- THEN the system returns 200 OK

### Scenario: Auth service login - valid service client

- GIVEN an active service client exists
- AND the client secret is available through Vault
- WHEN POST `/auth/login` is called with `grant_type=client_credentials`, valid `client_id`, and valid `client_secret`
- THEN the system returns 200 OK
- AND the response contains a valid JWT service token
- AND the response contains the effective scope list
- AND `expires_in` in the response equals 3600

### Scenario: Service client uses the issued JWT with different scope casing

- GIVEN an active temporary client with mixed-case grants in PostgreSQL
- WHEN login requests a subset with different casing or omits scope
- THEN the response and JWT preserve the requested spelling, order and repetitions or the full registered list when omitted
- AND decisions, note filtering and resource updates accept the issued token for valid operations when it contains the complete name `bot` in any case
- AND changing only the registry casing leaves the same JWT usable
- AND a similar name such as `bot_admin` does not grant `bot`
- AND removing any scope in the JWT causes authentication to fail even if `bot` remains granted
- AND audit distinguishes requested and effective scopes and correlates the rejection with the protected request

### Scenario: Auth service login - invalid service credentials

- GIVEN an active service client exists
- WHEN POST `/auth/login` is called with an invalid `client_secret`
- THEN the system returns 401 Unauthorized
- AND no token is issued

### Scenario: Auth service UpdateResource - create note resource

- GIVEN an authenticated service client with valid JWT token
- AND the client sends `UpdateResourceRequest` with `resource.type="note"`, `operation="create"`, and valid relations
- WHEN the `UpdateResource` API is called
- THEN the system returns 200 OK
- AND the note resource tuple is written to OpenFGA
- AND the response contains the written tuple

### Scenario: Auth service UpdateResource - create reminder resource

- GIVEN an authenticated service client with valid JWT token
- AND the client sends `UpdateResourceRequest` with `resource.type="reminder"`, `operation="create"`, and valid relations
- WHEN the `UpdateResource` API is called
- THEN the system returns 200 OK
- AND the reminder resource tuple is written to OpenFGA

### Scenario: Auth service UpdateResource - invalid operation for change_type

- GIVEN an authenticated service client
- AND the client sends `UpdateResourceRequest` with `change_type="resource_added"` and `operation="delete"`
- WHEN the `UpdateResource` API is called
- THEN the system returns 400 Bad Request
- AND no tuple is written to OpenFGA

### Scenario: Auth service UpdateResource - idempotent retry

- GIVEN an authenticated service client
- AND a previous `UpdateResourceRequest` with the same `idempotency_key` and payload was successfully processed
- WHEN the same request is sent again
- THEN the system returns 200 OK
- AND the stored response is returned
- AND no new tuple is written to OpenFGA

### Scenario: RabbitMQ message publish/consume
- GIVEN RabbitMQ is running
- AND the test queue is purged
- WHEN a message with unique `event_id` is published to the queue
- AND the message is consumed with `auto_ack=False`
- THEN the system receives the message
- AND the received `event_id` matches the published `event_id`
- AND the full message payload matches the expected payload
- AND the message is acknowledged only after successful validation

### Scenario: Test isolation - no side effects
- GIVEN the shared baseline is prepared and test A creates temporary data in the database
- WHEN test A completes
- AND test B runs
- THEN test B sees the shared baseline without test A's temporary data
- AND cleanup preserves unrelated data

### Scenario: Bot tests [PLANNED]
- GIVEN bot is running
- WHEN user sends message to bot
- THEN bot processes message correctly

### Scenario: Repeating resource creation on a retained environment

- GIVEN the service and infrastructure are still running after the previous pytest run
- WHEN the note, space, and reminder creation scenarios run
- THEN the resources created by the tests use distinct identifiers
- AND after each scenario, the fixture removes the created relationships through the test OpenFGA API (delete is not yet implemented in the auth-service API)
- AND the conflict scenario creates its own resource beforehand and does not depend on parameter order
- AND preparation does not clear other environment data or restart the service

Before validating an audit message, the fixture purges only the auth-service test error
queue so that messages from a previous failed run do not replace the new scenario's result.


## Fixture-based data preparation (current contract)

For auth-service, a session-scoped autouse fixture executes all
`testdata/auth-service/*.up.sql` files through psycopg in a single transaction.
`ON CONFLICT` on fixed test keys allows repeated runs without affecting other rows.
The baseline data remains available for IDE debugging; individual test fixtures clean
up their temporary resources. `SEED_DATA=false` skips preparation locally; CI requires
`true`. The standalone `make test-data-auth-service-up` command uses the same loader
without running pytest. The migrate CLI and test-data version history are not used.
Only auth-service runs schema migrations.


### Cleanup after resource preparation fails

- WHEN the preparatory request for the 409 scenario writes relationships and then returns an error or raises an exception
- THEN the `isolated_resource` fixture attempts to remove its unique object's relationships in `finally`, even before `yield`
- AND the preparation error is preserved, the test body does not run, and baseline records and other objects are not deleted


## Shared PostgreSQL configuration

Pytest and the auth-service data loader SHALL read PostgreSQL settings through the
same YAML source and PostgresConfig model. PYTEST_CONFIG selects the file; otherwise,
config.yaml in the process working directory is used. Relative paths are resolved
from that directory. The integration runner supplies an explicit path as before.
Missing optional PostgreSQL fields or the entire postgres section SHALL use the same
defaults. Standalone seed SHALL accept PostgreSQL-only YAML without auth_service.
A missing/non-file config path or invalid YAML SHALL fail before seed connects to
the database; diagnostics SHALL NOT disclose YAML contents or credentials.
TESTDATA_DATABASE_URL remains an explicit override for seed only.

### Scenario: Seed follows the tests' configuration
- GIVEN pytest starts outside the repository with a valid local config.yaml
- WHEN its auth-service data fixture runs without PYTEST_CONFIG
- THEN both clients and seed use that file's PostgreSQL settings
- AND partial PostgreSQL settings receive the same defaults

### Scenario: Standalone seed with an invalid config path
- GIVEN PYTEST_CONFIG names a missing file or a directory and no explicit DSN is set
- WHEN the standalone seed command runs
- THEN it reports a safe error and does not attempt a database connection


## Webserver integration environment (BZ-206)

The webserver profile SHALL be selected explicitly with INTEGRATION_SERVICE=webserver.
The default profile and all existing auth-service commands, state and image inputs
SHALL remain compatible. WEBSERVER_MODE and TEST_MODE SHALL support all four
host/container combinations on Linux; CI SHALL use container/container.

The webserver environment SHALL prepare PostgreSQL, Redis and RabbitMQ. It SHALL
apply the explicit schema manifest from the pinned docker source before service
readiness, seed and tests. Migration 000014 (Sequin deployment configuration) SHALL
NOT run. Repeated preparation SHALL preserve data and reject a changed migration
manifest on an existing environment. Auth-service continues to own its migrations.
Webserver tests SHALL NOT require auth-service, db-worker or Elasticsearch processes.

The stable integration-up/seed/rabbitmq-setup/test/logs/down/run interface SHALL
support webserver. Up SHALL stop before seed/tests. Webserver containers-up/down
SHALL manage IDE dependencies and schema preparation; the runner SHALL NOT manage
the IDE process or its dependencies. Host/host seed and tests SHALL not invoke
Docker or require up. Container jobs retained from earlier runs remain accessible
through logs/down. User YAML files SHALL NOT be rewritten.

Webserver SQL SHALL come from the same pytests version as the tests and load through
one atomic, repeatable session fixture or standalone seed. The shared baseline SHALL
remain for IDE use; unrelated data SHALL remain intact. SEED_DATA=false SHALL be
local-only. Notes tests SHALL purge only their test queue before each request, wait
for messages with a bounded timeout, validate request identity and clean up their
own messaging state. The full health/metrics/notes suite SHALL run.

Service CI SHALL test its current commit image with published tests (latest or an
explicit tag). Pytests CI and local execution SHALL use current tests/data against
published webserver latest or WEBSERVER_IMAGE. CI SHALL skip secret-dependent fork
PR jobs before private checkout, isolate runs without host ports, show actual image
IDs/digests and pytest results, then attempt cleanup even after preparation or log
errors. Local container success SHALL clean up its resources; failures SHALL retain
them and diagnostics. Host runs SHALL retain IDE infrastructure. Cleanup SHALL
never adopt or remove another project's resources.


### Auth-service compatibility with BZ-167

Follow the HTTP operation audit contract in auth-service specs/auth-service/spec.md for auth-service.login, politics.filter_notes, fga.update_resource and check_decision. Check exactly one terminal event per attempt, including authentication and decoding failures. Check the original operation, first failing stage, level, kind, status, code, safe message and cause. Distinguish expired JWTs from other refusals and a missing Vault secret from a wrong secret even for identical HTTP responses. Check requested login parameters, verified caller and internal user only when known, note and resource metadata and absence of secrets. Compare the exact request UUID from the body for updates or the transport header for login and filtering. For generated IDs verify a nonzero UUID and equality across available sources. Keep decision correlation rules below.

Read the local log on the observable stand and verify filtered RabbitMQ delivery independently. A successful login must produce one completed local event and no error message. Correlate setup logins separately. Retain duplicate detection, bounded waits, failure injection and delivery diagnostics.

A successful synchronization returns the resource with its attributes (null when absent). Space creation requires the verified owner and space type, and returns the owner, created and type relationships. An error identifies the resource by type and ID.


### Independent decisions for one subject

Use checks and results arrays for every request including the single-action scenarios below. Assert case-sensitive check_id, order, exact common meta and no aggregate outcome. Compare mixed actions with single-item results and explanations. Include identical actions, all allows, all denials and 100 checks with hidden reasons and one complete JSONB row. For a U+0000 inside a field_mask name, assert 400 invalid_request, the exact check and field indices, a decode_request failure event and no decision row. Keep the individual deny for a structurally valid forbidden field. Reject the old envelope, zero or 101 actions, malformed and duplicate check_id, invalid nested attributes and ambiguous JSON with 400, indexed paths where applicable, no decision and one correlated failure. Verify one terminal audit with counts and context.checks keyed by check_id including additional owner evidence. Verify versions, full reasons, action and resource in storage. Component tests cover chunk boundaries and a failed second call.

Verify all 100 ordered results for a user checking deletion rights on distinct shared spaces owned by that user or another user, including both sides of the OpenFGA chunk boundary. Compare every stored entry and the totals in one terminal event with the seeded permissions. For a viewer reading someone else's note and reminder and attempting to stop the reminder, compare the original and reordered batch with individual checks. For an admin editing a viewer and the shared space owner, verify the owner check by check_id in the event and the protected_space_owner denial in history.

Exercise POST /api/v0/decisions/check as a registered bot user against the pinned authorization model and field policy. Check the HTTP outcome, stable reason codes and the requested identity, action and resource. Repeating a request ID creates a new decision, including for a denial. Persisted reasons are independent of whether the HTTP client requested them. A mismatched subject returns 403 and creates no decision. Fixtures own their SQL identities, decision request IDs and graph objects, including cleanup after a failed assertion.

Nginx enforces the deployment's request-body size limit at ingress. Pytests calls auth-service directly. For an owner reading a shared space, appending 1 MiB of trailing JSON whitespace to the valid request SHALL still produce HTTP 200, `allow` and the reason `allowed_via_fga_relation`. The padding exercises the direct handler with a body larger than 1 MiB to catch a second size cutoff in auth-service.

Space decisions cover create, read, rename and delete for every role. Only the verified owner may rename either kind or delete a shared space. A personal space cannot be deleted. Missing, contradictory or unknown space types grant no access. All registered users can create shared spaces; personal creation checks the user's existing personal-space marker.

Note decisions cover creation in each parent space, reading, updating and deleting. Cross the caller's space role with the record author's role, including a registered nonmember. Shared authors retain ownership rights without membership. In personal spaces only the space owner has access. Exercise orphans, conflicting or missing type markers, a second parent, a conflicting supplied space_id and unknown notes. Check title/text masks, repeated fields, unknown and technical fields.

Reminder decisions exercise the same role, ownership and parent combinations for create, read, update and delete. Stop is an independent action authorized by can_stop without a field mask. Reminder fields are title and remind_at, while the note-only text field is forbidden.

Member decisions cross the caller's role, target's existing role, requested role, and add/edit/remove action. Include self-management, an admin managing another admin, attempts to change the owner, and a registered or unknown target without membership. Personal spaces deny all member changes, including changes initiated by their owner. Only viewer, editor and admin may be assigned; remove accepts no role.

Direct POST /api/v0/resources/update SHALL enforce the stored space type and ownership even when the caller supplies a decision_id. Reject creation with a missing, unsupported or ambiguous type or a foreign owner, attempts to change the stored type, deletion of a personal space, membership changes in a personal space and changes to the owner's membership in a shared space. A rejected request SHALL return HTTP 400 with its request_id and resource ID, status `error`, result `failed` and error code `VALIDATION_FAILED`. With RabbitMQ available, each attempt SHALL produce a correlated failed `fga.update_resource` event with the same error code, stage `check_space_privacy` and a nonempty cause. The space relationships and personal-space markers SHALL remain unchanged, including after a retry with fresh request and idempotency keys.

After successful personal-space synchronization, a second create decision for the owner is denied. A check alone never reserves the personal slot. Concurrent writes for two personal IDs owned by one user, or one space ID requested by different owners and types, yield one success and one conflict. Read the resulting relationships or decisions to verify that the losing write left no partial object.

Only POST /api/v0/decisions/check SHALL require the exact canonical JSON field names at every object level. Reject a noncanonical spelling, a repeated field or a case collision even when the values agree. Before authorization or persistence, return HTTP 400 `invalid_request`, emit a correlated failed `check_decision` event at `decode_request` and create no decision row. A uniquely supplied canonical, valid request_id identifies that error. If request_id itself is repeated or ambiguous, no body ID is trusted: omit it from the error JSON and use the HTTP request correlation ID in the response header and audit.

Reject unsupported action/resource pairs and action-specific attributes with a field-level 400. Relational denial takes precedence over field restrictions. Check both consistency options and the public reasons switch. An early token rejection uses a valid X-Request-ID across the response and audit; otherwise a generated ID appears in the response header and event, with the rejected body unread.


Completed RabbitMQ deliveries for both allow and deny SHALL match the HTTP result, request ID and decision ID.
The completed audit of first personal space creation SHALL name the personal type and the subject's
`has_personal_space` check. Member audit SHALL include `target_is_owner` only after the secondary check
returned a boolean. A denied primary relation skips that check.

#### Dependency failures during a decision check

For each valid request below, make one dependency unavailable after the service is ready.
`POST /api/v0/decisions/check` SHALL return HTTP 503 with exactly `error_code`, `message`
and the submitted `request_id` in the JSON body. The `X-Request-ID` response header SHALL
match that ID. PostgreSQL SHALL contain no decision row for that request.

| Operation and failure | HTTP and audit `error_code` | HTTP and audit `message` | Audit stage |
| --- | --- | --- | --- |
| Renaming a shared space as its owner fails during trusted identity lookup. | `identity_store_unavailable` | `Identity store is unavailable` | `verify_subject` |
| Renaming a shared space as its owner fails during the OpenFGA permission check. | `openfga_unavailable` | `Relationship check is unavailable` | `check_relation` |
| Creating a shared space fails when OpenFGA cannot return the pinned model. | `openfga_unavailable` | `Relationship check is unavailable` | `check_relation` |
| Creating a personal space fails when OpenFGA cannot check the user's `has_personal_space` relation. | `openfga_unavailable` | `Relationship check is unavailable` | `check_relation` |
| A nonmember requests a shared-space rename. PostgreSQL rejects the insert after the service computes `deny`. | `decision_store_unavailable` | `Decision store is unavailable` | `save_decision` |
| The owner requests a shared-space rename. PostgreSQL rejects the insert after the service computes `allow`. | `decision_store_unavailable` | `Decision store is unavailable` | `save_decision` |

With RabbitMQ available, each attempt SHALL deliver one terminal `check_decision` event
with status `failed`, the same request ID, error code and message, and the stage listed above.
Identity and OpenFGA failures SHALL omit `decision_id` and `decision` from the event context.
For both insert failures, the event context SHALL retain the computed `allow` or `deny` for each check_id,
a nonzero `decision_id`, the pinned `authorization_model_id` and the active `policy_version`.
The service's component tests cover failures within the embedded field policy.
