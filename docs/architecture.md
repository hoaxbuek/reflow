# Reflow 架构

![Reflow 架构](images/architecture.png)

## 主线

```mermaid
flowchart LR
    A[League Client / LCU] --> B[时间线同步与缓存<br/>match-history.sqlite3]
    R[.rofl / MP4 / WebM] --> C[回放分析]
    B --> D[Evidence / 对局快照]
    D --> E[Review Service]
    E --> F[LangGraph<br/>plan → tools → answer → citation]
    F --> G[工具与知识<br/>domain / RAG / MCP]
    E --> H[训练目标]
    B --> I[趋势 cache-first]
    B --> P[多局对比 / 周报 cache-first]
    L --> Q[离线夹具回放<br/>evals/fixtures/lcu]
    Q --> B
    C --> E
    J[FastAPI Web + CLI] --> E
    E --> K[SQLite 或 MySQL + Redis]
    E --> L[HMAC 分享 / 限流]
    M[浅色前端工作台] --> J
    N[Agent Harness] --> O[多模型报告]
```

## 数据与运行链路

1. `data_sources/cn/` 通过本机 LCU 读取账号、近期战绩和逐分钟时间线，按 `用户 + 账号` 归属写入 `match-history.sqlite3`，并保存战绩摘要供趋势页离线读取。
2. `features/review/service.py` 统一承接 CLI 与 FastAPI 请求：恢复会话检查点、记录 trace 与任务笔记、执行审批幂等，并调用 LangGraph 图。
3. `features/review/graph.py` 按“计划 → 审批 → 工具 → 回答 → 引用”执行；`tools/` 与 `rag/` 输出可回查的证据和引用。
4. `features/training/` 保存补刀、对位经济和死亡数目标，并按游戏账号核对后续三场同位置对局；AI 教练的自由文本备注单独保存。
5. `features/trends/` 优先读取缓存战绩与时间线，客户端关闭时也能展示趋势；只有没有缓存时才连接 LCU 补齐并写回。
6. `features/evaluation/` 运行 Harness 套件，并与确定性和多模型 profile 的结果并排比较。
7. `app/share_api.py` 使用 HMAC 只读分享令牌，令牌携带缓存归属，读取分享时直接查本地时间线，不要求分享者保持客户端在线。
8. `features/compare/` 与 `features/reports/` 只读缓存战绩和时间线，提供 2–3 局逐分钟对比（确定性差异 + 证据编号）、周报（趋势、训练目标进度、重复弱点和 Markdown 导出）；数据缺失时明确说明而不推断。
9. `data_sources/cn/fixture_client.py` 复用正式 `LeagueClient` 解析逻辑并替换 HTTP 传输；`evals/fixtures/lcu/` 与 `evals/fixture_replay.py` 让同步、复盘、趋势、训练目标、周报和对比在无客户端时端到端回放。`evals/retrieval_eval.py` 对固定问题集离线评估检索 Recall@K/MRR、引用准确性与拒答。

## 前端与安全

- 前端位于 `app/web/`，使用浅灰白画布 + 青绿色强调；`app.js` 负责对局、分钟检查器和 AI 教练，`insights.js` 负责散金/死亡地图等洞察，`replay.js`、`training.js`、`trends.js`、`compare.js`、`weekly.js`、`harness.js` 各管一个视图，周报支持 Markdown 导出和打印样式。
- `security/` 提供 Bearer/JWT 校验、限流、HMAC 分享签名和只读约束。
- 数据默认落在 `var/`；SQLite 用于本地单机，`LOL_MEMORY_BACKEND=mysql-redis` 时目标、审批、玩家记忆和轨迹写 MySQL，图检查点写 Redis。

## 验证入口

- `python -m pytest tests -q`：核心服务、LCU、时间线、回放、训练、趋势、对比、周报、夹具回放、分享与 Harness 回归。
- `node --test tests/*.test.cjs`：前端端点、视图契约、趋势与 Harness 重试检查；`node --check` 检查全部前端脚本语法。
- `python -m evals.harness` / 网页 Harness 视图：质量、延迟和故障恢复对比。
- `python -m evals.fixture_replay`：离线 LCU 夹具端到端回放；`python -m evals.retrieval_eval --fail-on-baseline`：RAG 检索与引用评测（报告见 `evals/retrieval_report.md`）。
