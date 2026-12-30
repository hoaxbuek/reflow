# 运行手册

## 离线故障验收

运行 `python -m pytest -q tests/integration/test_offline_acceptance.py` 可复现工具读取超时及重试、模型参数异常、审批重放与编号不匹配、独立进程恢复和跨用户恢复请求。测试使用临时 SQLite 并检查用户可见结果、数据库状态与 JSON 日志，无须访问模型服务。

自动化调用必须保存暂停响应中的 `pending[].approval_id`，恢复时把同一编号放入 HTTP 请求体或 CLI 的 `--approval-id` 参数。过期、已完成或不属于当前用户的审批返回冲突（HTTP 409），响应头 `X-Trace-Id` 可用于查找 `request_rejected` 事件。

## HTTP 与容器

在 `.env` 为每位玩家配置独立的高熵 Bearer 令牌，格式见 `.env.example`。使用单个 worker 运行，保持同会话串行。普通接口按客户端地址限流（每分钟 60 次）并按令牌映射用户限流（每分钟 30 次）。

```powershell
.\.venv\Scripts\python.exe -m uvicorn lol_agent.app.api:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

保留的 HTTP 接口：

- 健康与复盘：`GET /health`；`POST /sessions/{session}/review`；`POST /sessions/{session}/review/stream`（SSE 分段核验流式，含 `: ping` 心跳与 `progress`/`token`/`reset_draft`/`done`/`error` 事件，协议见下节）；`POST /sessions/{session}/resume`（审核 `review_plan`）；`GET /sessions/{session}/trace`。除 `/health` 与挂载的静态页面资源外都需要 Bearer。
- 客户端对局与强化：`GET /client/status`、`GET /client/matches?limit=10`、`GET /client/matches/{game_id}`（可加 `?opponent_id=编号`）、`GET /client/matches/{game_id}/augments`、`GET /client/augments/icon?path=...` 全部挂 `Depends(identity)`，要求 Bearer 并计入 `api` 组限流（每主机 60 次/分、每用户 30 次/分）。客户端接口要求服务与 League Client 运行在同一台 Windows 电脑上直接启动（不能依赖 Docker 容器内环回地址访问宿主机客户端）。客户端离线时返回 503 与安全错误说明，不返回 PUUID。lockfile 自动探测失败时可在 `.env` 配置 `LOL_LOCKFILE`。
- 回放与知识：`POST /replay/file-analysis`（`.rofl` 时间线绑定，在线 LCU 优先、用户隔离缓存回退，返回 `timeline_source` 为 `lcu` 或 `cache`）；`POST /replay/analyze`（MP4/WebM 短片分析）；`/replay/client/*`（本机 Replay API 检测、跳转、录制；除 Bearer 外还要求 HTTP 请求来源为 `127.0.0.1`/`::1` 回环地址，否则 403）；`GET /knowledge/matchup`（对位知识）。
- 前端只加载 `app/web/` 下的 `app.js`、`timeline.js`、`insights.js`、`replay.js` 和 `voice.js`。HTML/JS/CSS 响应带 `Cache-Control: no-cache`。

以下旧接口已删除，GET 请求返回 404：`/trends`、`/training/goal`、`/training/cs-goal`、`/compare`、`/reports/weekly`、`/memory/profile`、`/harness/*`、`/client/live`、`/shares*`、`/matches/{game_id}/highlights`、`/matches/{game_id}/recap-card`。

### 强化图标与 LCU 自动探测防护

- `GET /client/augments/icon?path=...`：仅允许 `/lol-game-data/assets/` 前缀、`.png` 后缀，拒绝 `..`、反斜杠、协议、查询串或 `#`（非法 400）；未带有效 Bearer 返回 401（鉴权失败前不会连接 LCU）；触发每用户 30 次/分或每主机 60 次/分返回 429；LCU 未提供图片返回 404，LCU 不可达返回 503。合法返回 `image/png` 与 `Cache-Control: private, max-age=86400`，服务端有锁保护 512 张内存 LRU。
- 前端图标渲染：`insights.js` 用带 `Authorization: Bearer` 的 `fetch` 拉取 Blob，再用 `URL.createObjectURL` 赋给 `img.src`（全程零 `innerHTML`）。缓存上限 128 个 objectURL，LRU 淘汰及 `pagehide` 时调用 `URL.revokeObjectURL` 防内存泄漏；同一路径在飞请求复用同一 Promise。为避免 10 人 40+ 标签并发把 `identity` 的 30 次/分用户桶打满（自触发 429），网络请求只发给主卡图标（每局面板最多 4 个），双方标签只复用已缓存 Blob、未命中时保持纯文本+悬停提示；图标请求 401/429/失败时不回退裸 `src`，卡片名称/描述/胜率照常显示。
- LCU 自动探测（`lockfile is None` 且 Windows `os.name == "nt"`）：`lcu.auto_credentials()` 用全局锁做单飞，首个线程执行 `powershell.exe Get-Process` 探测期间并发调用阻塞等待并共享结果；探测成功后缓存凭据 5 秒（`_AUTO_CREDENTIALS_SUCCESS_TTL`），失败后缓存失败原因 5 秒冷却（`_AUTO_CREDENTIALS_FAILURE_COOLDOWN`）再允许重试。显式指定 `LOL_LOCKFILE` 时直接读文件，不启子进程、不受冷却缓存影响；非 Windows 平台不传 lockfile 直接报「请在运行客户端的电脑上指定 --lockfile」。

### SSE 流式事件协议（`POST /sessions/{session}/review/stream`）

除 `: ping` 心跳注释行（15 秒无事件发一次，客户端按非 `data:` 行忽略）外，每帧格式为 `data: <单行JSON>\n\n`：

| 顺序/事件 `type` | JSON 字段 | 说明与客户端义务 |
| --- | --- | --- |
| 首帧 `start` | `{"type":"start"}` | 连接与流建立确认 |
| `progress`（0 到多次） | `{"type":"progress","stage":"retrieving"\|"drafting"\|"verifying"\|"retrying"}` | 检索工具执行、开始起草、句块校验、准备重写阶段提示；连续同阶段去重（`retrying` 不省略）。前端仅更新状态文案（`chatMode`） |
| `token`（0 到多次） | `{"type":"token","text":"..."}` | 已通过句/段级 `valid_inline_citations` 与 `grounded_quantities` 且未超长度上限的文本块；前端追加到临时草稿 |
| `reset_draft`（0 到多次） | `{"type":"reset_draft","reason":"too_long"\|"unsupported_quantity"\|"invalid_citation"\|"fallback"}` | 之前推送的临时草稿作废重写（重试或异常降级前发出，仅在本轮确实推送过草稿时发送）。前端必须清空临时草稿文本/气泡 |
| 成功末帧 `done` | `{"type":"done","result":{...}}` | `result.answer` 是最终权威文本（可能为模型成稿或确定性证据兜底）；前端删除临时气泡并以 `result.answer` 正式渲染（含引用徽标） |
| 失败末帧 `error` | `{"type":"error","status":409\|422\|500,"message":"...","trace_id":"..."}` | 终止流（409 会话冲突、422 参数/来源错误、500 内部异常）；断连由服务端 `ReviewStream` 监听并触发 `cancellation` 取消模型流 |

句级切块细节：只在 `\n`、`。`、`！`、`？`（位于 `[...]` 外）且其后紧邻的 `[来源ID]` 括号已闭合时切块；流未结束时若切块末尾只是裸标点还会等下一 token 确认是否紧跟引用，避免把 `。[src]` 拆成无引用块误判。不含引用的分句不单独推送，留在缓冲与后续带引用分句合并核验（或流结束时统一核验）；含数值的分句块只用该块内的引用 ID 做数值接地。某句校验失败立即停止消费并 `close()` 当前模型流，坏块及其后文本绝不通过 `token` 发出。

离线验收可运行：

```powershell
# 夹具同步 → 缓存 → 单局复盘 → 同会话追问
.\.venv\Scripts\python.exe -m evals.fixture_replay
# RAG 检索与引用基线门槛（报告输出位置由参数指定）
.\.venv\Scripts\python.exe -m evals.retrieval_eval --report <目录>/retrieval.json --markdown <目录>/retrieval.md --fail-on-baseline
# 默认离线评测（CI 执行）与 CLI Harness（CI 在打包镜像中执行 --suite all）
.\.venv\Scripts\python.exe -m evals.run --report <目录>/eval-report.json
.\.venv\Scripts\python.exe -m evals.harness run --suite all --profiles deterministic --fail-on-error
```

```powershell
docker build -t lol-cn-agent:0.1.0 .
# -e LOL_RAG_DATA_DIR 必须显式给容器内路径：防止 --env-file .env 里写的 Windows 主机路径覆盖容器挂载目录
docker run --rm --env-file .env `
  -e LOL_RAG_DATA_DIR=/opt/agent/rag-data -e LOL_DATA_DIR=/opt/agent/var `
  --mount "type=bind,source=D:\rag-data,target=/opt/agent/rag-data,readonly" `
  -p 127.0.0.1:8000:8000 -v lol-agent-data:/opt/agent/var lol-cn-agent:0.1.0
```

镜像以普通用户运行，健康检查访问本机 HTTP。HTTP 也支持受信任身份服务签发的 HS256 JWT（校验签名、过期时间、issuer 和 audience，subject 作为用户标识）。

## 部署拓扑边界（本地 Windows 伴生 vs Linux 容器）

| 维度 | 本地 Windows 客户端伴生模式 | Linux 容器后端模式 |
| --- | --- | --- |
| 运行方式 | Windows 宿主机直接 `python -m uvicorn lol_agent.app.api:app --host 127.0.0.1 --port 8000 --workers 1`，与 League Client 同一用户会话 | `docker build` / `docker run`（镜像基于 `python:3.13-slim`，默认 `--host 0.0.0.0 --workers 1`） |
| 客户端连接 | lockfile 文件、`LOL_LOCKFILE` 或 PowerShell `Get-Process` 自动发现（带 5 秒成功/失败缓存与单飞锁） | 不支持直连宿主机客户端：容器 `127.0.0.1` 是容器自身，`os.name != "nt"` 时不做 PowerShell 自动发现；客户端类接口离线返回 503 |
| SGP 与官方分路/强化 | 可用（本机 LCU 会话取 SGP token，主机白名单内 `*.lol.qq.com`） | 无本机 LCU 会话时不可用 SGP；只能读已导入数据或用户隔离离线缓存（缓存中已合并的官方分路元数据仍可用） |
| 录像与实时画面 | `/replay/client/*`（`/replay/client/status`、`/seek`、`/record`，本机 Replay API 跳转/录制）、`.rofl` 在线时间线绑定、MP4/WebM `/replay/analyze`；代码内 `LeagueClient.live_game` 支持 `127.0.0.1:2999` Live Client Data 读取（`/client/live` HTTP 路由已删除） | 支持上传 `.rofl`（在线不可用时回退到 `history_owners` 绑定当前令牌用户的本地时间线缓存，`timeline_source="cache"`）、MP4/WebM 视觉短片分析（需配视觉模型） |
| 复盘与知识问答 | 全量支持（对局工具、局势账本、对位/101/海克斯库、RAG） | 支持导入/缓存对局与纯知识问答；`data_sources/cn/local.py` 本地 JSON、`.rofl` 缓存回退与已缓存时间线均可离线复盘 |

## 外部数据目录 `LOL_RAG_DATA_DIR` 与拉取脚本

运行时两个大资产（`stats.sqlite3` 约 70 MB、`knowledge.json` 约 7 MB）默认仍在包内 `src/lol_agent/rag/`，也可通过环境变量放到外部目录。优先级如下（显式 Store `db_path` 参数最高，供测试与指定库脚本使用）：

| 资产 | 优先级顺序 | 缺失时行为 |
| --- | --- | --- |
| `stats.sqlite3` | 显式 `db_path` → `LOL_RAG_DATA_DIR/stats.sqlite3` → `src/lol_agent/rag/stats.sqlite3` | 只读查询抛出带恢复命令的 `FileNotFoundError`（提示运行 `scripts/fetch_rag_data.py` 或调整 `LOL_RAG_DATA_DIR`）；仓储单例惰性读取当前环境变量（`.env` 后加载也生效） |
| `knowledge.json` | `LOL_RAG_DATA_DIR/knowledge.json`（显式设置时不静默跨目录回退）→ `LOL_DATA_DIR`（`data_dir`）下的 `knowledge.json`（存在才用）→ `src/lol_agent/rag/knowledge.json` | 抛出带恢复命令的 `FileNotFoundError` |

离线数据写入脚本 `evals/build_patch_data.py`、`evals/fetch_101_snapshot.py`、`evals/fetch_101_hex_snapshot.py` 的默认目标库同样走 `stats_db_path()`，设置 `LOL_RAG_DATA_DIR` 后写入该目录下的 `stats.sqlite3`。`evals/build_patch_data.py` 的 `build()` 已移除写旧版单版本大 JSON 的副作用，只返回 payload 并由 `main()` 写入 `opgg_*` 表。`evals/migrate_stats_to_sqlite.py` 仅是当年把旧 `patch_data/`、`lol101/` JSON 迁入 SQLite 的一次性脚本，当前运行无需执行。

`scripts/fetch_rag_data.py`（纯标准库，可独立运行）规则：
- `--source` 支持本地目录、本地 `.zip`（目标文件必须在 ZIP 根目录、文件名精确匹配）或 HTTP(S)/`file://` URL（Release 资产目录前缀，或直接以文件名结尾的单文件 URL）。
- **强制预期 SHA-256**：用可重复的 `--sha256 文件名=64位hex` 或 `--manifest manifest.json`（JSON 为 `{"knowledge.json":"...", "stats.sqlite3":"..."}` 或包一层 `"sha256"` 键）；缺哈希直接报错退出码 1。
- **原子落盘与防误覆盖**：先写目标目录内 `.tmp` 临时文件并流式算 SHA-256，一致才 `os.replace` 原子替换；哈希不符删除临时文件，绝不改动已有正式文件。目标已存在且未加 `--force` 时：哈希一致幂等跳过（`skipped-existing`），哈希不同报错退出码 1（不覆盖）。
- 支持 `--verify-only` 不联网只校验目标目录已有文件（不符时也不改文件）；`--files knowledge.json` 或 `--files stats.sqlite3` 可只拉单个文件；默认 `--data-dir` 取 `LOL_RAG_DATA_DIR`（未设则 `src/lol_agent/rag`）。

```powershell
# 1) 在宿主机从本地归档拉取并校验（把路径与 URL 换成实际值；PowerShell 下不要把占位符写成尖括号重定向）
$ReleaseBaseUrl = "填入你的 Release 资产目录 URL"   # 形如 .../releases/download/<tag> 的下载目录前缀
.\.venv\Scripts\python.exe scripts/fetch_rag_data.py `
  --source $ReleaseBaseUrl --data-dir D:\rag-data --manifest D:\rag-data-manifest.json

# 也可从本地目录或本地 zip 拉取：
.\.venv\Scripts\python.exe scripts/fetch_rag_data.py `
  --source D:\rag-assets --data-dir D:\rag-data `
  --sha256 "knowledge.json=填入64位哈希" --sha256 "stats.sqlite3=填入64位哈希"

# 2) 只校验不下载（部署前健康自检）
.\.venv\Scripts\python.exe scripts/fetch_rag_data.py --data-dir D:\rag-data --manifest D:\rag-data-manifest.json --verify-only

# 3) 容器运行时只读挂载外部数据目录（显式 -e 容器内路径，覆盖 .env 里可能写的主机侧 LOL_RAG_DATA_DIR）
docker run --rm --env-file .env `
  -e LOL_RAG_DATA_DIR=/opt/agent/rag-data `
  --mount "type=bind,source=D:\rag-data,target=/opt/agent/rag-data,readonly" `
  -p 127.0.0.1:8000:8000 lol-cn-agent:0.1.0
```

打包与容器边界（已落地代码）：
- `pyproject.toml`：`package-data` 移除了 `rag/*.sqlite3`，并在 `exclude-package-data` 排除 `rag/knowledge.json`、`rag/stats.sqlite3` 与 `rag/*.sqlite3`。其余 5 个小型 JSON 字典（`champion_meta.json`、`champion_names.json`、`game_aliases.json`、`playstyle_archetypes.json`、`summoner_spells.json`，合计约 215 KB）仍由 `"rag/*.json"` 打进 wheel。因此 wheel 本身不含 77 MB 大资产。
- `Dockerfile`：新增 `COPY scripts ./scripts`（镜像内保留 `scripts/fetch_rag_data.py` 供校验/拉取），创建 `/opt/agent/rag-data` 并默认 `ENV LOL_RAG_DATA_DIR=/opt/agent/rag-data`。**容器采用运行时只读挂载**：若启动时不挂载数据目录到 `/opt/agent/rag-data`，服务启动会因缺少 `knowledge.json` 报带恢复说明的 `FileNotFoundError`（这是有意显式失败，不静默用空库）。注意若用 `--env-file .env` 而 `.env` 里写了 Windows 主机路径的 `LOL_RAG_DATA_DIR`，请像上面命令一样显式加 `-e LOL_RAG_DATA_DIR=/opt/agent/rag-data`（`docker run -e` 优先级高于 `--env-file`）。
- `scripts/rag_data_manifest.json`：记录当前两份资产的预期 SHA-256（普通小 JSON，建议随代码提交）；离线构建器更新了资产内容时，须同步重算更新该清单。

平滑过渡与 CI 数据源前提（重要）：
- 当前**尚未执行把 `src/` 内原文件移出的步骤**（`stats.sqlite3` 已 gitignore，`knowledge.json` 仍在 `src/` 等待确认后 `git rm`）。本地不设 `LOL_RAG_DATA_DIR` 时仍读 `src/` 内副本；设为外部目录（如 `var/rag-data`）时测试与评测优先读外部目录。
- 测试与评测脚本中的 `knowledge.json` 硬编码已清理：所有测试加载、`retrieval_eval.py`/`mode_kb_benchmark.py`/`harness.py`/`mode_model_acceptance.py` 的 provenance 哈希及 `mode_model_acceptance.py` 的 `load_notes`、只读评测题构建器 `build_mode_kb_cases.py` 均走 `knowledge_json_path()`/`load_review_notes(None)`。注意：离线层合并写入构建器（如 `build_mode_knowledge.py`、`build_guide_layer.py`、`build_macro_notes.py` 等）职责是生成源 `knowledge.json`，仍默认写源路径（多数支持 `--file`/`path` 参数指定输出），不要在未备份时对着外部只读挂载目录直接跑写库构建。
- CI（`.github/workflows/ci.yml`）：job 级设 `LOL_RAG_DATA_DIR=${{ runner.temp }}/rag-data`，「Prepare RAG runtime data」步骤在 `pytest`/`evals` 前准备并 `--verify-only` 校验该目录——优先用仓库变量 `RAG_DATA_RELEASE_URL`（Release 资产目录前缀）经 `fetch_rag_data.py` 拉取；若未设该变量但源码树仍有 `src/lol_agent/rag/` 包内数据，则从源码复制进该目录（保证过渡期 CI 立即可跑）。容器内 Harness 校验用 `--mount type=bind,source=.../rag-data,target=/opt/agent/rag-data,readonly` 只读挂载。
- **④ 移出 `src/` 后的 CI 前置条件**：数据既不在 Git 里、又暂不发布 Release 时，GitHub 托管 runner 无法凭空取得 77 MB 数据。若 ④ 已执行而仓库变量 `RAG_DATA_RELEASE_URL` 仍为空（也未改接私有制品库/对象存储等 URL 来源），CI 会在「Prepare RAG runtime data」步骤给出明确错误并退出（不会跳过或篡改门禁）。届时需先配置 `RAG_DATA_RELEASE_URL`（或将 CI 切到预置了该数据目录的 self-hosted runner）再推送。

### 关于把 `knowledge.json` 迁入 SQLite / FTS5 的评估结论（本轮不实施）

本轮仅做路径解耦，**不把 `knowledge.json` 迁入 FTS5**，原因是它不是单纯的文件读取替换：
1. 现有 `load_notes` 会把 8508 条笔记按空行段落与 600 字窗口切成 8516 个 `Note` chunk，并在 Python 侧用 `rag/relevance.py` 的自定义分词/词项过滤构建 `_index_terms` 缓存；`review_tools` 打分排序、`build_kb_tree` 子库路由、`positions`/`modes`/`champions`/前缀与 `ref/` 隔离过滤都直接消费这份 `list[Note]`。
2. SQLite FTS5 默认 `unicode61` 分词器不按项目的连续中文二字组/停用词口径分词；直接改成 `MATCH` 检索会改变召回排序，`retrieval_eval`（70 题）与 `mode_kb_benchmark` 冻结基线必然波动，不满足「改动小且不影响基线」前提。
3. 若只是把 SQLite 行再物化成全量 `list[Note]` 交给现有打分器，虽然能去掉 7 MB JSON 文本解析，但内存对象并未省掉，且要额外维护离线建库流程，收益/复杂度比在当前过渡期不高。

后续低风险迁移路径（如未来确认要做）：第一步保留 `knowledge.json` 为构建源，离线生成含精确 chunk 字段的只读 `notes.sqlite3`（存切分后的 `id/title/text/source/patch/positions/modes/champions`），`load_review_notes` 从 SQLite 行还原**完全相同的 `list[Note]`** 交给现有 Python 检索器——先验证两基准指标逐位持平与全量 pytest 通过；第二步再评估自定义 Python 分词倒排表替代 FTS5 词法匹配，且必须过检索基线门禁。

## MySQL 和 Redis 记忆

为什么有这一层：默认 SQLite 适合单机单进程；当后端要多副本部署、多 worker/多进程共享同一会话的 LangGraph 检查点（Redis checkpointer），或让审批记录与轨迹跨实例持久化并按用户/时间范围查询（MySQL）时，本地文件 SQLite 无法跨容器共享与并发扩展，才需要 MySQL/Redis 层。代价是额外运维两套服务、密码与 TLS 配置。

单机精简便携启动（默认即精简配置）：不要设置 `LOL_MEMORY_BACKEND`（或显式设为 `sqlite`），不要启动 `compose.memory.yaml`，保持 `uvicorn ... --workers 1` 单 worker，`.env` 只需 `LOL_API_TOKENS`（本地网页会自动提示填入）与可选的模型/`LOL_LOCKFILE` 配置，记忆与缓存自动落在 `LOL_DATA_DIR`（默认 `./var`）下的三个 SQLite 文件中。

启用多实例记忆时设置 `LOL_MEMORY_BACKEND=mysql-redis`，并在 `.env` 配置 `LOL_MYSQL_PASSWORD` 和 `LOL_REDIS_PASSWORD`。`docker compose -f compose.memory.yaml up -d --wait` 启动本机 MySQL 8 和 Redis 8（默认宿主机端口 `13306` 和 `16379`）。MySQL 保存审批记录和会话轨迹，Redis 保存 LangGraph 检查点；不再保存训练目标或跨会话玩家画像。连接远程 MySQL 必须设置 `LOL_MYSQL_SSL_CA`。

已有 SQLite 记忆可停服后用 `lol-agent migrate-memory` 导入：迁移审批记录、未过期会话检查点与轨迹；历史 `facts` 表中遗留的 `goal` 和 `player_profile` 记录会被跳过。

## SQLite 与恢复

`match-history.sqlite3` 保存国服时间线缓存（`timeline_games`、`timeline_frames`）、近期战绩摘要（`matches`）以及用户到账号缓存命名空间的映射（`history_owners`）。`.rofl` 离线回退只读取 `history_owners` 绑定到当前用户的缓存（单令牌且无 JWT 的单机环境允许旧单命名空间回退），找不到或多账号歧义返回 503/拒绝。

`sessions.sqlite3` 保存 LangGraph 检查点（thread ID 由用户与会话共同决定），`players.sqlite3` 保存计划审批记录（`approvals`）、会话访问时间（`sessions`）和会话轨迹（`reflow_session_traces`）。复盘保留最近 3 轮原文问答和更早轮的滚动摘要。审批结果按操作 ID 幂等记录，重复恢复同一已完成审批会返回冲突。

备份或还原前停止写入，整体复制数据文件（包括 SQLite 的 WAL 和 SHM 文件）。启动时检查 `players.sqlite3` 的 `PRAGMA user_version`（支持版本 0/1/2，依次执行 `001.sql`、`002.sql` 迁移）；未知版本拒绝启动。MySQL 模式通过 `reflow_schema_migrations` 记录迁移。

- `lol-agent --user player1 --session bot forget-session`：删除该会话的检查点与轨迹。
- `lol-agent prune`：离线清理超过 `LOL_RETENTION_DAYS`（默认 30 天）的会话、审批记录、遗留 facts 与轨迹。

## 教学内容摄取管线（攻略 → methods 层草稿）

外部攻略/教学内容先落成待审核草稿，人工审核后才进检索池；管线不直写 knowledge.json，默认离线可跑：

```powershell
# 1) 攻略原文放进任意目录（.md/.txt/.html；front matter 声明 mode/positions/champions 等）
.\.venv\Scripts\python.exe -m evals.ingest_guides --in examples
#    可选 LLM 蒸馏（失败/校验不过自动回退离线按句切块）：再加 --model glm-5.3-flash
# 2) 人工审核：交互式逐条过目（a 通过 / r 驳回 / s 跳过 / q 退出），不用打开 knowledge.json
.\.venv\Scripts\python.exe -m evals.review_guides
#    只看待审清单：--list；看单条：--show <id 或唯一子串>；导出可读审核单：--export-md <路径>
#    非交互：--approve <id> ... / --reject <id> ... [--note "备注"]
# 3) 只合并 approved 草稿，幂等重建 mode/<库>/guide-* 笔记
.\.venv\Scripts\python.exe -m evals.build_guide_layer
```

- 人工审核对象是 `evals/guide_drafts/*.draft.json` 里 `status=pending_review` 的**新增草稿**（每条正文 ≤360 字 + 原文对照），不是 8282 条的 `knowledge.json`；知识库是生成物，审核入口在各层构建脚本与草稿队列；
- 入库笔记 id 为 `mode/<库>/guide-<slug>`，归 methods 子库，带 `modes/positions/champions` 标签；
- 校验闸门（摄取与合并各跑一遍）：text ≤360 字单段、模式/位置/英雄名册合法、**草稿里的数值必须能在原文 excerpt 中找到**（杜绝编造）；不合规的草稿不落盘 / 不合并；
- 重复摄取幂等：同 id 且内容未变保留审核状态，内容变了重置 `pending_review`；撤回审核后重跑 `build_guide_layer` 会从知识库移除对应笔记；
- 样例输入：`examples/guide_sample.md`；LLM 蒸馏提示词：`evals/guide_distill.v1.md`。

## 日志与排障

节点耗时、工具状态、请求结果和供应商返回的 token 用量写入标准错误，按 `trace_id` 关联。用户与会话在日志中使用哈希摘要；应用事件不写入原始问题或令牌。配置每百万 token 的输入和输出价格后，usage 事件包含估算模型成本。

| 现象 | 检查与处置 |
| --- | --- |
| 401 或 429 | 检查 Bearer 令牌映射或等待限流窗口过去 |
| 409 | 同一会话存在待审批/进行中的请求，或恢复编号已过期；核对 `pending[].approval_id` 或换新会话名 |
| 503 读取战绩 / `.rofl` | 客户端未进入大厅或 lockfile 不可读；`.rofl` 还需确认当前令牌用户在缓存中有该局绑定 |
| 报告缺少快照 | 检查输入中指定分钟的双方累计经济；相邻分钟不作插值 |
| 查不到某版本 | 检查本地知识库的 patch 值与文本来源，修改后重启服务 |
| 模型降级 / 只显示依据摘录 | 用 `trace_id` 查找 `interpretation_fallback`、`invalid_citation`、`unsupported_quantity`，核对引用 ID 与数值接地 |
| 浏览器显示旧界面 | HTML/JS/CSS 已带 `Cache-Control: no-cache` 与版本参数；仍异常时确认访问的是新启动的服务端口 |
| 数据库锁或只读 | 检查卷权限、可用空间和 worker 数；停服后再备份、清理或恢复 |
| 提示缺少 `knowledge.json` / `stats.sqlite3`（`FileNotFoundError`） | 报错信息内含 `scripts/fetch_rag_data.py` 恢复命令；按提示指定含预期 SHA-256 的 `--source`/`--manifest` 拉取，或检查 `LOL_RAG_DATA_DIR` 是否指错目录（显式设置时不自动回退其他目录） |

## 已知局限：`grounded_quantities` 的中文口语数值盲区

数值门禁与 SSE 句级核验共用 `citations.grounded_quantities`（正则词表），它只对能解析为「白名单单位 + 已知指标/方向词」的显式数值断言做强校验。以下行为均已在当前代码上实测确认（非估算）：

- **整句被跳过数值解析、配无关来源也判接地通过（漏检）**：
  - `经济快三千块`、`经济差快三千块`：`_NUMBER` 虽能匹配 `三千`，但后缀是 `块` 而非 `_UNIT` 白名单的 `金币/金幣/点经济`（数字与单位间也不允许夹 `快` 这类修饰字），整条事实被跳过；`_quantities` 返回 `[]`，`grounded_quantities` 返回 `True`。
  - `还剩半血`、`半血`：`半` 不在 `_DIGITS`/`_NUMBER` 数字字符集，`血` 也不是白名单单位 -> `_quantities` 为 `[]`，判 `True`。
  - `只领先两千多金币`：`两千` 后紧跟 `多` 再才是 `金币`，`多` 不在 `_UNIT` 允许的前缀空白里 -> 该数字被跳过，判 `True`。
  - `亏了一大波兵`、`三成胜率`：没有白名单数字+单位组合（`波兵`/`成` 未覆盖）-> `_quantities` 为 `[]`，判 `True`。
- **跨指标单位碰撞误判为已接地**：`大招差五秒`、`大招还差5秒` 被解析为 `('second', 'gap', 5)`——单位池只有通用 `second`（秒），没有区分「技能冷却」与「时间间隔」。实测来源为「双方上次回城时间相差 5 秒」时，回答 `大招差五秒 [来源]` 的 `grounded_quantities` 返回 `True`（5 秒恰好等于另一件事的差值，被误当成大招冷却证据）；若来源没有 `second/gap/5` 则会正常拦截。
- **与流式门禁的关系**：这些口语盲区同样存在于流式句级核验（因为复用同一函数），所以「未核验数字不提前推送」严格成立的范围是**能被 `grounded_quantities` 识别出来的数值断言**，不应向玩家宣传为拦截一切中文口语数字幻觉。

**盲测与收敛计划（严禁编造漏检率）**：目前尚未做覆盖上述口语表达的系统盲测，本文与代码均**不写任何估算的漏检率或误拦率百分比**。后续按以下步骤执行：

1. **建独立冻结盲测集**：放在独立评测数据文件中（不混入训练/提示词 few-shot），按类别分层抽样：模糊金额（`快三千块/两千多/大几百`）、血量口语（`半血/残血/丝血`）、技能冷却（`大招差五秒/还差5秒有大`）、概数比例（`三成/两成多`）、兵线/次数口语（`亏了一波兵/少两三个`）。每个子类成对构造「来源明确支撑，应放行」与「来源矛盾或来源无此事实，应拦截」样本，人工逐条核对金标准标签后冻结文件哈希。
2. **先测基线真值**：在未修改正则的当前版本上跑盲测，分别报告漏检率（应拦截却被放行数 / 应拦截总数）与误拦率（应放行却被拦截数 / 应放行总数），同时公开样本量与分子分母；样本量小就报原始计数和比例，不夸大统计显著性。
3. **小步修复且防回归**：候选改动按风险从低到高逐项独立验证——① 单位词表补 `块/块钱`（映射 `gold`）与数字-单位间有限的口语修饰字（需与 `citations.py` 既有「一两/两三」概数跳过规则联测，防误吞概数）；② 技能冷却秒数与通用时间差分桶（`冷却秒` vs 普通 `秒`，消除 `second/gap` 跨指标碰撞）；③ 对 `半血/残血` 等无精确数值的血量描述，规范模型措辞或引入显式非精确声明口径，而不是硬编造血量百分比数字。
4. **门禁顺序**：每一步先跑 `tests/unit/test_citations.py`、`test_citations_edges.py`、全量 pytest、SSE 流式测试与两个检索基线，再跑冻结盲测对比分子分母；盲测集原题词禁止塞进提示词、`_METRIC`/`_DIRECTION` 特例或正则黑名单。
