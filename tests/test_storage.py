from __future__ import annotations

import json
from pathlib import Path

from tutor_reports.api_client import CourseInfo
from tutor_reports.reports.orchestration import ReportResult
from tutor_reports.storage import ReportStorage


def test_storage_writes_metadata(tmp_path: Path) -> None:
    storage = ReportStorage(tmp_path)
    course = CourseInfo(
        course_id="course-v1:ORG+NUM+RUN",
        org="ORG",
        number="NUM",
        run="RUN",
        display_name="Course",
    )
    result = ReportResult(report_key="grade_report", status="SUCCESS")
    result.file_path = tmp_path / "dummy.csv"
    metadata_path = storage.write_metadata(tmp_path, course, [result])
    data = json.loads(metadata_path.read_text())
    assert data["course_id"] == course.course_id
    assert data["reports"][0]["status"] == "SUCCESS"


def test_storage_create_zip(tmp_path: Path) -> None:
    storage = ReportStorage(tmp_path)
    folder = tmp_path / "course"
    folder.mkdir()
    (folder / "file.txt").write_text("content")
    archive_path = storage.create_zip(folder)
    assert archive_path.exists()
