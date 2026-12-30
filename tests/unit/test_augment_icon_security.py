from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lol_agent.app import api as api_module
from lol_agent.app.api import create_app
from lol_agent.core.config import Settings


@pytest.fixture(autouse=True)
def clear_icon_cache(monkeypatch):
    monkeypatch.setattr(api_module, "_AUGMENT_ICON_CACHE", api_module.OrderedDict())


def _make_app(tmp_path, monkeypatch, *, http_status=200):
    calls = []

    class FakeHttp:
        def get(self, path):
            calls.append(path)
            return SimpleNamespace(status_code=http_status, content=b"png-bytes" if http_status == 200 else b"")

    @contextmanager
    def fake_connect(lockfile=None):
        yield SimpleNamespace(http=FakeHttp())

    monkeypatch.setattr(api_module, "connect", fake_connect)
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path),
        "LOL_API_TOKENS": '{"u1":"token-one","u2":"token-two"}',
    })
    app = create_app(settings)
    app.state.service = SimpleNamespace(settings=settings)
    return app, calls


def test_icon_requires_bearer_and_does_not_touch_lcu_when_unauthorized(tmp_path, monkeypatch):
    app, lcu_calls = _make_app(tmp_path, monkeypatch)
    client = TestClient(app)
    params = {"path": "/lol-game-data/assets/ASSETS/icon.png"}

    assert client.get("/client/augments/icon", params=params).status_code == 401
    assert client.get(
        "/client/augments/icon", params=params, headers={"Authorization": "Bearer wrong"}
    ).status_code == 401
    assert lcu_calls == []


def test_icon_bearer_success_cache_and_whitelist(tmp_path, monkeypatch):
    app, lcu_calls = _make_app(tmp_path, monkeypatch)
    client = TestClient(app)
    headers = {"Authorization": "Bearer token-one"}

    assert client.get(
        "/client/augments/icon", params={"path": "/lol-game-data/assets/../x.png"}, headers=headers
    ).status_code == 400
    ok = client.get(
        "/client/augments/icon", params={"path": "/lol-game-data/assets/ASSETS/a.png"}, headers=headers
    )
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/png"
    assert "private" in ok.headers["cache-control"]
    again = client.get(
        "/client/augments/icon", params={"path": "/lol-game-data/assets/ASSETS/a.png"}, headers=headers
    )
    assert again.status_code == 200 and again.content == b"png-bytes"
    assert lcu_calls == ["/lol-game-data/assets/ASSETS/a.png"]


def test_icon_rate_limit_enforced_on_cached_and_uncached_requests(tmp_path, monkeypatch):
    app, _ = _make_app(tmp_path, monkeypatch)
    client = TestClient(app)
    params = {"path": "/lol-game-data/assets/ASSETS/cached.png"}
    h1 = {"Authorization": "Bearer token-one"}
    h2 = {"Authorization": "Bearer token-two"}

    for index in range(30):
        response = client.get("/client/augments/icon", params=params, headers=h1)
        assert response.status_code == 200, (index, response.text)
    limited = client.get("/client/augments/icon", params=params, headers=h1)
    assert limited.status_code == 429

    # 不同用户桶隔离；未带令牌仍优先走 401 鉴权失败。
    assert client.get("/client/augments/icon", params=params, headers=h2).status_code == 200
    assert client.get("/client/augments/icon", params=params).status_code == 401
