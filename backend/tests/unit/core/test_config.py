import re

import pytest

from app.core.config import REPO_ROOT, Settings, SettingsError, load_settings
from tests.conftest import TEST_FIELD_KEY, TEST_HASH_KEY

# Synthetic values only.
SECRET_DB_URL = "postgresql+psycopg://app_rw:s3cret-test-pw@localhost:5432/hc_credentials"
REQUIRED = {
    "APP_ENV": "local",
    "DATABASE_URL": SECRET_DB_URL,
    "OIDC_ISSUER_URL": "http://localhost:8080/realms/test",
    "OIDC_AUDIENCE": "test-api",
    "OIDC_CLIENT_ID": "test-web",
    "FIELD_ENCRYPTION_LOCAL_KEY": TEST_FIELD_KEY,
    "FIELD_HASH_KEY": TEST_HASH_KEY,
}
# Keys in .env.example that the API deliberately does not read.
NOT_READ_BY_API = re.compile(r"^(VITE_|POSTGRES_|DB_[A-Z_]+_PASSWORD$|KEYCLOAK_)")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Start every test from an empty environment so the developer's shell cannot leak in."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    for key, value in REQUIRED.items():
        monkeypatch.setenv(key, value)
    return monkeypatch


def load() -> Settings:
    return load_settings(_env_file=None)


def example_keys() -> set[str]:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    return set(re.findall(r"^([A-Z][A-Z0-9_]*)=", text, flags=re.MULTILINE))


def test_loads_with_only_required_values() -> None:
    settings = load()

    assert settings.app_env == "local"
    assert settings.database_url.get_secret_value() == SECRET_DB_URL


@pytest.mark.parametrize(
    "missing",
    ["APP_ENV", "DATABASE_URL", "OIDC_ISSUER_URL", "OIDC_AUDIENCE", "OIDC_CLIENT_ID",
     "FIELD_HASH_KEY"],
)  # fmt: skip
def test_missing_required_setting_fails_fast_with_its_name(
    clean_env: pytest.MonkeyPatch, missing: str
) -> None:
    clean_env.delenv(missing)

    with pytest.raises(SettingsError, match=missing):
        load()


