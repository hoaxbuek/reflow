# Reflow 架构

![Reflow 架构](images/architecture.png)

视觉版源文件：[`docs/architecture.html`](architecture.html)。当前架构聚焦**单局赛后复盘**；多局趋势、对比、周报、训练目标、跨会话画像、分享、高光卡片、实时陪练和网页 Harness 已于 2026-12-23 移除。

## 主线

```mermaid
flowchart LR
    A[League Client / LCU 只读] --> B[时间线同步与用户隔离缓存<br/>match-history.sqlite3]
    R[.rofl / MP4 / WebM] --> C[回放时间线或画面分析]
    B --> D[Evidence / 逐分钟快照与事件]
    C --> E[Review Service]
    D --> E
    J[FastAPI Web + CLI] --> E
    E --> F[LangGraph<br/>plan → 计划审批 → tools → report]
    F --> G[对局工具与位置/模式 RAG<br/>domain / tools / rag]
    F --> H[citations<br/>引用归属与数值接地校验]
    E --> K[会话检查点 / 计划审批 / 轨迹<br/>SQLite 或 MySQL + Redis]
    L[浅色单局工作台<br/>app.js / insights / replay / voice] --> J
    M[离线评测脚本 evals/ 与 CLI Harness] --> E
```

## 数据与运行链路

