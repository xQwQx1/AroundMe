# AroundMe 技术架构设计

| 项目 | 内容 |
|---|---|
| 版本 | v1.1 |
| 日期 | 2026-11-16 |
| 状态 | P0–P8 已完成；P9 本地可用（地点解析、坐标转换、缓存、数据保鲜）已实现 |
| 目标城市 | 广州（首个城市，配置化，不硬编码） |
| 技术栈 | Python 3.11+、FastAPI、SQLite、Streamlit、DeepSeek |

---

## 1. 目标与范围

### 1.1 产品目标

用户提供当前位置、兴趣偏好、搜索范围和预算，系统从多个来源发现附近的活动，完成信息抽取、数据清洗、去重、真实性评估和个性化推荐，并解释“为什么推荐这个”。

### 1.2 MVP 范围

- 单一城市：广州
- 输入：位置（文本或坐标）、兴趣标签、半径、预算、时间窗
- 多源召回：种子数据集 + 手动粘贴/链接导入 + 1 个公开 API
- 归一化、去重、可信度评分
- 个性化排序与推荐理由
- Web 界面与 REST API
- 可选的 LLM 查询解析与 Agent 编排

### 1.3 非目标（明确不做）

- 支付、报名、票务闭环
- 社交功能、评论、UGC 发布
- 多城市同时运营
- 移动端 App
- 实时推送
- 复杂机器学习推荐模型
- 大规模爬虫系统

---

## 2. 设计原则

1. **确定性内核，LLM 增强。** 没有 LLM，系统也能完成完整链路。任何 LLM 调用失败都必须能降级。
2. **三层数据，保留证据链。** `raw_record` → `event` → `search_session / feedback`。原始层不可变，归一化层可重算。
3. **单体优先，边界清晰。** 一个 FastAPI 服务 + 一个 Streamlit 客户端 + 一个 SQLite。模块靠接口隔离，不靠网络隔离。
4. **每个模块都有测试。** 领域层纯函数优先，外部依赖用 Fake 或录制的 fixture。
5. **简单、稳定、可扩展。** 能用标准库和 20 行 Python 解决的，不引入框架。

---

## 3. 核心业务流程

```
用户输入（位置 / 兴趣 / 半径 / 预算 / 时间）
        │
        ▼
[1] 查询理解   QueryParser → UserQuery（结构化、可校验、有默认值）
        │
        ▼
[2] 多源召回   SourceRegistry → 各 SourceAdapter → RawRecord[]
        │
        ▼
[3] 归一化     字段映射 / LLM 抽取 / 日期价格清洗 / 地理编码 / 分类映射
        │
        ▼
[4] 去重合并   分块 → 相似度 → 聚类 → 规范 Event（保留每个来源的链接）
        │
        ▼
[5] 可信度     来源权威 / 完整度 / 跨源印证 / 时效 / 一致性 / 抽取置信
        │
        ▼
[6] 推荐       硬过滤 → 加权排序 → 多样性 → 生成推荐理由
        │
        ▼
[7] 呈现       列表 / 地图 / 详情 + 来源链接 + 可信度标识
        │
        ▼
[8] 反馈       点击 / 收藏 / 隐藏 → 更新兴趣权重、来源权重
```

| 阶段 | 输入 | 输出 | 失败处理 |
|---|---|---|---|
| 查询理解 | 用户表单/文本 | `UserQuery` | 文本解析失败则要求用表单 |
| 多源召回 | `UserQuery` | `RawRecord[]` | 单源失败只影响该源 |
| 归一化 | `RawRecord` | `EventCandidate` | 单条失败进低置信队列 |
| 去重合并 | `EventCandidate[]` | `Event[]` | 保守合并，保留链接可拆分 |
| 可信度 | `Event[]` | 带分数的 `Event[]` | 打分失败降为 C 级 |
| 推荐 | `Event[]` + `UserProfile` | 排序结果 | 排序失败按时间返回 |
| 解释 | 排序结果 | 理由文本 | 失败用模板 |

