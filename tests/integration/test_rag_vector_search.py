from contextlib import contextmanager
from unittest.mock import Mock

from lol_agent.rag.retrieval import Note, search
from lol_agent.rag.vector_cache import CachedEmbeddings


def test_vector_recall_finds_paraphrase_inside_version_and_role_scope():
    notes = [
        Note(
            id="role/bottom/coach", title="走砍训练", text="普攻出手后移动，保持射程。", patch="general", source="教程"
        ),
        Note(id="role/bottom/unrelated", title="补兵训练", text="用尾刀取得金币。", patch="general", source="教程"),
        Note(id="role/top/other", title="其他分路", text="观察河道入口。", patch="general", source="教程"),
        Note(id="role/bottom/outdated", title="旧版本条目", text="过期资料。", patch="25.21", source="教程"),
    ]
    question = "怎样边退边打？"
    embeddings = Mock()
    embeddings.embed_query.return_value = [1.0, 0.0]
    embeddings.embed_documents.return_value = [[1.0, 0.0], [0.0, 1.0]]
    assert search(notes, question, "26.23", None, position="BOTTOM") == []
    assert [note.id for note in search(notes, question, "26.23", embeddings, position="BOTTOM")] == [
        "role/bottom/coach"
    ]
    embeddings.embed_documents.assert_called_once_with([f"{note.title}\n{note.text}" for note in notes[:2]])


def test_vector_recall_cannot_substitute_for_missing_version_fact():
    notes = [Note(id="patch/26.23", title="防御塔调整", text="提高收益。", patch="26.23", source="公告")]
    embeddings = Mock()
    assert search(notes, "此版本破败王者之刃改了什么？", "26.23", embeddings) == []
    assert embeddings.mock_calls == []


def test_document_vectors_persist_per_model_and_passage_text(tmp_path):
    path = tmp_path / "rag-vectors.sqlite3"
    provider = Mock()
    provider.embed_documents.return_value = [[1.0, 0.0], [0.0, 1.0]]
    indexed = CachedEmbeddings(provider, path, "model-a")
    assert indexed.embed_documents(["甲", "乙", "甲"]) == [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]
    provider.embed_documents.assert_called_once_with(["甲", "乙"])

    reloaded = CachedEmbeddings(provider, path, "model-a")
    assert reloaded.embed_documents(["乙", "甲"]) == [[0.0, 1.0], [1.0, 0.0]]
    assert provider.embed_documents.call_count == 1
    provider.embed_documents.return_value = [[0.6, 0.8]]
    assert reloaded.embed_documents(["甲", "乙更新"]) == [[1.0, 0.0], [0.6, 0.8]]
    provider.embed_documents.assert_called_with(["乙更新"])

    other = CachedEmbeddings(provider, path, "model-b")
    assert other.embed_documents(["甲"]) == [[0.6, 0.8]]
    provider.embed_documents.assert_called_with(["甲"])


def test_document_vectors_load_in_batches_then_serve_from_memory(tmp_path, monkeypatch):
    path = tmp_path / "vectors.sqlite3"
    texts = [f"段落 {index}" for index in range(501)]
    vectors = [[float(index), 1.0] for index in range(len(texts))]
    provider = Mock()
    provider.embed_documents.return_value = vectors
    assert CachedEmbeddings(provider, path, "model-a").embed_documents(texts) == vectors
    reloaded = CachedEmbeddings(provider, path, "model-a")
    sql = []
    open_db = reloaded._db

    @contextmanager
    def record_sql():
        with open_db() as db:
            db.set_trace_callback(sql.append)
            yield db

    monkeypatch.setattr(reloaded, "_db", record_sql)
    returned = reloaded.embed_documents(texts[::-1] + [texts[0]])
    assert returned == vectors[::-1] + [vectors[0]]
    assert len([statement for statement in sql if statement.startswith("SELECT")]) == 2
    sql.clear()
    returned[-1][0] = -50
    assert reloaded.embed_documents(texts) == vectors
    assert sql == []
    provider.embed_documents.assert_called_once_with(texts)


def test_lexical_index_refreshes_when_a_passage_changes():
    note = Note(id="changed", title="复盘方法", text="记录独立事件。", patch="general", source="教程",
                keywords=["初版观察点"])
    assert search([note], "初版观察点", "general", None) == [note]
    note.keywords[:] = ["更正测量项"]
    assert search([note], "初版观察点", "general", None) == []
    assert search([note], "更正测量项", "general", None) == [note]
