# AroundMe

兴趣活动发现 Agent：给定位置、兴趣、搜索半径和预算，从多个来源发现附近活动，完成信息抽取、清洗、去重、可信度评估和个性化推荐。

## 文档

- [技术架构](docs/architecture.md)

## 当前进度

- [x] 架构设计（v1.0）
- [x] P0 工程骨架（配置、领域模型、数据库、种子数据、API、页面）
- [ ] P1 单源管道
- [ ] P2 去重与可信度
- [ ] P3 搜索 API 与界面
- [ ] P4 LLM 层
- [ ] P5 Agent 编排
- [ ] P6 多源与韧性
- [ ] P7 推荐与反馈
- [ ] P8 评估与打磨

## 本地开发

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

### 建库并导入种子数据

```powershell
python -m app.cli init-db
python -m app.cli seed
```

种子数据是合成的，只用于开发和演示。

### 启动 API

```powershell
uvicorn app.main:app --reload
```

打开 <http://127.0.0.1:8000/docs> 可以看到接口文档，<http://127.0.0.1:8000/health> 是健康检查。

### 启动页面

另开一个终端：

```powershell
streamlit run streamlit_app.py
```

## 配置

复制 `.env.example` 为 `.env`，按需修改。`.env` 不提交到 git，密钥只放在环境变量里。

## 测试

```powershell
pytest
```
