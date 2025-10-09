from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Sequence

# ASSUMPTION: конфигурация отчётов совпадает с legacy Instructor API (без NAU custom).


@dataclass(frozen=True)
class ReportDefinition:
    """Описание одного типа отчёта."""

    key: str
    trigger_endpoints: Sequence[str]
    task_types: Sequence[str]
    download_types: Sequence[str]
    requires_additional_info: bool = False


REPORT_DEFINITIONS: Dict[str, ReportDefinition] = {
    "get_students_profile": ReportDefinition(
        key="get_students_profile",
        trigger_endpoints=("get_students_features/csv", "get_students_profile"),
        task_types=(
            "get_students_features",
            "get_students_profile",
            "student_profile_info",
            "get_students_features/csv",
        ),
        download_types=(
            "student_profile_info",
            "students_features",
            "students_features_csv",
        ),
    ),
    "get_students_who_may_enroll": ReportDefinition(
        key="get_students_who_may_enroll",
        trigger_endpoints=("get_students_who_may_enroll",),
        task_types=("get_students_who_may_enroll", "may_enroll_info"),
        download_types=("may_enroll_info",),
    ),
    "get_student_anonymized_ids": ReportDefinition(
        key="get_student_anonymized_ids",
        trigger_endpoints=("get_anon_ids", "get_student_anonymized_ids"),
        task_types=(
            "get_anon_ids",
            "get_student_anonymized_ids",
            "anonymized_ids",
            "anonimized_ids",
            "anon_ids",
        ),
        download_types=("anonymized_ids", "anonimized_ids", "anon_ids"),
    ),
    "grade_report": ReportDefinition(
        key="grade_report",
        trigger_endpoints=("calculate_grades_csv",),
        task_types=("calculate_grades_csv", "graded", "grade_report"),
        download_types=("grade_report",),
    ),
    "problem_grade_report": ReportDefinition(
        key="problem_grade_report",
        trigger_endpoints=("problem_grade_report", "generate_problem_grade_report"),
        task_types=("problem_grade_report", "problem_grade"),
        download_types=("problem_grade_report",),
    ),
    "ora_data_report": ReportDefinition(
        key="ora_data_report",
        trigger_endpoints=("generate_ora2_data_report", "generate_ora_data_report"),
        task_types=("ora2_data", "ora_data_report"),
        download_types=("ORA_data", "ora2_data"),
    ),
    "ora_summary_report": ReportDefinition(
        key="ora_summary_report",
        trigger_endpoints=(
            "generate_ora2_summary_report",
            "generate_ora2_status_report",
        ),
        task_types=("ora2_summary", "ora2_status", "ora_summary_report"),
        download_types=("ORA_summary", "ora2_summary", "ORA_status", "ora2_status"),
    ),
    "get_problem_responses": ReportDefinition(
        key="get_problem_responses",
        trigger_endpoints=("get_problem_responses", "calculate_problem_responses_csv"),
        task_types=(
            "get_problem_responses",
            "calculate_problem_responses_csv",
            "problem_responses",
            "student_state_from",
        ),
        download_types=("student_state_from", "student_state_from_block"),
        requires_additional_info=True,  # TODO: реализовать выбор block_id.
    ),
    "proctored_exam_results": ReportDefinition(
        key="proctored_exam_results",
        trigger_endpoints=("generate_proctored_exam_results",),
        task_types=("proctored_exam_results",),
        download_types=("proctored_exam_results",),
    ),
    "onboarding_exam_results": ReportDefinition(
        key="onboarding_exam_results",
        trigger_endpoints=("generate_onboarding_exam_results",),
        task_types=("onboarding_exam_results",),
        download_types=("onboarding_exam_results",),
    ),
}

DEFAULT_REPORT_KEYS: List[str] = list(REPORT_DEFINITIONS.keys())


def resolve_report_definitions(keys: Sequence[str]) -> List[ReportDefinition]:
    """Возвращает список определений по ключам."""
    if not keys or (len(keys) == 1 and keys[0] == "all"):
        return [REPORT_DEFINITIONS[key] for key in DEFAULT_REPORT_KEYS]
    definitions: List[ReportDefinition] = []
    for key in keys:
        if key not in REPORT_DEFINITIONS:
            raise KeyError(f"Unknown report key: {key}")
        definitions.append(REPORT_DEFINITIONS[key])
    return definitions


def available_reports() -> Iterable[str]:
    """Возвращает доступные ключи отчётов."""
    return REPORT_DEFINITIONS.keys()
