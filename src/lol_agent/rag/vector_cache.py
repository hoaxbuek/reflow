import json
import sqlite3
from collections import OrderedDict
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from threading import Lock

from langchain_core.embeddings import Embeddings

from lol_agent.core.config import Settings

_SQL_BATCH_SIZE = 500
_MEMORY_LIMIT = 512


class CachedEmbeddings(Embeddings):
    def __init__(self, provider: Embeddings, path: Path, namespace: str):
        self.provider = provider
        self.path = path
        self.namespace = namespace
        self._hot: OrderedDict[str, tuple[float, ...]] = OrderedDict()
        self._hot_lock = Lock()

    @contextmanager
    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS document_vectors ("
                "namespace TEXT NOT NULL, digest TEXT NOT NULL, vector TEXT NOT NULL, "
                "PRIMARY KEY (namespace, digest))"
            )
            yield connection

    def embed_query(self, text: str) -> list[float]:
        return self.provider.embed_query(text)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        keys = [sha256(text.encode("utf-8")).hexdigest() for text in texts]
        unique = dict(zip(keys, texts, strict=True))
        with self._hot_lock:
            cached = {key: self._hot[key] for key in unique if key in self._hot}
            for key in cached:
                self._hot.move_to_end(key)
        unresolved = [key for key in unique if key not in cached]
        if unresolved:
            with self._db() as db:
                for start in range(0, len(unresolved), _SQL_BATCH_SIZE):
                    batch = unresolved[start:start + _SQL_BATCH_SIZE]
                    placeholders = ", ".join("?" for _ in batch)
                    rows = db.execute(
                        f"SELECT digest, vector FROM document_vectors WHERE namespace=? AND digest IN ({placeholders})",
                        (self.namespace, *batch),
                    )
                    cached.update((key, tuple(json.loads(vector))) for key, vector in rows)
        missing = {key: text for key, text in unique.items() if key not in cached}
        if missing:
            vectors = self.provider.embed_documents(list(missing.values()))
            new = dict(zip(missing, map(tuple, vectors), strict=True))
            with self._db() as db:
                db.executemany(
                    "INSERT OR REPLACE INTO document_vectors(namespace, digest, vector) VALUES (?, ?, ?)",
                    [(self.namespace, key, json.dumps(vector, allow_nan=False)) for key, vector in new.items()],
                )
            cached.update(new)
        if unresolved:
            with self._hot_lock:
                for key in unresolved:
                    self._hot[key] = cached[key]
                    self._hot.move_to_end(key)
                while len(self._hot) > _MEMORY_LIMIT:
                    self._hot.popitem(last=False)
        return [list(cached[key]) for key in keys]


def cache_embeddings(provider: Embeddings | None, settings: Settings) -> CachedEmbeddings | None:
    if provider is None:
        return None
    configuration = json.dumps([
        settings.embedding_model,
        getattr(provider, "model", None),
        str(getattr(provider, "openai_api_base", "") or ""),
        getattr(provider, "dimensions", None),
    ], default=str)
    namespace = sha256(configuration.encode("utf-8")).hexdigest()
    return CachedEmbeddings(provider, settings.data_dir / "rag-vectors.sqlite3", namespace)
