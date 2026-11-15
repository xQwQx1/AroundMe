# AroundMe

兴趣活动发现 Agent：给定位置、兴趣、搜索半径和预算，从多个来源发现附近活动，完成信息抽取、清洗、去重、可信度评估和个性化推荐。

## 文档

- [技术架构](docs/architecture.md)
- [离线评估](docs/evaluation.md)

## 当前进度

- [x] 架构设计（v1.0）
- [x] P0 工程骨架（配置、领域模型、数据库、种子数据、API、页面）
- [x] P1 单源搜索管道（硬过滤、打分排序、CLI 搜索）
- [x] P2 去重合并与可信度评估
- [x] P3 搜索 API 与界面
- [x] P4 LLM 层（一句话解析、粘贴抽取、规则降级）
- [x] P5 Agent 编排（工具集、自写 tool loop、执行轨迹）
- [x] P6 多源与韧性（并发抓取、失败隔离、熔断、源健康）
- [x] P7 推荐与反馈（八分量排序、画像 EMA、多样性、推荐理由）
- [x] P8 评估与打磨（金标准集、nDCG/F1、回归阈值、文档）
- [ ] P7 推荐与反馈
- [ ] P8 评估与打磨

## 本地开发

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

### 建库并导入数据

```powershell
python -m app.cli init-db
python -m app.cli ingest
```

`ingest` 会并发抓取所有已注册的数据源：

| 来源 | 类型 | 条数 | 说明 |
|---|---|---|---|
| `seed-gz` | seed | 30 | 主种子 CSV |
| `manual-gz` | manual | 8 | 补充来源，其中 3 条与主种子重复 |
| `json-gz` | api | 4 | JSON Feed，演示第二种数据格式 |

重复记录会被合并成一条活动，来源保留为多条证据，可信度随之提高。

`python -m app.cli seed` 只导入前两份 CSV，保留它是为了测试和最小复现。

### 查看数据源健康

```powershell
python -m app.cli sources
```

显示每个源的连续失败次数和上次成功时间。连续失败 3 次会进入熔断，5 分钟内不再重试。

### 重算可信度

```powershell
python -m app.cli trust
```

可信度依赖当前时间（活动越来越近、信息越来越旧），改了数据或过一段时间后可以单独重算，不需要重新抓取。

### 搜索活动

```powershell
# 城市中心 8 公里内，喜欢爵士或音乐，预算 150 元以内，最多 5 条
python -m app.cli search --radius 8 --interest 爵士 --interest 音乐 --budget 150 --limit 5

# 只看未来 7 天
python -m app.cli search --days 7
```

输出会列出每条活动的得分、距离、价格和命中的兴趣标签，以及被排除的原因统计。

### 启动 API

```powershell
uvicorn app.main:app --reload
```

打开 <http://127.0.0.1:8000/docs> 可以看到接口文档，<http://127.0.0.1:8000/health> 是健康检查。

| 接口 | 作用 |
|---|---|
| `GET /health` | 服务与数据库状态 |
| `POST /search` | 按位置、兴趣、预算搜索活动 |
| `GET /events/{id}` | 活动详情，含全部来源与可信度理由 |
| `GET /sources` | 数据源列表、活动数与健康状态（连续失败、上次成功） |
| `GET /tags` | 标签及使用次数，给页面做兴趣选项 |
| `POST /parse` | 一句话 → 结构化搜索条件（LLM，失败退回规则） |
| `POST /extract` | 粘贴活动文本 → 结构化活动（只预览，不入库） |
| `POST /agent` | 多步 Agent：模型自己决定搜索、换条件、查详情 |
| `GET /profile/{id}` | 用户画像：兴趣权重、预算档、默认半径 |
| `POST /feedback` | 记录收藏/隐藏/点击，并用 EMA 更新画像 |

搜索示例：

```powershell
curl.exe -X POST http://127.0.0.1:8000/search `
  -H "Content-Type: application/json" `
  -d '{"radius_km": 8, "interests": ["爵士"], "budget_max_yuan": 200, "limit": 5}'
```

### 启动页面

另开一个终端：

```powershell
streamlit run streamlit_app.py
```

