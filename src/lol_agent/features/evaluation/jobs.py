import json
import logging
import re
from datetime import datetime, timezone
from threading import Lock, Thread
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lol_agent.core.config import Settings

logger = logging.getLogger(__name__)


class HarnessBusy(RuntimeError):
    pass


class HarnessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite: str = Field(default="smoke", pattern=r"^[a-z][a-z0-9-]{0,40}$")
    profiles: list[str] = Field(default_factory=lambda: ["deterministic"], min_length=1, max_length=2)
    models: list[str] = Field(default_factory=list, max_length=2)

    @field_validator("profiles")
    @classmethod
    def known_profiles(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("Profile 不能重复")
        unknown = set(values) - {"deterministic", "configured"}
        if unknown:
            raise ValueError("未知 Profile")
        return values

    @field_validator("models")
    @classmethod
    def safe_models(cls, values):
        cleaned = []
        for value in values:
            value = value.strip()
            if not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,120}", value):
                raise ValueError("模型名称格式无效")
            if value not in cleaned:
                cleaned.append(value)
        return cleaned


class HarnessManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.jobs: dict[str, dict] = {}
        self.lock = Lock()

    @staticmethod
    def suites():
        from evals.harness import list_suites

        return list_suites()

    def _profiles(self, request):
        from evals.harness import Profile

        profiles = []
        if "deterministic" in request.profiles:
            profiles.append(Profile("deterministic", ""))
        if "configured" in request.profiles:
            if not self.settings.model:
                raise ValueError("configured Profile 没有可用的模型配置")
            profiles.append(Profile("configured", self.settings.model))
        for model in request.models:
            profiles.append(Profile(f"model:{model}", model))
        if not profiles:
            raise ValueError("至少选择一个 Profile 或模型")
        return profiles

    def start(self, request: HarnessRequest, owner: str):
        from evals.harness import load_suite

        if request.suite not in {suite["id"] for suite in self.suites()}:
            raise ValueError("未知 Harness 套件")
        profiles = self._profiles(request)
        total = len(profiles) * len(load_suite(request.suite)["cases"])
        with self.lock:
            self._cleanup()
            if any(job["status"] in {"queued", "running"} for job in self.jobs.values()):
                raise HarnessBusy("已有 Harness 任务运行中")
            job_id = uuid4().hex
            self.jobs[job_id] = {
                "id": job_id, "owner": owner, "suite": request.suite,
                "profiles": [profile.id for profile in profiles],
                "status": "queued", "created_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None, "error": None, "report": None,
                "progress": {"completed": 0, "total": total, "current_profile": None, "current_case": None},
            }
        Thread(target=self._work, args=(job_id, profiles, request.suite), daemon=True).start()
        return self.get(job_id, owner)

    def get(self, job_id: str, owner: str):
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job["owner"] != owner:
                raise KeyError(job_id)
            return {key: value for key, value in job.items() if key != "owner"}

    def _work(self, job_id, profiles, suite):
        from evals.harness import render_markdown, run_suite

        def progress(completed, total, profile_id, case_id):
            with self.lock:
                job = self.jobs.get(job_id)
                if job:
                    job["progress"] = {"completed": completed, "total": total,
                                       "current_profile": profile_id, "current_case": case_id}

        try:
            with self.lock:
                self.jobs[job_id]["status"] = "running"
            report = run_suite(
                suite, profiles, base_env=dict(self.settings.environment), on_progress=progress)
            directory = self.settings.data_dir / "harness"
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"{job_id}.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
            (directory / f"{job_id}.md").write_text(render_markdown(report), "utf-8")
            with self.lock:
                job = self.jobs[job_id]
                job.update(status="completed", report=report,
                           finished_at=datetime.now(timezone.utc).isoformat())
        except Exception as exc:
            logger.exception("Harness job failed", extra={"job_id": job_id})
            with self.lock:
                job = self.jobs[job_id]
                job.update(status="failed", error=f"{type(exc).__name__}: {str(exc)[:300]}",
                           finished_at=datetime.now(timezone.utc).isoformat())

    def _cleanup(self):
        if len(self.jobs) < 20:
            return
        finished = sorted(
            (job for job in self.jobs.values() if job["status"] not in {"queued", "running"}),
            key=lambda job: job["created_at"])
        for job in finished[:len(self.jobs) - 19]:
            self.jobs.pop(job["id"], None)
