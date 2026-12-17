import time

from fastapi.testclient import TestClient

from lol_agent.app.api import create_app
from lol_agent.config.settings import Settings


def test_harness_job_api_is_authenticated_and_user_scoped(tmp_path, monkeypatch):
    tokens = '{"harness-a":"test-harness-a","harness-b":"test-harness-b"}'
    monkeypatch.setenv("LOL_API_TOKENS", tokens)
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path), "LOL_MODEL": "", "LOL_API_TOKENS": tokens,
    })
    headers = {"Authorization": "Bearer test-harness-a"}
    with TestClient(create_app(settings)) as client:
        assert client.get("/harness/suites").status_code == 401
        suites = client.get("/harness/suites", headers=headers)
        assert suites.status_code == 200
        assert {"smoke", "core", "roles", "resilience", "all"} <= {
            item["id"] for item in suites.json()["suites"]
        }

        started = client.post("/harness/runs", headers=headers,
                              json={"suite": "smoke", "profiles": ["deterministic"]})
        assert started.status_code == 202
        run_id = started.json()["id"]
        assert started.json()["status"] in {"queued", "running"}

        for _ in range(100):
            job = client.get(f"/harness/runs/{run_id}", headers=headers).json()
            if job["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)
        assert job["status"] == "completed", job.get("error")
        assert job["progress"]["completed"] == job["progress"]["total"] == 5
        assert job["report"]["profiles"][0]["metrics"]["pass_rate"] == 1
        assert (tmp_path / "harness" / f"{run_id}.json").exists()
        assert (tmp_path / "harness" / f"{run_id}.md").exists()

        other = client.get(f"/harness/runs/{run_id}",
                           headers={"Authorization": "Bearer test-harness-b"})
        assert other.status_code == 404

        invalid = client.post("/harness/runs", headers=headers,
                              json={"suite": "missing", "profiles": ["deterministic"]})
        assert invalid.status_code == 422
        too_many_models = client.post("/harness/runs", headers=headers, json={
            "suite": "smoke", "profiles": ["deterministic"],
            "models": ["model-a", "model-b", "model-c"],
        })
        assert too_many_models.status_code == 422
