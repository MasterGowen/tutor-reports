from __future__ import annotations

import functools
import sys
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import click
from loguru import logger

from tutor_reports.api_client import CourseInfo, OpenEdxLegacyClient, split_course_key
from tutor_reports.config import AppConfig, load_config
from tutor_reports.handlers import (
    ReportHandler,
    SummaryMetadataHandler,
    ZipArchiveHandler,
)
from tutor_reports.reports.base import available_reports
from tutor_reports.reports.orchestration import (
    PipelineOptions,
    ReportOrchestrator,
    ReportProgressEvent,
)
from tutor_reports.scheduler import run_scheduler
from tutor_reports.storage import ReportStorage
from tutor_reports.tui import LiveProgress

__all__ = ["cli"]


@dataclass
class RuntimeContext:
    config: AppConfig
    client: OpenEdxLegacyClient
    storage: ReportStorage
    handlers: List[ReportHandler] = field(default_factory=list)

    def close(self) -> None:
        self.client.http.session.close()


def configure_logging(level: str) -> None:
    logger.remove()
    logger.add(sys.stdout, level=level.upper())
    logger.debug("Logging configured", level=level)


@click.group()
@click.option(
    "--env-file", type=click.Path(dir_okay=False, path_type=str), help="Путь к .env"
)
@click.option(
    "--config-file",
    type=click.Path(dir_okay=False, path_type=str),
    help="Путь к config.toml",
)
@click.option("--base-url", type=str, help="Базовый URL LMS (override ENV)")
@click.option("--email", type=str, help="Email LMS (override ENV)")
@click.option("--password", type=str, help="Пароль LMS (override ENV)")
@click.option("--tutor-root", type=str, help="Путь TUTOR_ROOT (override ENV)")
@click.option("--log-level", type=str, help="Уровень логирования (override ENV)")
@click.pass_context
def cli(
    ctx: click.Context,
    env_file: Optional[str],
    config_file: Optional[str],
    base_url: Optional[str],
    email: Optional[str],
    password: Optional[str],
    tutor_root: Optional[str],
    log_level: Optional[str],
) -> None:
    """
    CLI для автоматизации legacy instructor отчётов Open edX.
    """
    ctx.ensure_object(dict)
    overrides: Dict[str, str] = {}
    if base_url:
        overrides["LMS_BASE_URL"] = base_url
    if email:
        overrides["LMS_EMAIL"] = email
    if password:
        overrides["LMS_PASSWORD"] = password
    if tutor_root:
        overrides["TUTOR_ROOT"] = tutor_root
    if log_level:
        overrides["LOG_LEVEL"] = log_level.upper()

    ctx.obj["env_file"] = env_file
    ctx.obj["config_file"] = config_file
    ctx.obj["base_overrides"] = overrides
    ctx.obj["log_level_override"] = log_level


def common_scope_options(func):
    options = [
        click.option("--scope", type=click.Choice(["all", "session", "list", "active"]), default="all"),
        click.option("--session", "session_key", type=str, help="Run / session key (для scope=session)"),
        click.option("--course", "courses", multiple=True, help="Явный список course_id (для scope=list)"),
        click.option("--include-org", "include_orgs", multiple=True, help="Фильтр по org (scope=all/session)"),
        click.option("--exclude-course", "exclude_courses", multiple=True, help="Идентификаторы курсов для исключения"),
    ]
    for option in reversed(options):
        func = option(func)
    return func


def common_report_options(func):
    option = click.option(
        "--reports",
        "reports_option",
        multiple=True,
        help="Список отчётов (через запятую или с повторением) или 'all'.",
    )

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return option(wrapper)

def load_app_config(
    ctx: click.Context, extra_overrides: Optional[Dict[str, str]] = None
) -> AppConfig:
    overrides = dict(ctx.obj.get("base_overrides", {}))
    if extra_overrides:
        overrides.update(extra_overrides)
    config = load_config(
        env_file=ctx.obj.get("env_file"),
        toml_file=ctx.obj.get("config_file"),
        overrides=overrides,
    )
    configure_logging(
        ctx.obj.get("log_level_override", config.logging.level) or config.logging.level
    )
    return config


