import math
import re
from collections import Counter
from collections.abc import Collection as _Collection
from functools import lru_cache
from pathlib import Path
from typing import Annotated, NamedTuple
from unicodedata import normalize

from langchain_core.embeddings import Embeddings
from pydantic import BaseModel, Field, TypeAdapter

from lol_agent.core.config import DEFAULT_VECTOR_MIN_SCORE
from lol_agent.domain.review import POSITION_VALUES, Position
from lol_agent.rag.data_paths import knowledge_json_path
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
    # 可选：位置分区标签。为空表示对任意位置可见；非空则只在玩家处于这些位置时进入检索池。
    positions: list[Annotated[str, Field(min_length=2, max_length=8)]] | None = Field(default=None, max_length=5)
    # 逻辑知识库成员标签（ranked / normal / aram / aram_mayhem）；None 表示未标库的旧式通用笔记。
    modes: list[Annotated[str, Field(min_length=2, max_length=24)]] | None = Field(default=None, max_length=8)


POSITION_BY_PREFIX = {"top": "TOP", "jungle": "JUNGLE", "mid": "MIDDLE", "bottom": "BOTTOM", "utility": "UTILITY"}
POSITIONS_FIELD_MAX = 5
LIBRARY_NATIVE_PREFIX = {
    "ranked": "mode/ranked/",
    "normal": "mode/normal/",
    "aram": "mode/aram/",
    "aram_mayhem": "mode/aram_mayhem/",
}
# 子库（collection）只在本局模式路由后的池子里做二次过滤，永不跨模式；
# 模型在工具调用里选择子库，决定检索角度，而不是选择知识库分区。
COLLECTION_PREFIXES = {
    "baselines": ("ref/baseline/", "ref/usage/"),
    "signatures": ("ref/signature/",),
    "roles": ("role/",),
    "methods": ("mode/",),
    "review": ("review/",),
    "mechanics": ("mechanics/",),
    "macro": ("ref/macro/",),
}
SEARCH_COLLECTIONS = frozenset(COLLECTION_PREFIXES)
# 参照层（ref/）默认不进常规检索池：它是按需调用的子库，只有模型显式选择
# baselines/signatures 时才可达，保证既有检索基线零退化。
_REFERENCE_PREFIX = "ref/"
_LIBRARY_FILLER = re.compile(
    "怎么计算|如何计算|怎么判断|怎么看|为什么|怎么样|该怎么|怎么|如何|什么|哪些|有没有|是不是|可不可以|可以|"
    "这局|这场|这一局|请问|帮我|一下",
    re.IGNORECASE,
)
_STOP_CHARS = frozenset("的了着过吗呢吧啊嘛我你他她它在是和或也都很太就又还再先")


def patch_line(version: str | None) -> str | None:
    """归一版本号为 X.Y 版本线（与 matchup/registry 的 _patch_line 同规则，本地定义避免循环 import）。"""
    match = re.fullmatch(r"(\d+\.\d+)(?:\.\d+)*", (version or "").strip())
    return match[1] if match else None


def note_position(note: Note) -> Position | None:
    parts = note.id.split("/")
    return POSITION_BY_PREFIX.get(parts[1]) if len(parts) > 2 and parts[0] == "role" else None


def note_positions(note: Note) -> tuple[Position, ...]:
    """显式 positions 字段优先（空列表表示不限位置）；None（未标注）回退到 role/ 前缀的隐式位置。"""
    if note.positions is not None:
        return tuple(p for p in note.positions if p in POSITION_VALUES)
    implicit = note_position(note)
    return (implicit,) if implicit else ()


def matches_position(note: Note, position: Position | None) -> bool:
    """位置过滤：无位置标注的笔记对任意位置可见；已标注的只在匹配位置可见。"""
    scoped = note_positions(note)
    return not scoped or (position is not None and position in scoped)


def matches_champions(note: Note, champion_ids: _Collection[int] | None) -> bool:
    """英雄过滤：无 champions 标签的笔记对任意对局可见；已标注的笔记要求其全部
    英雄都出现在本局（玩家或对手）中——「诺手对盖伦」笔记不会进入诺手对凯尔的对局。"""
    if not note.champions:
        return True
    if not champion_ids:
        return False
    return set(note.champions) <= set(champion_ids)


def load_review_notes(data_dir: Path | None) -> list[Note]:
    return load_notes(knowledge_json_path(data_dir))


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


class _LibraryIndex(NamedTuple):
    title: frozenset[str]
    bag: frozenset[str]
    keywords: tuple[str, ...]


@lru_cache(maxsize=4096)
def _library_index(title: str, text: str, keywords: tuple[str, ...]) -> _LibraryIndex:
    title_terms = frozenset(tokens(title))
    kw_tokens = tokens(" ".join(keywords))
    bag = frozenset(title_terms | tokens(text) | kw_tokens)
    norm_keywords = tuple(sorted(
        {key for word in keywords if len(key := _keyword_text(word)) >= 2},
        key=len, reverse=True,
    ))
    return _LibraryIndex(title_terms, bag, norm_keywords)


def _library_query_terms(query: str) -> set[str]:
    cleaned = _LIBRARY_FILLER.sub(" ", normalize("NFKC", query))
    terms = tokens(cleaned)
    out = set()
    for term in terms:
        if len(term) == 2 and all("\u4e00" <= ch <= "\u9fff" for ch in term) and any(ch in _STOP_CHARS for ch in term):
            continue
        out.add(term)
    return out


