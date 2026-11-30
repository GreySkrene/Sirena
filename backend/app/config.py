from __future__ import annotations

from pathlib import Path

import re

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Local-only configuration. Library roots are stored in SQLite, not here."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_DIR / ".env",
        env_prefix="SIRENA_",
        populate_by_name=True,
        extra="ignore",
    )

    # AMADEUS_* aliases preserve existing private installations while all new
    # configuration is written and documented under the SIRENA_* namespace.
    data_dir: Path = Field(PROJECT_DIR / "data", validation_alias=AliasChoices("SIRENA_DATA_DIR", "AMADEUS_DATA_DIR"))
    database_url: str | None = Field(None, validation_alias=AliasChoices("SIRENA_DATABASE_URL", "AMADEUS_DATABASE_URL"))
    backup_dir: Path | None = Field(None, validation_alias=AliasChoices("SIRENA_BACKUP_DIR", "AMADEUS_BACKUP_DIR"))
    export_dir: Path | None = Field(None, validation_alias=AliasChoices("SIRENA_EXPORT_DIR", "AMADEUS_EXPORT_DIR"))
    backup_retention_count: int = Field(default=10, ge=1, le=1000, validation_alias=AliasChoices("SIRENA_BACKUP_RETENTION_COUNT", "AMADEUS_BACKUP_RETENTION_COUNT"))
    # Full-library enumeration can be expensive, so the HTTP API keeps it
    # disabled unless the operator explicitly opts in.
    allow_full_scan: bool = Field(False, validation_alias=AliasChoices("SIRENA_ALLOW_FULL_SCAN", "AMADEUS_ALLOW_FULL_SCAN"))
    # LAN access is deliberately opt-in.  The PIN is an encoded salted PBKDF2
    # verifier produced by ``python -m app.provision_pin``; it is never a PIN.
    lan_mode: bool = Field(False, validation_alias=AliasChoices("SIRENA_LAN_MODE", "AMADEUS_LAN_MODE"))
    lan_pin_hash: str | None = Field(None, validation_alias=AliasChoices("SIRENA_LAN_PIN_HASH", "AMADEUS_LAN_PIN_HASH"))
    lan_session_ttl_seconds: int = Field(default=8 * 60 * 60, ge=60, le=7 * 24 * 60 * 60, validation_alias=AliasChoices("SIRENA_LAN_SESSION_TTL_SECONDS", "AMADEUS_LAN_SESSION_TTL_SECONDS"))
    lan_login_max_attempts: int = Field(default=5, ge=1, le=20, validation_alias=AliasChoices("SIRENA_LAN_LOGIN_MAX_ATTEMPTS", "AMADEUS_LAN_LOGIN_MAX_ATTEMPTS"))
    lan_login_window_seconds: int = Field(default=15 * 60, ge=60, le=24 * 60 * 60, validation_alias=AliasChoices("SIRENA_LAN_LOGIN_WINDOW_SECONDS", "AMADEUS_LAN_LOGIN_WINDOW_SECONDS"))
    lan_login_lockout_seconds: int = Field(default=15 * 60, ge=60, le=24 * 60 * 60, validation_alias=AliasChoices("SIRENA_LAN_LOGIN_LOCKOUT_SECONDS", "AMADEUS_LAN_LOGIN_LOCKOUT_SECONDS"))
    # A revocable BotFather token.  It is intentionally local-only: it is
    # loaded from ignored configuration, never stored in the catalog, and
    # never included in an API response.
    telegram_bot_token: SecretStr | None = Field(None, validation_alias="SIRENA_TELEGRAM_BOT_TOKEN")
    # Optional explicit URL for a trusted phone to open the local audio stream.
    # It is omitted from Telegram cards unless supplied and non-loopback.
    telegram_listening_base_url: str | None = Field(None, validation_alias="SIRENA_TELEGRAM_LISTENING_BASE_URL")
    # A daily outbound prompt is deliberately opt-in.  It uses the computer's
    # local clock and only runs while the local Telegram worker is active.
    telegram_daily_send_enabled: bool = Field(False, validation_alias="SIRENA_TELEGRAM_DAILY_SEND_ENABLED")
    telegram_daily_send_time: str = Field("09:00", validation_alias="SIRENA_TELEGRAM_DAILY_SEND_TIME")
    # Telegram attachments are opt-in because conversion creates derived media
    # and Telegram cloud-stores a copy of anything sent through the bot.
    telegram_audio_upload_enabled: bool = Field(False, validation_alias="SIRENA_TELEGRAM_AUDIO_UPLOAD_ENABLED")
    # A local, administrator-provided FFmpeg executable.  Sirena never
    # downloads a converter at runtime; when omitted it may use ``ffmpeg``
    # already available on PATH.
    telegram_audio_ffmpeg_path: Path | None = Field(None, validation_alias="SIRENA_TELEGRAM_AUDIO_FFMPEG_PATH")
    telegram_audio_conversion_timeout_seconds: int = Field(
        default=180, ge=30, le=600, validation_alias="SIRENA_TELEGRAM_AUDIO_CONVERSION_TIMEOUT_SECONDS"
    )
    telegram_audio_bitrate_kbps: int = Field(
        default=192, ge=64, le=320, validation_alias="SIRENA_TELEGRAM_AUDIO_BITRATE_KBPS"
    )

    @field_validator("telegram_daily_send_time")
    @classmethod
    def validate_telegram_daily_send_time(cls, value: str) -> str:
        normalized = value.strip()
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", normalized):
            raise ValueError("SIRENA_TELEGRAM_DAILY_SEND_TIME must use local 24-hour HH:MM")
        return normalized

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'amadeus.sqlite3').resolve().as_posix()}"

    @property
    def resolved_backup_dir(self) -> Path:
        return self.backup_dir or self.data_dir / "backups"

    @property
    def resolved_export_dir(self) -> Path:
        return self.export_dir or self.data_dir / "exports"

    @property
    def resolved_telegram_audio_cache_dir(self) -> Path:
        """Project-local derived media only; never a source-library location."""
        return self.data_dir / "telegram-audio"


settings = Settings()
