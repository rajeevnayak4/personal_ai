import json

import pytest
from fastapi.testclient import TestClient

from personal_ai.app import create_app
from personal_ai.config import Config
from tests.fakes import FakeProvider

TOKEN = "test-token-123"


@pytest.fixture()
def config(tmp_path):
    return Config(data_dir=tmp_path / "data", host="127.0.0.1", port=0, api_token=TOKEN,
                  workspace_dir=tmp_path / "workspace")


@pytest.fixture()
def provider():
    return FakeProvider()


def _app(config, provider):
    app = create_app(config, provider=provider, manage_runtime=False)
    app.state.memory_worker.idle_seconds = 0
    return app


@pytest.fixture()
def client(config, provider):
    with TestClient(_app(config, provider)) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        yield c


@pytest.fixture()
def anon_client(config, provider):
    with TestClient(_app(config, provider)) as c:
        yield c


def read_events(response) -> list[dict]:
    """Parse a server-sent-events response body."""
    events = []
    for block in response.text.split("\n\n"):
        if block.startswith("data: "):
            events.append(json.loads(block[6:]))
    return events
