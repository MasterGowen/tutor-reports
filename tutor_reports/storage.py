from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Sequence

from loguru import logger

from tutor_reports.api_client import CourseInfo
from tutor_reports.reports.models import ReportResult


class ReportStorage:
    """
    Слой работы с файловой системой:
    создаёт директории, сохраняет файлы, архивы, метаданные и ротацию.
    """

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir

    def course_output_dir(self, course: CourseInfo, timestamp: object) -> Path:
        org, number, run = course.org, course.number, course.run
        ts = self._format_timestamp(timestamp)
        target = self.base_dir / org / number / run / ts
        target.mkdir(parents=True, exist_ok=True)
        return target

    def persist_download(self, course_dir: Path, report_key: str, filename: str) -> Path:
        safe_key = report_key.replace("/", "_")
        target_dir = course_dir / safe_key
        target_dir.mkdir(parents=True, exist_ok=True)
        return target_dir / filename

    def write_metadata(
        self,
        course_dir: Path,
        course: CourseInfo,
        report_results: Sequence[ReportResult],
    ) -> Path:
        payload = {
            "course_id": course.course_id,
            "org": course.org,
            "number": course.number,
            "run": course.run,
            "display_name": course.display_name,
            "reports": [
                {
                    "report_key": result.report_key,
                    "status": result.status,
                    "message": result.message,
                    "file": str(result.file_path) if result.file_path else None,
                    "started_at": result.started_at.isoformat(),
                    "completed_at": result.completed_at.isoformat() if result.completed_at else None,
                }
                for result in report_results
            ],
        }
        metadata_path = course_dir / "metadata.json"
        metadata_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
        return metadata_path

    def create_zip(self, course_dir: Path) -> Path:
        archive_base = str(course_dir)
        shutil.make_archive(archive_base, "zip", root_dir=course_dir)
        archive_path = Path(f"{archive_base}.zip")
        return archive_path

    def apply_retention(self, retention_days: int) -> None:
        if retention_days <= 0:
            return
        cutoff = self._now().timestamp() - retention_days * 24 * 3600
        for path in self.base_dir.glob("*/*/*/*"):
            if not path.is_dir():
                continue
            timestamp = path.name
            parsed = self._parse_timestamp(timestamp)
            if parsed is None:
                continue
            if parsed.timestamp() < cutoff:
                shutil.rmtree(path, ignore_errors=True)
                zip_path = path.with_suffix(".zip")
                if zip_path.exists():
                    zip_path.unlink()
                logger.info("Removed outdated report directory", path=str(path), retention_days=retention_days)

    @staticmethod
    def _format_timestamp(timestamp: object) -> str:
        if hasattr(timestamp, "strftime"):
            return timestamp.strftime("%Y%m%dT%H%M%SZ")
        return str(timestamp)

    @staticmethod
    def _parse_timestamp(value: str):
        from datetime import datetime, timezone

        try:
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    @staticmethod
    def _now():
        from datetime import datetime, timezone
        return datetime.utcnow().replace(tzinfo=timezone.utc)