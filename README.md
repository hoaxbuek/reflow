# 英雄联盟国服赛后复盘 Agent

从已登录的国服客户端查询近期战绩，或导入一局对局的双方经济快照，复盘指定分钟的经济差。可以先审核分析计划，再决定是否保存训练目标。`examples/` 放合成演示数据，`evals/fixtures/` 还包含脱敏真实对局，用于回归验证。

## 项目结构

**Reflow 的主线是用可信的对局证据回答玩家的问题。** 命令行和网页共用同一个复盘服务。时间线同步、回放导入、训练目标、趋势和评测各有独立入口。

### 从入口追一次复盘

```text
网页 app/web/app.js → FastAPI app/api.py
命令行 lol-agent    → app/cli.py
                          ↓
              features/review/service.py
         装配模型和记忆，恢复会话，记录轨迹
                          ↓
      features/review/graph.py + state.py + nodes.py
         计划 → 按需审批 → 选工具 → 执行 → 生成带引用的回答
                          ↓
         tools/ → domain/ 计算对局指标，或 rag/ 检索资料
```

例如问「15 分钟我落后多少经济」，业务层根据对应快照计算差值，回答层带回帧引用。继续问「那 10 分钟呢」，`Service.run` 从会话检查点恢复对局，再查新分钟的证据。训练目标由 `features/training/` 直接取 10 分钟快照核对指标，不需要经过模型。

### 代码放在哪一层

核心代码位于 `src/lol_agent/`，下面的包路径相对于这个目录。

```text
features/
  review/       对局问答服务、LangGraph 图、节点、状态、上下文和提示词
  replay/       回放导入、画面分析、证据结构和提示词
  training/     补刀、对位经济与死亡数目标、进度校验和指标模型
  trends/       多局趋势：读取缓存战绩和时间线，输出 10 分钟指标序列
  compare/      2–3 局缓存对比：关键分钟差值、相对差值和确定性重复差异
  reports/      周报：缓存趋势、训练目标进度、重复弱点和 Markdown 导出
  highlights/   精彩时间窗：缓存时间线/事件/经济波动的确定性窗口与战报卡片 PNG
  live/         实时对局：LCU 对局阶段与实时数据脱敏摘要、离线快照缓存
  evaluation/   网页评测任务的启动、轮询和报告查询
app/web/
  app.js        核心状态、图表、AI 教练会话与视图切换
  timeline.js   时间线连续帧与经济区间纯函数（可在 Node 中校验）
  insights.js   转折、散金、死亡地图和对位知识面板
  highlights.js 精彩时间窗面板与战报卡片下载（缓存接口 + 本地确定性兜底）
  live.js       实时对局横幅，仅在对局中显示并按间隔轮询
  voice.js      可选浏览器语音提问与回答朗读（无后端依赖）
  replay.js     短片与客户端回放分析
  harness.js    Harness 评测任务启动、轮询与报告渲染
  training.js   训练目标读取、写入与进度展示
  trends.js     最近对局趋势图与明细
  compare.js    多局对比选择器、对比表格与重复差异
  weekly.js     周报面板、Markdown 导出与打印视图
```

| 目录 | 负责什么 |
| --- | --- |
| `app/` | CLI、FastAPI、MCP 与静态网页入口，将请求交给对应功能 |
| `domain/` | 多处共用的对局、请求数据模型和经济转折计算 |
| `data_sources/` | 国服客户端连接、本地对局导入、时间线同步与缓存、离线夹具客户端（`cn/fixture_client.py`）、联网搜索接入 |
| `tools/`、`rag/` | 将业务能力包装成模型工具。知识库负责切分、召回、重排和返回出处 |
| `llm/` | 公用的模型适配与凭据解析 |
| `core/`、`config/`、`protocols/mcp/` | Agent、消息、工具注册和配置定义。配置实现在 `core/config.py`，`config/settings.py` 保留导入入口。MCP 协议适配位于 `protocols/mcp/` |
| `memory/` | 会话检查点、训练目标、审批和轨迹的持久化，包含 SQLite 与 MySQL／Redis 后端和迁移 |
| `security/`、`reliability/`、`observability/` | 身份与限流、可重试错误、结构化日志、模型用量和监控 |

根目录的 `evals/` 放评测场景、断言和报告代码，`tests/` 放单元与集成测试，`examples/` 放可直接导入的样本。运行产生的数据默认在 `var/`。国服时间线固定使用 `match-history.sqlite3`。默认记忆后端另外使用 `players.sqlite3` 和 `sessions.sqlite3`。使用 MySQL／Redis 时，目标、审批、玩家记忆和轨迹写 MySQL，图的检查点写 Redis。

**改哪里可以从需求倒推。** 改训练目标看 `features/training/`，改趋势页看 `features/trends/` 和 `app/web/trends.js`，改回放分析看 `features/replay/`，改 Agent 的执行顺序看 `features/review/graph.py` 和同目录的 `nodes.py`，改网页交互和样式看 `app/web/`。新增通用对局指标放在 `domain/`，要给模型调用再注册到 `tools/`。启动与部署命令见[运行手册](docs/operations.md)。

## 架构图

![Reflow 架构](docs/images/architecture.png)