**两个循环，不要混在一起：**

- **外层用户循环**：用户改条件、看详情、给反馈，产生新的搜索 session。
- **内层 Agent 循环**：一次请求内，Agent 决定调哪个工具、要不要补搜、要不要换源。

一次搜索 = 一个 `search_session`，记录查询快照、来源状态、结果 ID、耗时。它是评估和排障的基本单位。

**预算目标：**

- 纯管道搜索 P95 < 5 秒（本地 SQLite + 缓存）
- LLM 查询解析 < 2 秒
- Agent 最多 6 步；单次请求最多 1 次规划调用 + 少量工具调用

---

## 4. 整体系统架构

```
┌──────────────────────────────────────────────┐
│ Streamlit（瘦客户端：表单、列表、地图、追踪）    │
└───────────────────┬──────────────────────────┘
                    │ HTTP / JSON
┌───────────────────▼──────────────────────────┐
│ FastAPI：路由、Pydantic Schema、错误映射、DI    │
└─────────┬──────────────────────┬─────────────┘
          │                      │
┌─────────▼─────────┐  ┌─────────▼─────────────┐
│ Agent 编排层       │  │ 应用服务层              │
│ 工具注册 / 循环 /   │  │ Search / Ingest /      │
│ 预算 / 追踪 / 降级  │  │ Feedback / Profile     │
└─────────┬─────────┘  └─────────┬─────────────┘
          │  只调用应用服务        │
          └──────────┬───────────┘
                     ▼
          ┌────────────────────────┐
          │ 领域层（纯 Python）      │
          │ 实体、值对象、策略        │
          │ 无 I/O、无框架依赖        │
          └──────────▲─────────────┘
                     │ 实现领域定义的 Protocol
          ┌──────────┴─────────────┐
          │ 基础设施层               │
          │ 数据源适配器 / LLM 网关   │
          │ SQLite 仓储 / 地理编码     │
          │ 缓存 / 配置 / 日志        │
          └────────────────────────┘
```

**依赖规则：**

1. 只能向下依赖：UI → API → Agent/Application → Domain。
2. `domain/` 不允许 import `infra/`、`fastapi`、`openai` 等外部依赖。
3. 外部能力（LLM、数据源、地理编码、数据库）通过 `Protocol` 定义，运行时注入。
4. Agent 只能调用 Application 的公开用例，不能直接碰 Repository 或 SQL。

**运行时拓扑（开发环境）：**

- 进程 1：`uvicorn app.main:app --reload`
- 进程 2：`streamlit run app/ui/Home.py`
- Streamlit 通过 HTTP 调 FastAPI；API 无状态，状态放 SQLite 和 `st.session_state`。

**明确不引入：** LangChain、向量数据库、Celery、Redis、消息队列、微服务、K8s。

---

## 5. 模块划分

