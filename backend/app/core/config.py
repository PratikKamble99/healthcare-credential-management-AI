"""Typed application settings, read from environment variables and the repo-root `.env`.

Every field here has a matching key in `.env.example` (a unit test enforces it).
`load_settings()` fails fast with the names of missing or invalid settings and never
echoes their values, because values include passwords and keys.
"""

import base64
from pathlib import Path
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from fastapi import Request
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]

PositiveInt = Annotated[int, Field(gt=0)]
NonNegativeInt = Annotated[int, Field(ge=0)]
Ratio = Annotated[float, Field(gt=0, le=1)]
CommaList = Annotated[list[str], NoDecode]
CommaIntList = Annotated[list[PositiveInt], NoDecode]
JwtAlgorithm = Literal[
    "RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"
]

# (setting, value that triggers the rule, setting that becomes required)
_REQUIRED_WHEN: tuple[tuple[str, object, str], ...] = (
    ("storage_backend", "s3", "s3_documents_bucket"),
    ("storage_backend", "s3", "s3_kms_key_id"),
    ("malware_scanner", "clamav", "clamav_host"),
    ("field_encryption_backend", "local", "field_encryption_local_key"),
    ("field_encryption_backend", "kms", "field_encryption_kms_key_id"),
    ("llm_provider", "anthropic", "anthropic_api_key"),
    ("embedding_provider", "bedrock", "embedding_model_id"),
    ("registry_mode", "live", "nursys_api_base_url"),
    ("registry_mode", "live", "nursys_api_username"),
    ("registry_mode", "live", "nursys_api_password"),
    ("registry_mode", "live", "oig_exclusions_source_url"),
    ("email_backend", "ses", "email_from_address"),
    ("langsmith_tracing", True, "langsmith_api_key"),
)

# Dev/test-only choices that silently weaken PHI protection if used on real data
# (SECURITY.md §3, ARCHITECTURE.md §7). Rejected when APP_ENV=production.
_FORBIDDEN_IN_PRODUCTION: tuple[tuple[str, object], ...] = (
    ("llm_provider", "fake"),
    ("llm_provider", "anthropic"),  # direct API is for synthetic data only; production uses Bedrock
    ("embedding_provider", "fake"),
    ("ocr_provider", "fake"),
    ("ocr_provider", "local"),
    ("registry_mode", "fake"),
    ("storage_backend", "local"),
    ("malware_scanner", "none"),
    ("field_encryption_backend", "local"),
    ("pii_detector", "regex"),
    ("email_backend", "console"),
    ("oidc_require_verified_email", False),  # AUTH.md §1.3: first sign-in needs a verified email
    ("oidc_admin_mfa", "when_claimed"),  # AUTH.md §1.4: Admin tokens must prove MFA
)


