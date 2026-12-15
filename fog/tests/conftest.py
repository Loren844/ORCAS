"""Fixtures communes aux tests."""

import pytest

from orca_fog.messages import ReportValidator
from orca_fog.settings import Settings
from support import SCHEMA, TANKS


@pytest.fixture
def validator() -> ReportValidator:
    return ReportValidator.from_file(SCHEMA)


@pytest.fixture
def settings() -> Settings:
    return Settings(tanks_file=TANKS, report_schema_file=SCHEMA)