| 模块 | 职责 | 关键约束 |
|---|---|---|
| `api/` | 路由、请求/响应 Schema、异常映射、SSE | 薄，不含业务逻辑 |
| `agent/runner.py` | tool loop、预算、trace、critic 重规划、系统提示注入 | 工具是应用服务的薄包装 |
| `agent/critic.py` | 证据是否够用的确定性检查 + 模型修订意见 | 评审失败不阻断回答 |
| `agent/stream.py` | 同步 runner → 事件流（线程 + 队列） | 不复制业务逻辑 |
| `application/search.py` | 过滤、打分、排序、解释 | 唯一知道完整检索流程的地方 |
| `application/memory.py` | 长期记忆抽取、滚动摘要、注入文案 | 失败不影响回答 |
| `application/ingest.py` / `multi_ingest.py` | 拉取、入库、并发、熔断 | 单源失败不影响整体 |
| `application/venue_service.py` | 附近去处：缓存优先、缺失时在线补 | 受地图额度限制 |
| `domain/` | `Event`、`Venue`、`UserQuery`、排序、可信度、去重 | 纯函数，重点测试对象 |
| `sources/` | 每个数据源一个适配器 | 配置驱动，可单独测试 |
| `llm/client.py` | OpenAI 兼容网关：普通调用 + SSE 流式 | 唯一对外的 LLM 出口 |
| `llm/query.py` / `extract.py` / `research.py` | 解析、抽取、评判 | 规则优先，LLM 兜底 |
| `llm/memory.py` / `llm/summary.py` | 偏好抽取、对话摘要 | 有强信号才调用 |
| `infra/` | 腾讯地图、Tavily、路由、SQLite、迁移 | 外部 IO 只在 infra |
| `logging.py` | 日志格式、request_id、轮转 | 密钥不进日志 |
| `ui/` | Streamlit 页面：地图、对话、条件搜索 | 只调 API，不读库 |
| `eval/` | 检索评估 + Agent 任务评估 | 与 `tests/` 分开 |

---

## 6. 调用关系

### 6.1 确定性搜索

```
POST /search
  → run_search()
      1. 解析地点（location_text → 地理编码）或直接用经纬度
      2. search_events()：SQL 过滤（状态/时间/距离/预算）+ 打分排序
      3. 解释：matched_tags / reasons / trust
  → SearchResponse(items, stats, center)
```

### 6.2 Agent 模式

```
POST /chat 或 /chat/stream
  → _prepare()：最近 8 条历史 + 会话摘要 + 长期记忆 + 界面定位
  → run_agent()
      → make_plan()                 2-4 步计划（闲聊跳过）
      → 工具循环（≤6 步 / 20 秒 / 2 万 token）
          resolve_location / search_events / find_venues / plan_route
          web_search / get_event_detail / list_tags / list_sources / save_shortlist
      → detect_shortfalls()         0 条 / 工具全失败 → 证据不足
      → plan_revision()             模型写“下一轮怎么查”，最多重规划 N 次
      → 预算跨轮共享，评审失败就停
  → 落库：chat_message + agent_run；再更新 memory / summary
  → ChatResponse(items, places, plan, replans, trace, steps, tokens)
```

流式路径只是把同一个 `run_agent` 放到工作线程，事件通过队列转成 SSE；
`plan / tool / replan / delta / done / error` 六种事件。

### 6.3 硬规则

1. 工具不实现业务：`search_events` 内部就是调用 `SearchService`。
2. Agent 不计算分数，只读取应用层返回的结果。
3. 每个阶段有显式输入输出类型，可单独测试。
4. 失败隔离：单源失败只影响该源；LLM 失败回退规则；Agent 失败回退固定管道。

### 6.4 降级路径

| 故障 | 行为 |
|---|---|
| 某个数据源超时 | 返回其余来源，`source_status` 标记失败 |
| 地理编码失败（没 key / 无结果 / 上游错） | 返回 503 / 404 / 502 并说明原因；页面退回经纬度输入 |
| LLM 解析失败 | 规则解析，或要求用表单 |
| LLM 抽取失败 | 该条进低置信队列，不影响其他记录 |
| Agent 超步数/超时 | 返回已有结果 + 直接走确定性管道 |
| 数据库写失败 | 整个请求失败并回滚，不做半写 |

---

## 7. 数据模型

### 7.1 三层结构

| 层 | 表 | 特性 |
|---|---|---|
| 原始层 | `raw_record` | 不可变，保留原始 payload 和内容哈希 |
| 规范层 | `event` + `event_source` + `event_tag` | 可重算，保留每个来源的证据 |
| 使用层 | `search_session` + `feedback` | 记录查询与反馈，用于评估和画像 |

### 7.2 表清单

