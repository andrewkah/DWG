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

Keep `.env` local; it is ignored by Git. Create/update the schema with:

```powershell
uv run alembic upgrade head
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