def build_runtime(config: AppConfig) -> RuntimeContext:
    client = OpenEdxLegacyClient.create(config.base_url)
    client.login(config.email, config.password)
    storage = ReportStorage(config.storage.output_dir)
    storage.base_dir.mkdir(parents=True, exist_ok=True)
    handlers: List[ReportHandler] = [
        SummaryMetadataHandler(),
        ZipArchiveHandler(storage=storage, create_when_empty=False),
    ]
    return RuntimeContext(
        config=config, client=client, storage=storage, handlers=handlers
    )


def parse_reports_option(
    reports_option: Sequence[str], default: Sequence[str]
) -> List[str]:
    if not reports_option:
        return list(default)
    collected: List[str] = []
    for item in reports_option:
        parts = [part.strip() for part in item.split(",") if part.strip()]
        collected.extend(parts)
    return collected or list(default)


def resolve_courses(
    client: OpenEdxLegacyClient,
    scope: str,
    session_key: Optional[str],
    include_orgs: Sequence[str],
    courses: Sequence[str],
    exclude_courses: Sequence[str],
) -> List[CourseInfo]:
    exclude_set: Set[str] = set(exclude_courses)
    include_orgs_list = list(include_orgs) or None

    if scope == "list":
        if not courses:
            raise click.ClickException("Укажите хотя бы один --course для scope=list")
        resolved = [
            stub_course_info(course) for course in courses if course not in exclude_set
        ]
        return resolved

    if scope == "active":
        # ASSUMPTION: пока критерий активных курсов не определён.
        raise click.ClickException("scope=active пока не реализован (TODO).")

    raw_courses = client.list_courses(include_orgs=include_orgs_list)
    selected: List[CourseInfo] = []
    for course in raw_courses:
        if course.course_id in exclude_set:
            continue
        if scope == "session":
            if not session_key:
                raise click.ClickException("Для scope=session требуется --session.")
            if course.run != session_key:
                continue
        selected.append(course)
    return selected


def stub_course_info(course_id: str) -> CourseInfo:
    org, number, run = split_course_key(course_id)
    return CourseInfo(
        course_id=course_id,
        org=org,
        number=number,
        run=run,
        display_name=None,
        start=None,
        end=None,
    )


def progress_logger(event: ReportProgressEvent) -> None:
    message = f"[{event.course_id}] {event.report_key}: {event.status}"
    if event.message:
        message += f" ({event.message})"
    logger.info(message)


def compose_progress_callbacks(*callbacks):
    def _inner(event: ReportProgressEvent) -> None:
        for callback in callbacks:
            try:
                callback(event)
            except Exception:  # pragma: no cover
                logger.exception("Progress callback failed")

    return _inner


def build_pipeline_options(
    config: AppConfig, overrides: Dict[str, Optional[int | float | bool]]
) -> PipelineOptions:
    reports_cfg = config.reports
    return PipelineOptions(
        concurrency=int(overrides.get("concurrency") or reports_cfg.concurrency),
        task_timeout_seconds=int(
            overrides.get("task_timeout_seconds") or reports_cfg.task_timeout_seconds
        ),
        guess_after_seconds=int(
            overrides.get("guess_after_seconds") or reports_cfg.guess_after_seconds
        ),
        fresh_hours=float(overrides.get("fresh_hours") or reports_cfg.fresh_hours),
        skip_missing_endpoint=bool(
            overrides.get("skip_missing_endpoint", reports_cfg.skip_missing_endpoint)
        ),
        fail_fast=bool(overrides.get("fail_fast", reports_cfg.fail_fast)),
        retention_days=int(
            overrides.get("retention_days") or config.storage.retention_days
        ),
    )