1. **输入与缓存**：`data_sources/cn/` 通过本机 LCU 只读接口获取账号、近期战绩与逐分钟时间线，按 `用户 + 账号` 归属写入 `match-history.sqlite3`（含 `history_owners` 映射）。`.rofl` 入口在线 LCU 优先，离线时只回退当前令牌用户绑定的缓存（`timeline_source="cache"`）。
2. **统一复盘入口**：`features/review/service.py` 同时服务网页、CLI 和离线评测：校验会话锁与用户归属、恢复检查点、解析已绑定的 `replay_refs`、记录 trace 与任务笔记。
3. **LangGraph 执行**：`plan` 生成计划，仅在 `review_plan=True` 时进入 `approve_plan` 中断审批；随后 `choose → execute` 调用注册工具，必要时 `reconsider` 补查一次，最后 `report` 生成回答。回答长度按问题档位分级：默认 420 字速览，问题含「详细/展开/深入」等措辞时切换到 2400 字结构化复盘（总评、关键节点、训练清单，`analysis.py` 的 `answer_profile`，配 `prompts/interpret_detailed.v1.md`），接地校验对所有档位一致。不再有 `approve_goal` 节点或跨会话画像注入。
4. **多模式知识库与位置融合 RAG**：`domain/knowledge_base.py` 按队列/模式路由到 `ranked`、`normal`、`aram`、`aram_mayhem` 四个逻辑库（`Note.modes` 显式成员标签，原生条目按 `Note.modes` 独立标注，全库 `knowledge.json` 共 8508 条原始笔记（检索切块后 8516 块），其中 7210 条为位置池由名册 CSV（OP.GG mainstream roles）驱动生成的全量英雄对位矩阵，173 个英雄全覆盖：排位 C(n,2) 组合对、匹配另含镜像对局。另有版本化统计与快照数据层 `src/lol_agent/rag/stats.sqlite3`（SQLite 只读仓储 `OpggStore`/`Lol101Store`/`Hex101Store` 按主键查询，运行时已不再读取旧版按版本拆分的大 JSON 快照文件）：`opgg_*` 表存 OP.GG 26.24 的 13652 条对位胜率与 264 条出装/符文/加点数据，`lol101_*` 表存 101 `16.23`/`16.24` 共 4790 张对位攻略卡，`hex_*` 表存 101 海克斯强化统计；OP.GG 对位/出装数据由 `evals/build_patch_data.py` 解析 CSV 后直接写入 `opgg_*` 表（`build()` 只返回 payload 不再另写大 JSON），检索时按本局 patch 合成为「版本对位数据」与「版本出装参照（己方+对手）」证据，不进入 `knowledge.json` 检索池），0 命中只在本库重试、不跨库借笔记；`special`/`custom` 禁止借用峡谷策略笔记并给出可引用边界上下文；问题措辞或注入不能覆盖本局队列模式（无对局或队列未知时可按问题明确指定模式选库）。知识库按「模式 → 位置 → 英雄对位 → 子库」多级组织：模式与位置（`Note.positions` 标签 + `role/` 前缀隐式位置）由对局事实或问题措辞确定性解析；英雄维度由 `Note.champions` 标签承载——带英雄标签的笔记只在标签全部命中本局双方英雄时可见（Data Dragon 官方数据提供 id→中文名映射，位置上下文会写出对位双方英雄名），检索结果通过 `matchup_hits` 自动附带双方对位资料；子库分支（`baselines` 健康基准、`signatures` 失败签名、`roles` 位置职责、`methods` 模式方法、`review` 口径）由路由 Agent 依据 `rag/tree.py` 生成的树清单选择——清单只包含当前子树内非空分支，模型看不到也无法路由到子树之外。`ref/` 参照层默认不进常规检索池，仅经子库选择可达；位置已知时工具自动附带一条位置匹配的基准笔记（`baseline_hits`，与 `focus_hits` 同构）。证据不足时 reconsider 节点升级为 KB 重路由：可对已完成的知识检索换分支带新查询再查一次（受 `max_rounds` 上限约束）。行为由 `mode_kb_benchmark`、`kb_route` 事件与单元/集成测试共同把关。`ranked`/`normal` 保留 `role_context` 位置指标与 `focus_hits`（焦点补充也在本库内检索），ARAM 用去人为阈值的 `mode_review_context`；各库复盘清单放进 `ContextPacket.game_modes` question 上下文而不混入 `sources`。前端在回答内展示「知识库来源」徽标。
5. **回答可信校验与分段核验流式**：引用必须属于本轮 `ContextPacket.sources`，数值与方向由 `citations.grounded_quantities` 核对。非流式分支仍走 `with_structured_output`（schema + citations + 全文数值接地）。网页 SSE 流式分支消费 `chat.stream` 时采用安全句/段边界缓冲：遇 `\n` 或 `。`/`！`/`？` 且不在 `[...]` 内、标点后的 `[来源ID]` 闭合括号已到齐（无未闭合 `[`）才切块；尚未附引用的分句先留在缓冲，与后续带引用分句合并核验或在流结束时统一核验。每个候选块先过 `valid_inline_citations` 与 `grounded_quantities`（引用集合取该块内 `[来源ID]`）且累计长度不超档位上限（速览 420、海克斯卡 680、详细 2400 字符）才立即调用 `on_token` 增量推送，未通过块绝不推送。一旦某块失败立即关闭本轮模型流（不再读取错稿尾部）：若本轮已推送过 token，先回调 `on_reset` 发出 `reset_draft`，再携带上一轮错稿（`AIMessage`）与反馈重写。尝试总次数：速览/海克斯最多 3 次（至多 2 次重写），详细档最多 2 次（至多 1 次重写）；重试耗尽或模型流异常回落到 `nodes.report` 的确定性证据摘录兜底。前端收到 `reset_draft` 清空临时气泡，收到 `done` 始终以 `done.result.answer` 作为最终权威文本渲染。注意口语化中文数值存在校验盲区（见下文「部署拓扑与已知边界」），不得把流式门禁理解为对一切中文数字幻觉的 100% 拦截。
6. **离线评测保留在命令行**：`evals/fixture_replay.py` 回放 `同步 → 缓存 → 单局复盘 → 同会话追问`；`evals/retrieval_eval.py` 跑原 70 条 RAG 基线；`evals/mode_kb_benchmark.py` 跑 100 条分模式构建集与 32 条冻结 held-out 盲测（报告真实泛化 Recall@3 0.7917 并保留 6 条失败，跨库违规为 0）；`evals/mode_model_acceptance.py` 跑 5 场景真实模型冒烟（保留演进历史与 1 条 URF 被数值校验拦截的失败）；`evals/harness.py` 跑确定性/模型故障注入。玩家网页不加载 Harness 代码。

## SSE 事件协议（`POST /sessions/{session}/review/stream`）

除 `: ping` 心跳注释行（每 15 秒无事件发送一次）外，每帧均为 `data: {JSON}`：

