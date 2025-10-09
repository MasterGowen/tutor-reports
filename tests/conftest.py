from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def restore_environ():
    """Очищает переменные окружения между тестами."""
    original = os.environ.copy()
    yield
    to_remove = [key for key in os.environ if key not in original]
    for key in to_remove:
        os.environ.pop(key, None)
    for key, value in original.items():
        os.environ[key] = value