def test_empty_value_counts_as_missing(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("OIDC_AUDIENCE", "")

    with pytest.raises(SettingsError, match="OIDC_AUDIENCE"):
        load()


def test_error_message_never_contains_setting_values(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("DATABASE_URL", "postgresql://app_rw:s3cret-test-pw@localhost/db")

    with pytest.raises(SettingsError) as raised:
        load()

    assert "DATABASE_URL" in str(raised.value)
    assert "s3cret-test-pw" not in str(raised.value)
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__


def test_secrets_are_masked_in_repr() -> None:
    assert "s3cret-test-pw" not in repr(load())


@pytest.mark.parametrize(
    ("trigger", "value", "needed"),
    [
        ("STORAGE_BACKEND", "s3", "S3_DOCUMENTS_BUCKET"),
        ("FIELD_ENCRYPTION_BACKEND", "kms", "FIELD_ENCRYPTION_KMS_KEY_ID"),
        ("LLM_PROVIDER", "anthropic", "ANTHROPIC_API_KEY"),
        ("EMBEDDING_PROVIDER", "bedrock", "EMBEDDING_MODEL_ID"),
        ("REGISTRY_MODE", "live", "NURSYS_API_PASSWORD"),
        ("EMAIL_BACKEND", "ses", "EMAIL_FROM_ADDRESS"),
        ("LANGSMITH_TRACING", "true", "LANGSMITH_API_KEY"),
    ],
)
def test_setting_required_by_another_setting_fails_fast(
    clean_env: pytest.MonkeyPatch, trigger: str, value: str, needed: str
) -> None:
    clean_env.setenv(trigger, value)

    with pytest.raises(SettingsError, match=f"{needed} is required when {trigger}"):
        load()


def test_local_encryption_key_is_required_by_default(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.delenv("FIELD_ENCRYPTION_LOCAL_KEY")

    with pytest.raises(SettingsError, match="FIELD_ENCRYPTION_LOCAL_KEY is required"):
        load()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("ORG_TIMEZONE", "Mars/Olympus_Mons"),
        ("EXTRACTION_CONFIDENCE_THRESHOLD", "1.5"),
        ("DATABASE_POOL_SIZE", "0"),
        ("APP_ENV", "prod"),
        ("EXPIRY_ALERT_DAYS", "60,soon"),
        ("FIELD_ENCRYPTION_LOCAL_KEY", "test-key"),  # not base64
        ("FIELD_ENCRYPTION_LOCAL_KEY", "c2hvcnQ="),  # base64, but 5 bytes, not 32
        ("FIELD_HASH_KEY", "c2hvcnQ="),
    ],
)
def test_invalid_value_is_rejected(clean_env: pytest.MonkeyPatch, key: str, value: str) -> None:
    clean_env.setenv(key, value)

    with pytest.raises(SettingsError, match=key):
        load()


def test_comma_separated_lists_are_parsed(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("UPLOAD_ALLOWED_TYPES", "application/pdf, image/png")
    clean_env.setenv("EXPIRY_ALERT_DAYS", "90,30")

    settings = load()

    assert settings.upload_allowed_types == ["application/pdf", "image/png"]
    assert settings.expiry_alert_days == [90, 30]


def test_every_setting_is_documented_in_env_example() -> None:
    documented = {key for key in example_keys() if not NOT_READ_BY_API.match(key)}

    assert documented == {name.upper() for name in Settings.model_fields}


PRODUCTION_SAFE = {
    "APP_ENV": "production",
    "LLM_PROVIDER": "bedrock",
    "ANTHROPIC_API_KEY": "test-key",  # present so the anthropic case reaches the production check
    "EMBEDDING_PROVIDER": "bedrock",
    "EMBEDDING_MODEL_ID": "test-embedding-model",
    "OCR_PROVIDER": "textract",
    "REGISTRY_MODE": "live",
    "NURSYS_API_BASE_URL": "https://nursys.invalid/api",
    "NURSYS_API_USERNAME": "test-user",
    "NURSYS_API_PASSWORD": "test-password",
    "OIG_EXCLUSIONS_SOURCE_URL": "https://oig.invalid/list.csv",
    "STORAGE_BACKEND": "s3",
    "S3_DOCUMENTS_BUCKET": "test-bucket",
    "S3_KMS_KEY_ID": "test-kms-key",
    "MALWARE_SCANNER": "clamav",
    "CLAMAV_HOST": "clamav.invalid",
    "FIELD_ENCRYPTION_BACKEND": "kms",
    "FIELD_ENCRYPTION_KMS_KEY_ID": "test-kms-key",
    "EMAIL_BACKEND": "ses",
    "EMAIL_FROM_ADDRESS": "noreply@example.com",
}


@pytest.fixture
def production_env(clean_env: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for key, value in PRODUCTION_SAFE.items():
        clean_env.setenv(key, value)
    return clean_env


def test_production_with_real_adapters_loads(production_env: pytest.MonkeyPatch) -> None:
    assert load().app_env == "production"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("LLM_PROVIDER", "fake"),
        ("LLM_PROVIDER", "anthropic"),
        ("EMBEDDING_PROVIDER", "fake"),
        ("OCR_PROVIDER", "fake"),
        ("OCR_PROVIDER", "local"),
        ("REGISTRY_MODE", "fake"),
        ("STORAGE_BACKEND", "local"),
        ("MALWARE_SCANNER", "none"),
        ("FIELD_ENCRYPTION_BACKEND", "local"),
        ("PII_DETECTOR", "regex"),
        ("EMAIL_BACKEND", "console"),
        ("OIDC_REQUIRE_VERIFIED_EMAIL", "false"),
    ],
)
def test_production_rejects_dev_only_choice(
    production_env: pytest.MonkeyPatch, key: str, value: str
) -> None:
    production_env.setenv(key, value)

    expected = f"{key}={value} is not allowed when APP_ENV=production"
    with pytest.raises(SettingsError, match=expected):
        load()


def test_production_defaults_are_not_production_safe(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("APP_ENV", "production")

    with pytest.raises(SettingsError, match="is not allowed when APP_ENV=production"):
        load()


@pytest.mark.parametrize("app_env", ["local", "test", "staging"])
def test_dev_only_choices_are_allowed_outside_production(
    clean_env: pytest.MonkeyPatch, app_env: str
) -> None:
    clean_env.setenv("APP_ENV", app_env)
    clean_env.setenv("PII_DETECTOR", "regex")

    assert load().pii_detector == "regex"


@pytest.mark.parametrize("app_env", ["test", "staging", "production"])
def test_debug_logging_is_rejected_outside_local(
    production_env: pytest.MonkeyPatch, app_env: str
) -> None:
    production_env.setenv("APP_ENV", app_env)
    production_env.setenv("LOG_LEVEL", "DEBUG")

    expected = f"LOG_LEVEL=debug is not allowed when APP_ENV={app_env}"
    with pytest.raises(SettingsError, match=expected):
        load()


def test_debug_logging_is_allowed_locally(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("LOG_LEVEL", "DEBUG")

    assert load().log_level == "DEBUG"


def test_env_example_is_valid_once_the_keys_are_set(clean_env: pytest.MonkeyPatch) -> None:
    for key in REQUIRED:
        clean_env.delenv(key)
    clean_env.setenv("FIELD_ENCRYPTION_LOCAL_KEY", TEST_FIELD_KEY)
    clean_env.setenv("FIELD_HASH_KEY", TEST_HASH_KEY)

    settings = load_settings(_env_file=REPO_ROOT / ".env.example")

    assert settings.oidc_audience == "hc-credentials-api"  # inline comment stripped
    assert settings.expiry_alert_days == [60, 30, 7]
