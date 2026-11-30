# 本地完整跑通：腾讯地图 + 智谱 GLM

目标：在本机把“输入地点 → 解析 → 搜索 → 推荐 → 反馈”整条链路跑通，不只跑测试。

需要两样东西，都能免费拿到：

| 用途 | 服务 | 免费额度 | 注册耗时 |
|---|---|---|---|
| 地点 → 坐标 | 腾讯位置服务 | 个人开发者每日 1 万次，地址解析 6000 次/日 | 约 10 分钟 |
| 一句话解析、Agent | 智谱 GLM-4-Flash | 0 元，免费档并发 1 | 约 5 分钟 |

额度以控制台为准，个人本地调试完全够用。

> 模型选择：优先 `glm-4-flash-250414`。`glm-4.7-flash` 也免费，但高峰常返回
> `429 / 1305（访问量过大）`；客户端会自动重试两次，仍失败就换回 `glm-4-flash-250414`。

---

## 1. 申请腾讯位置服务 Key

1. 打开 <https://lbs.qq.com/>，注册并完成个人实名认证。
2. 进入控制台 → 应用管理 → 创建应用（名称随意，类型选“工具”即可）。
3. 在应用下“添加 Key”，**勾选 WebServiceAPI**。
4. 给这个 Key 启用“地址解析”“逆地址解析”服务（腾讯控制台里叫“WebService API 配额分配”）。
5. 复制 Key。**两个白名单都留空**：
   - 「域名白名单」只用于浏览器 JSONP；服务端调用填了会被 `110` 拦。
   - 「授权IP」留空即可；如果一定要限制，填本机**公网出口 IP**，填 `127.0.0.1` 会得到 `112`。
   - 不要开启「SN 签名校验」（开了就必须在请求里带 `sig`，本项目暂未实现）。
6. 保存后等 1–2 分钟生效。

### 如果报 `121 每日调用量已达上限`

这不是 Key 坏了，而是**额度还没分配**。新建 Key 不会自动获得额度，必须手动分配：

1. 控制台左侧 → **配额管理 → 账户额度**。
2. 找到 WebService API 的表格，翻到 **「地址解析-地址转坐标和地址信息」** 这一行
   （表格分页，通常在第 2 页）。
3. 两种做法任选：
   - **一键分配**：页面上的「一键分配」按钮，会把账户额度自动分给所有 Key，最省事；
   - **手工分配**：在该行「操作」列点「配额分配 / 额度分配」，勾选你的 Key，
     填一个每日额度（例如 5000），提交。
4. 保存后立即生效，不用重启服务，直接重跑 `locate`。

注意：

- 我们用的是 **地址解析**（`address=` 参数），**逆地址解析**（`location=`）用不到，不用分配。
- 如果「账户总额度」本身就是 0，说明个人实名认证还没完成，先完成认证。
- 如果报 `111`，说明 Key 开了 SN 签名校验：到 Key 设置里关掉即可（项目暂未实现 `sig` 计算）。

> 腾讯返回的是 GCJ-02 坐标，项目已在适配器里转成 WGS-84，不需要你手工处理。

## 2. 申请智谱 Key

1. 打开 <https://bigmodel.cn/>，注册（手机号）。
2. 控制台 → API Keys → 创建，复制 Key。
3. 模型名用 `glm-4-flash-250414`（免费、支持 JSON 模式和工具调用）。
4. 如果免费模型下线，控制台里换一个标价 0 的 Flash 模型即可，只改 `.env` 里的模型名。

## 3. 写 `.env`

在项目根目录复制模板：

```powershell
Copy-Item .env.example .env
```

然后填四项：

```powershell
AROUNDME_TENCENT_MAP_KEY=腾讯的key

AROUNDME_ENABLE_LLM=true
AROUNDME_ENABLE_AGENT=true
AROUNDME_LLM_BASE_URL=https://open.bigmodel.cn/api/paas/v4
AROUNDME_LLM_MODEL=glm-4-flash-250414
AROUNDME_LLM_API_KEY=智谱的key
```

注意：

- `.env` 已在 `.gitignore` 里，不会被提交；不要把 key 贴到聊天或提交记录里。
- `get_settings()` 有进程内缓存，改了 `.env` 必须重启 `uvicorn` / `streamlit` 才生效。
- 只配腾讯 key 也能跑：一句话搜索走规则解析、Agent 关闭，地点搜索正常。

## 4. 建库、导入、验证

```powershell
python -m app.cli init-db
python -m app.cli ingest
```

`ingest` 会额外抓取三个联网源：**广州图书馆**（每批 72 条）、
**秀动广州**（每批 40 条，带购票链接）、**广州市文广旅局演出审批**（每批 ~170 条）；
顺便导入 37 条公园/动物园/电影院等场地种子。
离线或不想联网时，在 `.env` 里设 `AROUNDME_ENABLE_LIVE_SOURCES=false`。

验证地点解析（会写入缓存）：

```powershell
python -m app.cli locate --text 珠江新城
```

期望看到坐标（WGS-84）、地址和“来源：tencent”；再执行一次，来源会变成“缓存”。

按地点搜索：

```powershell
python -m app.cli search --place 珠江新城 --interest 爵士 --radius 3 --limit 5
```

找附近的公园/动物园/电影院：

```powershell
python -m app.cli venues --place 珠江新城 --radius 5 --category 公园 --category 动物园
```

验证 LLM 解析（需要智谱 key）：