@cli.command()
@common_scope_options
@common_report_options
@click.option("--concurrency", type=int, help="Переопределение concurrency.")
@click.option(
    "--task-timeout",
    "task_timeout_seconds",
    type=int,
    help="Переопределение таймаута задач (сек).",
)
@click.option(
    "--guess-after",
    "guess_after_seconds",
    type=int,
    help="Время до попытки найти готовый файл (сек).",
)
@click.option(
    "--fresh-hours", type=float, help="Макс. возраст файла для эвристики (часы)."
)
@click.option(
    "--retention-days", type=int, help="Сколько дней хранить архивы (0 = не удалять)."
)
@click.option(
    "--fail-fast/--no-fail-fast",
    default=None,
    help="Останавливать ли обработку при первой ошибке.",
)
@click.option(
    "--skip-missing-endpoint/--no-skip-missing-endpoint",
    default=None,
    help="Пропускать отсутствующие endpoint.",
)
@click.option("--tui/--no-tui", default=False, help="Включить TUI мониторинг.")
@click.pass_context
def run(
    ctx: click.Context,
    scope: str,
    session_key: Optional[str],
    courses: Sequence[str],
    include_orgs: Sequence[str],
    exclude_courses: Sequence[str],
    reports_option: Sequence[str],
    concurrency: Optional[int],
    task_timeout_seconds: Optional[int],
    guess_after_seconds: Optional[int],
    fresh_hours: Optional[float],
    retention_days: Optional[int],
    fail_fast: Optional[bool],
    skip_missing_endpoint: Optional[bool],
    tui: bool,
) -> None:
    """Запускает полный цикл: trigger + ожидание + скачивание + обработчики."""
    config = load_app_config(ctx)
    runtime = build_runtime(config)
    try:
        report_keys = parse_reports_option(
            reports_option, config.reports.default_reports
        )
        courses_list = resolve_courses(
            runtime.client, scope, session_key, include_orgs, courses, exclude_courses
        )
        if not courses_list:
            logger.warning("No courses matched selection criteria")
            return

        overrides = {
            "concurrency": concurrency,
            "task_timeout_seconds": task_timeout_seconds,
            "guess_after_seconds": guess_after_seconds,
            "fresh_hours": fresh_hours,
            "retention_days": retention_days,
            "fail_fast": fail_fast
            if fail_fast is not None
            else config.reports.fail_fast,
            "skip_missing_endpoint": skip_missing_endpoint
            if skip_missing_endpoint is not None
            else config.reports.skip_missing_endpoint,
        }
        pipeline_options = build_pipeline_options(config, overrides)

        logger.info(
            "Run pipeline",
            courses=len(courses_list),
            scope=scope,
            reports=report_keys,
            concurrency=pipeline_options.concurrency,
        )

        orchestrator = ReportOrchestrator(
            runtime.client, runtime.storage, runtime.handlers
        )

        progress_callbacks = [progress_logger]
        live = LiveProgress(
            enabled=tui,
            courses=[course.course_id for course in courses_list],
            reports=report_keys,
        )
        if tui:
            progress_callbacks.append(live.callback)
        progress_callback = compose_progress_callbacks(*progress_callbacks)

        with live:
            results = orchestrator.run_reports(
                courses=courses_list,
                report_keys=report_keys,
                options=pipeline_options,
                progress_callback=progress_callback,
            )
        for course_result in results:
            status = "ok" if course_result.succeeded else "with errors"
            logger.info(
                "Course processed",
                course=course_result.course.course_id,
                status=status,
                output=str(course_result.output_dir),
            )
    finally:
        runtime.close()


@cli.command()
@common_scope_options
@common_report_options
@click.pass_context
def trigger(
    ctx: click.Context,
    scope: str,
    session_key: Optional[str],
    courses: Sequence[str],
    include_orgs: Sequence[str],
    exclude_courses: Sequence[str],
    reports_option: Sequence[str],
) -> None:
    """Только постановка задач (trigger)."""
    config = load_app_config(ctx)
    runtime = build_runtime(config)
    try:
        report_keys = parse_reports_option(
            reports_option, config.reports.default_reports
        )
        courses_list = resolve_courses(
            runtime.client, scope, session_key, include_orgs, courses, exclude_courses
        )
        if not courses_list:
            logger.warning("No courses matched selection criteria")
            return

        pipeline_options = build_pipeline_options(config, {})
        orchestrator = ReportOrchestrator(
            runtime.client, runtime.storage, runtime.handlers
        )
        orchestrator.trigger_reports(
            courses=courses_list,
            report_keys=report_keys,
            options=pipeline_options,
            progress_callback=progress_logger,
        )
    finally:
        runtime.close()


