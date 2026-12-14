# SG-BE-FINAL-LK — restart-stable synthetic credential storage

Scope corrected by owner: only key management, protected storage and restart recovery.
Base: 2a6c408f4a63a3e648748b7481c79416e37502dc. No legacy code imported, no LK authentication, CAPTCHA, personal-data collector, scheduler, external calls or cloud resources. Existing API and immutable YDB migrations are unchanged.

## Configuration

The API no longer creates a random KEK at each startup. Test-only setting
`SG_REGISTRATION_TEST_LK_KEYRING` is a secret JSON string with exactly two fields:
`active_version` (identifier) and `keys` (mapping of version identifiers to
canonical padded URL-safe Base64 encodings of independently generated 32-byte
keys). The active version must exist. One to eight distinct keys are accepted.
Version identifiers contain 1–32 ASCII letters, digits, underscores or hyphens.
Unknown/duplicate fields, duplicate versions/material, invalid encodings,
missing active version and oversized values are rejected with a fixed error.

Example shape only (not a usable secret):

    {"active_version":"test-v1","keys":{"test-v1":"<random 32-byte key encoded as URL-safe base64>"}}

Generate disposable synthetic material outside Git (e.g. cryptography AESGCM.generate_key(256)
or a cryptographically secure random generator). Supply the same secret through
the approved local test environment's protected secret injection on each
restart or replica. Do not generate a new key at every launch. Never reuse
the Telegram signing key, commit key material, pass it in command-line
arguments, or print it to logs. Keep shell tracing off. CI tests create random
test material in memory; no fixture key material is committed.

Allowed only with environment=test and enabled synthetic registration.
Non-test or disabled registration configuration containing the keyring is
rejected. If test registration is enabled but no keyring is supplied, metadata
reads and deletion remain possible; new saves fail with 503
credential_encryption_unavailable. No ephemeral-key or plaintext fallback.
An invalid supplied keyring fails startup, rather than silently dropping it.

## Storage and key versions

Existing AES-256-GCM envelope/DEK and record AAD remain unchanged. The configured
provider uses key_id synthetic-configured and the active version in wrapped
metadata. The wrapping AAD separately authenticates the version and record
binding (user, institution, group, selection revision and credential revision).
Each wrap uses a fresh nonce. Only encrypted payload, wrapped DEK, nonce and
key metadata remain in YDB; the KEK never enters YDB, PostgreSQL, queues, API
responses or logs.

For a new test key version, provision the new and old versions together and
change active_version. Existing records remain readable under the old version;
new writes use the active version. The existing rewrap primitive authenticates
the old envelope and can wrap its DEK under the active version. No bulk
rotation worker or persistent rotation mutation is introduced here. Retain the
old key until every dependent record/backup is reconciled; do not change bytes
under an existing version. Lost or wrong keys and tampering fail closed.
Old synthetic-local records from the prior process-random KEK cannot be
recovered after that key is lost; require explicit replacement of synthetic
credentials, or deletion. Never silently reinterpret or rewrite them.

## Internal recovery handoff

The existing RegistrationRepository exposes
`university_account_envelope(context, expected_revision) -> Envelope`.
Use only inside the same shared RegistrationStore transaction, after
RegistrationService.require_active_group / RegistrationAccountTransaction.authorize
has established server-side context. The method rechecks selection and owner,
exact credential revision, saved status and both current consents; returns
only ciphertext and wrapping metadata. It adds no route and does not decrypt.
EnvelopeCipher.open is an internal primitive; use only for authorized synthetic
tests here. No new plaintext recovery service, worker, queue or public endpoint.
Future authorized access integration must revalidate consent/revision before
use and result persistence, and must not cache decrypted secrets or put them
in a job payload.

## Acceptance and infrastructure handoff

The current base's tests stay intact. Shared fixture injects one independently
generated test KEK across app lifespans. New tests cover independent Python
process recovery, version rotation/rewrap, wrong/missing/legacy keys, malformed
and disallowed config, real isolated YDB recovery with fresh application/driver
and session, unchanged stored row, revision guards, withdrawal, and no
overwrites when keys are absent. Existing atomicity and privacy tests remain.

Agent 04/infrastructure: supply SG_REGISTRATION_TEST_LK_KEYRING explicitly to
any future synthetic API/worker process that writes/opens LK envelopes. Use
same injected value across restarts; no change to shared workflow, scheduler,
migrator or OpenAPI in this task. Production provider, durable key custody,
rotation execution, disaster recovery and legal approvals are separate
architectural gates. No live accounts or keys handled.
