# DWG

A workflow execution platform that allows a business to define a data-collection workflow once and expose that workflow through multiple interfaces, initially REST and USSD.

## Run locally

Install the project and its dependencies, then start the API:

```powershell
uv sync
uv run fastapi dev
```

To dial a registered workflow in the USSD simulator, include a `service_code`
in the `POST /api/v1/dev/workflows` request. It must match the simulator's
`--code` value (default: `*384*100#`). Workflow registrations and shortcode
bindings are stored in memory and are cleared when the API restarts.