| 表 | 作用 | 关键字段 |
|---|---|---|
| `source` | 数据源注册与权重 | `id, name, kind, reliability_prior, enabled, config_json, last_ok_at` |
| `raw_record` | 不可变原始快照 | `id, source_id, external_id, fetched_at, payload_json, content_hash, parse_status` |
| `event` | 归一化后的规范活动 | 见 7.3 |
| `event_source` | 活动与来源的多对多证据 | `event_id, raw_record_id, source_url, match_confidence, is_primary` |
| `event_tag` | 标签 | `event_id, tag, weight, origin` |
| `user_profile` | 用户画像 | `id, home_lat, home_lng, interests_json, budget_level, default_radius` |
| `search_session` | 一次搜索的完整快照 | `id, profile_id, query_json, result_ids, source_status_json, latency_ms` |
| `feedback` | 反馈事件 | `id, profile_id, event_id, action, created_at` |
| `ingestion_run` | 摄入批次 | `id, source_id, started_at, finished_at, fetched, accepted, rejected, error` |
| `tool_call` | Agent/LLM 可观测性 | `id, session_id, step, tool_name, args_json, result_summary, latency_ms, tokens, status` |
| `agent_run` | 每轮对话轨迹（评估/回放） | `id, session_id, question, answer, mode, steps, tokens, tool_calls, replans, stopped_reason, latency_ms` |
| `chat_message` | 对话文本 | `id, session_id, role, content, created_at` |
| `chat_summary` | 长对话滚动摘要 | `session_id, summary, covered_count, updated_at` |
| `user_memory` | 长期偏好 | `id, profile_id, kind, value, confidence, hits, source` |
| `venue` | 附近去处（公园/美食等） | `id, name, category, address, district, lat, lng, source_id` |
| `geocode_cache` | 地点文本 → 坐标缓存 | `query_text, city, lat, lng, formatted_address, district, provider, created_at` |
| `schema_version` | 迁移版本 | `version, applied_at` |

### 7.3 event 关键字段

```
id, title, summary, category,
start_at, end_at, timezone,
venue_name, address, city, district,
lat, lng, coord_system,
price_min_cents, price_max_cents, currency, is_free,
booking_url, organizer, image_url,
trust_score, trust_level, trust_reasons_json,
status(active/expired/cancelled/unknown),
first_seen_at, last_seen_at
```

### 7.4 数据约定

1. **时间**：数据库统一存 UTC，同时保留原始时区字符串；展示时转本地。
2. **坐标**：全库统一 WGS-84，另存 `coord_system`；GCJ-02 在 adapter 边界转换，绝不混列。
3. **价格**：整数分，不用浮点；`price_min/price_max` 表达区间，`is_free` 单独标记。
4. **溯源**：任何 `event` 必须至少关联一条 `event_source`；没有来源的活动不允许入库。
5. **软删除**：用 `status`，不物理删除，便于审计和回溯。
6. **城市**：`city`、`district` 是查询与索引字段，不是装饰字段。

### 7.5 索引

- `event(status, start_at)`
- `event(city, district, start_at)`
- `event(lat, lng)`（先经纬度范围粗筛，再 Python 算 haversine）
- `event_source(event_id)`
- `raw_record(content_hash)`
- `feedback(profile_id, event_id)`

### 7.6 数据量与 SQLite

- 目标是 10 万条活动以内，SQLite 完全够用。
- 启用 `PRAGMA journal_mode=WAL` 和 `PRAGMA foreign_keys=ON`。
- 数据量再大再考虑 FTS5 或 PostgreSQL，不在 MVP 范围。

---

## 8. 多数据源接入方案

### 8.1 Adapter 协议

```
search(query: UserQuery) -> list[RawRecord]
fetch_detail(external_id) -> RawRecord
health() -> SourceHealth
```

Adapter 只负责：认证、分页、限流、错误分类（auth / rate_limit / network / parse）、把原始响应原样塞进 `RawRecord`。不做字段清洗，不做去重。

