from lol_agent.core.config import Settings
from lol_agent.memory.sqlite import Memory


class MemoryBusy(RuntimeError):
    pass


def build_memory(settings: Settings):
    backend = settings.memory_backend
    if backend == "sqlite":
        return Memory(settings.data_dir)
    if backend == "mysql-redis":
        try:
            from lol_agent.memory.mysql_redis import MySQLRedisMemory
        except ModuleNotFoundError as exc:
            raise RuntimeError('请安装记忆后端依赖 pip install -e ".[storage]"') from exc
        return MySQLRedisMemory(settings.database_memory, settings.retention_days)
    raise ValueError("LOL_MEMORY_BACKEND 需要设置为 sqlite 或 mysql-redis")
