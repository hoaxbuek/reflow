from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.config.settings import Settings


def test_static_code_assets_require_revalidation(tmp_path):
    with TestClient(create_app(Settings(tmp_path))) as client:
        for path in ("/", "/app.js", "/styles.css"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-cache"
        asset = client.get("/assets/champion-placeholder.svg")
        assert asset.status_code == 200
        assert asset.headers.get("cache-control") != "no-cache"