| `type` | 字段 | 含义与客户端处理 |
| --- | --- | --- |
| `start` | — | 流已建立（排在最前） |
| `progress` | `stage`：`retrieving` / `drafting` / `verifying` / `retrying` | 阶段进度（连续同阶段去重，`retrying` 必发）；前端只更新状态文案，不写入草稿 |
| `token` | `text` | 已通过句/段级引用与数值核验的文本块；客户端追加到临时草稿气泡 |
| `reset_draft` | `reason`：`too_long` / `unsupported_quantity` / `invalid_citation` / `fallback` | 先前推送的草稿作废重写；前端必须清空临时草稿气泡，不得保留残留文本 |
| `done` | `result`（含 `answer`、`citations`、`trace_id` 等） | 最终权威结果（排在最后）；前端删除临时气泡并用 `result.answer` 正式渲染 |
| `error` | `status`、`message`、可选 `trace_id` | 失败终止帧（409 会话冲突、422 参数/来源错误、500 内部错误等） |

## 部署拓扑与已知边界

- **本地 Windows 客户端伴生模式**：服务直接跑在运行 League Client 的 Windows 用户会话下（`uvicorn ... --host 127.0.0.1 --workers 1`）。支持 lockfile 读取或 PowerShell `Get-Process` 自动发现 LCU（无 lockfile 自动探测有单飞锁 + 5 秒成功缓存 + 5 秒失败冷却，防并发图标/战绩请求引发子进程风暴）；支持 SGP 官方分路/已选强化补齐、本机 Replay API `/replay/client/*`（状态/跳转/录制）以及 `.rofl` 在线时间线绑定；代码内 `LeagueClient.live_game`/`_live_client_data` 还支持 `127.0.0.1:2999` Live Client Data 读取（注意 `/client/live` HTTP 接口本身已删除）。所有 `/client/*` 接口（含 `/client/matches/{id}/augments` 与 `/client/augments/icon`）均要求 Bearer 并受 `identity` 限流（每主机 60 次/分、每用户 30 次/分）。
- **Linux 容器后端模式**：容器内 `127.0.0.1` 指向容器自身，且 `os.name != "nt"` 时 `credentials(None)` 直接拒绝自动探测、不会调用 PowerShell。因此容器后端**不直连宿主机 League Client**，只支持离线/导入对局数据（网页上传对局 JSON、`.rofl` 绑定当前用户已缓存时间线回退、MP4/WebM 短片分析、已缓存对局复盘与 RAG 问答）；客户端离线的 `/client/*` 接口返回 503 安全错误。
- **为什么保留 MySQL/Redis 可选层与单机精简**：默认 `memory_backend="sqlite"` 零外部服务（`sessions.sqlite3` 检查点、`players.sqlite3` 审批/轨迹、`match-history.sqlite3` 缓存），单机直接启动即可。`LOL_MEMORY_BACKEND=mysql-redis` 面向多实例/多租户共享状态（Redis 存 LangGraph 检查点、MySQL 存审批与轨迹，供跨进程路由与横向扩容）。单机不要启动 `compose.memory.yaml`，保持默认 `sqlite` 且 `--workers 1`。
- **77 MB 静态资产解耦（分两步平滑过渡）**：运行时通过 `LOL_RAG_DATA_DIR` 指定外部 `knowledge.json` / `stats.sqlite3` 目录（未设时回退包内 `src/lol_agent/rag/`）；`scripts/fetch_rag_data.py` 支持从 Release URL、本地目录或 `.zip` 拉取并强制 SHA-256 校验后原子落盘，`scripts/rag_data_manifest.json` 保存两份资产的预期 SHA-256。`pyproject.toml` 已将 `rag/knowledge.json` 与 `rag/*.sqlite3` 排除出 wheel（其余 5 个小字典 JSON 仍随包分发）；Docker 采用运行时只读挂载（默认 `ENV LOL_RAG_DATA_DIR=/opt/agent/rag-data`，运行容器时把外部数据目录以 `:ro`/`readonly` 挂到该路径）。当前源码树 `src/` 内原文件暂未移出（移出属独立确认步骤）；测试与评测脚本已统一经 `knowledge_json_path()`/`load_review_notes` 取知识库，无 `src/.../knowledge.json` 硬编码。CI 优先用仓库变量 `RAG_DATA_RELEASE_URL` 拉取数据，过渡期源码树尚有包内数据时则从源码复制并校验到 runner 临时目录供测试与容器挂载使用。`knowledge.json` 不迁 FTS5：现有检索依赖 Python 自定义分词 `_index_terms` 与内存打分/树路由，FTS5 默认分词器会改变中文召回并冲击 `retrieval_eval` 冻结基线（详见 `docs/operations.md` 评估方案）。
- **已知局限与口语数值盲测基线（`evals/colloquial_grounding_eval.py` + 冻结集 `evals/colloquial_grounding_cases.json`，30 题 / 5 类各 3 对）**：
  - 改进前基线（仅标准单位词表、未区分冷却秒数与通用秒数）：漏检率 **14/15（93.3%）**，误拦率 **1/15（6.7%）**（`大招冷却还差 5 秒` 被 `还差` 判为 `second/gap/5` 导致误拦）。
  - 通用词表与冷却秒数分桶后（扩展 `块`/`成`/`波兵`、允许 `快`/`多` 口语概数并规避 `一块` 误伤、技能/召唤师技能冷却统一归入 `cooldown_second`）：漏检率降至 **2/15（13.3%）**，误拦率 **0/15（0.0%）**；`fuzzy_gold`、`skill_cooldown`、`approx_ratio`、`wave_colloquial` 四类均为 0 漏检、0 误拦。
  - 残余边界（2 条漏检，均保留在冻结集中不做特例硬编码）：`半血`、`残血` 等**不含数词的定性血量词**不在正则数值校验器职责范围内，仍需依赖视觉/语义核验或「无画面核验」约束提示。

