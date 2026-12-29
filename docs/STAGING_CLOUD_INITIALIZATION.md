# Closed staging infrastructure initialization

Only `backend/ranepa-registration-check`, Render service `studgroup-2-staging`, Supabase project `zxttqitwlcuezkjjooyi`, and the separately created staging YDB are in scope. Never enable the synthetic registration gate in staging. Neither production nor existing pilot databases are authorized.

## Required protected runtime configuration

| Name | Value / purpose |
| --- | --- |
| SG_ENVIRONMENT | staging |
| SG_REGISTRATION_TEST_ENABLED | false |
| SG_DATABASE_URL | existing protected SQLAlchemy psycopg session pooler DSN, port 5432, sslmode=verify-full |
| SG_DATABASE_CA_FILE | /etc/secrets/supabase-ca.crt |
| SG_YDB_ENDPOINT | grpcs://ydb.serverless.yandexcloud.net:2135 |
| SG_YDB_DATABASE | /ru-central1/b1g2j5aq3pottf0mtttp/etnk9km1h33j15087bv1 |
| SG_YDB_SERVICE_ACCOUNT_KEY_FILE | /etc/secrets/ydb-key.json |
| SG_STAGING_INITIALIZE_SCHEMA | false by default; true only for the explicit initialization deployment |

Download the CA certificate of the new Supabase project from Database Settings, save its PEM contents as the named Render Secret File. Store the new rotated Yandex authorized key in the other Secret File. Do not copy credentials into Git, logs, CI, or chat. Remove the redundant ydb-key.json environment variable only after confirming the Secret File.

The guarded initialization runs before Uvicorn only when the explicit flag is true. It checks the exact two resource identifiers before connecting, requires the staging gate to remain closed, applies the reviewed additive schema migrations, and checks both stores. Repeated execution is idempotent on a fully initialized schema; errors are not ignored. The explicit local YDB migration command remains local/test only. Turn the initialization flag back to false after successful deployment. This is a single-operator staging migration, not an authorization for production or unattended external schema changes.

References: https://yandex.cloud/en/docs/iam/operations/iam-token/create-for-sa and https://supabase.com/docs/guides/platform/ssl-enforcement.

This change does not enable live Telegram registration, run any browser operation, or confirm live data collection. Those require separate acceptance. The old module directory remains untouched.