### 8.2 四层接入

| 层级 | 类型 | 用途 | 风险 |
|---|---|---|---|
| L1 | 种子数据集（CSV/JSON） | 开发、测试、演示、评估 | 无，必备 |
| L2 | 手动粘贴 / 链接导入 | 万能兜底，验证抽取 | 无 |
| L3 | 官方 API / RSS | 真实数据主力 | 需要 key、有配额 |
| L4 | HTML 抓取 | 最后手段 | 易碎、可能违反 ToS |

**本项目起点**：L1 + L2 + 一个 L3。

### 8.3 广州数据源计划

- L1：广州种子活动集（天河、越秀、海珠、荔湾等），覆盖展览、演出、市集、运动、手作等类别。
- L2：用户粘贴活动文本或链接，系统抽取字段。
- L3：优先活动行、地方文旅、场馆公开接口或 RSS；如果找不到稳定合规的 API，L2 升级为“链接导入”，第三个源顺延到 P6，不虚构接口。

### 8.4 执行与容错

- 第一版：顺序执行，每源独立超时（8 秒），单源失败不影响整体。
- 第二版：`ThreadPoolExecutor` 并发 + 信号量限流，总超时兜底。
- 熔断：连续 N 次失败暂停 15 分钟，半开重试。
- 返回 `source_status`：哪些源成功、耗时、失败原因。

### 8.5 缓存与幂等

- `content_hash` 去重，同源同内容不重复入库。
- 搜索级缓存 `(source, normalized_query)`，短 TTL。
- `ingestion_run` 记录批次，支持“只重算不重抓”。

---

## 9. 可信度评估机制

可信度评估的是**证据强度**，不是事实正确。系统无法证明活动一定举办，只能说明有多少独立证据支持它。

### 9.1 信号与权重

| 信号 | 权重 | 说明 |
|---|---|---|
| 来源权威性 | 25 | 官方票务/主办方 > 聚合平台 > 论坛帖子；可按历史准确率调整 |
| 字段完整度 | 15 | 时间、地点、价格、链接等必填字段的覆盖比例 |
| 跨源印证 | 20 | 多源出现同一活动加分；关键字段冲突扣分 |
| 时效性 | 15 | 未来活动、最近更新加分；过期或长期未更新扣分 |
| 内部一致性 | 10 | 开始<结束、价格区间合理、地址能落到场馆 |
| 抽取置信度 | 10 | 规则命中质量或 LLM confidence |
| 用户反馈 | 5 | 举报/“已结束”标记，后期启用 |

### 9.2 等级与策略

| 分数 | 等级 | 策略 |
|---|---|---|
| ≥ 80 | A 可信 | 默认展示，正常排序 |
| 60–79 | B 较可信 | 默认展示 |
| 40–59 | C 待核实 | 展示但加标识，排序降权 |
| < 40 | D 存疑 | 默认隐藏，可切换查看 |

### 9.3 LLM 的角色

只复核边缘案例：C/D 级、或跨源字段冲突的簇。输入原文 + 抽取字段 + 来源，输出结构化判断：

```
{ verdict: supported / contradicted / insufficient,
  evidence_span: "原文中的依据",
  confidence: 0-1 }
```

必须引用原文片段，禁止自由发挥。结果按内容哈希缓存。**LLM 不打分，只提供证据判断**，最终分数仍由 Python 公式计算。

### 9.4 校准

人工标注 100 条活动（可信/存疑/错误），度量 A 级桶的 precision，目标 ≥ 0.9。该集合同时作为回归测试。

### 9.5 解释性

每条活动返回 `trust_reasons`：哪些信号加分、哪些扣分。UI 展示徽章和原因，而不是只给一个数字。

---

## 10. 个性化推荐机制

### 10.1 四段式

