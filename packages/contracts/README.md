# Backend API contract

`openapi.json` is generated from the FastAPI application; never edit it manually.
Run from the repository root after installing the backend:

```sh
python -m studgroup_api.export_openapi
python -m studgroup_api.export_openapi --check
```

CI validates the checked-in artifact and publishes it as a workflow artifact.
Frontend may consume this file without a running backend. Contract changes
require architecture review. Every HTTP response receives a server-generated
`X-Request-ID` UUID; errors contain the same ID in `error.request_id`.
