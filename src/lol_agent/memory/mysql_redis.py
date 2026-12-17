from contextlib import ExitStack, closing, contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path

import pymysql
from langgraph.checkpoint.redis import RedisSaver
from sqlalchemy import create_engine

from lol_agent.core.config import DatabaseMemorySettings
from lol_agent.memory.backend import MemoryBusy
from lol_agent.memory.player_profile import PLAYER_PROFILE, PlayerProfiles
from lol_agent.memory.traces import SessionTraces


class MySQLRedisMemory:
    def __init__(self, settings: DatabaseMemorySettings, retention_days: int):
        self.settings = settings
        ttl = {"default_ttl": retention_days * 24 * 60, "refresh_on_read": True}
        if not settings.mysql_ssl_ca and settings.mysql_host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("连接远程 MySQL 时必须设置 LOL_MYSQL_SSL_CA，避免明文传输记忆数据")
        namespace = sha256(f"{settings.mysql_host}:{settings.mysql_port}/{settings.mysql_database}".encode()).hexdigest()[:16]
        prefix = f"reflow_{namespace}_checkpoint"
        self._engine = create_engine(
            "mysql+pymysql://", creator=self._connect, pool_size=5, max_overflow=5,
            pool_timeout=5, pool_recycle=1800, pool_pre_ping=True,
            # A trace updates existing rows before inserting a new one. Avoid gap locks
            # between distinct sessions; writes within a session have a named lock.
            isolation_level="READ COMMITTED",
        )
        options = {"socket_connect_timeout": 5, "socket_timeout": 10}
        if settings.redis_password:
            options["password"] = settings.redis_password
        with ExitStack() as resources:
            resources.callback(self._engine.dispose)
            with self.transaction() as cursor:
                cursor.execute("CREATE TABLE IF NOT EXISTS reflow_schema_migrations "
                               "(version VARCHAR(64) PRIMARY KEY, applied_at DATETIME(6) NOT NULL)")
                cursor.execute("SELECT version FROM reflow_schema_migrations")
                applied = {row[0] for row in cursor.fetchall()}
                for migration in sorted(Path(__file__).with_name("migrations").glob("mysql_*.sql")):
                    if migration.stem in applied:
                        continue
                    for statement in migration.read_text("utf-8").split(";"):
                        if statement.strip():
                            cursor.execute(statement)
                    cursor.execute("INSERT INTO reflow_schema_migrations(version, applied_at) "
                                   "VALUES(%s, UTC_TIMESTAMP(6))", (migration.stem,))
            self._saver = resources.enter_context(RedisSaver.from_conn_string(
                settings.redis_url, connection_args=options, ttl=ttl,
                checkpoint_prefix=prefix, checkpoint_write_prefix=f"{prefix}_write",
            ))
            self._saver.setup()
            self._resources = resources.pop_all()

        self.traces = SessionTraces(self.transaction, placeholder="%s")
        self.profiles = PlayerProfiles(self.transaction, mysql=True)

    def close(self):
        self._resources.close()

    def _connect(self):
        settings = self.settings
        ssl = {"ssl_ca": settings.mysql_ssl_ca, "ssl_verify_cert": True, "ssl_verify_identity": True}
        return pymysql.connect(host=settings.mysql_host, port=settings.mysql_port, user=settings.mysql_user,
                               password=settings.mysql_password, database=settings.mysql_database,
                               charset="utf8mb4", connect_timeout=5, read_timeout=10, write_timeout=10,
                               **(ssl if settings.mysql_ssl_ca else {}))

    @contextmanager
    def transaction(self):
        # Closing the proxy returns it to the pool, which rolls back unfinished work.
        with closing(self._engine.raw_connection()) as connection, connection.cursor() as cursor:
            yield cursor
            connection.commit()

    def saver(self):
        return nullcontext(self._saver)

    @contextmanager
    def lock_session(self, key: str):
        name = sha256(f"{self.settings.mysql_database}:{key}".encode()).hexdigest()
        # MySQL releases the named lock when this dedicated connection closes.
        with closing(self._connect()) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT GET_LOCK(%s, 5)", (name,))
            if cursor.fetchone()[0] != 1:
                raise MemoryBusy("此会话正在处理另一项请求，请稍后重试。")
            yield

    @contextmanager
    def session(self, key: str, days: int):
        with self.lock_session(key), self.saver() as saver:
            yield saver

    def forget_session(self, key: str):
        with self.lock_session(key), self.saver() as saver:
            saver.delete_thread(key)
            self.traces.forget(key)

    def goal(self, user: str) -> str | None:
        with self.transaction() as cursor:
            cursor.execute("SELECT value FROM reflow_memory_facts WHERE user_key=%s AND name='goal'", (user,))
            row = cursor.fetchone()
        return row[0] if row else None

    def decide(self, user: str, operation: str, action: str, approved: bool, goal: str | None = None):
        with self.transaction() as cursor:
            try:
                cursor.execute(
                    "INSERT INTO reflow_memory_approvals(operation,user_key,action,approved,recorded_at) "
                    "VALUES(%s,%s,%s,%s,UTC_TIMESTAMP(6))", (operation, user, action, approved),
                )
            except pymysql.err.IntegrityError as exc:
                if exc.args[0] != 1062:
                    raise
                return
            if approved and goal is not None:
                cursor.execute(
                    "INSERT INTO reflow_memory_facts(user_key,name,value,updated_at) VALUES(%s,'goal',%s,UTC_TIMESTAMP(6)) "
                    "ON DUPLICATE KEY UPDATE value=%s, updated_at=UTC_TIMESTAMP(6)", (user, goal, goal),
                )

    def forget_goal(self, user: str):
        with self.transaction() as cursor:
            cursor.execute("DELETE FROM reflow_memory_facts WHERE user_key=%s AND name='goal'", (user,))

    def prune(self, days: int):
        with self.transaction() as cursor:
            cursor.execute("DELETE FROM reflow_memory_approvals WHERE recorded_at < UTC_TIMESTAMP() - INTERVAL %s DAY",
                           (days,))
            cursor.execute("DELETE FROM reflow_memory_facts WHERE updated_at < UTC_TIMESTAMP() - INTERVAL %s DAY AND name <> %s",
                           (days, PLAYER_PROFILE))
        self.traces.prune(days)
