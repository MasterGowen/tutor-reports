from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Sequence

from loguru import logger

from tutor_reports.api_client import CourseInfo
from tutor_reports.reports.models import ReportResult
from tutor_reports.storage import ReportStorage

__all__ = [
    "ReportHandler",
    "ZipArchiveHandler",
    "SummaryMetadataHandler",
]


class ReportHandler(ABC):
    """
    Базовый интерфейс постобработчиков отчётов.

    Каждый обработчик вызывается после того, как все файлы отчётов курса
    были сохранены в файловой системе.
    """

    @abstractmethod
    def handle(
        self,
        course: CourseInfo,
        output_dir: Path,
        results: Sequence[ReportResult],
    ) -> None:
        """Выполняет обработку вместе с метаданными."""


class ZipArchiveHandler(ReportHandler):
    """
    Создаёт ZIP-архив по содержимому каталога курса.
    """

    def __init__(self, storage: ReportStorage, create_when_empty: bool = False) -> None:
        self._storage = storage
        self._create_when_empty = create_when_empty

    def handle(
        self,
        course: CourseInfo,
        output_dir: Path,
        results: Sequence[ReportResult],
    ) -> None:
        if not any(result.file_path for result in results) and not self._create_when_empty:
            logger.debug("ZIP handler skipped (no files)", course=course.course_id)
            return
        archive_path = self._storage.create_zip(output_dir)
        logger.info("ZIP archive created", course=course.course_id, archive=str(archive_path))


class SummaryMetadataHandler(ReportHandler):
    """
    Пример расширяемости: сохраняет summary.json с итогами по отчётам.
    """

    def handle(
        self,
        course: CourseInfo,
        output_dir: Path,
        results: Sequence[ReportResult],
    ) -> None:
        summary = {
            "course_id": course.course_id,
            "reports": [
                {
                    "key": result.report_key,
                    "status": result.status,
                    "file": str(result.file_path) if result.file_path else None,
                    "message": result.message,
                }
                for result in results
            ],
        }
        summary_path = output_dir / "summary.json"
        summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False))
        logger.debug("Summary metadata written", course=course.course_id, path=str(summary_path))