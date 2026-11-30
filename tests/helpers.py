"""Small helpers shared by the test modules."""
from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from db import DataError

TODAY = "2026-11-24"


def days_ago(n: int) -> str:
    """ISO date ``n`` days before today (negative ``n`` gives a future date)."""
    return (date.today() - timedelta(days=n)).isoformat()


def raises(fn, *args, contains: str = "", **kwargs) -> None:
    """Call ``fn`` and expect a DataError whose message contains ``contains`` (any case)."""
    with pytest.raises(DataError, match=f"(?i){re.escape(contains)}"):
        fn(*args, **kwargs)
