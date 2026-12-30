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

## Private staging CAPTCHA WebApp

The registration OpenAPI contract is unchanged. The owner-only WebApp is a separate internal surface mounted by the staging gateway under `/api/manual`. Its HTML and JS ship with the API. Routes stay disabled without supervised worker IPC. Responses have `Cache-Control: no-store`. No client-provided success flag exists.

| Method and path | Request | Response |
| --- | --- | --- |
| GET `/{uuid}`, GET `/app.js` | No sensitive parameters | Static shell or script without challenge data |
| POST `/{uuid}/state` | JSON with `init_data` | One opening, returning `access`, integer `frame` and a scoped PNG data URL in `screenshot`, `expires_in` in seconds and optional preview images `left` and `right` |
| POST `/{uuid}/answer` | Same signed `init_data`, `access`, `frame`, owner-selected integer `angle_left` and `angle_right` from 0 to 359 | Single submission to unchanged native sliders only, `status=submitted` or `status=changed` |
| POST `/{uuid}/move` | Same signed `init_data`, `access`, `frame`, normalized `drag` array of four coordinates | Updated frame or `status=submitted` |
| POST `/{uuid}/finish` | Same fields without `drag` | Refresh the widget or `status=submitted` |
| POST `/{uuid}/cancel` | Same fields without `drag` | `status=cancelled` |

Every POST requires the exact staging Origin, JSON content type, fresh Telegram signature and configured owner. Failed authorization, stale frames and unavailable challenges return 404. Each accepted action consumes its frame. The opening expires within 240 seconds. Submitted only means the browser can resume observing the portal. The server verifies the protected page independently before committing an encrypted session.

## Reconcile a university account save

After an ambiguous PUT, GET `/registration/university-account` accepts the
original UUID in `X-Operation-ID` alongside the usual cookie and session header.
The server reads the authenticated user's operation and current revision in
one transaction. An unknown save returns 409 (it may still commit). A superseded
revision also returns 409. Never replay a password. On a matching response,
check the revision and both consents and read registration progress separately.