1. **硬过滤**：状态有效、距离 ≤ 半径、价格与预算有交集、时间窗匹配。
2. **加权打分**：见 10.2。
3. **多样性**：同类别最多 2 条，同场馆最多 1 条，简化 MMR 重排。
4. **解释**：从分数分量生成结构化理由，可选 LLM 润色。

### 10.2 打分公式

```
score = 0.30 × 兴趣匹配
      + 0.20 × 距离衰减
      + 0.15 × 时间匹配
      + 0.10 × 预算匹配
      + 0.10 × 可信度
      + 0.05 × 新鲜度
      + 0.05 × 新颖度
      + 0.05 × 热度
```

- 兴趣匹配：用户标签权重与活动标签的重叠度，归一化。
- 距离衰减：`exp(-d / radius)`。
- 时间匹配：活动时段与用户可用时段的交集比例。
- 预算匹配：预算内为 1，略超线性衰减，远超为 0。
- 新颖度：已看过/已收藏降权。
- 热度：收藏/点击的对数归一化，冷启动用来源热度先验。

权重放配置文件，单测验证单调性（距离越近分数不应更低，可信度越高分数不应更低）。

### 10.3 冷启动

引导用户选 5–10 个兴趣标签；默认半径 5km；预算分三档；用来源热度做先验。

### 10.4 反馈学习

标签权重用 EMA：`w ← (1-α)w + α·signal`，α≈0.2。收藏 +1、隐藏 −1、点击 +0.3，按月衰减。

### 10.5 评估

构造 50–100 对人工偏好（A 比 B 更相关），算 nDCG@10 / precision@10；同时监控距离中位数、类别覆盖数、可信度分布。

---

## 11. Python / LLM / Agent 分工

| 能力 | 执行者 | 原因 | 失败降级 |
|---|---|---|---|
| 表单条件解析 | Python | 结构化输入 | — |
| 自由文本 → 查询条件 | LLM | 语言理解 | 规则解析 / 表单 |
| API 字段映射 | Python | 确定性映射 | 记录解析失败 |
| 帖子/文章 → 活动字段 | LLM | 非结构化抽取 | 规则抽取 / 低置信队列 |
| 日期、价格、地址清洗 | Python 优先 | 可判定、可测试 | LLM 兜底 + 校验 |
| 地理编码 | Python + 外部服务 | 确定性调用 | 保留原文，距离未知 |
| 活动去重 | Python | 特征 + 阈值 | 人工复核队列 |
| 可信度打分 | Python | 公式可解释、可校准 | — |
| 边界可信度复核 | LLM | 读原文判断 | 维持 C 级 |
| 排序 | Python | 数值计算 | — |
| 推荐理由 | 模板 → LLM 润色 | 文案自然度 | 直接用模板 |
| 选源、补搜、重试 | Agent | 多步决策 | 固定管道 |
| 持久化、事务 | Python | 必须可靠 | 回滚 |
| 异常恢复 | Python 规则 + Agent 决策 | 两者结合 | 返回已有结果 |

**判断口诀：**

- 能写成 20 行稳定 Python 的，不要用 LLM。
- 需要“读懂人话/脏文本”的，用 LLM，但必须 Schema 校验 + 兜底。
- 需要“根据中间结果决定下一步”的，才用 Agent。
- Agent 不碰数据库、不算分数、不拼 SQL。

---

## 12. Agent 设计

### 12.1 工具集

| 工具 | 作用 |
|---|---|
| `resolve_location(text)` | 地点文本 → 坐标（腾讯地理编码，带缓存）；成功后成为本次搜索圆心 |
| `search_events(query)` | 召回 + 归一 + 去重 + 可信 + 排序，返回 Top N 摘要 |
| `get_event_detail(event_id)` | 单个活动详情与来源证据 |
| `list_tags()` | 当前库里的兴趣标签，供模型把用户的话映射成标签 |
| `list_sources()` | 数据源状态，决定是否换源 |
| `save_shortlist(event_ids)` | 保存候选，供多轮对比 |

