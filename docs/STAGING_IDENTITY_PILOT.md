# Closed identity pilot

This is a deliberately bounded first real Telegram test: Telegram HMAC, profile, official group-code selection and session recovery. University credentials, live group binding, preparation completion and product access remain closed on the server. No synthetic evidence is accepted in the pilot.

- Use the exact new staging databases and the dedicated bot stgp_bot.
- Complete guarded schema initialization first, turn SG_STAGING_INITIALIZE_SCHEMA=false.
- SG_WEB_BUILD_MODE=registration-pilot for the Docker build.
- SG_STAGING_IDENTITY_ENABLED=true, SG_STAGING_ALLOWED_TELEGRAM_IDS set to a comma-separated owner-approved list (1–8 numeric IDs).
- SG_TELEGRAM_TEST_BOT_ENABLED=true, SG_TELEGRAM_BOT_TOKEN, SG_TELEGRAM_BOT_USERNAME=stgp_bot, and a distinct random SG_TELEGRAM_WEBHOOK_SECRET.
- Backend verifies getMe on startup. A valid real Telegram initData is required and the allowlist is checked before writes and on session operations.
- The frontend requires the exact HTTPS staging origin and the explicit pilot consent; registration stops visibly at LK. Do not enter real university credentials.
- Configure Mini App menu with the HTTPS staging URL only after successful health/readiness and owner approval.

This code does not establish university enrollment or implement live collectors. The synthetic local test gate stays unchanged. Production build excludes the pilot UI. The reserved original module directory is outside this change.
