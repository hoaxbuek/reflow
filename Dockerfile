FROM python:3.13-slim
WORKDIR /opt/agent
COPY pyproject.toml ./
COPY src ./src
COPY evals ./evals
COPY examples/cn-match.json ./examples/cn-match.json
COPY scripts ./scripts
RUN pip install --no-cache-dir ".[models,storage]" && useradd --create-home agent \
    && mkdir -p /opt/agent/var /opt/agent/rag-data \
    && chown -R agent:agent /opt/agent/var /opt/agent/rag-data
ENV LOL_DATA_DIR=/opt/agent/var
# 运行时通过只读挂载提供大资产：-e LOL_RAG_DATA_DIR=/opt/agent/rag-data -v <host_data_dir>:/opt/agent/rag-data:ro
ENV LOL_RAG_DATA_DIR=/opt/agent/rag-data
USER agent
VOLUME ["/opt/agent/var"]
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"
CMD ["uvicorn", "lol_agent.app.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
