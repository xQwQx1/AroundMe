# AroundMe

[![CI](https://github.com/xQwQx1/AroundMe/actions/workflows/ci.yml/badge.svg)](https://github.com/xQwQx1/AroundMe/actions)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

<!-- 截图占位：把截图保存为 docs/images/home.png 后，删除本行和最后一行，图片就会显示
![AroundMe 首页：地图 + 对话](docs/images/home.png)
-->

兴趣活动发现 Agent：给定位置、兴趣、搜索半径和预算，从多个来源发现附近活动，完成信息抽取、清洗、去重、可信度评估和个性化推荐。

## 文档

- [技术架构](docs/architecture.md)
- [离线评估](docs/evaluation.md)
- [本地完整跑通（智谱 + 腾讯地图）](docs/local-run.md)
- [活动数据源评估（待审查）](docs/data-sources.md)
- [更新日志](CHANGELOG.md)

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
- [x] P9 本地可用（地点解析、地图坐标转换、缓存、数据保鲜）
- [x] P10 真实数据（广州图书馆自动接入、商业演出粘贴入库）
- [x] P11 数据扩容（图书馆深抓、秀动 + 市局审批自动接入、公园/动物园/电影院等场地）
- [x] P12 数据治理与体验（过期/合成数据清理、LLM 研究模式、地图与浏览器定位）
- [x] P13 排序与界面（距离优先排序、应用化界面：顶栏/标签页/卡片主题）
- [x] P14 对话为核心（地图置顶、常驻对话、去处/美食/绿道推荐、骑行/步行路线规划）
- [x] P15 Agent 评审与重规划（确定性证据检查 + 模型修订意见，最多 2 次重查）
- [x] P16 可验证性与上下文（Agent 任务评估、长期记忆、滚动摘要、SSE 流式回答）
- [x] P17 工程化地基（结构化日志 + request_id、日志轮转、GitHub Actions CI）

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
| `seed-gz` | seed | 30 | 主种子 CSV（合成数据） |
| `manual-gz` | manual | 8 | 补充来源，其中 3 条与主种子重复 |
| `json-gz` | api | 4 | JSON Feed，演示第二种数据格式 |
| `gzlib` | html | 每批 72 | **广州图书馆官方活动**（12 页，需要联网） |
| `showstart-gz` | html | 每批 40 | **秀动广州**：livehouse/小剧场，带购票链接（需要联网） |
| `gzwglj` | html | 每批 ~170 | **广州市文广旅局营业性演出审批**（官方口径，需要联网） |

`seed-venues`（37 条公园/动物园/电影院等场地）由同一命令顺带导入，不进活动表。

重复记录会被合并成一条活动，来源保留为多条证据，可信度随之提高。
三个 `html` 源是联网源：`AROUNDME_ENABLE_LIVE_SOURCES=false` 时只跑本地源（测试默认如此）。
广州图书馆的翻页数用 `AROUNDME_LIBRARY_MAX_PAGES` 调（默认 12，列表实际有 1700+ 页）。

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

# 按地点搜索（需要腾讯地图 key，见 docs/local-run.md）
python -m app.cli search --place 珠江新城 --interest 爵士 --radius 3
```

输出会列出每条活动的得分、距离、价格和命中的兴趣标签，以及被排除的原因统计。

### 解析地点（需要腾讯地图 key）

```powershell
python -m app.cli locate --text 珠江新城
```

它会把地址转成 WGS-84 坐标并缓存；后续同一句地点不再消耗地图配额。

### 自动抓取的商业演出

商业演出现在有两条**免费、无需登录**的自动通道：

| 来源 | 拿到什么 | 没有的 |
|---|---|---|
| `showstart-gz`（秀动广州） | 演出名、艺人、时间、场馆、**票价、购票链接** | 街道地址（靠补坐标） |
| `gzwglj`（市文广旅局审批表） | 演出名、举办单位、日期区间、演出场所、许可编号 | 票价、海报、购票链接 |

秀动的列表页服务端直出 HTML，`pageNo` 翻页，一次抓 2 页 = 40 条；
市局每周发一条汇总，一条页面就是一张表（`演出时间` 只有日期，按“当天全天”入库）。

抓完之后跑一次补坐标，它们才能参与距离搜索：

```powershell
python -m app.cli refresh   # 抓取 → 补坐标（默认每轮 60 条）→ 过期 → 重算可信度
```

补坐标用腾讯地理编码，按“地址 → 场馆名”的顺序解析，结果进 `geocode_cache`，
同一个场馆第二次是零请求。想一次补更多条：调 `AROUNDME_GEO_ENRICHMENT_LIMIT`。

> **小红书 / 微博 / 公众号**：没有可用接口，也不做自动抓取（登录态、反爬、ToS）。
> 这类内容走“复制分享文案 → 粘贴 → 抽取”：`POST /extract` 会先去掉
> `点击链接打开小红书`、话题标签、表情等噪声，再交给模型抽字段；
> 原文链接会附在末尾，用来填 `booking_url`。规则见 `app/application/social.py`。

### 手动导入商业演出

大麦、广州大剧院、星海音乐厅、花城满座都没有稳定的公开接口（官方站点还有反爬），
所以这几家仍然走“粘贴 → 抽取 → 确认入库”：

1. 页面下方「粘贴一条活动，自动抽取字段」→ 粘贴活动文案 → 点「抽取」；
2. 核对标题、时间、场馆、票价，点「确认并保存到活动库」；
3. 有地址时自动调腾讯地理编码补坐标，保存后就能被距离搜索命中；
4. 重复保存同一条活动会合并，不会产生第二条。

也可以直接调接口：

```powershell
$body = '{"title":"音乐剧《测试之夜》","start_at":"2026-11-28T19:30:00+08:00","venue_name":"广州大剧院","address":"广州市天河区珠江东路1号","price_min_cents":18000,"tags":["音乐剧"]}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/events `
  -ContentType 'application/json; charset=utf-8' `
  -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

### 清理过期/测试数据

```powershell
python -m app.cli purge
```

一次删掉：合成活动（seed/manual/json 来源）、已结束活动、人员备案类的低质量标题、
同名同区的重复场地、失去归属的原始记录。
服务启动时也会自动把已结束的活动标成过期，所以搜索结果不会出现“昨天的活动”。

合成数据默认不再导入（`AROUNDME_ENABLE_DEMO_SOURCES=false`）；要跑演示再打开。

### 研究模式（LLM 扩词 + 逐条评判）

页面「一句话描述」下面勾选「研究模式」，或直接调接口：

```powershell
$body = '{"question": "周末想听点爵士，预算200以内", "location_text": "珠江新城", "limit": 5}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/research `
  -ContentType 'application/json; charset=utf-8' `
  -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

它做两件事，**不是让模型上网找活动**：

1. 把需求扩展成更多兴趣词（只用本地库里存在的标签），各召回一次再合并；
2. 对候选逐条打分（0-1）并给 `recommend/maybe/skip` 和一句理由。

候选永远来自本地真实抓取的数据，模型只负责扩词和排序，所以不会编出不存在的演出。
没有 LLM 时自动退化为普通搜索，结果里 `relevance` 为空。

### 多轮对话

页面顶部「和助手对话」支持连续追问，同一 session 的历史消息会带给模型：

```powershell
$body = '{"message": "番禺区这周末有什么适合带娃的？"}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/chat `
  -ContentType 'application/json; charset=utf-8' `
  -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

返回里的 `session_id` 带着再发一次，就接着上一轮聊。对话记录存在 `chat_message` 表，
只回放最近 8 条文本；工具调用每轮重新决策。

#### 流式回答（SSE）

`POST /chat/stream` 用 SSE 一边跑一边推，页面就是靠它做到“打字机”效果的：

```powershell
curl -N -X POST http://127.0.0.1:8000/chat/stream ^
  -H "Content-Type: application/json" ^
  -d "{\"message\":\"番禺附近有什么好吃的\"}"
```

事件顺序：

| 事件 | 内容 | 用途 |
|---|---|---|
| `start` | session_id、是否带摘要、读到的记忆 | 先建气泡 |
| `plan` | 执行计划 | 显示“打算怎么查” |
| `tool` | 工具名、状态、耗时 | 显示“正在查” |
| `replan` | 差在哪、评审建议 | 解释为什么又查一遍 |
| `delta` | 回答增量 | 逐字显示 |
| `done` | 和 `POST /chat` 相同的完整结果 | 落库、渲染卡片 |
| `error` | 出错原因 | 显示失败原因 |

没开 LLM 时只会有 `start` + `done`（固定管道一次给完）。

#### 上下文与长期记忆

两件事分开做（都在 `app/application/memory.py`）：

- **短期**：历史只回放最近 8 条；更早的消息攒够 8 条就压成 3-5 行摘要，
  存进 `chat_summary`，下一轮作为“之前对话的摘要”进系统提示；
- **长期**：用户句子里出现“我住/我喜欢/预算/不吃/带娃”这类强信号时，
  让模型抽成 `interest / area / budget / habit / note` 存进 `user_memory`。
  同一个说法重复出现会 `hits + 1`、置信度 +0.15（说过三次比说过一次更可信）。

注入提示词时还会合并 `user_profile.interests`——也就是你点“收藏/隐藏”累积出来的权重，
所以**反馈第一次真正进入了对话**，而不只是搜索排序。两个来源都为空时，提示词里不会出现这一段。

```powershell
# 看一眼记住了什么
sqlite3 data/aroundme.db "select kind, value, hits, confidence from user_memory;"
```

### 联网找线索（Tavily）

联网搜索现在是 Agent 的一个工具（`web_search`），不是独立脚本：

- 页面对话框上方勾选「允许联网搜索」，`POST /chat` 传 `"allow_web": true`；
- Agent 自己判断本地数据够不够，需要时调用 `web_search`，再结合结果回答并给出来源链接；
- 没配 `AROUNDME_TAVILY_API_KEY` 时开关不可用，工具调用会返回“联网搜索未开启”。

独立接口 `POST /research/web` 仍保留，用于“只想要线索、不要对话”的场景。

### 地图与浏览器定位

结果下方有一张地图：红点活动、绿点场地、蓝圈搜索半径。

底图默认高德（中文建筑/POI），`AROUNDME_MAP_TILES=osm` 可切回 OpenStreetMap。
高德瓦片属于非官方用法，个人自用没问题；对外请换成有授权的腾讯/高德 JS API。

左侧「地点」现在是四选一：**手填地点 > 区域 > 浏览器定位 > 城市中心**，
并且会显示「当前中心：番禺区（22.9380, 113.3840）」，搜索结果的头部也会回显坐标——
不会再出现“定位在番禺、却一直从越秀搜”的错觉。

「📍 使用我的位置」按钮：浏览器授权后会读取经纬度，
优先写进页面 URL（`?lat=..&lng=..`）并刷新；如果浏览器/iframe 不允许跳转，
把组件里显示的坐标粘到「或粘贴坐标」也一样。选「番禺区」等区域则不需要任何定位权限。

### 找附近的公园、动物园、电影院

场地和活动是两类数据：场地没有开始时间，只有位置和类型。

```powershell
# 用离线种子（37 条，不需要地图 key）
python -m app.cli venues-seed

# 找附近场地
python -m app.cli venues --place 珠江新城 --radius 5 --category 公园 --category 动物园

# 从腾讯地图在线抓一批（需要 key，会消耗地点搜索额度）
python -m app.cli venues-refresh --place 珠江新城 --radius 5
```

页面上对应「附近好去处」区块：选类型、拖半径、点「查找场地」；
点「从地图刷新附近场地」才会打地图接口，平时读库。

### 日常数据维护

```powershell
python -m app.cli refresh
```

一次做四件事：重新抓取所有源 → 给缺坐标的活动补地理编码 →
把已结束的活动标记为过期 → 重算可信度。
可以挂到 Windows 任务计划程序里每天跑一次，数据就不会越来越旧。

### 启动 API

```powershell
uvicorn app.main:app --no-access-log
```

`--no-access-log` 关掉 uvicorn 自带的访问日志：我们自己的中间件会打一行带
`request_id` 和耗时的日志，两行重复没必要。`--reload` 在部分 Windows 环境会卡在
multiprocessing 命名管道上，所以默认不用；改完代码重启进程即可。

打开 <http://127.0.0.1:8000/docs> 可以看到接口文档，<http://127.0.0.1:8000/health> 是健康检查。

| 接口 | 作用 |
|---|---|
| `GET /health` | 服务与数据库状态 |
| `POST /search` | 按位置、兴趣、预算搜索活动（`location_text` 或 `lat/lng`，`sort=distance/relevance`） |
| `POST /venues/search` | 找附近场地（公园/动物园/电影院…），支持类目过滤 |
| `POST /venues/refresh` | 从腾讯地图在线抓一批场地入库，再返回列表（需 key） |
| `POST /geocode` | 地点文本 → 坐标（腾讯地图，带缓存） |
| `GET /events/{id}` | 活动详情，含全部来源与可信度理由 |
| `POST /events` | 手动入库（粘贴/抽取确认后写库，走去重与可信度链路） |
| `GET /sources` | 数据源列表、活动数与健康状态（连续失败、上次成功） |
| `GET /tags` | 标签及使用次数，给页面做兴趣选项 |
| `POST /parse` | 一句话 → 结构化搜索条件（LLM，失败退回规则） |
| `POST /extract` | 粘贴活动文本 → 结构化活动（只预览，不入库） |
| `POST /agent` | 多步 Agent：模型自己决定搜索、换条件、查详情 |
| `POST /chat` | 多轮对话：带 `session_id` 继续上一轮，历史消息一起给模型 |
| `POST /research` | 研究模式：LLM 扩词召回 + 逐条评判 |
| `POST /research/web` | 联网线索：Tavily 搜索 + LLM 抽取（不入库） |
| `POST /route` | 路线规划：步行 / 骑行 / 驾车，返回距离、时长、主要路段 |
| `GET /profile/{id}` | 用户画像：兴趣权重、预算档、默认半径 |
| `POST /feedback` | 记录收藏/隐藏/点击，并用 EMA 更新画像 |

搜索示例（PowerShell；中文 body 用 UTF-8 字节发送，避免编码问题）：

默认排序是 `distance`：**距离由近到远；0.5 公里一档，档内兴趣命中多的在前**。
要按原来的八分量综合得分排，传 `"sort": "relevance"`；页面上对应左侧「排序」单选。

```powershell
$body = '{"radius_km": 8, "interests": ["爵士"], "budget_max_yuan": 200, "limit": 5}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/search `
  -ContentType 'application/json; charset=utf-8' `
  -Body ([Text.Encoding]::UTF8.GetBytes($body))

# 按地点名（需要腾讯地图 key）
$body = '{"location_text": "珠江新城", "radius_km": 3, "interests": ["爵士"]}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/search `
  -ContentType 'application/json; charset=utf-8' `
  -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

### 启动页面

另开一个终端：

```powershell
streamlit run streamlit_app.py
```

打开 <http://127.0.0.1:8501>，页面从上到下是：**地图 → 对话 → 推荐结果 → 更多功能**。

- 地图置顶：当前中心 + 半径 + 红点活动、绿点去处。换区域、贴坐标、用定位都会让地图立刻跟过去；
- 对话区常驻：输入框上方有「允许联网搜索（Tavily）」开关，
  打开后 Agent 可以自己决定是否调用 `web_search` 查公开网页；
- 每条回答下面能展开「执行计划」「执行过程」和活动/去处卡片；
- 条件搜索、附近好去处、数据管理收进「更多功能」里，不抢主流程。

#### 定位是怎么生效的

Streamlit 的 HTML 组件跑在 iframe 里，iframe 改不了父页面地址，所以在组件里点
「使用我的位置」永远不会让页面变化。现在改成走 API 的定位页：

1. 侧边栏「📍 使用我的位置」是普通链接，整页跳到 `http://127.0.0.1:8000/locate`；
2. 定位页取到坐标后跳回 `AROUNDME_UI_URL`，地址栏带 `?lat=&lng=&acc=`；
3. 页面只接收一次坐标就把它从地址栏清掉，同时把地图中心、后续搜索、Agent 的
   “当前定位”一起切过去；`?s=<session>` 保留，对话文本会从库里接回来。

三种定位来源（浏览器定位 / 粘贴坐标 / 选区域）都是「谁最后被改动谁生效」，
不会再出现“选过区域之后坐标永远不生效”。改端口或用局域网访问时，记得同步
`AROUNDME_UI_URL`，否则定位后跳不回这个页面。

> 改完 Python 代码要重启 API 进程（`start.bat` 里的窗口），否则页面调用的是旧代码。

结果下方是「附近好去处」：选类型（公园、动物园、电影院……）和半径，
点「查找场地」看附近场地，点「从地图刷新附近场地」才会联网抓取。

每条结果下方有“收藏 / 隐藏”按钮，点击后左侧“我的画像”会更新兴趣权重；
后续搜索会用画像补默认条件，并降低已隐藏活动的排名。

### 开启真实地点与 LLM（本地完整功能）

复制 `.env.example` 为 `.env`，填两项即可：

```powershell
# 腾讯位置服务（地址解析）：lbs.qq.com 申请，个人开发者有免费额度
AROUNDME_TENCENT_MAP_KEY=你的key

# 智谱 GLM-4-Flash（免费）：bigmodel.cn 申请
AROUNDME_ENABLE_LLM=true
AROUNDME_ENABLE_AGENT=true
AROUNDME_LLM_BASE_URL=https://open.bigmodel.cn/api/paas/v4
AROUNDME_LLM_MODEL=glm-4-flash-250414
AROUNDME_LLM_API_KEY=你的key
```

> `glm-4.7-flash` 也免费，但高峰常返回 `429`；客户端会自动重试两次，仍失败就换
> `glm-4-flash-250414`。两个模型都支持 JSON 模式和工具调用。

不配也能跑：地点解析关闭后页面退回经纬度输入，一句话搜索走规则解析。
申请步骤、验证命令和常见错误见 [本地完整跑通](docs/local-run.md)。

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
用户提问 → 调 resolve_location 解析地点 → 调 search_events → 结果太少 → 放大半径重搜 → 给出推荐
```

页面上勾选“Agent 模式”，或直接调接口：

```powershell
$body = '{"question": "珠江新城附近周末想听点音乐，预算 150 以内"}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/agent `
  -ContentType 'application/json; charset=utf-8' `
  -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

- 必须显式开启：`AROUNDME_ENABLE_AGENT=true`，否则返回 503。
- 想真正多步决策还要开 LLM：`AROUNDME_ENABLE_LLM=true` + API key。
- 只开 Agent 不开 LLM 时，自动退化成规则管道，仍然能返回结果。
- 三重预算：最多 6 步、20 秒、2 万 token；都可以用 `AROUNDME_AGENT_MAX_*` 调。
  本地小模型慢，建议把秒数调到 120、步数保持 6。
- 工具集共 9 个：`resolve_location`、`search_events`、`find_venues`、`plan_route`、
  `web_search`、`get_event_detail`、`list_tags`、`list_sources`、`save_shortlist`。
  地点解析失败会作为“观察结果”返回给模型，模型可以换个说法或用城市中心继续。
- 每次工具调用都会写进 `tool_call` 表，响应里的 `trace` 可以看到每一步。

#### 结果不够时：critic + 重规划

一轮工具调用结束后，先做一次**不花钱的确定性检查**（[critic.py](app/agent/critic.py)）：

| 情况 | 判定 |
|---|---|
| `search_events` / `find_venues` / `web_search` 返回 0 条 | 证据不足 |
| 查询工具全部失败 | 证据不足 |
| 部分失败但拿到了结果 | 够用，不重试 |
| 只调了 `list_tags` / `plan_route` / `get_event_detail` | 不算召回，不重试 |
| 预算用尽（步数/时间/token）、模型报错、纯闲聊 | 不重试 |

不足时让模型写一份**修订意见**（`retry` / `hint` / 1-3 条下一步），把它作为系统提示
注入对话再跑一轮，最多 `AROUNDME_AGENT_MAX_REPLANS` 次（默认 1，也就是最多两轮；
0 表示关闭 critic）：

```
第 1 轮：search_events(radius_km=0.5) → 0 条
        → 评审：放大半径到 2 公里（radius_km=2）
第 2 轮：search_events(radius_km=2) → 3 条 → 回答
```

- 步数/秒数/token 预算**跨轮共享**，重试不会把预算翻倍；
- 每次重查都必须由评审明确说 `retry=true` 才会继续，避免对着空区域反复重试；
- 评审本身失败（限流/不合格式）就直接结束，不再重试——模型这会儿多半也不健康；
- 响应里多了 `replans` 字段，聊天页可以展开「重规划（N 次）」看到原因和建议。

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

### Agent 任务评估

排序评估只看检索质量，看不出“这轮对话有没有办成事”。Agent 评估补这一块：

```powershell
python -m app.cli eval-agent                      # 跑默认任务集
python -m app.cli eval-agent --replans 0 --replans 1   # 对比 critic 开/关
python -m app.cli eval-agent --no-llm --limit 3   # 没配密钥时只看固定管道
```

任务集是 [eval/agent_tasks.jsonl](eval/agent_tasks.jsonl)，一行一个任务：

```json
{"id": "food-panyu", "question": "番禺附近有什么好吃的", "lat": 22.938, "lng": 113.384,
 "expect": {"kind": "data", "tools": ["find_venues"], "data_kind": "places", "min_items": 1},
 "max_seconds": 40}
```

成功判定不是“模型说了什么”，而是：调了期望的工具 + 工具成功 + 拿到了 ≥N 条候选 + 没超时。
失败会被分类，方便直接定位该改哪里：

| 分类 | 含义 |
|---|---|
| `no_tool` | 一次工具都没调（可能又在凭记忆编） |
| `wrong_tools` | 调了工具，但不是需要的那类 |
| `tool_failed` | 调对了，工具自己报错 |
| `empty_results` | 工具成功但 0 条结果 |
| `stopped` | 预算/时间/模型错误导致提前结束 |
| `no_answer` | 没有回答文本 |
| `slow` | 超过任务规定时长 |
| `fallback_no_data` | 没开 LLM 时固定管道也没拿到候选 |

输出长这样（报告同时写到 `eval/reports/agent-<时间>.json`）：

```
任务结果
id              ok  tools                      items   steps  repl   ms      failure
food-panyu      ✓   find_venues                0/5     2      0      3120
chat-hello      ✓   -                          0/0     1      0      1800

== replans=1 ==
成功率 85.7%（6/7）  p50 2900ms  p95 5200ms
平均步数 2.4  工具 1.2 次  重规划 0.3 次  token 1450/任务（共 10150）
失败分类：empty_results 1

== 对比（后一个减前一个） ==
成功率 +14.3%  平均步数 +0.6  p95 +900ms  token +320/任务
```

`--min-success 0.8` 可以让它当回归门禁用（低于门槛返回非 0）。

## 已知限制

- 种子数据是合成的，默认不导入真实库（`AROUNDME_ENABLE_DEMO_SOURCES=false`），只用于测试。
- 只支持广州，新增城市需要补 `CityProfile`。
- 没有登录体系，画像固定为 `demo-user`，反馈没有用户隔离。
- LLM 与 Agent 默认关闭；不配密钥时降级为规则解析和固定管道。
- 研究模式的候选仍来自本地库：想“让模型真的上网找”，需要额外的搜索 API（Bing/博查等）
  或允许抓网页，成本和合规风险都要单独评估。
- 地点解析依赖腾讯地图 key；没配时 `location_text` 返回 503，页面退回经纬度输入。
- 地图用 OpenStreetMap：需要能访问外网瓦片；打不开时页面仍可看列表。
- 浏览器定位只能走 API 的 `/locate` 页面：Streamlit 组件在 iframe 里改不了父页面地址。
  定位是整页跳转，会新建一个 Streamlit 会话，对话文本靠地址栏里的 `?s=<session>`
  从库里恢复（活动卡片不恢复，追问一次即可）。`AROUNDME_UI_URL` 必须和实际访问地址一致。
- 地点缓存 180 天有效：地址搬家或改名后最多半年才自动刷新，可以删 `geocode_cache` 表强制重查。
- 大麦、广州大剧院、星海音乐厅仍无自动源（无公开接口 / 站点反爬），只能手动粘贴入库。
- 小红书、微博、公众号不做自动抓取：只支持粘贴分享文案，先清洗噪声再抽取。
- 广东省博物馆站点列表由脚本加载、没有可解析的活动链接，暂未接入。
- 市局审批表只有日期没有时刻，按“当天全天”入库；票价未知的条目标了“价格未知”，不冒充免费。
- 补坐标受地图额度限制：`refresh` 每轮最多补 60 条，剩下的下一轮继续。
- 秀动、市局审批的地址是场馆/申报单位名称，少数公司名解析不出坐标，那条就不参与距离搜索。
- 离线评估集仍基于合成数据；真实数据多了以后要重新校准阈值。
- 评估样本小（25 对去重、5 个查询），只能当回归信号，不是对外准确率。

## 配置

复制 `.env.example` 为 `.env`，按需修改。`.env` 不提交到 git，密钥只放在环境变量里。

## 日志

每个请求有 8 位 `request_id`，日志格式：

```
2026-11-24T21:03:11+0800 INFO    [8f2c1a3b] app.api.chat: chat turn session=9b31 mode=agent steps=3 tools=1 replans=0 tokens=1450 latency=8120ms stopped=-
2026-11-24T21:03:11+0800 INFO    [8f2c1a3b] app.agent.runner: tool find_venues status=ok 21ms count=5
2026-11-24T21:03:11+0800 INFO    [8f2c1a3b] app.main: http POST /chat -> 200 8134ms
```

- 同时写控制台（stderr）和 `logs/aroundme.log`（`AROUNDME_LOG_FILE`，留空则只打控制台）；
- 文件按大小轮转：**磁盘上限 ≈ 5MB × (5+1) = 30MB**，不会无限增长；
- 响应头带 `X-Request-Id`，可以拿它去日志里搜这一次请求；
- 测试环境（`AROUNDME_ENV=test`）不写文件，避免在仓库里生成 logs/；
- 密钥不进日志（`Authorization` 只出现在请求头里，日志只记模型名、状态码、耗时）。

```powershell
# 看今天的错误
Select-String -Path logs\aroundme.log -Pattern "ERROR|replan"
```

## 测试

```powershell
pytest                 # 600+ 个测试，约 30 秒
ruff check app eval tests   # 需要先 pip install ruff（或 pip install -e ".[dev]"）
python -m eval.run_eval     # 离线检索评估
```

## CI

`.github/workflows/ci.yml`：每次 push / PR 在 GitHub 的干净机器上装依赖、跑 ruff、
跑 pytest、再跑一次离线检索评估。全绿才适合合并。

为什么它和本地跑测试不一样：CI 没有你的 `.env`、没有你的数据库、没有缓存，
所以能抓出“只在我机器上能跑”的问题（这个项目的测试本来就靠环境变量隔离）。

LLM 评估（`eval-agent`）**不放进 CI**：要花钱，而且模型限流会让结果不稳定。
需要回归时在本地跑，或以后加成夜间任务。

## 更新日志与许可证

- 版本变化见 [CHANGELOG.md](CHANGELOG.md)；
- 代码以 [MIT 许可证](LICENSE) 发布。
