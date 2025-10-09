from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urljoin, urlparse

import requests
from loguru import logger
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

JsonDict = Dict[str, Any]


class ApiClientError(RuntimeError):
    """Исключение уровня API клиента."""


def parse_datetime(value: Optional[str]) -> Optional[dt.datetime]:
    """Парсит ISO8601 строку в datetime с UTC."""
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def split_course_key(course_key: str) -> Tuple[str, str, str]:
    """Разбивает course_id на org, number, run."""
    try:
        _, rest = course_key.split(":", 1)
        parts = rest.split("+")
        org = parts[0] if len(parts) > 0 else "_"
        number = parts[1] if len(parts) > 1 else "_"
        run = parts[2] if len(parts) > 2 else "_"
        return org, number, run
    except ValueError:
        return "_", "_", "_"


@dataclass(frozen=True)
class CourseInfo:
    """Информация о курсе."""

    course_id: str
    org: str
    number: str
    run: str
    display_name: Optional[str] = None
    start: Optional[dt.datetime] = None
    end: Optional[dt.datetime] = None

    @classmethod
    def from_api(cls, payload: JsonDict) -> "CourseInfo":
        course_id = payload.get("id") or payload.get("key")
        if not course_id:
            raise ValueError("Course payload missing identifier")
        org, number, run = split_course_key(course_id)
        return cls(
            course_id=course_id,
            org=org,
            number=number,
            run=run,
            display_name=payload.get("name") or payload.get("display_name"),
            start=parse_datetime(payload.get("start")),
            end=parse_datetime(payload.get("end")),
        )


@dataclass(frozen=True)
class InstructorTaskInfo:
    """Сведения о задаче генерации отчёта."""

    task_type: str
    state: str
    created: Optional[dt.datetime] = None
    updated: Optional[dt.datetime] = None
    task_id: Optional[str] = None
    message: Optional[str] = None


@dataclass(frozen=True)
class ReportDownloadInfo:
    """Информация о файле отчёта, доступного для скачивания."""

    download_url: str
    filename: str
    created_at: Optional[dt.datetime]
    report_type: str


def _pick_cookie(
    jar: requests.cookies.RequestsCookieJar, name: str, base: str
) -> Optional[str]:
    hostname = urlparse(base).hostname
    if hostname is None:
        return None
    best_match: Optional[requests.cookies.Cookie] = None
    for cookie in jar:
        if cookie.name != name:
            continue
        if cookie.domain and (
            hostname == cookie.domain or hostname.endswith(cookie.domain.lstrip("."))
        ):
            if best_match is None:
                best_match = cookie
            else:
                current_path = cookie.path or "/"
                best_path = best_match.path or "/"
                if best_path != "/" and current_path == "/":
                    continue
                if (cookie.expires or 0) > (best_match.expires or 0):
                    best_match = cookie
    return best_match.value if best_match else None


class HttpClient:
    """Обёртка над requests.Session с логированием и retry."""

    def __init__(
        self, base_url: str, session: Optional[requests.Session] = None
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", "tutor-reports/0.1")
        self._logger = logger.bind(component="http", base_url=self.base_url)

    @retry(
        retry=retry_if_exception_type(requests.RequestException),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    def request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Any] = None,
        json: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: int = 60,
        stream: bool = False,
        allow_redirects: bool = True,
        absolute: bool = False,
    ) -> requests.Response:
        """Выполняет HTTP-запрос с автоматическими retry."""
        full_url = url if absolute else urljoin(self.base_url + "/", url.lstrip("/"))
        hdrs = dict(headers or {})
        self._logger.debug(
            "HTTP request",
            method=method,
            url=full_url,
            params=params,
            has_data=data is not None,
            has_json=json is not None,
        )
        response = self.session.request(
            method=method.upper(),
            url=full_url,
            params=params,
            data=data,
            json=json,
            headers=hdrs,
            timeout=timeout,
            stream=stream,
            allow_redirects=allow_redirects,
        )
        self._logger.debug("HTTP response", url=full_url, status=response.status_code)
        return response

    def clone(self) -> "HttpClient":
        """Создаёт копию клиента, делясь cookies и заголовками."""
        new_session = requests.Session()
        new_session.headers.update(self.session.headers)
        new_session.cookies.update(self.session.cookies.get_dict())
        return HttpClient(self.base_url, session=new_session)

    def get_csrf_token(self) -> Optional[str]:
        """Возвращает csrftoken из cookie."""
        return _pick_cookie(self.session.cookies, "csrftoken", self.base_url)

    def ensure_csrf_token(self) -> str:
        """Гарантирует наличие csrftoken, выполняя GET /login при необходимости."""
        token = self.get_csrf_token()
        if token:
            return token
        response = self.request("GET", "/login", timeout=30)
        response.raise_for_status()
        token = self.get_csrf_token()
        if not token:
            raise ApiClientError("CSRF token not found after /login")
        return token


