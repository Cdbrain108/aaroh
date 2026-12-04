"""Keep every regression test off the user's ledger and use normal Windows ACLs."""
import os
from pathlib import Path
from uuid import uuid4

import pytest

TEST_ROOT = Path(__file__).resolve().parents[1] / 'scratch' / ('tests-' + uuid4().hex[:10])
TEST_ROOT.mkdir(parents=True)
os.environ['AUTOAPPLY_DB_PATH'] = str(TEST_ROOT / 'jobs.sqlite')
os.environ['DISABLE_SCHEDULER'] = 'true'
os.environ['DRY_RUN'] = 'true'


def pytest_sessionstart(session):
    from db.database import init_db
    init_db()


@pytest.fixture
def tmp_path():
    # pytest's mode=0700 directory creation fails under the managed Windows ACL.
    path = TEST_ROOT / uuid4().hex
    path.mkdir()
    return path


@pytest.fixture(autouse=True)
def offline_url_checks(monkeypatch):
    async def no_dns(url):
        return None
    monkeypatch.setattr('modules.url_validator.resolve_public_host', no_dns)
    # General regression tests do not run the live recheck transport. Dedicated
    # continuity tests below replace this fake and exercise persistence explicitly.
    from unittest.mock import AsyncMock
    monkeypatch.setattr('modules.url_validator.recheck_due_jobs', AsyncMock(return_value={'total_checked': 0}))
