from __future__ import annotations

import datetime as dt
import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Optional, Sequence

from loguru import logger

from tutor_reports.api_client import (
    CourseInfo,
    InstructorTaskInfo,
    OpenEdxLegacyClient,
)
from tutor_reports.reports.base import ReportDefinition, resolve_report_definitions
from tutor_reports.reports.models import (
    CourseRunResult,
    PipelineOptions,
    ReportProgressEvent,
    ReportResult,
)
from tutor_reports.storage import ReportStorage

if TYPE_CHECKING:
    from tutor_reports.handlers import ReportHandler


class ReportOrchestrator:
    """
    Управляет полным жизненным циклом отчётов: постановка, ожидание, скачивание.
    """

    POLL_INTERVAL_SECONDS = 5

    def __init__(
        self,
        client: OpenEdxLegacyClient,
        storage: ReportStorage,
        handlers: Optional[Sequence["ReportHandler"]] = None,
    ) -> None:
        self.client = client
        self.storage = storage
        self.handlers = list(handlers or [])

    def run_reports(
        self,
        courses: Sequence[CourseInfo],
        report_keys: Sequence[str],
        options: PipelineOptions,
        progress_callback: Optional[callable] = None,
    ) -> Sequence[CourseRunResult]:
        definitions = resolve_report_definitions(report_keys)
        timestamp = dt.datetime.utcnow().replace(tzinfo=dt.timezone.utc)
        results: list[CourseRunResult] = []
        errors: list[Exception] = []

        def worker(course: CourseInfo) -> CourseRunResult:
            child = ReportOrchestrator(self.client.clone(), self.storage, self.handlers)
            return child._process_course(course, definitions, timestamp, options, progress_callback)

        with ThreadPoolExecutor(max_workers=max(1, options.concurrency)) as pool:
            future_map: Dict[Future[CourseRunResult], CourseInfo] = {
                pool.submit(worker, course): course for course in courses
            }
            for future in as_completed(future_map):
                course = future_map[future]
                try:
                    results.append(future.result())
                except Exception as exc:  # pragma: no cover - защитная ветка
                    errors.append(exc)
                    logger.exception("Course processing failed", course=course.course_id)
                    if options.fail_fast:
                        logger.error("Fail-fast mode engaged, cancelling remaining tasks.")
                        for pending in future_map:
                            pending.cancel()
                        break

        if options.retention_days > 0:
            self.storage.apply_retention(options.retention_days)
        if errors and options.fail_fast:
            raise errors[0]
        return results

    def trigger_reports(
        self,
        courses: Sequence[CourseInfo],
        report_keys: Sequence[str],
        options: PipelineOptions,
        progress_callback: Optional[callable] = None,
    ) -> None:
        definitions = resolve_report_definitions(report_keys)
        for course in courses:
            self._trigger_only(course, definitions, options, progress_callback)

    def fetch_reports(
        self,
        courses: Sequence[CourseInfo],
        report_keys: Sequence[str],
        days_ago: int,
        progress_callback: Optional[callable] = None,
    ) -> Sequence[CourseRunResult]:
        definitions = resolve_report_definitions(report_keys)
        cutoff = dt.datetime.utcnow().replace(tzinfo=dt.timezone.utc) - dt.timedelta(days=days_ago)
        results: list[CourseRunResult] = []
        for course in courses:
            results.append(self._fetch_only(course, definitions, cutoff, progress_callback))
        return results

    # --- приватные методы ----------------------------------------------------

    def _trigger_only(
        self,
        course: CourseInfo,
        definitions: Sequence[ReportDefinition],
        options: PipelineOptions,
        progress_callback: Optional[callable],
    ) -> None:
        for definition in definitions:
            if definition.requires_additional_info:
                self._notify(progress_callback, course.course_id, definition.key, "SKIPPED", "Requires block_id (TODO).")
                continue
            triggered = self._trigger_report(course, definition)
            status = "TRIGGERED" if triggered else "SKIPPED"
            message = None if triggered else "Endpoint missing or request failed"
            self._notify(progress_callback, course.course_id, definition.key, status, message)

    def _fetch_only(
        self,
        course: CourseInfo,
        definitions: Sequence[ReportDefinition],
        cutoff: dt.datetime,
        progress_callback: Optional[callable],
    ) -> CourseRunResult:
        started = dt.datetime.utcnow().replace(tzinfo=dt.timezone.utc)
        course_dir = self.storage.course_output_dir(course, started)
        results: list[ReportResult] = []
        for definition in definitions:
            result = ReportResult(report_key=definition.key, status="PENDING")
            results.append(result)
            if definition.requires_additional_info:
                result.mark("SKIPPED", "Requires block_id (TODO).")
                self._notify(progress_callback, course.course_id, definition.key, result.status, result.message)
                continue
            download = self.client.latest_download(course.course_id, definition.download_types, cutoff)
            if not download:
                result.mark("MISSING", "Report file not found within requested timeframe.")
                self._notify(progress_callback, course.course_id, definition.key, result.status, result.message)
                continue
            target = self.storage.persist_download(course_dir, definition.key, download.filename)
            self.client.download_file(download, str(target))
            result.mark("SUCCESS", file_path=target)
            self._notify(progress_callback, course.course_id, definition.key, result.status)
        self.storage.write_metadata(course_dir, course, results)
        self._run_handlers(course, course_dir, results)
        completed = dt.datetime.utcnow().replace(tzinfo=dt.timezone.utc)
        return CourseRunResult(
            course=course,
            started_at=started,
            completed_at=completed,
            output_dir=course_dir,
            reports=results,
        )

    def _process_course(
        self,
        course: CourseInfo,
        definitions: Sequence[ReportDefinition],
        timestamp: dt.datetime,
        options: PipelineOptions,
        progress_callback: Optional[callable],
    ) -> CourseRunResult:
        started = dt.datetime.utcnow().replace(tzinfo=dt.timezone.utc)
        course_dir = self.storage.course_output_dir(course, timestamp)
        results: list[ReportResult] = []
        for definition in definitions:
            result = ReportResult(report_key=definition.key, status="PENDING")
            results.append(result)

            if definition.requires_additional_info:
                result.mark("SKIPPED", "Requires block_id (TODO).")
                self._notify(progress_callback, course.course_id, definition.key, result.status, result.message)
                continue

            triggered = self._trigger_report(course, definition)
            if not triggered:
                result.mark("SKIPPED", "Trigger endpoint missing or failed.")
                self._notify(progress_callback, course.course_id, definition.key, result.status, result.message)
                continue

            self._notify(progress_callback, course.course_id, definition.key, "TRIGGERED")
            deadline = time.time() + options.task_timeout_seconds
            guess_at = time.time() + max(0, options.guess_after_seconds)
            seen_task: Optional[InstructorTaskInfo] = None
            success = False

            while time.time() < deadline:
                tasks = self.client.list_instructor_tasks(course.course_id)
                relevant = self._pick_recent_task(tasks, definition)
                if relevant:
                    seen_task = relevant
                    self._notify(progress_callback, course.course_id, definition.key, relevant.state)
                    if relevant.state.upper() == "SUCCESS":
                        success = True
                        break
                    if relevant.state.upper() in {"FAILURE", "REVOKED"}:
                        break
                else:
                    self._notify(progress_callback, course.course_id, definition.key, "WAITING")

                if time.time() >= guess_at:
                    download = self.client.latest_download(
                        course.course_id,
                        definition.download_types,
                        started - dt.timedelta(minutes=5),
                    )
                    if download:
                        target = self.storage.persist_download(course_dir, definition.key, download.filename)
                        self.client.download_file(download, str(target))
                        result.mark("SUCCESS", file_path=target, message="Guessed existing file.")
                        self._notify(progress_callback, course.course_id, definition.key, result.status)
                        success = True
                        break
                time.sleep(self.POLL_INTERVAL_SECONDS)

            if not success:
                download = self.client.latest_download(
                    course.course_id,
                    definition.download_types,
                    started - dt.timedelta(minutes=5),
                )
                if download:
                    target = self.storage.persist_download(course_dir, definition.key, download.filename)
                    self.client.download_file(download, str(target))
                    result.mark("SUCCESS", file_path=target, message="Downloaded latest available file.")
                    self._notify(progress_callback, course.course_id, definition.key, result.status)
                    continue

                state = seen_task.state if seen_task else "UNKNOWN"
                result.mark("FAILED", f"Report task did not finish successfully (state={state}).")
                self._notify(progress_callback, course.course_id, definition.key, result.status, result.message)
                if options.fail_fast:
                    raise RuntimeError(result.message or "Report failed")
                continue

            download = self.client.latest_download(
                course.course_id,
                definition.download_types,
                started - dt.timedelta(minutes=5),
            )
            if not download:
                result.mark("FAILED", "Report file not found after successful task completion.")
                self._notify(progress_callback, course.course_id, definition.key, result.status, result.message)
                if options.fail_fast:
                    raise RuntimeError(result.message or "Report failed")
                continue

            target = self.storage.persist_download(course_dir, definition.key, download.filename)
            self.client.download_file(download, str(target))
            result.mark("SUCCESS", file_path=target)
            self._notify(progress_callback, course.course_id, definition.key, result.status)

        self.storage.write_metadata(course_dir, course, results)
        self._run_handlers(course, course_dir, results)
        completed = dt.datetime.utcnow().replace(tzinfo=dt.timezone.utc)
        return CourseRunResult(
            course=course,
            started_at=started,
            completed_at=completed,
            output_dir=course_dir,
            reports=results,
        )

    def _trigger_report(self, course: CourseInfo, definition: ReportDefinition) -> bool:
        for endpoint in definition.trigger_endpoints:
            try:
                if self.client.trigger_report(course.course_id, endpoint):
                    return True
            except Exception as exc:
                logger.warning(
                    "Trigger attempt failed",
                    course=course.course_id,
                    report=definition.key,
                    endpoint=endpoint,
                    error=str(exc),
                )
        return False

    def _pick_recent_task(
        self,
        tasks: Sequence[InstructorTaskInfo],
        definition: ReportDefinition,
    ) -> Optional[InstructorTaskInfo]:
        relevant = [
            task for task in tasks if task.task_type in definition.task_types
        ]
        relevant.sort(
            key=lambda t: t.created or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
            reverse=True,
        )
        return relevant[0] if relevant else None

    def _notify(
        self,
        callback: Optional[callable],
        course_id: str,
        report_key: str,
        status: str,
        message: Optional[str] = None,
    ) -> None:
        if callback:
            callback(ReportProgressEvent(course_id, report_key, status, message))

    def _run_handlers(
        self,
        course: CourseInfo,
        course_dir: Path,
        results: Sequence[ReportResult],
    ) -> None:
        for handler in self.handlers:
            try:
                handler.handle(course, course_dir, results)
            except Exception:  # pragma: no cover
                logger.exception("Report handler failed", handler=handler.__class__.__name__, course=course.course_id)