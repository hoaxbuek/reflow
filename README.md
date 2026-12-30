# Reflow · 英雄联盟国服赛后复盘 Agent

[![CI](https://github.com/hoaxbuek/reflow/actions/workflows/ci.yml/badge.svg)](https://github.com/hoaxbuek/reflow/actions/workflows/ci.yml)

聚焦**单局赛后复盘**的证据驱动 Agent：直连本机国服 League Client（LCU / SGP / Replay API）或导入对局 JSON / `.rofl` / 短片，以严格事实分层、模式硬隔离 RAG、句级核验流式输出与数值接地校验，回答每一分钟的对局与打法问题。

![Reflow 架构](docs/images/architecture.png)

完整架构说明见 [`docs/architecture.md`](docs/architecture.md)，部署与运维边界见 [`docs/operations.md`](docs/operations.md)。

---

## 核心特性

1. **国服客户端只读接入与用户隔离缓存**（`data_sources/cn/`）
   - Windows 本机通过 `NtQueryInformationProcess` 自动发现客户端凭证（单飞锁 + 5 秒成功缓存 / 失败冷却防风暴）、校验证书 `riotgames.pem`，并经腾讯 SGP 白名单补齐官方分路与海克斯已选强化。
   - 逐分钟时间线与战绩按 `用户 + 账号` 隔离缓存至 `match-history.sqlite3`；`.rofl` 离线时仅回退当前令牌用户绑定的缓存。
2. **模式硬隔离分层 RAG + 只读 SQLite 统计仓**（`domain/knowledge_base.py`、`rag/`）
   - 按对局 `queue_id` 确定性路由至 `ranked`、`normal`、`aram`、`aram_mayhem` 四个逻辑知识库，0 命中只在本库重试，彻底杜绝大乱斗/峡谷/海克斯攻略串库。
   - `rag/tree.py` 动态构造当前子树非空分支目录供 `reconsider` 二次重路由；`rag/stats_store.py` 以 `?mode=ro` 只读查询 `stats.sqlite3`（OP.GG 对位/出装、101 国服对位卡、海克斯强化统计），并通过 `scripts/fetch_rag_data.py`（SHA-256 校验 + 原子落盘）与 `LOL_RAG_DATA_DIR` 将 77 MB 大资产解耦出源码包与 Docker 镜像。
3. **事实分层 + 句/段级核验真流式 + 数值接地门禁**（`features/review/`）
   - 明确区分 `【官方事实】`、`【规则推算】`、`【位置代理】` 与 `【版本聚合非本局事实】`，并由 `ContextPacket` 按分区预算裁剪上下文。
   - SSE 流式接口（`POST /sessions/{session}/review/stream`）采用安全句/段边界缓冲：每块先过 `valid_inline_citations` 与 `grounded_quantities`（含带符号经济/补刀差、口语单位 `块`/`成`/`波兵` 以及 `cooldown_second` 冷却秒数分桶）才增量推送 `token`；中段不合规则立即截断模型流并下发 `reset_draft` 触发重写，重试耗尽回退确定性证据摘录。
4. **工程规范与安全防线**
   - `tests/unit/test_layers.py` 用 AST 静态校验锁死 `domain → rag/memory/tools → features → app` 单向依赖。
   - 全部业务接口（含 `/client/augments/icon`，前端改走带 Bearer 的 `fetch` Blob URL 防 429）统一受 Bearer/JWT 与主机/用户双维度限流保护；前端 `app/web/` 零 `innerHTML`。
   - 默认单机零依赖 `SQLite`，可选 `LOL_MEMORY_BACKEND=mysql-redis`（强制远程 MySQL TLS + `GET_LOCK` 会话互斥）。

---

## 目录结构

```text
src/lol_agent/
  domain/           对局模型、经济转折、第 M 分钟局势账本、模式与位置路由
  data_sources/cn/  国服 LCU / SGP / Windows 命令行探测 / Replay API / 时间线缓存
  rag/              分层检索、树路由、SQLite 只读统计仓（OP.GG / 101 / 海克斯）、外部数据路径
  features/
    review/         复盘服务、LangGraph 状态图、ContextPacket、句级核验流式与数值接地
    replay/         .rofl 时间线绑定与 MP4/WebM 短片多帧画面分析
  tools/            工具注册表、AST 沙箱高精度计算器、联网搜索、对局指标工具
  memory/           SQLite 与 MySQL+Redis 双后端、迁移脚本、轨迹持久化
  security/         Bearer/JWT 认证与双维度限流
  protocols/mcp/    FastMCP 只读服务端（lane_gold / search_notes）
  app/              FastAPI、CLI、MCP 与浅色单局前端（app.js / insights.js / replay.js / voice.js）
scripts/            fetch_rag_data.py 与 rag_data_manifest.json（SHA-256 资产同步）
evals/              检索基线、分模式路由基准、口语数值盲测、离线夹具回放与 CLI Harness
tests/              单元、集成、AST 分层门禁与 Node.js 前端契约测试
```

---

## 快速开始

### 1. 安装与准备运行时数据资产

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,models,mcp]"
```

从 GitHub Release 拉取并校验运行时大资产（`knowledge.json`、`stats.sqlite3`）：

```powershell
.\.venv\Scripts\python.exe scripts\fetch_rag_data.py `
  --source https://github.com/hoaxbuek/reflow/releases/download/v0.1.0-data `
  --data-dir .\var\rag-data `
  --manifest scripts\rag_data_manifest.json
$env:LOL_RAG_DATA_DIR = (Resolve-Path .\var\rag-data).Path
```

### 2. 离线体验（无需客户端与模型 Key）

```powershell
.\.venv\Scripts\lol-agent.exe review "15 分钟我落后多少？" --match examples/cn-match.json --minute 15
```

### 3. 启动 Web 工作台或国服伴生助手

```powershell
# 启动 Web 服务（Windows 本机伴生模式支持直连国服客户端）
.\.venv\Scripts\uvicorn.exe lol_agent.app.api:app --host 127.0.0.1 --port 8000 --workers 1

# 或命令行交互助手（自动同步近期战绩与逐分钟时间线）
.\.venv\Scripts\lol-agent.exe
```

### 4. Docker 容器运行（离线/导入对局与 RAG 后端）

```powershell
docker build -t lol-cn-agent .
docker run --rm -p 8000:8000 `
  -e LOL_RAG_DATA_DIR=/opt/agent/rag-data `
  -v "${PWD}\var\rag-data:/opt/agent/rag-data:ro" `
  lol-cn-agent
```

> 容器内 `127.0.0.1` 指向容器自身，不直连宿主机 League Client；直连国服客户端与 Replay API 请在 Windows 宿主机原生运行。

---

## 评测基准与验证

| 验证项 | 命令 | 实测结果 |
| --- | --- | --- |
| 代码静态检查 | `ruff check src tests evals` | **0 告警**（`E9` / `F` / `E501` 宽字符 120） |
| 单元与集成测试 | `python -m pytest -q` | **469+ passed**（含 AST 分层门禁与流式核验测试） |
| 前端契约测试 | `node --test tests/*.test.cjs` | **27 / 27 passed**（零 `innerHTML`） |
| RAG 检索与引用基线（70 题） | `python -m evals.retrieval_eval --fail-on-baseline` | `Recall@K = 0.9623`、`citation_grounded_rate = 1.0`、`abstention_rate = 1.0` |
| 模式隔离与路由基准（100 题） | `python -m evals.mode_kb_benchmark --fail-on-baseline` | 路由准确率 **`1.0000`**、跨库污染 **`0 / 100`**、`Recall@3 = 1.0000` |
| 冻结口语数值盲测（30 题 / 5 类） | `python -m evals.colloquial_grounding_eval` | 漏检率 **`14/15 (93.3%) → 2/15 (13.3%)`**、误拦率 **`1/15 (6.7%) → 0/15 (0.0%)`**（残余 2 条为无数字定性词 `半血`/`残血`） |
| 确定性 Harness 套件 | `python -m evals.harness run --suite all --profiles deterministic --fail-on-error` | **全部通过**（CI 同步在 Docker 只读挂载镜像内验证） |

环境变量配置模板见 [`.env.example`](.env.example)，MySQL/Redis 多实例记忆配置与排障见 [`docs/operations.md`](docs/operations.md)。
