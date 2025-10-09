from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from dotenv import load_dotenv
from loguru import logger

try:  # pragma: no cover - Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python <=3.10
    import tomli as tomllib  # type: ignore[no-redef]


@dataclass(frozen=True)
class SchedulerConfig:
    """Настройки планировщика APScheduler."""

    enabled: bool = True
    day_of_week: str = "sun"
    hour: int = 2
    minute: int = 0
    timezone: str = (
        "Etc/GMT-5"  # ASSUMPTION: часовой пояс для UTC+5 (раскладка Etc/* перевёрнута).
    )


@dataclass(frozen=True)
class StorageConfig:
    """Конфигурация путей хранения результатов."""

    tutor_root: Path
    output_subdir: str = "tutor-reports"
    retention_days: int = 0

    @property
    def output_dir(self) -> Path:
        """Абсолютный путь к директории с отчётами."""
        return self.tutor_root / self.output_subdir


@dataclass(frozen=True)
class ReportsConfig:
    """Конфигурация поведения генерации/выгрузки."""

    default_reports: List[str] = field(default_factory=lambda: ["all"])
    days_ago: int = 7
    concurrency: int = 2
    task_timeout_seconds: int = 3600
    guess_after_seconds: int = 120
    fresh_hours: float = 12.0
    skip_missing_endpoint: bool = True
    fail_fast: bool = False


@dataclass(frozen=True)
class LoggingConfig:
    """Настройки логирования."""

    level: str = "INFO"


@dataclass(frozen=True)
class AppConfig:
    """Базовая конфигурация приложения."""

    base_url: str
    email: str
    password: str
    storage: StorageConfig
    reports: ReportsConfig
    scheduler: SchedulerConfig
    logging: LoggingConfig


def _lookup_path(payload: Dict[str, Any], dotted_path: str) -> Any:
    current: Any = payload
    for part in dotted_path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
        if current is None:
            return None
    return current


def _parse_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _parse_int(value: Any, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:  # pragma: no cover - защитный код
        raise ValueError(f"Cannot parse integer from {value!r}") from exc


def _parse_float(value: Any, default: float) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError) as exc:  # pragma: no cover
        raise ValueError(f"Cannot parse float from {value!r}") from exc


def _parse_list(value: Any, default: Sequence[str]) -> List[str]:
    if value is None:
        return list(default)
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return list(default)
    return [item.strip() for item in text.split(",") if item.strip()]


def load_config(
    env_file: Optional[Path | str] = None,
    toml_file: Optional[Path | str] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> AppConfig:
    """
    Загружает конфигурацию приложения из .env, TOML и/или overrides.

    Порядок приоритетов: `overrides` > переменные окружения > TOML > значения по умолчанию.
    """
    overrides = overrides or {}

    if env_file is None:
        default_env = Path(".env")
        if default_env.exists():
            env_file = default_env
    if env_file:
        load_dotenv(dotenv_path=Path(env_file), override=False)

    toml_data: Dict[str, Any] = {}
    if toml_file:
        with open(Path(toml_file), "rb") as file:
            toml_data = tomllib.load(file)

    def _get_value(key: str, *, toml_path: Optional[str] = None) -> Optional[Any]:
        if key in overrides:
            return overrides[key]
        env_value = os.getenv(key)
        if env_value is not None:
            return env_value
        if toml_path:
            return _lookup_path(toml_data, toml_path)
        return None

    base_url = _get_value("LMS_BASE_URL", toml_path="lms.base_url")
    email = _get_value("LMS_EMAIL", toml_path="lms.email")
    password = _get_value("LMS_PASSWORD", toml_path="lms.password")
    tutor_root_value = _get_value("TUTOR_ROOT", toml_path="storage.tutor_root")

    if not base_url or not email or not password or not tutor_root_value:
        raise ValueError(
            "Не заданы обязательные переменные LMS_BASE_URL, LMS_EMAIL, LMS_PASSWORD, TUTOR_ROOT."
        )

    output_subdir = (
        _get_value("REPORT_OUTPUT_SUBDIR", toml_path="storage.output_subdir")
        or "tutor-reports"
    )
    retention_days = _parse_int(
        _get_value("REPORT_RETENTION_DAYS", toml_path="storage.retention_days"), 0
    )

    default_reports = _parse_list(
        _get_value("REPORT_LIST", toml_path="reports.default"), ["all"]
    )
    days_ago = _parse_int(
        _get_value("REPORT_FETCH_DAYS_AGO", toml_path="reports.days_ago"), 7
    )
    concurrency = _parse_int(
        _get_value("REPORT_CONCURRENCY", toml_path="reports.concurrency"), 2
    )
    task_timeout_seconds = _parse_int(
        _get_value(
            "REPORT_TASK_TIMEOUT_SECONDS", toml_path="reports.task_timeout_seconds"
        ),
        3600,
    )
    guess_after_seconds = _parse_int(
        _get_value(
            "REPORT_GUESS_AFTER_SECONDS", toml_path="reports.guess_after_seconds"
        ),
        120,
    )
    fresh_hours = _parse_float(
        _get_value("REPORT_FRESH_HOURS", toml_path="reports.fresh_hours"), 12.0
    )
    skip_missing_endpoint = _parse_bool(
        _get_value(
            "REPORT_SKIP_MISSING_ENDPOINT", toml_path="reports.skip_missing_endpoint"
        ),
        True,
    )
    fail_fast = _parse_bool(
        _get_value("REPORT_FAIL_FAST", toml_path="reports.fail_fast"), False
    )

    scheduler_enabled = _parse_bool(
        _get_value("REPORT_SCHED_ENABLED", toml_path="scheduler.enabled"), True
    )
    day_of_week = (
        _get_value("REPORT_SCHED_DAY_OF_WEEK", toml_path="scheduler.day_of_week")
        or "sun"
    )
    hour = _parse_int(_get_value("REPORT_SCHED_HOUR", toml_path="scheduler.hour"), 2)
    minute = _parse_int(
        _get_value("REPORT_SCHED_MINUTE", toml_path="scheduler.minute"), 0
    )
    timezone = (
        _get_value("REPORT_SCHED_TIMEZONE", toml_path="scheduler.timezone")
        or "Etc/GMT-5"
    )

    log_level = str(
        _get_value("LOG_LEVEL", toml_path="logging.level") or "INFO"
    ).upper()

    storage = StorageConfig(
        tutor_root=Path(str(tutor_root_value)).expanduser(),
        output_subdir=str(output_subdir),
        retention_days=retention_days,
    )
    reports = ReportsConfig(
        default_reports=default_reports,
        days_ago=days_ago,
        concurrency=concurrency,
        task_timeout_seconds=task_timeout_seconds,
        guess_after_seconds=guess_after_seconds,
        fresh_hours=fresh_hours,
        skip_missing_endpoint=skip_missing_endpoint,
        fail_fast=fail_fast,
    )
    scheduler = SchedulerConfig(
        enabled=scheduler_enabled,
        day_of_week=str(day_of_week),
        hour=hour,
        minute=minute,
        timezone=str(timezone),
    )
    logging_config = LoggingConfig(level=log_level)

    base_url_sanitized = str(base_url).rstrip("/")
    logger.debug(
        "Configuration loaded",
        base_url=base_url_sanitized,
        output_dir=str(storage.output_dir),
        reports=reports.default_reports,
        retention_days=storage.retention_days,
        scheduler_enabled=scheduler.enabled,
    )

    return AppConfig(
        base_url=base_url_sanitized,
        email=str(email),
        password=str(password),
        storage=storage,
        reports=reports,
        scheduler=scheduler,
        logging=logging_config,
    )
