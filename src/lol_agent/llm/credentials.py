from collections.abc import Mapping
from ipaddress import ip_address
from urllib.parse import urlsplit


# Insertion order defines the precedence for provider-specific credentials.
KEY_VARIABLES = {
    "modelscope": ("MODELSCOPE_API_KEY", "MODELSCOPE_TOKEN"),
    "openai": ("OPENAI_API_KEY",),
    "zhipu": ("ZHIPU_API_KEY", "ZHIPUAI_API_KEY"),
    "ollama": ("OLLAMA_API_KEY",),
    "vllm": ("VLLM_API_KEY",),
}
DEFAULT_URLS = {
    "modelscope": "https://api-inference.modelscope.cn/v1",
    "openai": "https://api.openai.com/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    "ollama": "http://localhost:11434/v1",
    "vllm": "http://localhost:8000/v1",
}
CLOUD_HOSTS = {urlsplit(url).hostname: provider for provider, url in DEFAULT_URLS.items()
               if provider not in {"ollama", "vllm"}}
LOCAL_PORTS = {11434: "ollama", 8000: "vllm"}
LOCAL_KEYS = {"ollama": "ollama", "vllm": "EMPTY"}
OPENAI_URL_VARIABLES = ("OPENAI_BASE_URL", "OPENAI_API_BASE")
NATIVE_PREFIXES = {
    "anthropic", "anthropic_bedrock", "azure_ai", "azure_openai", "baseten", "bedrock", "bedrock_converse",
    "cohere", "deepseek", "fireworks", "google_anthropic_vertex", "google_genai", "google_vertexai", "groq",
    "huggingface", "ibm", "langsmith", "litellm", "meta", "mistralai", "nvidia", "openrouter", "perplexity",
    "together", "upstage", "xai",
}


def _configured(env: Mapping[str, str], *names: str) -> str:
    return next((value for name in names if (value := env.get(name, "").strip())), "")


def _parse_url(url: str):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ValueError("模型服务地址格式无效") from None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
        raise ValueError("模型服务地址需要是 HTTP(S) URL，凭据请单独配置")
    return parsed, port


def _provider_from_url(url: str) -> str | None:
    try:
        parsed, port = _parse_url(url)
    except ValueError:
        return None
    host = parsed.hostname
    if host in CLOUD_HOSTS:
        return CLOUD_HOSTS[host]
    if port not in LOCAL_PORTS:
        return None
    if host in {"localhost", "ollama", "vllm"}:
        return LOCAL_PORTS[port]
    try:
        if ip_address(host).is_private:
            return LOCAL_PORTS[port]
    except ValueError:
        pass
    return None


def _auto_detect_provider(env: Mapping[str, str]) -> str | None:
    for provider, key_names in KEY_VARIABLES.items():
        if _configured(env, *key_names):
            return provider
    if _configured(env, *OPENAI_URL_VARIABLES):
        return "openai"
    if url := _configured(env, "LLM_BASE_URL"):
        return _provider_from_url(url) or "compatible"
    key = _configured(env, "LLM_API_KEY")
    if key.startswith("ms-"):
        return "modelscope"
    if key.startswith(("sk-proj-", "sk-svcacct-")):
        return "openai"
    return None


def _resolve_credentials(provider: str, env: Mapping[str, str]) -> dict[str, str]:
    common_url = _configured(env, "LLM_BASE_URL")
    common_key = _configured(env, "LLM_API_KEY")
    if provider == "compatible":
        url, key = common_url, common_key
        if not url:
            raise ValueError("OpenAI 兼容网关需要配置 LLM_BASE_URL")
    else:
        url_names = OPENAI_URL_VARIABLES if provider == "openai" else (f"{provider.upper()}_BASE_URL",)
        url = _configured(env, *url_names)
        if not url and common_url and _provider_from_url(common_url) == provider:
            url = common_url
        url = url or DEFAULT_URLS[provider]
        key = _configured(env, *KEY_VARIABLES[provider])
        # The generic credential is paired with the generic endpoint when supplied.
        if not key and (url.rstrip("/") == common_url.rstrip("/") or (not common_url and provider not in LOCAL_KEYS)):
            key = common_key
        key = key or LOCAL_KEYS.get(provider, "")
    parsed, _ = _parse_url(url)
    if not parsed.path.rstrip("/") and provider in DEFAULT_URLS:
        url = parsed._replace(path=urlsplit(DEFAULT_URLS[provider]).path).geturl()
    if not key:
        names = " / ".join((*KEY_VARIABLES.get(provider, ()), "LLM_API_KEY"))
        raise ValueError(f"{provider} 模型缺少密钥，请检查 {names}")
    return {"api_key": key, "base_url": url}


def resolve_model(model: str, env: Mapping[str, str]) -> tuple[str, dict[str, str]]:
    prefix, colon, suffix = model.strip().partition(":")
    explicit = prefix.lower().replace("-", "_")
    provider = _configured(env, "LLM_PROVIDER").lower()
    if colon and explicit in NATIVE_PREFIXES:
        return f"{explicit}:{suffix.strip()}", {}
    if colon and explicit in {*KEY_VARIABLES, "compatible"}:
        provider, name = explicit, suffix.strip()
        if provider == "openai" and not _configured(env, *OPENAI_URL_VARIABLES, "OPENAI_API_KEY"):
            url = _configured(env, "LLM_BASE_URL")
            if url and _configured(env, "LLM_API_KEY") and _provider_from_url(url) != "openai":
                provider = "compatible"
    else:
        name = model.strip()
        provider = provider or _auto_detect_provider(env)
    if not name:
        raise ValueError("请为模型配置一个名称")
    if provider is None:
        if _configured(env, "LLM_API_KEY"):
            raise ValueError("无法从通用密钥识别模型服务，请配置 LLM_BASE_URL 或指定服务商")
        return name, {}
    if provider not in {*KEY_VARIABLES, "compatible"}:
        raise ValueError("LLM_PROVIDER 需要是 modelscope、openai、zhipu、ollama、vllm 或 compatible")
    return f"openai:{name}", _resolve_credentials(provider, env)