class SettingsError(Exception):
    """Configuration is missing or invalid. The message names settings, never values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # `KEY=` in .env means "not set", so defaults and REQUIRED apply
        extra="ignore",  # .env also holds Docker Compose and VITE_* values the API does not read
        frozen=True,
    )

    # Application
    # No default: a production server that forgets APP_ENV must not run as "local"
    # and skip the production checks below.
    app_env: Literal["local", "test", "staging", "production"]
    app_name: str = "hc-credentials"
    app_base_url: str = "http://localhost:5173"
    api_base_url: str = "http://localhost:8000"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    org_timezone: ZoneInfo = ZoneInfo("America/New_York")

    # Database
    database_url: SecretStr
    database_migration_url: SecretStr | None = None
    database_pool_size: PositiveInt = 10
    database_statement_timeout_ms: PositiveInt = 15000
    sql_tool_statement_timeout_ms: PositiveInt = 3000
    sql_tool_max_rows: PositiveInt = 200

    # Authentication (OIDC)
    oidc_issuer_url: str
    oidc_audience: str
    oidc_client_id: str
    # Asymmetric only: `none` and HS* (shared-secret) algorithms can never be configured.
    oidc_algorithms: Annotated[list[JwtAlgorithm], NoDecode] = ["RS256"]
    oidc_jwks_cache_seconds: PositiveInt = 3600
    oidc_clock_skew_seconds: NonNegativeInt = 30
    oidc_require_verified_email: bool = True
    oidc_app_access_group: str | None = None
    # Admin requests need an `amr` claim showing MFA; `when_claimed` skips tokens without one.
    oidc_admin_mfa: Literal["required", "when_claimed"] = "required"

    # User administration
    invite_expiry_days: PositiveInt = 14
    bootstrap_admin_email: str | None = None  # read by app/bootstrap.py, listed here for docs
    bootstrap_org_name: str | None = None

    # Document storage
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: Path = Path("./.data/documents")
    s3_documents_bucket: str | None = None
    s3_kms_key_id: str | None = None
    upload_max_bytes: PositiveInt = 10_485_760
    upload_allowed_types: CommaList = ["application/pdf", "image/png", "image/jpeg"]
    # `none` refuses to start when APP_ENV=production (SECURITY.md §Uploads).
    malware_scanner: Literal["none", "clamav"] = "none"
    clamav_host: str | None = None
    clamav_port: PositiveInt = 3310
    clamav_timeout_seconds: PositiveInt = 30

    # Field-level encryption
    field_encryption_backend: Literal["local", "kms"] = "local"
    field_encryption_local_key: SecretStr | None = None
    field_encryption_kms_key_id: str | None = None
    field_hash_key: SecretStr  # keyed hash for `_hash` lookup columns (crypto.lookup_hash)

    # LLM and embeddings
    llm_provider: Literal["fake", "bedrock", "anthropic"] = "fake"
    llm_routing_config: Path = Path("backend/app/llm/routes.yaml")
    aws_region: str = "us-east-1"
    anthropic_api_key: SecretStr | None = None
    embedding_provider: Literal["fake", "bedrock"] = "fake"
    embedding_model_id: str | None = None
    embedding_dim: PositiveInt = 1024
    llm_price_table: Path = Path("backend/app/llm/prices.yaml")

    # LLM budgets
    budget_tokens_per_chat_turn: PositiveInt = 30000
    budget_tokens_per_user_day: PositiveInt = 500000
    budget_usd_per_org_month: Annotated[float, Field(ge=0)] = 0

    # OCR, PII detection
    ocr_provider: Literal["fake", "textract", "local"] = "fake"
    pii_detector: Literal["presidio", "regex"] = "presidio"

    # Government registries
    registry_mode: Literal["fake", "live"] = "fake"
    nursys_api_base_url: str | None = None
    nursys_api_username: str | None = None
    nursys_api_password: SecretStr | None = None
    nppes_api_base_url: str = "https://npiregistry.cms.hhs.gov/api/"
    oig_exclusions_source_url: str | None = None
    registry_timeout_seconds: PositiveInt = 5
    registry_max_retries: NonNegativeInt = 1

    # Verification thresholds
    extraction_confidence_threshold: Ratio = 0.85
    name_match_threshold: Ratio = 0.90
    expiry_warning_days: PositiveInt = 60
    expiry_alert_days: CommaIntList = [60, 30, 7]

    # Chat
    chat_max_tasks_per_message: PositiveInt = 3
    chat_summary_token_threshold: PositiveInt = 6000
    chat_keep_last_messages: PositiveInt = 6
    chat_input_max_chars: PositiveInt = 4000

    # Jobs and events
    job_backend: Literal["postgres"] = "postgres"
    job_max_attempts: PositiveInt = 5
    outbox_poll_interval_ms: PositiveInt = 500

    # Email
    email_backend: Literal["console", "ses"] = "console"
    email_from_address: str | None = None

    # Observability
    otel_exporter_otlp_endpoint: str | None = None
    otel_service_name: str = "hc-credentials-api"
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None

    @field_validator("upload_allowed_types", "expiry_alert_days", "oidc_algorithms", mode="before")
    @classmethod
    def _split_commas(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("field_encryption_local_key", "field_hash_key")
    @classmethod
    def _require_256_bit_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            try:
                size = len(base64.b64decode(value.get_secret_value(), validate=True))
            except ValueError:
                size = 0
            if size != 32:
                raise ValueError("must be base64 of 32 random bytes (make gen-key)")
        return value

    @field_validator("database_url", "database_migration_url")
    @classmethod
    def _require_psycopg_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("must start with postgresql+psycopg://")
        return value

    @model_validator(mode="after")
    def _check_conditionally_required(self) -> Self:
        missing = [
            f"{needed.upper()} is required when {trigger.upper()}={str(value).lower()}"
            for trigger, value, needed in _REQUIRED_WHEN
            if getattr(self, trigger) == value and getattr(self, needed) is None
        ]
        if missing:
            raise ValueError("; ".join(missing))
        return self

    @model_validator(mode="after")
    def _reject_unsafe_choices_for_environment(self) -> Self:
        unsafe = []
        if self.app_env == "production":
            unsafe = [
                f"{name.upper()}={str(value).lower()} is not allowed when APP_ENV=production"
                for name, value in _FORBIDDEN_IN_PRODUCTION
                if getattr(self, name) == value
            ]
        if self.log_level == "DEBUG" and self.app_env != "local":
            # ERROR_HANDLING.md: DEBUG is for local diagnosis only.
            unsafe.append(f"LOG_LEVEL=debug is not allowed when APP_ENV={self.app_env}")
        if unsafe:
            raise ValueError("; ".join(unsafe))
        return self


def load_settings(**overrides: object) -> Settings:
    """Build settings from the environment and `.env`, failing fast on bad configuration.

    Raises:
        SettingsError: lists each missing or invalid setting by its environment variable
            name. Input values are left out because they may be secrets.
    """
    try:
        return Settings(**overrides)  # type: ignore[arg-type]  # overrides are env-style raw values
    except ValidationError as exc:
        problems = [
            f"{'.'.join(str(p) for p in err['loc']).upper() or 'SETTINGS'}: {err['msg']}"
            for err in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
        # `from None` keeps the original error, which contains the raw values, out of tracebacks.
        raise SettingsError("Invalid configuration: " + "; ".join(problems)) from None


def get_settings(request: Request) -> Settings:
    """FastAPI dependency: the settings loaded once by `create_app` (no global state)."""
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("app.state.settings is not set; build the app with create_app()")
    return settings
