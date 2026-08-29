"""Test fixtures.

No test hits the network or spends tokens: provider calls are replaced with
recorded responses from `fixtures/responses/`. Each test gets its own SQLite file
so nothing leaks between them.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "responses"


@pytest.fixture
def structured_response() -> dict[str, Any]:
    """A real response from the structured pass, recorded from the live API."""
    loaded: dict[str, Any] = json.loads((FIXTURES / "structured_pass.json").read_text())
    return loaded


@pytest.fixture(autouse=True)
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Point config at a temp database and a fake key, per test."""
    from api.app.config import get_settings

    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "huddle.db"))
    monkeypatch.setenv("AUDIO_DIR", str(tmp_path / "audio"))
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


class StubRunner:
    """Stands in for the job runner in route tests.

    Routes only ever call notify(); the runner itself is tested directly in
    test_jobs.py rather than through HTTP.
    """

    def __init__(self) -> None:
        self.notified = 0

    def notify(self) -> None:
        self.notified += 1


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """The app with its database created, but no live job runner."""
    from api.app import db
    from api.app.main import create_app

    await db.init_db()
    app = create_app()
    app.state.jobs = StubRunner()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
