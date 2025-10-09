from __future__ import annotations

import threading
from contextlib import AbstractContextManager
from typing import Dict, Iterable, Sequence

from loguru import logger
from rich.console import Console, RenderableType
from rich.live import Live
from rich.table import Table

from tutor_reports.reports.orchestration import ReportProgressEvent

console = Console()


class LiveProgress(AbstractContextManager["LiveProgress"]):
    """
    Простое TUI-окно на базе rich.Live для отображения статуса отчётов.
    """

    def __init__(
        self, enabled: bool, courses: Sequence[str], reports: Sequence[str]
    ) -> None:
        self._enabled = enabled
        self._reports = list(reports)
        self._state: Dict[str, Dict[str, str]] = {
            course: {report: "PENDING" for report in self._reports}
            for course in courses
        }
        self._messages: Dict[str, Dict[str, str]] = {
            course: {report: "" for report in self._reports} for course in courses
        }
        self._lock = threading.Lock()
        self._live: Live | None = None

    def __enter__(self) -> "LiveProgress":
        if self._enabled:
            self._live = Live(self._render(), console=console, refresh_per_second=4)
            self._live.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._enabled and self._live:
            self._live.__exit__(exc_type, exc, tb)

    def callback(self, event: ReportProgressEvent) -> None:
        if not self._enabled:
            return
        with self._lock:
            report_state = self._state.setdefault(event.course_id, {})
            report_messages = self._messages.setdefault(event.course_id, {})
            report_state[event.report_key] = event.status
            if event.message:
                report_messages[event.report_key] = event.message
            if self._live:
                self._live.update(self._render())

    def _render(self) -> RenderableType:
        table = Table(title="Прогресс генерации отчётов", expand=True)
        table.add_column("Course ID", style="cyan", no_wrap=True)
        for report in self._reports:
            table.add_column(report, style="magenta")

        for course, statuses in self._state.items():
            row = [course]
            for report in self._reports:
                status = statuses.get(report, "PENDING")
                message = self._messages.get(course, {}).get(report, "")
                formatted = status if not message else f"{status}\n{message}"
                row.append(formatted)
            table.add_row(*row)
        return table
