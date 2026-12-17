# 运行手册

## 离线故障验收

运行 `python -m pytest -q tests/integration/test_offline_acceptance.py` 可复现工具读取超时及重试、模型参数异常、审批重放、独立进程恢复和跨用户恢复请求。测试使用临时 SQLite 并检查用户可见结果、数据库状态与 JSON 日志。无须访问模型服务。

自动化调用必须保存暂停响应中的 `pending[].approval_id`，恢复或重试时将同一编号放入 HTTP 请求体或 CLI 的 `--approval-id` 参数。过期或已完成的审批返回冲突，HTTP 响应头 `X-Trace-Id` 可用于查找 `request_rejected` 事件。

## HTTP 与容器

在 `.env` 为每位玩家配置独立的高熵 Bearer 令牌，格式见 `.env.example`。使用单个 worker 运行，保持同会话串行。普通接口在鉴权前按客户端地址限流，每分钟 60 次，鉴权后每用户每分钟 30 次。状态轮询使用独立限额。

```powershell
.\.venv\Scripts\python.exe -m uvicorn lol_agent.app.api:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

`GET /health` 查看进程状态。`POST /sessions/{session}/review` 接收问题、对局 JSON 和可选计划。`POST /sessions/{session}/review/stream` 通过 SSE 通知开始、完成或错误，等待期间发送 `: ping` 心跳。模型正文通过引用校验后才以 `token` 事件发送。校验失败时直接返回依据工具结果生成的复盘。`POST /sessions/{session}/resume` 接收 `{"approve":true,"approval_id":"暂停响应中的编号"}`，审核计划时可附上修改后的 `plan`。这些接口都需要 Bearer 令牌。接口 schema 见本地服务的 `/docs`。本机启动使用环回地址，公网入口需要部署方提供 HTTPS、请求体大小限制和入口防刷。

读取已登录国服客户端时，使用 `GET /client/status` 检查连接、`GET /client/matches?limit=10` 获取近期战绩、`GET /client/matches/{game_id}` 获取用于复盘的逐分钟时间线；对位不明确时给最后一个接口追加 `?opponent_id=敌方参赛编号`。三个接口都需要 Bearer 令牌，近期战绩实时读取，单局时间线优先读缓存、缺失时补拉。服务必须与客户端运行在同一台 Windows 电脑上并直接在本机启动，不能使用 Docker 容器内的环回地址代替宿主机客户端。客户端未启动、未进入大厅或接口不可用时会返回 503 及安全错误说明，PUUID 不会出现在响应中。自动检测不到连接参数时，可在 `.env` 将 `LOL_LOCKFILE` 设置为本机 `LeagueClient\lockfile` 的完整路径后重启服务。

其余能力同样通过 Bearer 令牌访问：`GET /trends?limit=20` 读取缓存的近期战绩摘要和时间线，客户端关闭时仍可用，仅在缓存里没有该用户的战绩时才连接客户端补拉一次；`GET /compare?game_ids=a,b`（或 `POST /compare`）对比 2–3 场已缓存对局，缺少缓存时才尝试补拉；`GET /reports/weekly?limit=10` 基于缓存生成趋势、训练目标进度、重复弱点与 Markdown，数据缺失时返回说明而非报错；`/training/goal` 读取、设置和清除训练目标（旧的 `/training/cs-goal` 路径等价保留）；`/memory/profile` 读写玩家记忆；`/harness/suites`、`POST /harness/runs`、`GET /harness/runs/{run_id}` 运行评测任务，状态轮询使用独立的 120 次/分钟额度；`/shares` 与 `/shares/{token}` 生成和读取只读分享；`/knowledge/matchup` 查询对位知识；`/replay/*` 处理回放文件、客户端回放与本机录屏。前端脚本为 `app/web/` 下的 `app.js`、`timeline.js`、`insights.js`、`replay.js`、`harness.js`、`training.js`、`trends.js`、`compare.js` 和 `weekly.js`。

离线验收可运行 `python -m evals.fixture_replay` 用 `evals/fixtures/lcu/` 的录制响应回放同步、复盘、趋势、训练目标、周报与对比；`python -m evals.retrieval_eval --fail-on-baseline` 校验检索与引用基线与 `evals/retrieval_report.md`。

```powershell
docker build -t lol-cn-agent:0.1.0 .
docker run --rm --env-file .env -e LOL_DATA_DIR=/opt/agent/var -p 127.0.0.1:8000:8000 -v lol-agent-data:/opt/agent/var lol-cn-agent:0.1.0
```

镜像以普通用户运行，健康检查访问本机 HTTP。GitHub Actions 在提交和 PR 时运行测试、评测基线和镜像构建。发布目标、部署凭据和生产流量切换由部署环境配置。

HTTP 也支持受信任身份服务签发的 HS256 JWT。配置共享密钥、签发者和受众后，服务校验签名、过期时间、issuer 和 audience，并将 subject 作为用户标识。签发服务与应用共享的密钥应使用独立的高熵随机值。

## MySQL 和 Redis 记忆

设置 `LOL_MEMORY_BACKEND=mysql-redis`，并在 `.env` 配置 `LOL_MYSQL_PASSWORD` 和 `LOL_REDIS_PASSWORD`，其余连接参数见 `.env.example`。`docker compose -f compose.memory.yaml up -d --wait` 启动本机 MySQL 8 和 Redis 8：`LOL_MYSQL_PORT` 与 `LOL_REDIS_PORT` 控制宿主机映射端口（默认 13306 和 16379），应用默认使用相同端口；设置 `LOL_REDIS_URL` 时优先于 `LOL_REDIS_PORT`，连接远程 MySQL 必须设置 `LOL_MYSQL_SSL_CA`。MySQL 保存训练目标、玩家记忆、审批记录和会话轨迹，Redis 保存 LangGraph 检查点。已有 SQLite 数据可停止写入后运行 `lol-agent migrate-memory` 导入，再启动服务。

## SQLite 与恢复

`match-history.sqlite3` 保存国服时间线缓存（`timeline_games`、`timeline_frames`）、近期战绩摘要（`matches`）以及用户到账号缓存命名空间的映射（`history_owners`）。趋势接口优先读取这些缓存，客户端关闭时仍能展示已同步的对局。`sessions.sqlite3` 保存 LangGraph 检查点，用户与会话共同决定 thread ID。应用使用最近 6 轮问答并向工具选取节点提供最近 3 轮。`players.sqlite3` 保存训练目标、玩家记忆、审批结果、会话访问时间和会话轨迹（`reflow_session_traces`）。一次审批的审计和目标写入在同一事务中提交，同一操作重放复用操作 ID。[SQLite 检查点参考](https://reference.langchain.com/python/langgraph.checkpoint.sqlite/SqliteSaver)

备份或还原前停止写入，整体复制数据卷（包含 SQLite 的 WAL 和 SHM 文件，以及 `match-history.sqlite3` 缓存）。启动时检查 `players.sqlite3` 的 `PRAGMA user_version`，按顺序执行 `memory/migrations/001.sql`（facts、sessions、approvals）和 `002.sql`（`reflow_session_traces` 表及索引）升级到版本 2；遇到未知版本会拒绝启动。MySQL 模式通过 `reflow_schema_migrations` 记录并执行对应的 `mysql_001.sql` 和 `mysql_002.sql`。恢复时使用与备份匹配的应用版本和整套数据文件。

`lol-agent --user player1 forget-goal` 删除当前游戏账号的结构化训练目标和 AI 备注；客户端不可用时只清除 AI 备注并返回提示。`lol-agent --user player1 --session bot forget-session` 删除该会话的整个检查点历史。若要求清除历史中曾出现的目标文字，需要同时删除相关会话。离线运行 `lol-agent prune` 清理超期会话、目标、审批记录和轨迹，保留期由 `LOL_RETENTION_DAYS` 设置，默认 30 天。服务会在再次访问过期会话时清空旧检查点；持续清理闲置数据需由运维安排定期执行 prune。

## 日志与排障

节点耗时、工具状态、请求结果和供应商返回的 token 用量写入标准错误，按 `trace_id` 关联。用户与会话使用摘要；应用事件不写入原始问题、目标或令牌。配置每百万 token 的输入和输出价格后，usage 事件包含估算模型成本。嵌入服务的计费应单独核对。

```powershell
Get-Content run.jsonl | .\.venv\Scripts\python.exe -m lol_agent.observability.monitor --cost-limit 5 --error-rate 0.1 --failure-limit 3
```

将一个观察时段内的事件传入监控命令。它输出总成本、平均请求耗时、工具错误率与告警，触发告警时退出码为 1，便于接入现有通知系统。

| 现象 | 检查与处置 |
| --- | --- |
| 401 或 429 | 检查 Bearer 令牌映射或等待限流窗口过去 |
| 409 | 同一用户、同一会话恢复待审批任务，或选用新的会话名 |
| 报告缺少快照 | 在输入中检查指定分钟的双方累计经济。相邻分钟不作插值 |
| 查不到某版本 | 检查本地知识库的 patch 值和文本来源；匹配后重启服务 |
| 模型降级 | 用 trace_id 查找 fallback 和异常类别，核对供应商集成包、模型、密钥与网络 |
| 数据库锁或只读 | 检查卷权限、可用空间和 worker 数。停服后再备份、清理或恢复 |
