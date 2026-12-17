from pathlib import Path
from threading import Lock

from langchain_core.embeddings import Embeddings


class FastEmbedModel(Embeddings):
    def __init__(self, name: str, cache_dir: Path):
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise RuntimeError('本地向量检索需要安装 pip install -e ".[local-rag]"') from exc
        self.name = name
        self.cache_dir = cache_dir
        self._factory = TextEmbedding
        self._engine = None
        self._load_lock = Lock()

    @property
    def engine(self):
        with self._load_lock:
            if self._engine is None:
                self._engine = self._factory(model_name=self.name, cache_dir=str(self.cache_dir), threads=2)
            return self._engine

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self.engine.passage_embed(texts, batch_size=16)]

    def embed_query(self, text: str) -> list[float]:
        return next(self.engine.query_embed(text)).tolist()