class OpenEdxLegacyClient:
    """Клиент взаимодействия с Instructor API (legacy)."""

    def __init__(self, http: HttpClient) -> None:
        self.http = http
        self._logger = logger.bind(component="legacy-client")

    @classmethod
    def create(cls, base_url: str) -> "OpenEdxLegacyClient":
        """Создаёт клиент на основе базового URL."""
        return cls(HttpClient(base_url))

    def clone(self) -> "OpenEdxLegacyClient":
        """Клон с копией сессии (для потоков)."""
        return OpenEdxLegacyClient(self.http.clone())

    def login(self, email: str, password: str) -> None:
        """
        Выполняет вход в LMS.

        # ASSUMPTION: основной путь /user_api/v1/account/login_session/,
        # fallback — /login_ajax (как в исходных скриптах).
        """
        token = self.http.ensure_csrf_token()
        headers = {
            "Origin": self.http.base_url,
            "Referer": f"{self.http.base_url}/login",
            "X-CSRFToken": token,
            "Accept": "application/json",
        }
        response = self.http.request(
            "POST",
            "/user_api/v1/account/login_session/",
            json={"email": email, "password": password},
            headers=headers,
            timeout=30,
        )
        if response.status_code == 200:
            self._logger.info(
                "Login successful via /user_api/v1/account/login_session/"
            )
            return
        self._logger.warning(
            "Primary login endpoint failed",
            status=response.status_code,
            body=response.text[:200],
        )

        token = self.http.ensure_csrf_token()
        headers["X-CSRFToken"] = token
        response = self.http.request(
            "POST",
            "/login_ajax",
            data={"email": email, "password": password, "remember": True},
            headers=headers,
            timeout=30,
        )
        if response.status_code != 200:
            self._logger.error(
                "Fallback login failed",
                status=response.status_code,
                body=response.text[:200],
            )
            response.raise_for_status()
        self._logger.info("Login successful via /login_ajax")

    # -- Курсы -----------------------------------------------------------------

    def list_courses(
        self, include_orgs: Optional[Sequence[str]] = None
    ) -> List[CourseInfo]:
        """Возвращает список курсов с пагинацией."""
        page = 1
        page_size = 100
        courses: List[CourseInfo] = []
        include_orgs_set = set(include_orgs or [])
        while True:
            response = self.http.request(
                "GET",
                "/api/courses/v1/courses/",
                params={"page": page, "page_size": page_size},
                timeout=60,
            )
            response.raise_for_status()
            payload = response.json()
            results = payload.get("results", [])
            for item in results:
                try:
                    info = CourseInfo.from_api(item)
                except ValueError:
                    continue
                if include_orgs_set and info.org not in include_orgs_set:
                    continue
                courses.append(info)
            if not payload.get("next"):
                break
            page += 1
        self._logger.debug("Courses fetched", count=len(courses))
        return courses

    # -- Instructor tasks ------------------------------------------------------

    def trigger_report(self, course_id: str, endpoint: str) -> bool:
        """Триггерит отчёт; возвращает False при 404."""
        path = f"/courses/{course_id}/instructor/api/{endpoint}"
        referer = (
            f"{self.http.base_url}/courses/{course_id}/instructor#view-data_download"
        )
        headers = {
            "X-CSRFToken": self.http.ensure_csrf_token(),
            "Referer": referer,
            "Origin": self.http.base_url,
        }
        response = self.http.request("POST", path, headers=headers, timeout=120)
        if response.status_code == 404:
            self._logger.warning(
                "Trigger endpoint not found", course_id=course_id, endpoint=endpoint
            )
            return False
        response.raise_for_status()
        self._logger.info(
            "Report trigger requested", course_id=course_id, endpoint=endpoint
        )
        return True

    def list_instructor_tasks(self, course_id: str) -> List[InstructorTaskInfo]:
        """Получает список задач генерации отчётов."""
        path = f"/courses/{course_id}/instructor/api/list_instructor_tasks"
        headers = {
            "X-CSRFToken": self.http.ensure_csrf_token(),
            "Referer": f"{self.http.base_url}/courses/{course_id}/instructor",
            "Origin": self.http.base_url,
        }
        response = self.http.request("POST", path, headers=headers, timeout=60)
        if response.status_code == 405:
            response = self.http.request("GET", path, timeout=60)
        response.raise_for_status()
        payload = response.json()
        tasks_raw: Iterable[JsonDict]
        if isinstance(payload, dict):
            tasks_raw = payload.get("tasks", [])
        else:
            tasks_raw = payload  # type: ignore[assignment]
        tasks: List[InstructorTaskInfo] = []
        for item in tasks_raw:
            task = InstructorTaskInfo(
                task_type=item.get("task_type", ""),
                state=item.get("state", ""),
                created=parse_datetime(
                    item.get("created") or item.get("created_datetime")
                ),
                updated=parse_datetime(
                    item.get("updated") or item.get("updated_datetime")
                ),
                task_id=item.get("task_id") or item.get("id"),
                message=item.get("task_message") or item.get("message"),
            )
            tasks.append(task)
        return tasks

    def list_report_downloads(
        self, course_id: str, report_type: str
    ) -> List[ReportDownloadInfo]:
        """Возвращает список файлов отчётов для скачивания."""
        path = f"/courses/{course_id}/instructor/api/list_report_downloads"
        headers = {
            "X-CSRFToken": self.http.ensure_csrf_token(),
            "Referer": f"{self.http.base_url}/courses/{course_id}/instructor#view-data_download",
            "Origin": self.http.base_url,
        }
        response = self.http.request(
            "POST",
            path,
            data={"report_type": report_type},
            headers=headers,
            timeout=60,
        )
        if response.status_code in (403, 405):
            response = self.http.request(
                "GET",
                path,
                params={"report_type": report_type},
                timeout=60,
            )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        payload = response.json()
        downloads_raw: Iterable[JsonDict]
        if isinstance(payload, dict):
            downloads_raw = payload.get("downloads", [])
        else:
            downloads_raw = payload  # type: ignore[assignment]
        downloads: List[ReportDownloadInfo] = []
        for item in downloads_raw:
            url = item.get("download_url") or item.get("url") or item.get("link")
            if not url:
                continue
            filename = item.get("filename") or item.get("name") or "report.csv"
            downloads.append(
                ReportDownloadInfo(
                    download_url=self.absolute_url(url),
                    filename=filename,
                    created_at=parse_datetime(item.get("created")),
                    report_type=report_type,
                )
            )
        return downloads

    def absolute_url(self, href: str) -> str:
        """Преобразует относительную ссылку в абсолютную."""
        if href.startswith("http://") or href.startswith("https://"):
            return href
        return urljoin(self.http.base_url + "/", href.lstrip("/"))

    def download_file(
        self, download: ReportDownloadInfo, target: PathWriteable
    ) -> PathWriteable:
        """
        Скачивает отчёт и пишет в target (файл/поток).

        PathWriteable — протокол (определён ниже).
        """
        response = self.http.request(
            "GET", download.download_url, timeout=300, stream=True, absolute=True
        )
        response.raise_for_status()
        with open(target, "wb") as file:
            for chunk in response.iter_content(chunk_size=1 << 16):
                if chunk:
                    file.write(chunk)
        self._logger.info(
            "Report downloaded", filename=download.filename, target=str(target)
        )
        return target

    def latest_download(
        self,
        course_id: str,
        report_types: Sequence[str],
        started_after: Optional[dt.datetime],
    ) -> Optional[ReportDownloadInfo]:
        """Находит наиболее свежий файл среди указанных типов."""
        freshest: Optional[ReportDownloadInfo] = None
        for report_type in report_types:
            downloads = self.list_report_downloads(course_id, report_type)
            for download in downloads:
                if started_after and download.created_at:
                    if download.created_at < started_after:
                        continue
                if freshest is None:
                    freshest = download
                    continue
                if download.created_at and freshest.created_at:
                    if download.created_at > freshest.created_at:
                        freshest = download
        return freshest


PathWriteable = str  # `pathlib.Path | str`, но для упрощения типизации используем str — Path тоже str совместим.
