"""Real initData verifier using the dedicated bot credential and existing HMAC rules."""
from datetime import datetime

from studgroup_api.adapters.telegram_identity import verify_init_data
from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.application.registration import RegistrationService
from studgroup_api.domain.registration import RegistrationCode, RegistrationError, VerifiedProof
from studgroup_api.domain.registration_store import RegistrationStore


def verify_live_init_data(
    raw: str, config: TelegramLiveSettings, now: datetime,
) -> VerifiedProof:
    if not config.test_bot_enabled:
        raise RegistrationError(RegistrationCode.DISABLED)
    return verify_init_data(raw, config.token(), now)


def live_registration_service(
    store: RegistrationStore, config: TelegramLiveSettings,
) -> RegistrationService:
    """Agent 04 mounts the shared authenticated route and approved consent version.

    Existing service preserves atomic replay rejection, session context and scope.
    """
    if not config.test_bot_enabled:
        raise RegistrationError(RegistrationCode.DISABLED)
    return RegistrationService(store, config.token())
