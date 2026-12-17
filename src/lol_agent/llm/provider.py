import httpx
from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings

from lol_agent.core.config import Settings
from lol_agent.llm.credentials import DEFAULT_URLS, resolve_model
from lol_agent.llm.local_embeddings import FastEmbedModel


REPLAY_MODEL_TIMEOUT = 50


def _build_model(factory, model: str, settings: Settings, *, timeout=None, max_retries=1, embeddings=False):
    if not model.strip():
        return None
    resolved_name, options = resolve_model(model, settings.environment)
    url = options.get("base_url")
    common_url = settings.environment.get("LLM_BASE_URL", "").strip().rstrip("/")
    if url and common_url and (url.rstrip("/") == common_url or url.rstrip("/") == f"{common_url}/v1"):
        options.update(http_client=httpx.Client(trust_env=False),
                       http_async_client=httpx.AsyncClient(trust_env=False))
    if embeddings and url and url != DEFAULT_URLS["openai"]:
        options["check_embedding_ctx_length"] = False
    if not embeddings and resolved_name.startswith("openai:") and settings.environment.get("LOL_STREAM_USAGE") == "1":
        options["stream_usage"] = True
    timeout = timeout if timeout is not None else settings.model_timeout
    return factory(resolved_name, timeout=timeout, max_retries=max_retries, **options)


def chat_provider(model: str, *, settings: Settings | None = None, timeout=None, max_retries=1):
    if not model.strip():
        return None
    return _build_model(init_chat_model, model, settings or Settings.load(),
                        timeout=timeout, max_retries=max_retries)


def embedding_provider(settings: Settings):
    model = settings.embedding_model.strip()
    if model.startswith("fastembed:"):
        return FastEmbedModel(model.removeprefix("fastembed:"), settings.embedding_cache_dir)
    return _build_model(init_embeddings, model, settings, embeddings=True)


def providers(settings: Settings):
    return chat_provider(settings.model, settings=settings), embedding_provider(settings)


def vision_provider(settings: Settings):
    model = settings.vision_model.strip() or settings.model
    return chat_provider(model, settings=settings, timeout=min(settings.model_timeout, REPLAY_MODEL_TIMEOUT),
                         max_retries=0)


def replay_reasoner_provider(settings: Settings, vision):
    model = settings.model.strip()
    if not model:
        return None
    if settings.vision_model.strip() in {"", model}:
        return vision
    return chat_provider(model, settings=settings, timeout=min(settings.model_timeout, REPLAY_MODEL_TIMEOUT),
                         max_retries=0)
