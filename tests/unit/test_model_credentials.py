import pytest

from lol_agent.config.settings import Settings
from lol_agent.llm.credentials import resolve_model
from lol_agent.llm import provider


@pytest.mark.parametrize(("env", "expected_model", "endpoint", "key"), [
    ({"MODELSCOPE_API_KEY": "ms-key", "OPENAI_API_KEY": "openai-key",
      "ZHIPU_API_KEY": "zhipu-key", "LLM_BASE_URL": "https://elsewhere.example/v1"},
     "openai:test", "https://api-inference.modelscope.cn/v1", "ms-key"),
    ({"OPENAI_API_KEY": "openai-key", "ZHIPU_API_KEY": "zhipu-key",
      "LLM_BASE_URL": "https://api.openai.com.elsewhere.example/v1"},
     "openai:test", "https://api.openai.com/v1", "openai-key"),
    ({"LLM_BASE_URL": "https://open.bigmodel.cn", "LLM_API_KEY": "test-zhipu"},
     "openai:test", "https://open.bigmodel.cn/api/paas/v4", "test-zhipu"),
    ({"LLM_BASE_URL": "http://[::1]:11434"},
     "openai:test", "http://[::1]:11434/v1", "ollama"),
    ({"LLM_BASE_URL": "http://192.168.0.30:8000", "LLM_API_KEY": "local-key"},
     "openai:test", "http://192.168.0.30:8000/v1", "local-key"),
    ({"LLM_API_KEY": "ms-project-token"}, "openai:test", "https://api-inference.modelscope.cn/v1", "ms-project-token"),
    ({"LLM_API_KEY": "sk-proj-project-token"}, "openai:test", "https://api.openai.com/v1", "sk-proj-project-token"),
    ({"LLM_API_KEY": "ms-prefixed-other-key", "LLM_BASE_URL": "https://gateway.example/v1"},
     "openai:test", "https://gateway.example/v1", "ms-prefixed-other-key"),
])
def test_detection_precedence(env, expected_model, endpoint, key):
    assert resolve_model("test", env) == (expected_model, {"base_url": endpoint, "api_key": key})


def test_explicit_provider_and_local_model_tag():
    env = {"LLM_PROVIDER": "zhipu", "ZHIPU_API_KEY": "glm-key", "MODELSCOPE_API_KEY": "ms-key"}
    assert resolve_model("glm-test", env)[1]["api_key"] == "glm-key"
    assert resolve_model("modelscope:org/test", env)[1]["api_key"] == "ms-key"
    assert resolve_model("anthropic:claude-test", env) == ("anthropic:claude-test", {})
    assert resolve_model("qwen:7b", {"LLM_BASE_URL": "http://localhost:11434"})[0] == "openai:qwen:7b"


def test_ambiguous_or_unpaired_keys_are_not_routed():
    with pytest.raises(ValueError, match="无法从通用密钥识别"):
        resolve_model("test", {"LLM_API_KEY": "sk-ambiguous"})
    with pytest.raises(ValueError, match="zhipu 模型缺少密钥"):
        resolve_model("zhipu:test", {"LLM_BASE_URL": "https://gateway.example", "LLM_API_KEY": "generic"})


def test_model_builders_share_the_resolver(tmp_path, monkeypatch):
    monkeypatch.setattr(provider, "init_chat_model", lambda model, **options: (model, options))
    monkeypatch.setattr(provider, "init_embeddings", lambda model, **options: (model, options))
    settings = Settings.from_env({
        "LOL_DATA_DIR": str(tmp_path), "LOL_MODEL": "qwen:7b", "LOL_EMBEDDING_MODEL": "embed-test",
        "LOL_VISION_MODEL": "vision-test", "LLM_BASE_URL": "http://localhost:11434", "LOL_MODEL_TIMEOUT": "17",
    })
    chat, embeddings = provider.providers(settings)
    vision = provider.vision_provider(settings)
    assert [model for model, _ in (chat, embeddings, vision)] == [
        "openai:qwen:7b", "openai:embed-test", "openai:vision-test",
    ]
    for _, options in (chat, embeddings, vision):
        assert options["base_url"] == "http://localhost:11434/v1"
        assert options["api_key"] == "ollama"
        assert options["timeout"] == 17
    assert embeddings[1]["check_embedding_ctx_length"] is False
    assert vision[1]["max_retries"] == 0
