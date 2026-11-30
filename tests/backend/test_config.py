from pathlib import Path

from app.config import Settings


def test_sirena_environment_names_take_precedence_over_legacy_aliases(monkeypatch) -> None:
    monkeypatch.setenv("AMADEUS_DATABASE_URL", "sqlite:///legacy.sqlite3")
    monkeypatch.setenv("SIRENA_DATABASE_URL", "sqlite:///sirena.sqlite3")

    configured = Settings(_env_file=None)

    assert configured.database_url == "sqlite:///sirena.sqlite3"


def test_legacy_environment_names_remain_compatible(monkeypatch) -> None:
    monkeypatch.delenv("SIRENA_BACKUP_DIR", raising=False)
    monkeypatch.setenv("AMADEUS_BACKUP_DIR", "legacy-backups")

    configured = Settings(_env_file=None)

    assert configured.backup_dir == Path("legacy-backups")


def test_settings_still_accept_direct_field_values() -> None:
    configured = Settings(_env_file=None, data_dir=Path("custom-data"))

    assert configured.data_dir == Path("custom-data")


def test_full_scans_require_an_explicit_environment_opt_in(monkeypatch) -> None:
    monkeypatch.delenv("SIRENA_ALLOW_FULL_SCAN", raising=False)
    assert Settings(_env_file=None).allow_full_scan is False

    monkeypatch.setenv("SIRENA_ALLOW_FULL_SCAN", "true")
    assert Settings(_env_file=None).allow_full_scan is True


def test_telegram_audio_uploads_default_to_off_and_cache_under_project_data(tmp_path) -> None:
    configured = Settings(_env_file=None, data_dir=tmp_path / "sirena-data")

    assert configured.telegram_audio_upload_enabled is False
    assert configured.resolved_telegram_audio_cache_dir == tmp_path / "sirena-data" / "telegram-audio"