@cli.command()
@common_scope_options
@common_report_options
@click.option("--days-ago", type=int, help="Сколько дней назад искать готовые отчёты.")
@click.pass_context
def fetch(
    ctx: click.Context,
    scope: str,
    session_key: Optional[str],
    courses: Sequence[str],
    include_orgs: Sequence[str],
    exclude_courses: Sequence[str],
    reports_option: Sequence[str],
    days_ago: Optional[int],
) -> None:
    """Скачивание уже готовых отчётов без постановки задач."""
    config = load_app_config(ctx)
    runtime = build_runtime(config)
    try:
        report_keys = parse_reports_option(
            reports_option, config.reports.default_reports
        )
        courses_list = resolve_courses(
            runtime.client, scope, session_key, include_orgs, courses, exclude_courses
        )
        if not courses_list:
            logger.warning("No courses matched selection criteria")
            return

        days = days_ago if days_ago is not None else config.reports.days_ago
        orchestrator = ReportOrchestrator(
            runtime.client, runtime.storage, runtime.handlers
        )
        results = orchestrator.fetch_reports(
            courses=courses_list,
            report_keys=report_keys,
            days_ago=days,
            progress_callback=progress_logger,
        )
        for course_result in results:
            logger.info(
                "Fetch completed",
                course=course_result.course.course_id,
                output=str(course_result.output_dir),
            )
    finally:
        runtime.close()


@cli.command()
@common_scope_options
@common_report_options
@click.option("--concurrency", type=int, help="Переопределение concurrency.")
@click.option(
    "--task-timeout",
    "task_timeout_seconds",
    type=int,
    help="Переопределение таймаута задач (сек).",
)
@click.option(
    "--guess-after",
    "guess_after_seconds",
    type=int,
    help="Время до попытки найти готовый файл (сек).",
)
@click.option(
    "--fresh-hours", type=float, help="Максимальный возраст файла для эвристики (часы)."
)
@click.option(
    "--retention-days", type=int, help="Сколько дней хранить архивы (0 = не удалять)."
)
@click.pass_context
def scheduler(
    ctx: click.Context,
    scope: str,
    session_key: Optional[str],
    courses: Sequence[str],
    include_orgs: Sequence[str],
    exclude_courses: Sequence[str],
    reports_option: Sequence[str],
    concurrency: Optional[int],
    task_timeout_seconds: Optional[int],
    guess_after_seconds: Optional[int],
    fresh_hours: Optional[float],
    retention_days: Optional[int],
) -> None:
    """Запускает APScheduler, выполняющий `run` по расписанию."""
    config = load_app_config(ctx)
    extra = {
        "concurrency": concurrency,
        "task_timeout_seconds": task_timeout_seconds,
        "guess_after_seconds": guess_after_seconds,
        "fresh_hours": fresh_hours,
        "retention_days": retention_days,
    }
    report_keys = parse_reports_option(reports_option, config.reports.default_reports)

    def job() -> None:
        runtime = build_runtime(config)
        try:
            courses_list = resolve_courses(
                runtime.client,
                scope,
                session_key,
                include_orgs,
                courses,
                exclude_courses,
            )
            if not courses_list:
                logger.warning("Scheduler job: no courses matched criteria")
                return
            pipeline_options = build_pipeline_options(config, extra)
            orchestrator = ReportOrchestrator(
                runtime.client, runtime.storage, runtime.handlers
            )
            orchestrator.run_reports(
                courses=courses_list,
                report_keys=report_keys,
                options=pipeline_options,
                progress_callback=progress_logger,
            )
        except Exception:  # pragma: no cover - логирование для мониторинга
            logger.exception("Scheduler job failed")
        finally:
            runtime.close()

    run_scheduler(config, job)