### 12.2 循环

观察 → 决策 → 调工具 → 观察，最多 6 步；token / 时间 / 工具调用次数三重预算；达到条件或预算即停。

### 12.3 护栏

- 工具参数 Pydantic 校验，非法参数直接拒绝。
- 每个工具有超时和幂等约定。
- 禁止 Agent 传任意 URL 抓取（SSRF），只允许白名单源。
- 所有调用写 `tool_call` 表，UI 可展示“Agent 做了什么”。

### 12.4 实现方式

自写 tool loop，约 150–250 行，不使用 LangChain。理由是工具只有 6 个、模型是 OpenAI 兼容接口，自写更透明、更易调试，也符合学习目标。等需要多 Agent 协作或复杂记忆时再评估 LangGraph。

### 12.5 降级

Agent 是可选模式：`/search` 永远保留确定性管道；Agent 失败、超时、超预算时回退到固定管道。

---

## 13. 技术难点

| 难点 | 影响 | 对策 |
|---|---|---|
| 数据源合规与稳定性 | 最大不确定性，可能没数据 | Adapter 隔离；种子 + 粘贴保底；优先官方 API/RSS |
| 跨源实体对齐 | 重复活动、错误合并 | 分块 + 多信号 + 保守阈值；link 表可拆分 |
| 地址与坐标系 | 距离算错、地图偏移 | 统一 WGS-84；GCJ-02 在 adapter 边界转换 |
| 模糊时间表达 | “每周六”无法结构化 | MVP 只收具体场次；周期性活动后置 |
| 信任评估无 ground truth | 分数不可信 | 小规模标注 + A 级 precision 校准 |
| LLM 幻觉/格式不稳 | 抽取错字段 | JSON Schema + 证据引用 + 重试 + 规则兜底 |
| 延迟与成本 | 体验差、账单失控 | 并发、缓存、小模型、边缘案例才用 LLM |
| 评估困难 | 不知道改动是否变好 | 金标准集 + 离线指标 + 回归 |
| 范围蔓延 | 做不完 | 阶段化垂直切片，每阶段可运行 |
| 双进程与状态 | 调试烦 | API 无状态，`session_state` 只放 UI 状态 |

---

## 14. 分阶段开发计划

| 阶段 | 目标 | 交付物 | 验收标准 |
|---|---|---|---|
| P0 骨架 | 工程地基 | 目录、配置、领域模型、schema、迁移、种子数据、测试 | `pytest` 全绿；一条命令建库并导入种子 |
| P1 单源管道 | 打通“进→洗→查” | 1 个 adapter、Normalizer、Cleaner、CLI 搜索 | CLI 按距离/类别返回结果；清洗规则有单测 |
| P2 去重 + 可信度 | 数据质量 | 分块、相似度、合并、信任打分、金标准集 | 去重 F1 ≥ 0.8；A 级 precision ≥ 0.9 |
| P3 API + UI | 可用雏形 | `/search`、`/events/{id}`、`/sources`、Streamlit 页面 | 浏览器完成完整搜索，显示来源与可信度 |
| P4 LLM 层 | 自然语言入口 | LLMGateway、查询解析、粘贴抽取、校验与降级 | 解析评估集准确率 ≥ 90%；LLM 故障仍可用 |
| P5 Agent | 多步编排 | 5 个工具、tool loop、trace、feature flag | 模糊查询场景成功率达标；超步数能降级 |
| P6 多源与韧性 | 真实数据 | 第 2/3 个源、并发、熔断、缓存、源健康页 | 单源故障不影响整体 |
| P7 推荐与反馈 | 个性化 | 排序、多样性、理由、画像 EMA、反馈接口 | nDCG 优于 baseline；多样性达标 |
| P8 评估与打磨 | 收尾 | 全量评估、文档、演示脚本、性能优化 | 回归全绿；README 可复现 |
| P9 本地可用 | 真实输入 | 腾讯地理编码、GCJ-02 转换、地点缓存、过期清理、智谱/Ollama 接入 | 本机能用真实地点名搜索；`refresh` 一条命令保鲜 |

