"""All source transports are fake; the only DB is a temporary SQLite fixture."""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import ModuleType, SimpleNamespace
from uuid import uuid4

import pytest

from scripts.ledger_baseline import inventory
from scripts.source_probe import clean, probe, safe_url


@pytest.fixture
def transport(monkeypatch):
    state = SimpleNamespace(status=200, url="https://example.invalid/jobs/1", error=None,
                            calls=0, rows=[])

    class Session:
        def request(self, method, url, **kwargs):
            state.calls += 1
            assert kwargs["timeout"] == 20
            if state.error:
                raise state.error
            return SimpleNamespace(status_code=state.status, url=state.url)

    class Frame:
        columns = ["description", "date_posted"]

        def to_dict(self, orient):
            return state.rows

    def scrape_jobs(**kwargs):
        assert kwargs["fetch_description"] is True
        try:
            Session().request("GET", state.url)
        except ConnectionError:
            pass  # Reproduce JobSpy returning an empty DataFrame after an error.
        return Frame()

    modules = {
        "requests": {"Session": Session},
        "curl_cffi": {},
        "curl_cffi.requests": {"Session": type("CurlSession", (), {"request": lambda *a, **k: None})},
        "jobspy": {"scrape_jobs": scrape_jobs},
    }
    for name, attributes in modules.items():
        module = ModuleType(name)
        module.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, module)
    return state


def test_swallowed_network_error_is_not_empty(transport):
    transport.error = ConnectionError("fixture transport unavailable")
    result = probe("linkedin", "pc")
    assert result["status"] == "ERROR"
    assert result["rows_returned"] == 0
    assert result["blocked"] is False
    assert result["http"][0]["error"] == "fixture transport unavailable"


@pytest.mark.parametrize(("code", "expected"), [(403, "BLOCKED"), (406, "BLOCKED"), (429, "RATE_LIMITED")])
def test_block_response_is_distinct(transport, code, expected):
    transport.status = code
    result = probe("naukri", "pc")
    assert result["status"] == expected
    assert result["blocked"] is True
    assert result["http"][0]["status"] == code


def test_login_redirect_is_blocked(transport):
    transport.url = "https://example.invalid/authwall"
    assert probe("linkedin", "pc")["blocked"] is True


def test_valid_empty_response_is_empty(transport):
    assert probe("google", "pc")["status"] == "EMPTY"


def test_missing_description_remains_null(transport):
    transport.rows = [{"description": float("nan"), "date_posted": None}]
    result = probe("indeed", "pc")
    assert result["rows"][0]["description"] is None
    assert result["rows"][0]["description_length"] == 0
    json.dumps(result, allow_nan=False)


def test_diagnostic_urls_do_not_include_credentials_or_queries():
    assert safe_url("https://user:password@example.invalid/jobs/1?token=private#private") == "https://example.invalid/jobs/1"
    assert clean("None") is None


@pytest.fixture
def fixture_directory():
    # pytest's mode-0700 temp directories are inaccessible under this Windows
    # runner's ACLs. Use an ordinary unique workspace directory instead.
    root = Path(__file__).resolve().parents[1] / "scratch"
    directory = root / ("baseline-test-" + uuid4().hex)
    directory.mkdir(parents=True)
    try:
        yield directory
    finally:
        fixture = directory / "fixture.sqlite"
        if fixture.exists():
            fixture.unlink()
        directory.rmdir()


def test_inventory_is_read_only_and_reports_bad_data(fixture_directory):
    path = fixture_directory / "fixture.sqlite"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE jobs_ledger(status TEXT,portal TEXT,description TEXT,date_posted TEXT)")
        connection.executemany("INSERT INTO jobs_ledger VALUES(?,?,?,?)", [
            ("READY_TO_APPLY", "LinkedIn", "nan", "Within last 24 hours"),
            ("DISCOVERED", "Naukri", "A" * 220, "2026-10-25"),
        ])
        connection.commit()
    before = path.read_bytes()
    result = inventory(path)
    assert result["integrity_check"] == "ok"
    assert result["ready_missing_or_short_descriptions"] == 1
    assert result["unparseable_iso_dates"] == 1
    assert path.read_bytes() == before
