import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


DEFAULT_VECTOR_MIN_SCORE = 0.58


def _int_env(env: Mapping[str, str], key: str, default: int) -> int:
    value = env.get(key)
    if value is None or not str(value).strip():
        return default
    try:
        return int(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"{key} 必须是整数，当前为 {value!r}") from exc


def _float_env(env: Mapping[str, str], key: str, default: float) -> float:
    value = env.get(key)
    if value is None or not str(value).strip():
        return default
    try:
        return float(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"{key} 必须是数字，当前为 {value!r}") from exc


@dataclass(frozen=True)
class AuthSettings:
    tokens: Mapping[str, str] = field(repr=False)
    jwt_secret: str = field(repr=False)
    jwt_issuer: str
    jwt_audience: str


@dataclass(frozen=True)
class SearchSettings:
    brave_key: str = field(default="", repr=False)
    tavily_key: str = field(default="", repr=False)
    timeout: float = 5.0


@dataclass(frozen=True)
class ContextConfig:
    system_tokens: int = 2600
    question_tokens: int = 8400
    match_tokens: int = 3600
    rag_tokens: int = 2200
    history_tokens: int = 3200
    encoding: str = ""

    def __post_init__(self):
        if min(self.system_tokens, self.question_tokens) < 1:
            raise ValueError("系统指令和当前问题的上下文预算必须大于 0")
        if min(self.match_tokens, self.rag_tokens, self.history_tokens) < 0:
            raise ValueError("对局、RAG 和历史的上下文预算不能为负数")

    @classmethod
    def from_env(cls, env: Mapping[str, str]):
        defaults = cls()
        budgets = {
            name: _int_env(env, f"LOL_CONTEXT_{name.upper()}", getattr(defaults, name))
            for name in ("system_tokens", "question_tokens", "match_tokens", "rag_tokens", "history_tokens")
        }
        return cls(**budgets, encoding=env.get("LOL_CONTEXT_ENCODING", "").strip())


@dataclass(frozen=True)
class DatabaseMemorySettings:
    mysql_host: str
    mysql_port: int
    mysql_database: str
    mysql_user: str
    mysql_password: str = field(repr=False)
    mysql_ssl_ca: str | None
    redis_url: str = field(repr=False)
    redis_password: str | None = field(repr=False)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    model: str = ""
    embedding_model: str = ""
    input_price: float = 0
    output_price: float = 0
    retention_days: int = 30
    max_rounds: int = 5
    lockfile: Path | None = None
    vision_model: str = ""
    recursion_limit: int = 18
    environment: Mapping[str, str] = field(default_factory=lambda: os.environ, repr=False, compare=False)
    memory_backend: str = "sqlite"
    context: ContextConfig = field(default_factory=ContextConfig)

    @classmethod
    def load(cls):
        load_dotenv()
        return cls.from_env(os.environ)

    @classmethod
    def from_env(cls, env: Mapping[str, str]):
        lockfile = env.get("LOL_LOCKFILE")
        return cls(
            data_dir=Path(env.get("LOL_DATA_DIR", "var")),
            model=env.get("LOL_MODEL", env.get("LLM_MODEL", "")),
            embedding_model=env.get("LOL_EMBEDDING_MODEL", ""),
            input_price=_float_env(env, "LOL_INPUT_PRICE", 0),
            output_price=_float_env(env, "LOL_OUTPUT_PRICE", 0),
            retention_days=max(1, _int_env(env, "LOL_RETENTION_DAYS", 30)),
            max_rounds=max(1, _int_env(env, "LOL_MAX_ROUNDS", 5)),
            lockfile=Path(lockfile) if lockfile else None,
            vision_model=env.get("LOL_VISION_MODEL", ""),
            recursion_limit=max(1, _int_env(env, "LOL_RECURSION_LIMIT", 18)),
            environment=env,
            memory_backend=env.get("LOL_MEMORY_BACKEND", "sqlite").strip().lower(),
            context=ContextConfig.from_env(env),
        )

    @property
    def model_timeout(self) -> int:
        return _int_env(self.environment, "LOL_MODEL_TIMEOUT",
                        _int_env(self.environment, "LLM_TIMEOUT", 60))

    @property
    def rag_vector_min_score(self) -> float:
        score = _float_env(self.environment, "LOL_RAG_VECTOR_MIN_SCORE", DEFAULT_VECTOR_MIN_SCORE)
        if not 0 < score <= 1:
            raise ValueError("LOL_RAG_VECTOR_MIN_SCORE 必须大于 0 且不超过 1")
        return score

    @property
    def embedding_cache_dir(self) -> Path:
        return Path(self.environment.get("LOL_EMBEDDING_CACHE_DIR") or self.data_dir / "rag-models")

    @property
    def database_memory(self) -> DatabaseMemorySettings:
        env = self.environment
        password = env.get("LOL_MYSQL_PASSWORD", "")
        if not password:
            raise ValueError("使用 mysql-redis 记忆后端时需要设置 LOL_MYSQL_PASSWORD")
        redis_url = env.get("LOL_REDIS_URL", "").strip() or (
            f"redis://127.0.0.1:{_int_env(env, 'LOL_REDIS_PORT', 16379)}/0"
        )
        return DatabaseMemorySettings(
            mysql_host=env.get("LOL_MYSQL_HOST", "127.0.0.1"),
            mysql_port=_int_env(env, "LOL_MYSQL_PORT", 13306),
            mysql_database=env.get("LOL_MYSQL_DATABASE", "lol_agent"),
            mysql_user=env.get("LOL_MYSQL_USER", "lol_agent"),
            mysql_password=password,
            mysql_ssl_ca=env.get("LOL_MYSQL_SSL_CA") or None,
            redis_url=redis_url,
            redis_password=env.get("LOL_REDIS_PASSWORD") or None,
        )

    @property
    def search(self) -> SearchSettings:
        env = self.environment
        return SearchSettings(
            brave_key=(env.get("BRAVE_SEARCH_API_KEY") or env.get("BRAVE_API_KEY") or "").strip(),
            tavily_key=env.get("TAVILY_API_KEY", "").strip(),
            timeout=_float_env(env, "LOL_SEARCH_TIMEOUT", 5),
        )

    @property
    def auth(self) -> AuthSettings:
        env = self.environment
        raw = env.get("LOL_API_TOKENS") or "{}"
        try:
            tokens = json.loads(raw)
        except ValueError as exc:
            raise ValueError("LOL_API_TOKENS 必须是 JSON 对象") from exc
        if not isinstance(tokens, dict) or any(
                not isinstance(name, str) or not isinstance(secret, str)
                for name, secret in tokens.items()):
            raise ValueError("LOL_API_TOKENS 必须是字符串到字符串的 JSON 对象")
        return AuthSettings(
            tokens=tokens,
            jwt_secret=env.get("LOL_JWT_SECRET", ""),
            jwt_issuer=env.get("LOL_JWT_ISSUER", "lol-agent-auth"),
            jwt_audience=env.get("LOL_JWT_AUDIENCE", "lol-cn-agent"),
        )