_GENERIC_LIBRARY_KEYWORDS = {"大乱斗", "海克斯大乱斗", "匹配", "排位", "复盘"}


def _search_named_library(pool: list[Note], query: str, embeddings: Embeddings | None, k: int,
                         vector_min_score: float, native_prefix: str, reference) -> list[Note]:
    terms = _library_query_terms(query)
    index = {n.id: _library_index(n.title, n.text, tuple(n.keywords)) for n in pool}
    keyword_token_sets = {
        n.id: [(key, frozenset(tokens(key))) for key in index[n.id].keywords]
        for n in pool
    }
    all_kw_tokens = {t for pairs in keyword_token_sets.values() for _, ts in pairs for t in ts}
    df = Counter(t for doc in index.values() for t in (terms | all_kw_tokens) if t in doc.bag)
    idf = {t: math.log1p(len(pool) / max(1, df[t])) for t in (terms | all_kw_tokens)}
    # 只剥离非否定虚字做关键词包含匹配（保留“不”避免“不支持”变“支持”）。
    keyword_query = _keyword_text(re.sub(r"[的了很太]", "", query))

    scores: dict[str, float] = {}
    for n in pool:
        doc = index[n.id]
        shared = terms & doc.bag
        pairs = keyword_token_sets[n.id]
        full_matches = [key for key, _ in pairs if key in keyword_query and key not in _GENERIC_LIBRARY_KEYWORDS]
        token_matches = [
            (key, ts) for key, ts in pairs
            if (ts & terms) and not all(k in _GENERIC_LIBRARY_KEYWORDS for k in [key])
        ]
        if not shared and not full_matches and not token_matches:
            continue
        score = sum(idf.get(t, 0.0) for t in shared)
        score += 0.9 * len(terms & doc.title)
        if token_matches:
            best_kw_idf = max(
                (max((idf.get(t, 0.0) for t in (ts & terms)), default=0.0)) for _, ts in token_matches
            )
            score += 1.4 * best_kw_idf
        if full_matches:
            score += 0.8 * min(2, len(full_matches))
        if n.id.startswith(native_prefix):
            score += 1.2
        scores[n.id] = score

    vector_pool = [n for n in pool if n.id in scores] if reference else pool
    if embeddings is not None and vector_pool:
        vector = embeddings.embed_query(query)
        vectors = embeddings.embed_documents([n.title + "\n" + n.text for n in vector_pool])
        norm = math.hypot(*vector)
        for n, v in zip(vector_pool, vectors, strict=True):
            cosine = sum(a * b for a, b in zip(vector, v, strict=True)) / max(1e-12, norm * math.hypot(*v))
            if cosine >= vector_min_score:
                scores[n.id] = scores.get(n.id, 0.0) + cosine * 3

    ranked = sorted(
        (n for n in pool if n.id in scores),
        key=lambda n: (scores[n.id], n.id.startswith(native_prefix), n.id),
        reverse=True,
    )
    return ranked[:k]


def search(notes: list[Note], query: str, patch: str, embeddings: Embeddings | None, k: int = 3,
           position: Position | None = None, *, vector_min_score: float = DEFAULT_VECTOR_MIN_SCORE,
           mode_key: str | None = None, collection: str | None = None,
           champion_ids: _Collection[int] | None = None) -> list[Note]:
    query = query.strip()
    if k < 1 or not query:
        return []
    reference = reference_question(query)
    if reference and reference.patch:
        patch = reference.patch
    # 统一为 X.Y 版本线，兼容 LCU 返回的 4 段 gameVersion（如 26.24.123.4567）。
    patch = patch_line(patch) or patch
    allowed_patches = {patch} - {"general", "unknown"} if reference and reference.versioned else {"general", patch}
    pool = [n for n in notes if n.patch in allowed_patches]
    native_prefix = LIBRARY_NATIVE_PREFIX.get(mode_key or "")
    if native_prefix is not None:
        # 命名知识库只看显式声明了该库成员资格的笔记，绝不按前缀猜测或跨库借笔记。
        pool = [n for n in pool if n.modes is not None and mode_key in n.modes]
    elif mode_key:
        pool = [n for n in pool if n.id.startswith(f"mode/{mode_key}/")]
    else:
        pool = [n for n in pool if not n.id.startswith("mode/")]
    if collection and collection in COLLECTION_PREFIXES:
        prefixes = COLLECTION_PREFIXES.get(collection)
        pool = [n for n in pool if n.id.startswith(prefixes)]
    else:
        pool = [n for n in pool if not n.id.startswith(_REFERENCE_PREFIX)]
    pool = [n for n in pool if matches_champions(n, champion_ids)]
    if position:
        pool = [n for n in pool if matches_position(n, position)]
    if reference:
        pool = [n for n in pool if reference.supports(f"{n.title}\n{n.text}")]
    if exact := next((n for n in pool if n.id == query), None):
        return [exact]

    if native_prefix is not None:
        return _search_named_library(pool, query, embeddings, k, vector_min_score, native_prefix, reference)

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
    return sorted(
        candidates,
        key=lambda n: (bool(keyword_lengths[n.id]), scores[n.id] + len(terms & index[n.id].title)),
        reverse=True,
    )[:k]
