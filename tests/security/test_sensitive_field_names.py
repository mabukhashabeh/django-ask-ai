"""Credential and secret columns are hidden even when PII_FIELD_NAMES misses them.

PII_FIELD_NAMES matches personal data (email, phone, ssn, ...) by substring.
It did not cover secrets a Django project commonly stores: session keys and
payloads, API keys, OTP/MFA seeds, password salts, private keys, card
verification codes. ``django.contrib.sessions.Session.session_data`` (a signed
copy of a logged-in user's session) was therefore shown to the LLM and
accepted by the validator.

SENSITIVE_FIELD_NAMES matches whole snake_case words instead of substrings,
so ``otp`` hides ``otp_secret`` but not ``footprint``.
"""

import pytest
from django.test import override_settings

from django_ask_ai.introspect.schema import (
    build_model_info,
    get_excluded_fields,
    is_sensitive_field_name,
)

pytestmark = pytest.mark.security


@pytest.mark.parametrize(
    "name",
    [
        "session_key",
        "session_data",
        "api_key",
        "stripe_api_key",
        "apikey",
        "client_secret",
        "secret",
        "otp_secret",
        "totp_seed",
        "mfa_backup_codes",
        "password_salt",
        "private_key",
        "card_cvv",
        "cvc",
        "pin_code",
        "passport_number",
        "national_id",
        "tax_id",
        "date_of_birth",
        "dob",
        "refresh_jwt",
        "webhookSecret",
    ],
)
def test_secret_like_names_are_sensitive(name):
    assert is_sensitive_field_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "footprint",  # contains "otp"
        "shipping",  # contains "pin"
        "spinner_count",
        "secretary_name",  # word is "secretary", not "secret"
        "keyword",
        "salty_snack",
        "tracking_number",
        "status",
        "total",
        "publish_date",
    ],
)
def test_ordinary_names_are_not_sensitive(name):
    assert not is_sensitive_field_name(name)


def test_session_secrets_hidden_from_schema():
    from django.contrib.sessions.models import Session

    excluded = get_excluded_fields(Session)
    assert {"session_key", "session_data"} <= excluded
    visible = build_model_info(Session).visible_field_names()
    assert "session_data" not in visible
    assert "session_key" not in visible
    assert "expire_date" in visible


def test_validator_refuses_sensitive_field():
    from django.contrib.sessions.models import Session

    from django_ask_ai.engine.validator import QuerysetValidator
    from django_ask_ai.exceptions import AskValidationError

    visible = set(build_model_info(Session).visible_field_names())
    validator = QuerysetValidator({"Session": Session}, visible)
    with pytest.raises(AskValidationError):
        validator.validate("Session.objects.values('session_data')[:5]")


def test_empty_setting_turns_the_word_list_off():
    from django.contrib.sessions.models import Session

    with override_settings(
        ASK_AI={
            "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
            "SENSITIVE_FIELD_NAMES": [],
        }
    ):
        assert not is_sensitive_field_name("session_data")
        assert "session_data" not in get_excluded_fields(Session)


def test_project_can_extend_the_word_list():
    with override_settings(
        ASK_AI={
            "BACKENDS": {"default": {"PROVIDER": "deterministic", "MODEL": "m"}},
            "SENSITIVE_FIELD_NAMES": ["recovery_phrase"],
        }
    ):
        assert is_sensitive_field_name("wallet_recovery_phrase")
        assert not is_sensitive_field_name("api_key")  # replaced, not merged
