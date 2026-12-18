# Staging diagnostic channel

Optional, private destination independent of Mini App registration.

- SG_ENVIRONMENT=staging
- SG_DIAGNOSTICS_ENABLED=true (explicit opt-in)
- SG_TELEGRAM_BOT_USERNAME=stgp_bot
- SG_TELEGRAM_BOT_TOKEN: rotated test-bot secret, never in source
- ADMIN_TELEGRAM_ID: numeric private recipient, set by owner in Render
- Administrator must open the bot and send /start first.

Only fixed event codes, randomly generated correlation IDs, approved error categories and bounded numeric counters can be delivered. Do not send credentials, raw exceptions, university page contents, chat contents, screenshots, tokens, cookies, initData, or academic/person identifiers. The publisher verifies getMe before sending to the fixed recipient, bounds its queue and rate, and does not interfere with registration if delivery fails. Diagnostic delivery is best-effort, not a durable alert store; local sanitized logs remain authoritative.

Connected events: API/worker lifecycle and failures, cloud initialization, normal login boundary, preparation queue progress. A visible session does not emit LK_AUTH_SUCCESS; enrollment must be verified independently. Detailed per-week and attendance/grade/SDO parser events require real approved source adapters and are not implemented by this commit. No challenge-solving mechanism was modified or activated.
