import pytest

from lol_agent.core.config import ContextConfig, Settings


def test_database_memory_uses_redis_port_when_url_is_unset():
    settings = Settings.from_env({
        "LOL_DATA_DIR": "var",
        "LOL_MYSQL_PASSWORD": "secret",
        "LOL_REDIS_PORT": "16400",
    })

    assert settings.database_memory.redis_url == "redis://127.0.0.1:16400/0"


def test_database_memory_prefers_explicit_redis_url_over_port():
    settings = Settings.from_env({
        "LOL_DATA_DIR": "var",
        "LOL_MYSQL_PASSWORD": "secret",
        "LOL_REDIS_PORT": "16400",
        "LOL_REDIS_URL": "redis://redis.example:6379/2",
    })

    assert settings.database_memory.redis_url == "redis://redis.example:6379/2"


def test_database_memory_requires_mysql_password():
    with pytest.raises(ValueError, match="LOL_MYSQL_PASSWORD"):
        Settings.from_env({"LOL_DATA_DIR": "var"}).database_memory


def test_context_budget_empty_string_uses_default_and_bad_value_names_key():
    default_tokens = ContextConfig.from_env({}).match_tokens
    assert ContextConfig.from_env({"LOL_CONTEXT_MATCH_TOKENS": "   "}).match_tokens == default_tokens

    with pytest.raises(ValueError, match="LOL_CONTEXT_MATCH_TOKENS"):
        ContextConfig.from_env({"LOL_CONTEXT_MATCH_TOKENS": "三千"})


def test_context_budget_keeps_positive_and_non_negative_constraints():
    with pytest.raises(ValueError, match="系统指令和当前问题的上下文预算必须大于 0"):
        ContextConfig.from_env({"LOL_CONTEXT_SYSTEM_TOKENS": "0"})
    with pytest.raises(ValueError, match="不能为负数"):
        ContextConfig.from_env({"LOL_CONTEXT_RAG_TOKENS": "-1"})