```powershell
python -m app.cli search --place 珠江新城 --radius 5 --limit 3
```

## 5. 启动 API 和页面

终端 A：

```powershell
uvicorn app.main:app --no-access-log
```

终端 B：

```powershell
streamlit run streamlit_app.py
```

打开 <http://127.0.0.1:8501>：

1. 左侧“地点”填“珠江新城”，留空就用城市中心；
2. 选兴趣、半径、预算，点“搜索”；
3. 结果上方应显示“按地点搜索：珠江新城”；
4. 结果下方的「附近好去处」能看附近的公园/动物园/电影院，
   点「从地图刷新附近场地」才会联网抓取；
5. 再往下是地图：红点活动、绿点场地、蓝圈半径；
   左侧「📍 使用我的位置」可以按浏览器定位搜索；
6. 勾选“研究模式”，让模型先扩词召回、再逐条评判（比普通搜索慢，需要 LLM）；
7. 勾选“Agent 模式”，用一句话提问，展开“执行过程”能看到 `resolve_location` → `search_events` 的轨迹。

接口自测（PowerShell，中文 body 用 UTF-8 字节发送）：

```powershell
$body = '{"text": "珠江新城"}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/geocode `
  -ContentType 'application/json; charset=utf-8' `
  -Body ([Text.Encoding]::UTF8.GetBytes($body))

$body = '{"location_text": "珠江新城", "radius_km": 3}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/search `
  -ContentType 'application/json; charset=utf-8' `
  -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

## 6. 让数据不“过期”

种子活动的日期是固定的，时间一过就会被过滤掉。日常维护一条命令：

```powershell
python -m app.cli refresh
```

它做四件事：重新抓取所有源、给缺坐标的活动补地理编码、
把结束的活动标记为 expired、重算可信度。

清掉合成数据、已结束活动和重复场地：

```powershell
python -m app.cli purge
```

合成数据默认不再导入（`.env` 里 `AROUNDME_ENABLE_DEMO_SOURCES=false`）；
服务启动时也会自动把已结束的活动标成过期。

挂到 Windows 任务计划程序（每天 9:00）：

1. 任务计划程序 → 创建基本任务 → 每天 9:00；
2. 操作：启动程序，程序填 `.venv\Scripts\python.exe` 的绝对路径；
3. 参数填 `-m app.cli refresh`，起始于填项目根目录。

## 7. 可选：Tavily 联网线索

到 <https://tavily.com> 注册（每月 1000 次免费），把 key 写进 `.env`：

```powershell
AROUNDME_TAVILY_API_KEY=你的key
AROUNDME_WEB_SEARCH_DAILY_LIMIT=30
```

重启 API 后，页面「联网找线索」可用；没配 key 时接口返回 503。
线索只展示、不入库，点「确认入库」才写进活动库。

## 8. 地图与定位

- 底图默认高德瓦片（中文建筑/POI），`AROUNDME_MAP_TILES=osm` 可切回 OSM。
- 定位不准时优先用左侧「或选区域」选番禺区等区，中心点会显示在下方；
  浏览器定位受权限和 iframe 限制，失败时把坐标粘到「或粘贴坐标」。
- 搜不到东西时先确认「当前中心」是不是你要的区，再放大半径。

## 常见错误

| 现象 | 原因 | 处理 |
|---|---|---|
| `503 ... AROUNDME_TENCENT_MAP_KEY` | 没配 key，或改了 `.env` 没重启 | 填 key，重启进程 |
| `502 ... 110` | Key 的**域名白名单**拦了服务端调用 | 控制台把域名白名单留空 |
| `502 ... 112` | **授权 IP** 不匹配 | 授权IP 留空，或按报错里的来源 IP 填公网 IP |
| `502 ... 113` / `114` | Key 没开通“地址解析” | 配额分配里启用地址解析 |
| `502 ... 199` | Key 没勾 WebServiceAPI | 编辑 Key，勾选 WebServiceAPI |
| `502 ... 311` | Key 复制错了（多了空格/引号） | 重新复制，只填值 |
| `404 没有找到「XX」` | 地点太泛或写法不对 | 写全一点，如“天河区珠江新城” |
| `404 解析到了广州之外` | 项目只支持广州 | 换广州内的地点 |
| 智谱 `401` / `403` | key 错、余额/额度用尽、模型名不存在 | 控制台确认 key 与模型名 |
| `502 ... 121` | 该 Key 今日额度为 0 或用完 | 配额管理 → 账户额度 → 地址解析 → 配额分配，或点「一键分配」 |
| `502 ... 122` | 该 Key 本月额度用完 | 配额管理里调整/购买额度 |
| 智谱 `429` / `1305` | 免费模型当前访问量过大 | 客户端已自动重试两次；仍失败就换 `glm-4-flash-250414` |
| 智谱返回 `400 response_format` | 兼容实现不支持该参数 | 客户端已自动去掉并重试，无需处理 |
| 页面提示连不上 API | API 没启动或端口不一致 | 先起 `uvicorn`，核对 `AROUNDME_API_BASE_URL` |
| 地点一直用旧坐标 | 缓存 180 天有效 | 删 `geocode_cache` 表或换个说法 |

## 成本

- 本地单人使用：**0 元**。两家都有免费额度，且项目对地理编码做了缓存。
- 如果换 DeepSeek：按 2026 年调价后的价格，一次一句话解析几百 token，成本可以忽略；详见 `.env.example` 里的注释。
- 公开上线前再看两家的“非商业用途”条款，个人学习不受影响。
