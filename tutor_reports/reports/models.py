from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

from tutor_reports.api_client import CourseInfo


@dataclass(frozen=True)
class PipelineOptions:
    """
    Параметры запуска конвейера генерации отчётов.
    """
    concurrency: int
    task_timeout_seconds: int
    guess_after_seconds: int
    fresh_hours: float
    skip_missing_endpoint: bool
    fail_fast: bool
    retention_days: int


@dataclass(frozen=True)
class ReportProgressEvent:
    """
    Событие, информирующее об этапе выполнения отчёта.
    """
    course_id: str
    report_key: str
    status: str
    message: Optional[str] = None


@dataclass
class ReportResult:
    """
    Результат обработки одного отчёта.
    """
    report_key: str
    status: str
    message: Optional[str] = None
    file_path: Optional[Path] = None
    started_at: dt.datetime = field(
        default_factory=lambda: dt.datetime.utcnow().replace(tzinfo=dt.timezone.utc)
    )
    completed_at: Optional[dt.datetime] = None

    def mark(
        self,
        status: str,
        message: Optional[str] = None,
        file_path: Optional[Path] = None,
    ) -> None:
        self.status = status
        self.message = message
        if file_path is not None:
            self.file_path = file_path
        self.completed_at = dt.datetime.utcnow().replace(tzinfo=dt.timezone.utc)


@dataclass
class CourseRunResult:
    """
    Итоговые сведения по курсу за один запуск конвейера.
    """
    course: CourseInfo
    started_at: dt.datetime
    completed_at: dt.datetime
    output_dir: Path
    reports: Sequence[ReportResult]

    @property
    def succeeded(self) -> bool:
        return all(report.status == "SUCCESS" for report in self.reports)