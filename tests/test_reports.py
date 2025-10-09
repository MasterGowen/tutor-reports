from __future__ import annotations

import pytest

from tutor_reports.reports.base import REPORT_DEFINITIONS, resolve_report_definitions


def test_resolve_all_returns_all_definitions():
    defs = resolve_report_definitions(["all"])
    assert len(defs) == len(REPORT_DEFINITIONS)


def test_resolve_specific_keys():
    defs = resolve_report_definitions(["grade_report"])
    assert len(defs) == 1
    assert defs[0].key == "grade_report"


def test_resolve_unknown_key():
    with pytest.raises(KeyError):
        resolve_report_definitions(["unknown_report"])
