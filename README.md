# DWG

A workflow execution platform that allows a business to define a data-collection workflow once and expose that workflow through multiple interfaces, initially REST and USSD.

## Run locally

Install the project and its dependencies, then start the API:

```powershell
uv sync
uv run fastapi dev
```

Database-backed repositories can be enabled with environment variables:

```text
REPOSITORY_BACKEND=postgres
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DATABASE
```

Install PostgreSQL locally, create an empty development database, and place the
connection settings in the ignored `.env` file. Keep database credentials out
of source control. Apply the schema with:

```powershell
uv run alembic upgrade head
```

The existing `organizations -> workflows -> workflow_versions` model keeps
published DSL snapshots immutable. A `sessions` row references a workflow
version's external ID, pinning execution to that snapshot; `collected_data` is
stored as JSON. `execution_events` and `submissions` are associated with
sessions, and submissions also reference their workflow version. The
`idempotency_records` table stores a scoped request fingerprint and replayable
response. Existing API-key, provider-profile, and channel-binding tables remain
unchanged.

For example, a local `.env` may contain:

```text
REPOSITORY_BACKEND=postgres
DATABASE_URL=postgresql://dwg_user:YOUR_PASSWORD@localhost:5432/dwg
```

### Idempotency and retries

REST clients can send an `Idempotency-Key` header on session creation and
session-step requests. Keys are scoped by operation; step keys additionally
include the session identity. The key is stored with a SHA-256 fingerprint of
the request. Repeating the key and request replays the committed result for
24 hours; reusing the key with a different request returns HTTP 409. A session
step's state change, submission, execution event, and idempotency result commit
in one PostgreSQL transaction. The database uniqueness constraint and session OCC
check make concurrent duplicates safe. Requests without the header retain
the existing at-least-once behavior and rely only on OCC for concurrent writes.

USSD identities are scoped by provider and provider session. Africa's Talking
uses the full accumulated `text` payload as its retry identity; adapters can
provide an explicit `request_id` when available. The mock adapter falls back
to its `text` value. Since not every provider supplies a unique per-turn ID or
cumulative input, exact repeated values can be ambiguous: use a provider turn
ID whenever the provider supports one. USSD session IDs are deterministic
from the provider and provider session ID, so a process restart does not lose
the mapping. Short-code bindings are still in memory and must be restored after
restart. This API currently has no authenticated tenant identity, so REST
session-start idempotency keys share the `rest.sessions.start` scope; clients
should use high-entropy unique keys.

Idempotency entries expire after 24 hours and are removed lazily when the same
identity is next used; there is no background cleanup job. Session expiry/TTL
is not implemented yet: missing sessions return not found and terminal
sessions reject further turns.

### Tests

Run the existing unit, REST, and USSD suites:

```powershell
uv run pytest -q src/tests/unit src/tests/api
```

The PostgreSQL integration suite uses only PostgreSQL. Set `TEST_DATABASE_URL`
to a dedicated test database URL; it does not fall back to the application's
`DATABASE_URL`. The fixture creates a uniquely named `dwg_test_*` schema per
test and drops it afterward. The database role needs permission to create and
drop schemas.

```powershell
$env:TEST_DATABASE_URL = "postgresql://dwg_user:YOUR_PASSWORD@localhost:5432/dwg_test"
uv run pytest -q src/tests/integration
```

Run all suites together with:

```powershell
uv run pytest -q
```

### Pre-commit hooks

The pre-commit hooks run the same Ruff formatting and lint checks used by CI.
Install the development dependencies and enable the hook once per clone:

```powershell
uv sync --locked
uv run pre-commit install
```

Run the checks manually against the whole repository with:

```powershell
uv run pre-commit run --all-files
```

By default, the simulator dials an already-registered workflow. To optionally
register a workflow definition and bind it to the code being dialed, provide a
JSON file containing the workflow DSL and a version ID:

```powershell
uv run python -m dwg.cli.simulator `
  --workflow-file .\workflow.json `
  --version-id demo-v1 `
  --code '*384*100#'
```

This posts the definition to `POST /api/v1/dev/workflows` before dialing. The
`--code` value (default: `*384*100#`) is bound to that workflow version. Without
`--workflow-file`, the simulator behaves as before and expects the workflow and
shortcode to have been registered already. Registrations and bindings are
stored in memory and are cleared when the API restarts.
