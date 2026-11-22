import os
import tempfile
from pathlib import Path

import pytest

# Never touch the real var/ database from tests.
os.environ["RECORDS_AGENT_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")


def pytest_addoption(parser):
    parser.addoption("--live", action="store_true", help="run tests that call the LLM API")


def pytest_configure(config):
    config.addinivalue_line("markers", "live: calls the LLM API (run with --live)")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--live"):
        return
    skip = pytest.mark.skip(reason="needs --live (calls the LLM API)")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def fresh_ledger(tmp_path):
    """A clean ledger for one test."""
    from records_agent import db

    previous = db._ledger
    db._ledger = db.Ledger(tmp_path / "ledger.db")
    yield db._ledger
    db._ledger = previous
