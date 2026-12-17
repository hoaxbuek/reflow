import math
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Annotated, NamedTuple
from unicodedata import normalize

from langchain_core.embeddings import Embeddings
from pydantic import BaseModel, Field, TypeAdapter

from lol_agent.core.config import DEFAULT_VECTOR_MIN_SCORE
from lol_agent.domain.review import Position
from lol_agent.rag.relevance import query_terms, reference_question, relevant_terms, tokens


class Note(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    patch: str
    title: str
    source: str
    text: str
    keywords: list[Annotated[str, Field(min_length=2, max_length=80)]] = Field(default_factory=list, max_length=30)
    # 可选：这条资料适用的 Riot 英雄 id，用于按本局双方英雄匹配对位知识。
    champions: list[Annotated[int, Field(strict=True, ge=1, le=10000)]] = Field(default_factory=list, max_length=10)


POSITION_BY_PREFIX = {"top": "TOP", "jungle": "JUNGLE", "mid": "MIDDLE", "bottom": "BOTTOM", "utility": "UTILITY"}


def note_position(note: Note) -> Position | None:
    parts = note.id.split("/")
    return POSITION_BY_PREFIX.get(parts[1]) if len(parts) > 2 and parts[0] == "role" else None


def load_review_notes(data_dir: Path) -> list[Note]:
    local = data_dir / "knowledge.json"
    return load_notes(local if local.exists() else Path(__file__).with_name("knowledge.json"))


def load_notes(path: Path) -> list[Note]:
    notes = TypeAdapter(list[Note]).validate_json(path.read_bytes())
    chunks = []
    for note in notes:
        paragraphs = [s.strip() for s in note.text.split("\n\n") if s.strip()]
        for i, paragraph in enumerate(paragraphs):
            for start in range(0, len(paragraph), 600):
                ident = note.id if len(paragraphs) == 1 and len(paragraph) <= 600 else f"{note.id}/{i}-{start}"
                chunks.append(note.model_copy(update={"id": ident, "text": paragraph[start:start+600]}))
    if len({chunk.id for chunk in chunks}) != len(chunks):
        raise ValueError("知识片段 ID 必须唯一")
    for chunk in chunks:
        _index_terms(chunk.title, chunk.text, tuple(chunk.keywords))
    return chunks


def _keyword_text(text: str) -> str:
    return "".join(normalize("NFKC", text).casefold().split())


class _IndexedTerms(NamedTuple):
    title: frozenset[str]
    body: frozenset[str]
    keywords: tuple[str, ...]


@lru_cache(maxsize=4096)
def _index_terms(title: str, text: str, keywords: tuple[str, ...]) -> _IndexedTerms:
    title_terms = frozenset(tokens(title))
    normal_keywords = tuple(sorted(
        {key for word in keywords if len(key := _keyword_text(word)) >= 2},
        key=len, reverse=True,
    ))
    return _IndexedTerms(title_terms, title_terms | tokens(text), normal_keywords)


def search(notes: list[Note], query: str, patch: str, embeddings: Embeddings | None, k: int = 3,
           position: Position | None = None, *, vector_min_score: float = DEFAULT_VECTOR_MIN_SCORE) -> list[Note]:
    query = query.strip()
    if k < 1 or not query:
        return []
    reference = reference_question(query)
    if reference and reference.patch:
        patch = reference.patch
    allowed_patches = {patch} - {"general", "unknown"} if reference and reference.versioned else {"general", patch}
    pool = [n for n in notes if n.patch in allowed_patches]
    if position:
        pool = [n for n in pool if note_position(n) in (None, position)]
    if reference:
        pool = [n for n in pool if reference.supports(f"{n.title}\n{n.text}")]
    if exact := next((n for n in pool if n.id == query), None):
        return [exact]
    terms = query_terms(query, versioned=bool(reference and reference.versioned))
    index = {n.id: _index_terms(n.title, n.text, tuple(n.keywords)) for n in pool}
    matches = {ident: relevant_terms(terms, doc.body, doc.title) for ident, doc in index.items()}
    keyword_query = _keyword_text(query)
    keyword_lengths = {
        ident: next((len(key) for key in doc.keywords if key in keyword_query), 0)
        for ident, doc in index.items()
    }
    lexical = [n for n in pool if matches[n.id] or keyword_lengths[n.id]]
    df = Counter(term for doc in index.values() for term in terms & doc.body)
    scores = {n.id: sum(math.log1p(len(pool) / df[t]) for t in matches[n.id]) for n in lexical}
    for n in lexical:
        if length := keyword_lengths[n.id]:
            scores[n.id] += 3 + math.log1p(length)
    # Version changes and named matchups still require an explicit textual match.
    vector_pool = lexical if reference else pool
    if embeddings is not None and vector_pool:
        vector = embeddings.embed_query(query)
        vectors = embeddings.embed_documents([n.title + "\n" + n.text for n in vector_pool])
        norm = math.hypot(*vector)
        for n, v in zip(vector_pool, vectors, strict=True):
            cosine = sum(a*b for a, b in zip(vector, v, strict=True)) / max(1e-12, norm * math.hypot(*v))
            if cosine >= vector_min_score:
                scores[n.id] = scores.get(n.id, 0) + cosine * 3
    candidates = [n for n in pool if n.id in scores]
    candidates = sorted(candidates, key=lambda n: (bool(keyword_lengths[n.id]), scores[n.id]), reverse=True)[:3*k]
    return sorted(candidates, key=lambda n: (bool(keyword_lengths[n.id]), scores[n.id] + len(terms & index[n.id].title)),
                  reverse=True)[:k]
