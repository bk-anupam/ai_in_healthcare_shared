import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import reset_db  # noqa: E402
from clinic_inbox.fhir import FhirRecord  # noqa: E402


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "clinic.db"
    reset_db.reset(path)
    return str(path)


@pytest.fixture(scope="session")
def fhir():
    return FhirRecord()


def query(db_path, sql, params=()):
    con = sqlite3.connect(db_path)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()