按每周 10–15 小时，约 6–8 周。P0–P3 不接 LLM。

---

## 15. 测试策略

| 层级 | 对象 | 方式 |
|---|---|---|
| 单元 | domain 纯函数：清洗、相似度、信任分、排序分 | 快速、无 I/O、覆盖边界 |
| 契约 | 每个 SourceAdapter | 录制真实响应为 fixture，断言 RawRecord 结构 |
| 集成 | 管道 + 临时 SQLite | 种子数据跑完整链路 |
| 接口 | FastAPI | `TestClient`，覆盖错误码与降级 |
| LLM | 网关与抽取 | `FakeLLM` 回放固定响应；真实调用标记 `live` |
| Agent | 工具循环 | 录制工具调用序列，确定性回放 |
| 评估 | 去重/信任/排序 | `eval/` 金标准集，单独命令运行 |

**原则：**

- 每个模块合入前必须有测试。
- 测试不依赖真实网络和真实 LLM。
- 金标准集版本化，改动指标必须能复现。

---

## 16. 目录结构

```
aroundme/
  app/
    api/            # 路由与 schema
    agent/          # 工具、循环、trace
    application/    # search / ingest / feedback / profile
    domain/         # 实体、值对象、策略（纯）
    sources/        # 各数据源 adapter + 注册表
    normalize/      # 映射、抽取、清洗、地理编码
    dedup/          # 分块、相似度、合并
    trust/          # 信号与打分
    ranking/        # 过滤、打分、多样性、解释
    profile/        # 画像与反馈
    infra/          # db、llm、http、cache、config
    ui/             # Streamlit 页面
    main.py         # FastAPI 入口
    cli.py          # 建库、导入、搜索
  migrations/
    001_init.sql
  data/
    seed/guangzhou_events.csv
  tests/
    unit/ contract/ integration/ e2e/ fixtures/
  eval/
    datasets/ run_eval.py
  docs/
    architecture.md
```

---

## 17. 架构决策记录（ADR）

| 编号 | 决策 | 理由 | 代价 |
|---|---|---|---|
| ADR-001 | 确定性内核 + LLM 增强 | 可测试、可降级，先掌握软件工程主线 | LLM 能力后置 |
| ADR-002 | raw/event/session 三层数据 | 可重放、可审计、可调参 | 存储与代码略多 |
| ADR-003 | `sqlite3` + 手写 SQL + 编号迁移 | 零依赖、透明、便于学习 | 样板代码与手工迁移 |
| ADR-004 | 自写 tool loop，不用 LangChain | 透明、可控、符合学习目标 | 需自己实现重试与追踪 |
| ADR-005 | 全库统一 WGS-84 | 与 pydeck/OSM 底图一致，避免偏移 | 需在 adapter 边界转换 GCJ-02 |
| ADR-006 | FastAPI 与 Streamlit 分离 | UI 可替换、接口可测、Agent 复用 | 开发需两个进程 |
| ADR-007 | DeepSeek 走 OpenAI 兼容网关 | 成本低、可切换供应商 | 需处理格式不稳与限流 |
| ADR-008 | 单体优先，不引入中间件 | 个人开发可维护 | 扩展需后续重构 |

---

## 18. 开放问题

1. L3 数据源最终选谁：活动行、地方文旅、场馆 RSS，还是链接导入？
2. 地理编码已选腾讯位置服务（个人开发者免费额度更持久）；高德作为备选，切换只需换适配器。
3. 地图组件待定：pydeck + OSM（免费，国内可能慢）或腾讯/高德 JS 地图（要额外 key 与安全密钥）。
4. 部署方式：本机演示，还是云服务器？影响 CORS、密钥管理和进程守护。