## 前端与安全

- 前端位于 `app/web/`，浅灰白画布 + 青绿强调：`app.js` 负责对局、经济图、关键时刻、分钟检查器与 AI 教练，`insights.js` 负责散金/全队/死亡地图/对位知识，`replay.js` 负责回放导入与短片，`voice.js` 提供可选浏览器语音。
- `security/` 提供 Bearer/JWT 校验与按主机、按用户限流；时间线缓存与轨迹查询都按用户隔离，无只读分享旁路。
- `GET /client/augments/icon` 虽返回 `<img>` 可展示的图片，但前端**不**把该接口 URL 直接放进 `src`，而是带 `Authorization: Bearer` 调 `fetch` 拉取 Blob 后赋 `URL.createObjectURL`（最多缓存 128 个 objectURL，LRU 淘汰与 `pagehide` 时 `URL.revokeObjectURL`）；只为最多 4 张主卡发图标网络请求（同路径在飞去重），双方标签仅复用已缓存 Blob，避免 40+ 并发请求自触发每用户 30 次/分限流（429）。
- 数据默认落在配置的 `data_dir`；SQLite 用于单机，`LOL_MEMORY_BACKEND=mysql-redis` 时审批与轨迹写 MySQL、图检查点写 Redis。

## 验证入口

- `ruff check src tests evals`（配置 `select = ["E9", "F", "E501"]`、`line-length = 120`，无全局 `noqa`）：实测 `All checks passed!`（0 告警）。
- `python -m pytest -q`（含 `tests/unit/test_layers.py` AST 分层门禁）：核心复盘、LCU、缓存隔离、回放（含 ROFL 离线回退）、多模式知识库隔离与位置融合、流式句级核验与重试/降级、图标鉴权限流与 LCU 冷却、数据路径与拉取校验、计划审批与 CLI Harness 回归（2026-12-30 实测 **459 passed, 3 skipped**，3 skipped 为未设 `LOL_TEST_DATABASE_MEMORY_ENV` 的 MySQL/Redis 测试；设置 `LOL_RAG_DATA_DIR` 指向外部同步目录复跑同为 459 passed, 3 skipped）。
- `node --test tests/*.test.cjs` 与 `node --check src/lol_agent/app/web/*.js`（实测 **27 pass / 0 fail**；`app.js`/`insights.js` 零 `innerHTML`）。
- `python -m evals.fixture_replay`、`python -m evals.retrieval_eval --fail-on-baseline`（70 题门禁退出码 0，Recall@1 `0.8491`、Recall@K `0.9623`、引用有效率 `1.0`；报告 `passed:false` 为严格逐题全过标志，基线本身即如此，门禁按 `minimums`/`maximums` 判定）、`python -m evals.mode_kb_benchmark --fail-on-baseline`（100 题门禁退出码 0，路由 `1.0`、跨库违规 `0`（0/100）、Recall@1 `0.9125`、Recall@3 `1.0`）、`python -m evals.harness run --suite all --profiles deterministic`。
