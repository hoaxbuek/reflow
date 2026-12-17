FROM python:3.13-slim
WORKDIR /opt/agent
COPY pyproject.toml README.md ./
COPY src ./src
COPY evals ./evals
COPY examples/cn-match.json ./examples/cn-match.json
RUN pip install --no-cache-dir ".[models,storage]" && useradd --create-home agent && mkdir var && chown agent var
ENV LOL_DATA_DIR=/opt/agent/var
USER agent
VOLUME ["/opt/agent/var"]
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"
CMD ["uvicorn", "lol_agent.app.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
