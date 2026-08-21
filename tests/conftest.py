"""Testler gerçek kasaya dokunmasın diye her oturum için geçici bir veritabanı kullanılır."""

import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session", autouse=True)
def temporary_vault():
    from masking import store

    with tempfile.TemporaryDirectory() as tmp:
        store.DB_PATH = Path(tmp) / "test-lookup.db"
        store.init_db()
        yield


@pytest.fixture(autouse=True)
def clean_vault():
    from masking import store

    store.clear_all()
    yield
    store.clear_all()
