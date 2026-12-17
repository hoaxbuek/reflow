import pytest

from lol_agent.core.config import Settings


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