架构源文件见 [`docs/architecture.md`](docs/architecture.md)，可渲染视觉版见 [`docs/architecture.html`](docs/architecture.html)。核心链路是：LCU / 回放输入 → 时间线缓存证据 → Review Service 与 LangGraph → 领域工具/RAG → 带引用的回答；训练目标、趋势、回放和 Harness 复用同一份证据。

## 连接国服战绩

在运行英雄联盟的 Windows 电脑上，用普通 PowerShell 打开项目目录并启动助手：

```powershell
.\.venv\Scripts\lol-agent.exe
```

助手每 30 秒检查当前账号最近最多 20 场已结束的对局，首次自动回填已有对局。它按本地用户、账号、对局编号和帧时间戳，将客户端返回的整局时间线写入 `var/match-history.sqlite3`。每帧保留全体参赛者的可用字段、坐标和带时间戳的事件；最后一个不足整分钟的帧按实时时刻显示。近期战绩摘要也会写入同一个数据库，供客户端关闭时的趋势页读取。旧版仅有摘要的比赛会补拉时间线。

在助手里输入 `/时间线` 可按分钟查看上一局，也可问“10 分钟我的等级和补刀是多少？”。命令行支持 `timeline`（个人逐帧表）、`timeline --json`（所有玩家与事件原始字段），两者均可追加 `--game-id 编号`。查询时先通过大厅确认账号，随后优先读取缓存。客户端未提供的帧和数值保留为空缺。输入 `/退出` 结束同步。单次复盘或只开同步可分别执行：

```powershell
.\.venv\Scripts\lol-agent.exe review "10 分钟时经济差多少？"
.\.venv\Scripts\lol-agent.exe watch
```

在普通 PowerShell 中即可查询。连接器以 Windows 有限查询权限读取当前大厅的连接参数，通过本机 HTTPS 端口发送只读请求。凭据随客户端启动更新。客户端提供有效连接文件时，也可给任一命令追加 `--lockfile "安装目录\LeagueClient\lockfile"`。战绩查询无需模型密钥。历史最多请求近期 20 场，以客户端实际返回为准。