打开 <http://127.0.0.1:8501>，在左侧选兴趣、半径和预算，点“搜索”。

每条结果下方有“收藏 / 隐藏”按钮，点击后左侧“我的画像”会更新兴趣权重；
后续搜索会用画像补默认条件，并降低已隐藏活动的排名。

### 个性化与反馈

排序从 3 个分量扩展到 8 个（权重见 `app/domain/ranking.py`）：

```
兴趣 30% · 距离 20% · 时间 15% · 预算 10%
可信度 10% · 新鲜度 5% · 新颖度 5% · 热度 5%
```

- 用户没提供的条件（兴趣、时间窗、预算）对应分量不参与，权重自动归一化。
- 每条结果带 `reasons`（命中兴趣、步行可达、可信度）和 `components`（各分量得分），能解释“为什么推荐它”。
- 带 `profile_id` 搜索时启用多样性重排：同类别最多 2 条，同场馆最多 1 条。
- 反馈用 EMA 更新画像：收藏/去过 +1、点击 +0.3、隐藏 −1，α = 0.2，权重夹在 0 到 1。

目前只有一个演示画像 `demo-user`，没有登录体系。

页面顶部还可以直接写一句话：

```
这周末想听点爵士，预算 200 以内
```

它会被解析成 `interests / days / budget_max_yuan / radius_km` 再搜索。

- **不配 LLM 也能用**：默认走规则解析（关键词 + 正则），结果是确定的。
- 要启用 DeepSeek：在 `.env` 里设置

```powershell
AROUNDME_ENABLE_LLM=true
AROUNDME_LLM_API_KEY=sk-...
```

- LLM 调用失败、超时、返回格式不对时，自动退回规则解析，并在响应的 `warnings` 里说明原因。
- 同一句话会命中进程内缓存，不重复计费。

`POST /extract` 需要 LLM；未启用时返回 503。抽取结果是预览，不会写库。

### Agent 模式（可选）

固定管道是“解析 → 搜索 → 展示”，一条路走到底。Agent 模式会让模型看结果再决定下一步：

```
用户提问 → 调 search_events → 结果太少 → 自己决定放大半径重搜 → 给出推荐
```

页面上勾选“Agent 模式”，或直接调接口：

```powershell
curl.exe -X POST http://127.0.0.1:8000/agent `
  -H "Content-Type: application/json" `
  -d '{"question": "周末想听点音乐，预算 150 以内"}'
```

- 必须显式开启：`AROUNDME_ENABLE_AGENT=true`，否则返回 503。
- 想真正多步决策还要开 LLM：`AROUNDME_ENABLE_LLM=true` + API key。
- 只开 Agent 不开 LLM 时，自动退化成规则管道，仍然能返回结果。
- 三重预算：最多 6 步、20 秒、2 万 token；任何一项超了都会停下来并返回已有结果。
- 每次工具调用都会写进 `tool_call` 表，响应里的 `trace` 可以看到每一步。

## 离线评估

```powershell
python -m eval.run_eval
```

固定时间、临时建库、跑三组金标准集，任何指标低于阈值就返回非 0：

```
== 去重 ==
  P=1.000  R=1.000  F1=1.000  (tp=10 fp=0 fn=0)
== 排序 ==
  nDCG@10=0.744  P@3=0.733  (5 个查询)
== 可信度 ==
  A 级 3 条，precision=1.000  分布 A3 B36 C0 D0
== 延迟 ==
  p50=6.5ms  p95=7.2ms  (30 次)
```

数据集、指标定义和局限见 [离线评估](docs/evaluation.md)。

## 已知限制

- 数据是合成的，39 条活动；换成真实数据后指标要重新校准。
- 只支持广州，新增城市需要补 `CityProfile`。
- 没有登录体系，画像固定为 `demo-user`，反馈没有用户隔离。
- LLM 与 Agent 默认关闭；不配密钥时降级为规则解析和固定管道。
- 评估样本小（25 对去重、5 个查询），只能当回归信号，不是对外准确率。

## 配置

复制 `.env.example` 为 `.env`，按需修改。`.env` 不提交到 git，密钥只放在环境变量里。

## 测试

```powershell
pytest
```