自动复盘优先识别同位置对手。缺少明确分路时会显示个人分钟经济。要指定某个对手，可使用 `--opponent-id`。使用 `history --limit 5` 查看近期战绩；复盘其他场次可用 `review "问题" --game-id 编号`。短局或缺少该分钟快照时会说明原因。本地 LCU 接口的可用性随客户端版本变化。[Riot 对 League Client API 的说明](https://developer.riotgames.com/docs/lol#league-client-api)

## 在 Windows 运行

使用 Python 3.11 以上版本，在仓库根目录执行。已有项目虚拟环境时可从第二行开始。

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\lol-agent.exe review "15 分钟我落后多少？" --match examples/cn-match.json --minute 15
```

该局玩家有 4750 金币，对手有 5160 金币，结果应为 `-410`，引用为 `DEMO-CN-001@15m`。默认离线执行。用 `--focus both` 同时查对局和复盘知识，用 `--same-match` 追问同一会话上一轮的对局。指定分钟通过 `--minute` 或 API 的 `minute` 字段传入，默认 15。

```powershell
.\.venv\Scripts\lol-agent.exe --user player1 --session bot review "对位经济差是什么？" --focus notes --review-plan --goal "回看第一次回城"
.\.venv\Scripts\lol-agent.exe --user player1 --session bot resume approve --approval-id '计划审批编号' --plan search_notes
.\.venv\Scripts\lol-agent.exe --user player1 --session bot resume approve --approval-id '目标审批编号'
.\.venv\Scripts\lol-agent.exe --user player1 goal
```

第一次恢复确认分析计划，第二次恢复确认目标写入。从每次暂停响应的 `pending[].approval_id` 复制当前编号。任一步可用 `resume reject --approval-id '当前审批编号'` 拒绝。CLI 的用户参数用于本机选择档案，HTTP 的用户身份由服务端令牌映射确定。

## MySQL 和 Redis 记忆

启用 `LOL_MEMORY_BACKEND=mysql-redis` 后，MySQL 保存训练目标、玩家记忆、审批记录和会话轨迹，Redis 保存 LangGraph 的会话检查点和待审批状态。Redis 会话按 `LOL_RETENTION_DAYS` 在闲置后过期，默认 30 天。`prune` 清理过期的 MySQL 记录，`forget-goal` 和 `forget-session` 可以单独清除目标或会话。国服战绩缓存继续使用 `match-history.sqlite3`。

网页左侧的「跨会话记忆」可保存常玩位置、回答偏好，以及玩家确认在多场对局出现的问题。每条重复问题填写 2–5 个对局编号。MySQL 模式把这份玩家记忆保存到 `reflow_memory_facts`，记录更新时间，同一用户的新会话可以使用，直至手动更新或清空。已知的本局位置优先用于检索，过去的问题只用于提示复盘方向。CLI 使用 `profile show`、`profile save '<JSON>'` 和 `profile clear`，接口是 `/memory/profile`。

在 `.env` 设置 `LOL_MYSQL_PASSWORD` 和 `LOL_REDIS_PASSWORD`，然后运行以下命令。Compose 使用 MySQL 8 和 Redis 8，默认只在本机的 `13306` 和 `16379` 端口开放，数据保留在 Docker 卷中。端口可由 `LOL_MYSQL_PORT` 和 `LOL_REDIS_PORT` 调整，应用默认使用同样端口；连接已有数据库时可设置 `.env.example` 中的主机和连接地址（`LOL_REDIS_URL` 优先于 `LOL_REDIS_PORT`），Redis 需启用 JSON 和查询引擎。

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[storage]"
docker compose -f compose.memory.yaml up -d --wait
```

已有 SQLite 记忆时，先停止正在写入这些数据库的复盘服务，再执行迁移。默认从 `LOL_DATA_DIR` 读取，可用 `--from-dir` 指定旧目录。导入训练目标、玩家记忆、审批记录及未过期的会话和轨迹，目标已存在的记录和会话会保留现有版本。导入的 Redis 会话从迁移时重新计算保留期。迁移后启动复盘服务。

```powershell
.\.venv\Scripts\lol-agent.exe migrate-memory
```

### 会话压缩和轨迹

复盘保留最近三轮问答。更早的轮次压缩为滚动摘要，优先保留对局编号、有引用的事实和对应的 `trace_id`。旧摘要受 2,200 字符预算约束。规划、工具选择和生成答案可使用这段上下文理解追问，答案引用仍以本轮工具证据为准。压缩在本地完成。

查询 `GET /sessions/{session}/trace` 可查看经过身份认证的用户自己的会话轨迹。可用 `limit` 控制每页条数，使用响应中的 `next_before` 作为下一页的 `before`，也可按 `trace_id` 筛选同一次复盘及其审批。每条记录含原始问题或审批决定、答案、工具与引用、节点耗时和执行状态。若进程中断或未能写回结果，同一会话的下一次请求会把原 `running` 记录标记为 `incomplete`。轨迹在 SQLite 和 MySQL 模式下都会持久化，并可通过相同接口查询。

复盘轨迹的 `model_usage` 记录模型调用、所属节点、耗时、Token 和价格覆盖次数。`LOL_INPUT_PRICE` 与 `LOL_OUTPUT_PRICE` 按每百万 Token 计价。只有网关提供用量且设置了价格的调用才计入费用估算。

支持 `stream_options.include_usage` 的 OpenAI 兼容网关可以设置 `LOL_STREAM_USAGE=1`，将流式回答的 Token 用量纳入轨迹。模型回答发出前会检查引用编号，并拒绝本轮所引资料正文中找不到的明确数值。

网页分析时，发送按钮会切换为「取消分析」。流式连接断开会向后端发出取消信号。模型流会在读取数据块之间检查信号，已进入的同步调用会在返回或超时后释放会话。已开始记录的取消任务会在轨迹中显示为 `cancelled`。同一进程内，同一会话的重叠请求立即返回忙碌提示，其他会话可以继续执行。

```powershell
.\.venv\Scripts\lol-agent.exe --user player1 --session bot trace --limit 10
```

查询只返回 `LOL_RETENTION_DAYS` 内的轨迹，`prune` 会物理清理过期记录，`forget-session` 同时删除指定会话的检查点和轨迹。轨迹从启用此功能后开始采集，已有会话状态可继续用于追问。

### 最终回答的上下文预算与任务笔记

`ContextPacket` 给系统指令、当前问题、对局事实、RAG 和历史分别计量，预算可用 `.env.example` 中的 `LOL_CONTEXT_*_TOKENS` 设置。系统指令和当前问题完整保留，超预算时走确定性回答。对局事实按整条保留，RAG 可保留完整的首句，历史可裁成较短的问答摘录。模型引用只允许来自实际发送的证据。可通过 `LOL_CONTEXT_ENCODING` 指定与模型匹配的 `tiktoken` 编码，默认用 UTF-8 字节保守估算。预估计数与服务商返回的实际使用量分别记录。

发起最终模型调用前，轨迹的 `result.context_packet` 写入各分区预算、原始和选用 token 数、丢弃原因、实际保留的摘要和裁剪摘录。常规日志只记计量和引用。多个步骤或带审批的任务会在响应和轨迹里生成 `task_note`，包括 `task_state`、带来源的 `conclusion`、`blocker` 和 `action`。恢复审批后以同一 `trace_id` 保存进度，同会话追问可按历史预算带入最近一份任务笔记。

## 短片复盘

把客户端原名的 `.rofl`（例如 `HN1-11483298463.rofl`）拖入网页的「回放复盘」，Reflow 会按大区和对局编号加载当前账号的逐分钟时间线，直接显示经济转折和同期事件。`.rofl` 的文件内容留在本机，此入口只发送文件名给同源服务并在本机计算。画面识别入口接收 MP4 或 WebM。

导入后，「问问 AI」切换到这个对局并引用已绑定的回放证据。可直接问 `22:00–22:53 发生了什么？` 或 `这局有哪些经济反超？`。匹配同一对局和时间区间的已分析短片，也会提供带时间戳的画面观察。回放追问在本机整理这些证据，引用会显示在回答下方。

在 Reflow 网页里点击经济图旁的「分析这段回放」。可选择以 1 倍速录制的 1–90 秒连续短片（WebM 或 MP4），填写第一帧对应的游戏时间，例如 `05:00`。选中真实对局时，助手按游戏时间附上同期击杀、资源与附近的经济快照。点击分析中的时间标签可以跳到本机预览里的对应画面。

也可以在游戏安装目录的 `Config/game.cfg` 中将 `EnableReplayApi=1` 加到 `[General]`，然后打开一场客户端回放。从同一台电脑打开 Reflow 的本机地址，在「客户端回放」中检测连接、跳到选定时间，或录制 5–30 秒 WebM。录完可直接预览并点击「分析短片」。如果游戏回放和页面选中的对局一致，勾选确认即可合并时间线。游戏客户端负责生成画面，生成的短片会传到当前页面，录制临时文件会在请求完成后清理。[Riot Replay API 文档](https://developer.riotgames.com/docs/lol#game-client-api_replay-api)

安装模型扩展后，在 `.env` 将 `LOL_VISION_MODEL` 设置为能接收多张图像并输出 JSON 的模型名，再重启网页服务。未设置时使用 `LOL_MODEL` / `LLM_MODEL`。网页在本机抽取 JPEG，点击分析后提交截图和相关对局证据。配置了聊天模型时，视觉模型一次读取有序截图并标注各帧的站位、可见动作和限制，聊天模型再结合时间线总结。每个阶段最多调用一次模型，单次超时配置上限为 50 秒。服务端校验 JSON 和证据引用，分析不可用时，已匹配的对局证据仍可查看。

## 训练目标（补刀差、对位经济差、死亡数）

网页选中一局真实国服对局后，可在「训练目标」选择指标并填写阈值：补刀差填允许落后的最多补刀数，对位经济差填允许落后的最多金币，死亡数填整局允许的死亡上限。系统用 10 分钟原始帧核对补刀或双方累计金币，或用整局击杀事件的 `victimId` 统计阵亡次数，再按开局时间核对随后三场同大区、同位置对局，显示双方数值和帧引用。附有已确认分路但缺少快照的场次会标记为无法判断，其他位置跳过。目标按访问令牌用户和游戏账号保存，接口为 `/training/goal`，网页也使用该路径，旧的 `/training/cs-goal` 路径仍然可用。刷新战绩或在网页等待后续对局同步即可查看进度。客户端最近 20 场已经找不到基准局时，进度页会说明无法完整核对。

视野得分需要赛后统计，当前只用缓存时间线可核对的三项指标；需要时可用 `/client/matches/{game_id}` 单独取一局的赛后数据。

## 复盘视图：图表模式、散金、全队、死亡地图和趋势

网页的经济图可切换数据范围（个人／全队）和模式（累计金币、经济差、等级差、补刀差、散金）。缺少对应数据的模式会自动隐藏，缺少完整两队金币快照时「全队」按钮不可用。全队模式使用时间线里两队各五名参赛者的累计金币，个人模式使用已确认的对位。

「散金与回城」列出可用金币连续多个分钟高于阈值的时段，以及相邻分钟金币明显下降（视为购买）的位置，阈值可在页面调整。购买金额是下限估计，因为两次快照之间的收入会抵消一部分支出。逐帧可用金币来自客户端的 `currentGold`，客户端未提供时该面板隐藏。

「全队赛后数据」按队伍列出全部十名参赛者的经济、英雄伤害、承受伤害和视野得分，本人和本局对位会高亮。这些数据来自赛后统计，逐帧分析仍以时间线为准。

「死亡地图」把 `CHAMPION_KILL` 事件的位置画在示意地图上，红色标记是你被击杀的地点，灰色是其他击杀。地图坐标按 14820 归一化，Y 轴翻转成屏幕方向；只有事件带坐标时才落点。

「趋势」页面打开时自动读取最近最多 20 局，把 10 分钟对位经济差、补刀差和每局死亡数按由旧到新的顺序排成柱状图。最近六场都有某项指标时，页面显示该指标最近三场与之前三场的均值变化。接口 `GET /trends?limit=20` 优先读取 `var/match-history.sqlite3` 中持久化的战绩摘要与时间线缓存，因此 League Client 关闭后仍能查看已同步的对局；未同步的对局标记为待同步，不会为了趋势页逐局请求客户端。只有缓存里还找不到该用户的战绩记录时，才连接一次客户端拉取近期战绩并写回缓存。

散金也能直接问：「我这局散金多少？」会调用 `unspent_gold` 工具返回逐分钟可用金币、购买分钟和挂金时段，引用形如 `对局编号@15m-unspent`。

## 多局对比与周报

网页「对比」视图从缓存近期对局里选择 2–3 局，调用 `GET /compare?game_ids=a,b`（或 `POST /compare`，JSON 为 `{"game_ids":["a","b"]}`）。接口只读 `match-history.sqlite3` 中已缓存的战绩和时间线，不要求 League Client 在线；只有所选对局缺少缓存时才尝试连接客户端补拉。结果包含每局英雄/对位、胜负、整局死亡数，10/15/20 分钟（缺少时使用可用分钟）的对位经济差、补刀差、等级差和双方数值，相对第一局的逐分钟差值，以及不依赖模型的确定性重复差异列表；每条结论都带原始分钟快照编号，如 `900003@15m`；可核对对局不足 2 局时不会生成重复差异推断。

网页「周报」视图调用 `GET /reports/weekly?limit=10`，优先读取缓存战绩和时间线，汇总平均与最近三场相对之前三场的趋势变化、结构化训练目标进度（离线按缓存归属查找目标并核对后续同位置对局）、以及重复出现的死亡偏高、10 分钟补刀落后、对位经济大幅波动和散金时段。每项弱点列出对局编号和证据编号；缺少逐分钟可用金币、时间线未同步或数据少于 2 局时会在 `notices` 和 Markdown 中明确说明，不会补造数据。响应同时提供 `markdown` 字段，网页可一键导出 Markdown 或打印/存为 PDF。

```powershell
# API 入口（都需要 Bearer）
GET  /compare?game_ids=900001,900003
POST /compare           {"game_ids": ["900001", "900003"]}
GET  /reports/weekly?limit=10
```

## 精彩时间窗、战报卡片与实时对局

「精彩时间窗」面板调用 `GET /matches/{game_id}/highlights?limit=5`，从缓存时间线、经济差与关键事件中确定性地提取时间范围：经济反超/最大波动取自相邻快照，事件窗口按 45 秒聚合（跨事件不超过 90 秒），给出事件前后约 5 秒的定位范围。每个时间窗包含原因说明（只复述已记录的数据与事件，不推断原因）和证据编号（如 `900003@15m`、`900003@gold-timeline`、`900003@event-1`）。窗口仅包含元数据，`media.video_available` 固定为 `false`，不会附带或伪造回放视频；演示数据或接口不可用时前端按当前时间线在本地做同一套确定性推导。

「战报卡片」调用 `GET /matches/{game_id}/recap-card?format=png`（默认，1200 宽浅色 PNG）或 `?format=json`，汇总胜负、英雄/对位、KDA、补刀、关键分钟经济差/补刀差、死亡、赛后统计、前 3 个精彩时间窗和证据来源编号。卡片和 JSON 同样明确标注仅时间窗元数据。带缓存归属的只读分享链接提供 `GET /shares/{token}/highlights` 与 `GET /shares/{token}/recap-card`，无需登录或连接客户端即可从缓存读取。

```powershell
# API 入口（matches 路由需要 Bearer；shares 路由不需要）
GET /matches/{game_id}/highlights?limit=5
GET /matches/{game_id}/recap-card?format=png
GET /matches/{game_id}/recap-card?format=json
GET /shares/{token}/highlights
GET /shares/{token}/recap-card?format=png
```

`GET /client/live` 读取本机 League Client 的游戏阶段与对局中实时数据（LCU `gameflow-phase` / `session` 与 Live Client Data；无客户端时仍返回 HTTP 200 的 `available: false` 状态）。响应只包含脱敏后的最小字段：队列、英雄、游戏时间、KDA/补刀/可用金币/等级、队伍汇总、双方资源和目标事件；不返回召唤师名称、PUUID 或原始客户端文档。最近一次对局快照按用户缓存在 `LOL_DATA_DIR` 下的 `live-status-*.json`（仅脱敏字段），客户端离线或不在对局时返回 `state`、`stale`、`age_seconds`、`cache_used` 和 `last_game` 等可用性元数据。网页顶部「实时对局」横幅只在 `available && in_game` 时显示并每 10 秒轮询，离线或未开局时静默隐藏。夹具位于 `evals/fixtures/lcu/live/`，覆盖对局中、英雄选择、空闲和数据不完整场景。

AI 教练输入框下方提供可选的浏览器语音提问与朗读回答按钮（Web Speech API）。语音识别结果会填入输入框并交给现有 `sendMessage` → `/sessions/{session}/review/stream` 流程；朗读只播放助手回答。浏览器不支持时按钮禁用并显示中英文状态说明，不依赖任何后端接口。

## 离线夹具回放

`evals/fixtures/lcu/` 保存一套确定性的录制 LCU 响应（账号、战绩列表、对局详情和逐分钟时间线），由 `evals/fixtures/lcu/generate.py` 生成。`lol_agent.data_sources.cn.fixture_client.FixtureLeagueClient` 复用正式 `LeagueClient` 的解析代码，只替换 HTTP 传输层，因此无需修改生产 LCU 逻辑即可离线跑通同步 → 缓存 → 复盘 → 趋势 → 训练目标 → 周报 → 对比。`evals/fixture_replay.py` 通过替换各模块的 `connect` 入口演示整条链路并输出 JSON 摘要：

```powershell
.\.venv\Scripts\python.exe -m evals.fixture_replay
```

## 只读分享链接

网页顶部「分享这局」会把当前对局生成一个只读链接，形如 `/?share=<令牌>`。令牌是用 `LOL_JWT_SECRET` 派生的 HMAC 签名负载，包含分享用户、对局编号和过期时间，默认 7 天有效，不写入任何服务器状态。分享页只读取那一局的时间线和赛后统计，不能提问、不能设置训练目标，也不触发客户端战绩轮询。签名不对返回 403、过期返回 410、未配置密钥返回 503。

```powershell
# API 入口：POST 需要 Bearer，GET 不需要
POST /shares            {"game_id": "1234567890"}
GET  /shares/{token}
```

## 英雄对位知识

知识库条目可以带 `champions` 数组（Riot 英雄 id），例如剑姬对鳄鱼的资料标注 `[114, 58]`。网页的「对位知识」面板会提交双方英雄和本局版本，例如 `GET /knowledge/matchup?player_champion_id=114&opponent_champion_id=58&patch=25.21`。接口返回对应版本和通用资料，优先显示双方专属资料，也可以显示其中一名英雄的单英雄资料，最多返回 5 条。版本未知时返回通用资料。面板里的「结合本局问 AI」会把资料标题转成一个问题交给教练。

没有 `champions` 标签的资料不会被这个接口返回；普通关键词和向量检索不受影响。

## 经济转折如何识别

复盘时可以直接问“这局有哪些经济反超的关键帧？”或“我的对位经济什么时候反超？”。全队比较要求两边各五名参赛者都有累计金币；个人比较使用已确认或已指定的对手。回答列出领先方变化的时间窗口、两端经济差、同期击杀与建筑或野怪事件，以及相邻快照中变化最大的时段。事件证据保留击杀者、受害者、助攻、坐标、建筑或野怪目标和路线，并随经济窗口一并提供给模型。若只有个人经济可比，自动分析会标明实际比较对象。

「回放复盘」里的每次经济反超会显示「复盘这波」。检测到同期击杀、大型野怪或建筑事件时，Reflow 优先选择英雄击杀作为镜头锚点，推荐事件前 4 秒到后 8 秒的 12 秒片段。按钮会调用 Replay API 录制并自动进入画面分析，结果同时保留反超区间、两端经济差、事件时间和对局时间线。这里只把事件标作镜头锚点，画面分析仍需分别核对可见行动和无法确认的部分。没有同期事件的分钟快照只报告经济区间。

## 模型、检索与边界

模型构建支持自动识别。配置 `LOL_MODEL`（或 `LLM_MODEL`）、`LOL_VISION_MODEL` 或 `LOL_EMBEDDING_MODEL` 时可以只写模型名。识别顺序为显式服务商、专用密钥、服务地址、可识别的 `LLM_API_KEY` 前缀。同一环境里有多个专用密钥时，依次检查 ModelScope、OpenAI、智谱、Ollama、vLLM。地址识别使用主机名，Ollama 和 vLLM 也可从本地地址的 11434、8000 端口区分。

给单个模型指定服务商可写 `modelscope:组织/模型`、`zhipu:模型名` 或 `ollama:模型名:标签`。自定义兼容网关用 `LLM_BASE_URL` 和 `LLM_API_KEY`，也可设 `LLM_PROVIDER=compatible` 作为全局默认。每家服务可用对应的 `*_BASE_URL` 覆盖默认地址。项目通过 OpenAI 兼容接口连接这五家服务，仍需为聊天、向量和视觉分别选择支持对应能力的模型。

复制 `.env.example` 为 `.env` 后，可用 `pip install -e ".[models]"` 安装 OpenAI 兼容适配器。其他 LangChain 供应商可使用原生的 `供应商:模型名` 并安装对应集成包。结构化输出使用 function calling，模型超时可通过 `LOL_MODEL_TIMEOUT` 或 `LLM_TIMEOUT` 调整。配置模型后，位置主题、分钟查询和经济转折等明确请求由程序确定计划、参数和结束条件，模型只负责最终解读；含义不清的问题仍会规划步骤、通过 `bind_tools` 生成工具参数、观察结果并决定是否补查，最后用带引用的结构化结果解读。模型超时或返回不合规参数时，保留确定性分析与证据。指定过的分钟和已审核的计划由程序约束。

`rag/knowledge.json` 内置 88 条短知识和两篇复盘长文，覆盖补刀与换血、游走与反野、视野和资源交换等场景。长文按空行划分章节，切分时每个章节保留标题、版本和原文链接。网页「引用依据」可打开原文并查看历史版本标记。运维可按同一结构提供 `var/knowledge.json` 并重启。检索限定位置、对局版本及通用资料，单段超过 600 字符时继续分块。存在赛后统计时，检索结果会附带同位置指标，并针对相对差距较大的指标补充焦点知识，报告按本局数据、知识检查点和训练建议组织双重引用。离线使用中文双字词项及稀有度召回，按标题重合重排。设置 `LOL_EMBEDDING_MODEL` 可加入向量相似度，当前适用于小型知识库。补丁资料需要导入有出处的真实版本文档。

知识库加载时会预计算片段词项和关键词。文档向量按模型与片段哈希存入 SQLite，并批量读取到有容量上限的内存缓存中。修改知识库并重启后，已有向量可以复用，新增或修改的片段会在检索时补算。

模型工具只可读本轮已验证的对局和已载入的文档，没有命令执行或任意路径读取能力。文档作为数据传入，生成解释只接受命中证据集中的引用 ID。引用能否支持具体论断由评测和抽检检查。

查具体版本的改动或资源刷新时间时，需要命中对应版本的资料和对应主题。没有能回答问题的片段时，网页和 CLI 会显示「没有匹配到能回答这个问题的资料。」

资料可以添加 `keywords` 数组，填写玩家常用的简称和问法，例如「偷营地」「走砍」「卡兵线」。命中关键词时优先召回对应条目，仍按位置和版本筛选。知道完整片段 ID 时，也可以直接用该 ID 检索。

启用本地中文向量检索时，先安装 `pip install -e ".[local-rag]"`，再设置 `LOL_EMBEDDING_MODEL=fastembed:BAAI/bge-small-zh-v1.5`。首次查询会下载公开模型，模型默认缓存在 `var/rag-models`，也可设置 `LOL_EMBEDDING_CACHE_DIR`。文档向量存入 `var/rag-vectors.sqlite3`，按模型和正文内容复用。重启进程后可使用已缓存的向量。

网页、CLI 和 MCP 支持同一套关键词与向量检索。普通攻略问题会在符合位置和版本的片段中独立做向量召回。具体版本事实和指定英雄对位仍要求匹配文本证据。可用 `LOL_RAG_VECTOR_MIN_SCORE` 调整余弦相似度阈值，默认 `0.58` 基于当前本地模型和本项目语料。

网页回答里的引用编号可打开对应证据片段及原文链接。“查看本次回溯”会读取原问题、检索问法和工具记录。回答接口和会话轨迹都保存 `citations`，其中保留回答引用过的片段及其出处。以后修改知识库时，已有轨迹仍可核对当时的片段。CLI 可用回答返回的 `trace_id` 执行 `trace --trace-id <编号>`。

### MCP 协议层

`protocols/mcp/server.py` 使用 FastMCP 暴露 `lane_gold` 和 `search_notes` 两个只读工具。安装 `pip install -e ".[mcp]"` 后，可用 `lol-agent-mcp` 或 `python -m lol_agent.app.mcp` 通过 stdio 启动。复盘 Agent 在进程内使用 `ToolRegistry`。

`MCPClient` 支持 stdio 和 Streamable HTTP。每次连接初始化后只为 `allowed_tools` 发现目录，缓存该连接的工具定义，同一连接可调用多次。默认单个请求超时为 10 秒，目录发现最多 8 页，可由调用方设置。`tools/protocol_tools.py` 的 `mcp_tool` 将已允许并发现的 MCP 工具转换为可 `ainvoke` 的 LangChain 工具。

```python
import sys
from mcp import StdioServerParameters
from lol_agent.protocols.mcp.client import MCPClient
from lol_agent.tools.protocol_tools import mcp_tool

async def search_review_notes():
    params = StdioServerParameters(command=sys.executable, args=["-m", "lol_agent.app.mcp"])
    async with MCPClient.stdio(params, allowed_tools={"search_notes"}) as client:
        search = mcp_tool(client, "search_notes")
        return await search.ainvoke({"query": "对位经济差"})
```

## 开发和运行工具

`core/tool.py` 定义 `Tool` 和 `ToolRegistry`。继承 `Tool` 时填好名称和描述，用 Pydantic 定义 `args_schema`，在 `_run` 里实现业务逻辑。注册表也接受现有的 LangChain `@tool` 工具。复盘流程通过注册表绑定工具、验证参数并执行。

```python
from lol_agent.core.tool import ToolRegistry
from lol_agent.tools.calculator import CalculatorTool

tools = ToolRegistry()
tools.register(CalculatorTool())
print(tools.describe())
print(tools.invoke("calculate", {"expression": "(1287 - 410) / 5"})["result"])
```

在项目根目录用命令行发现工具或独立执行。计算工具支持小数、括号、四则运算、取余和有限的整数幂。

```powershell
.\.venv\Scripts\lol-agent.exe tools list
.\.venv\Scripts\lol-agent.exe tools run calculate '{"expression":"(1287 - 410) / 5"}'
.\.venv\Scripts\lol-agent.exe tools run search_web '{"query":"英雄联盟版本公告","backend":"merge","freshness":"week","limit":5}'
```

在 `.env` 配置 `BRAVE_SEARCH_API_KEY` 或 `TAVILY_API_KEY` 即可启用对应来源。`auto` 有时效要求时优先 Brave，其余查询优先 Tavily。首选来源无结果、超时或返回错误时会尝试另一个已配置的来源。`merge` 并行查询两家，按链接去重、按各来源的结果名次合并，并保留来源和错误信息。也可显式指定 `brave` 或 `tavily`。

网页问答和命令行复盘可直接查询下面四项，答案引用对应的时间线帧或事件。

| 工具 | 可以直接问 |
| --- | --- |
| `gold_change_between` | 10 到 15 分钟，我和对位的经济差变化了多少？ |
| `list_match_events` | 14:30 到 16:00 有哪些击杀和推塔？ |
| `unspent_gold` | 我这局散金多少？有没有金币一直挂在身上？ |
| `get_training_progress` | 我的补刀训练进度怎么样？ |

经济查询使用两个整分钟的快照。传入 `scope: "team"` 可比较两队。事件工具按毫秒查询，包含起止时刻。散金工具默认以 1300 金币为阈值，返回购买分钟和挂金时段，网页上的阈值输入框会即时重算同一份数据。训练进度使用当前用户和国服客户端账号已保存的目标，需要登录客户端。

```powershell
.\.venv\Scripts\lol-agent.exe tools run gold_change_between '{"start_minute":10,"end_minute":15}' --match evals/fixtures/cn-review-001.json --opponent-id 6
.\.venv\Scripts\lol-agent.exe tools run list_match_events '{"start_ms":870000,"end_ms":960000,"event_types":["CHAMPION_KILL","BUILDING_KILL"]}' --match examples/cn-match.json
.\.venv\Scripts\lol-agent.exe tools run unspent_gold '{}' --match evals/fixtures/cn-review-001.json
.\.venv\Scripts\lol-agent.exe --user local tools run get_training_progress '{}'
```

网页或交互助手可输入「计算：0.1 + 0.2」或「联网搜索：英雄联盟版本公告」。常规对局复盘继续使用时间线和本地 RAG。联网时只向所选搜索服务发送查询。返回的网页摘要、链接和来源可在回答中查看。

## 测试与评估

`python -m pytest tests/integration/test_real_review_web.py -q` 用脱敏的国服样本验证网页流式复盘、服务重启后的连续追问和引用回溯。

真实对局样本位于 `evals/fixtures/cn-review-001.json`。样本保留 HN1 客户端版本、原始帧时间和两名参赛者的逐分钟数值，比赛 ID 已替换；6 号是人为选定的敌方比较对象。项目的 `timeline --json` 输出、网页「导出复盘」文件和既有 Match JSON 都可以通过 `review --match` 导入。在同一会话中运行：

```powershell
.\.venv\Scripts\lol-agent.exe --session real-demo review "15 分钟我差多少钱？" --match evals/fixtures/cn-review-001.json --opponent-id 6
.\.venv\Scripts\lol-agent.exe --session real-demo review "那 10 分钟呢？"
.\.venv\Scripts\lol-agent.exe --session real-demo review "为什么落后？"
```

该三轮回归随默认评测运行。前两轮分别核对双方累计金币、差额、原始时间和引用。第三轮复用上一轮的 10 分钟上下文并说明因果证据的限度。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
node --test tests/*.test.cjs
.\.venv\Scripts\python.exe -m evals.run --report var/eval-report.json
```

前端脚本可用 `node --check src/lol_agent/app/web/<文件名>.js` 检查语法；`tests/timeline.test.cjs`、`tests/frontend.test.cjs` 和 `tests/wave2.test.cjs` 是不需要额外 npm 依赖的轻量脚本与契约检查。

评测覆盖正常、缺失快照、缺失对局及知识库无答案。报告给出预期答案片段命中率、任务完成率、预期引用命中率、Recall@3、MRR、平均步数和工具成功率。正常返回“缺少快照”属于调用成功。修改模型或 Prompt 后可加 `--configured` 评测配置的模型，加 `--judge-model 供应商:模型名` 对忠实度与引用支撑情况评分；逐题报告保留原始证据供人工抽检。默认 CI 检查离线基线；联网评分会产生模型调用费用。

RAG 检索与引用专项评测使用固定问题集 `evals/retrieval_cases.json`，在无模型、无网络的确定性模式下计算 Recall@1/Recall@K、直接检索与端到端 MRR、引用 ID 有效性、回答引用一致性、引用支撑、数值接地率、无答案拒答率、误拒答率和预期答案片段命中率，并校验 `evals/retrieval_baseline.json` 中的离线基线。实际结果已写入 `evals/retrieval_report.md`：

```powershell
.\.venv\Scripts\python.exe -m evals.retrieval_eval --markdown evals/retrieval_report.md --fail-on-baseline
```

在项目目录运行 `python -m evals.load_test --requests 20 --workers 4` 可压测离线复盘。加 `--configured-storage` 后会连接项目已配置的记忆后端，测试完成后清理临时会话。输出成功数、P50、P95 和吞吐量。

## Agent Harness

`evals/harness.py` 是独立于主流程的评测运行时，用统一场景比较确定性执行与不同模型配置，并注入可重复的故障。场景、断言和环境覆盖写在 `evals/harness_suites.json`。

```powershell
.\.venv\Scripts\python.exe -m evals.harness list
.\.venv\Scripts\python.exe -m evals.harness run --suite all --profiles deterministic --report var/harness.json --markdown var/harness.md --fail-on-error
.\.venv\Scripts\python.exe -m evals.harness run --suite smoke --profiles deterministic,configured --report var/harness-model.json
```

`smoke` 快速检查事实、RAG、缺失证据和提示词注入；`core` 覆盖 8 条基础回归；`roles` 覆盖 30 条位置知识；`resilience` 注入工具超时、模型不可用、缺失对局和上下文预算故障；`all` 合并后三组。`deterministic` 不调用模型，`configured` 使用当前 `.env` 模型，`--models name1,name2` 可增加同一供应商下的模型 Profile。每个用例使用独立临时数据目录和 SQLite 会话，不写入正式 `var/` 数据库。

报告记录通过率、跳过数、平均/P95 耗时、工具成功率和引用率，并保留每个用例的断言、上下文分区、任务笔记和失败摘要。Markdown 报告包含 Profile 对比与失败列表；Harness 不会把 API Key、访问令牌或环境变量写入报告。

网页左侧「开发者工具 → Harness 评测」提供同样的报告页：可选择套件、确定性与当前模型，最多再输入两个模型名称进行矩阵比较。前端通过受认证的异步 Job 运行，轮询使用独立的每分钟 120 次额度，不占用普通接口的每分钟 30 次额度；轮询遇到短暂的网络或服务端错误会按退避间隔重试，连续多次失败后才结束任务。报告写入 `LOL_DATA_DIR/harness/<run_id>.json` 和 `.md`，页面可下载 JSON。同一时间只允许一个 Harness 任务，任务只对发起它的 Bearer 用户可见。

```powershell
# API 入口
GET  /harness/suites
POST /harness/runs
GET  /harness/runs/{run_id}
```

服务启动、数据库保留、日志告警和故障排查见[运行手册](docs/operations.md)。
