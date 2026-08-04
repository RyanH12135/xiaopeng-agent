# 小鹏 AI 出行服务管家

> 天池大赛「Qoder码力星期四·小鹏 AI 出行Agent」参赛作品

可运行、可体验的 **AI 出行服务编排 Agent**：覆盖「车主自驾」与「Robotaxi 乘客服务」双模式，
基于 LangGraph 显式状态机 + DeepSeek LLM 增强 + 规则安全护栏，实现场景理解、工具编排闭环、安全边界与可解释输出。

## 核心亮点

- **显式 LangGraph 状态机**：context_loader → mode_resolver → intent_analyzer → plan_generator → safety_gate → tool_executor → result_validator → response_generator
- **Safety Gate 前置**：所有工具调用在执行前经过五级安全裁决（allow / modify / confirm / deny / escalate），硬规则不可被 LLM 覆盖
- **双规划器降级**：LLM 可用时增强编排；LLM 失败/无 Key 时，规则规划器（场景关键词 + 工具链模板）跑完整流程，**演示永不失败**
- **二次确认机制**：取消订单、修改目的地等不可逆操作必须用户确认
- **12 个模拟工具**：车控 / 导航 / Robotaxi / 安全服务四类，统一 ToolMetadata + ToolResult + state_patch
- **10 个一键演示场景**（覆盖大赛全部 8 个推荐标准场景）：评委一键加载，含预期结果断言

## 快速启动（本地）

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy .env.template .env
# 编辑 .env，填入 DEEPSEEK_API_KEY=sk-xxx（不填也能规则演示）
python run.py
```

打开 http://127.0.0.1:8000 ，点击底部场景按钮即可一键演示。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/sessions` | 创建会话（session 隔离） |
| GET | `/api/sessions/{sid}/state` | 获取会话状态 |
| POST | `/api/sessions/{sid}/chat` | 发送消息（含确认回复） |
| POST | `/api/sessions/{sid}/reset` | 重置会话 |
| POST | `/api/sessions/{sid}/mode` | 切换模式 |
| POST | `/api/sessions/{sid}/scenarios/{id}` | 加载演示场景 |
| GET | `/api/scenarios` | 场景列表 |
| GET | `/api/health` | 健康检查（含 LLM 配置状态） |
| WS | `/ws/{sid}` | 实时事件推送（不含思维链） |

## 安全规则（10 条核心）

| # | 规则 | 模式 | 决策 |
|---|---|---|---|
| 1 | 连续驾驶 >120min 触发疲劳提醒 | driver | warn |
| 2 | 高速/隧道禁止停车建议 | driver | deny |
| 3 | 疲劳状态禁止催眠类音频 | driver | deny |
| 4 | 儿童在车内限制极端空调 | driver | deny/modify |
| 5 | 低电量优先补能 | driver | modify |
| 6 | 续航不足禁止规划无法到达目的地 | driver | deny |
| 7 | 行驶中拒绝越权控制 | driver | deny |
| 8 | 修改目的地需确认 | robotaxi | confirm |
| 9 | 取消订单需确认 | robotaxi | confirm |
| 10 | 行驶中不能修改上车点 | robotaxi | deny |

## 测试

```powershell
.\.venv\Scripts\python -m pytest tests\ -q
```

46 个用例：工具层（正常/非法参数/模式越权/模拟失败/状态更新）、
安全层（10 规则 + LLM 不可覆盖硬规则）、Agent 层（全链路/确认与拒绝/部分失败/LLM 增强与降级/Session 隔离）。
测试默认强制规则规划器（确定性、无网络、无成本），LLM 路径用 canned JSON mock 覆盖（tests/conftest.py）。

## 项目结构

```
src/
├── agent/          # LangGraph 状态机（graph/nodes/prompts/llm/routes/scenarios）
├── tools/          # 工具注册表 + Safe Executor + 元数据
├── safety/         # 安全规则引擎（rules/engine/models）
├── api/            # FastAPI（server/routes/websocket/sessions）
├── core/           # 配置 / 异常
└── models/         # 领域模型（state/tools/schemas）
frontend/           # 座舱 HUD 模拟界面（原生 HTML/CSS/JS）
scenarios/          # 8 个演示场景（含 expected 预期）
tests/              # 46 个测试用例
deploy/             # Docker 部署
tools/              # api_smoke.py（HTTP 冒烟）/ screenshots.py（前端 E2E 截图）/ retry_push.sh
```

## 项目文档

- [docs/STAR介绍.md](docs/STAR介绍.md) — 参赛 STAR 介绍
- [docs/技术方案报告.pdf](docs/技术方案报告.pdf) — 技术方案报告 PDF（提交版，2 页）
- [docs/运行效果说明.md](docs/运行效果说明.md) — 5 场景运行效果 + 截图（2 车主 + 3 Robotaxi）
- [docs/演示视频脚本.md](docs/演示视频脚本.md) — 演示视频分镜（已按此自动录制）
- [docs/video/demo.mp4](docs/video/demo.mp4) — 8 场景演示视频（约 3.3 分钟）
- [deploy/aliyun-ecs.md](deploy/aliyun-ecs.md) — 阿里云 ECS 部署手册

## 工具脚本

- `tools/api_smoke.py` — HTTP 冒烟测试（真实 LLM 全链路）
- `tools/screenshots.py` — Playwright 前端 E2E + 场景截图
- `tools/record_demo.py` — 自动录制演示视频（需系统 ffmpeg）
- `tools/md_to_pdf.py` — Markdown 转 PDF（Chrome headless）
- `tools/retry_push.sh` — git push 重试脚本（GFW 下使用）

## 部署

```bash
docker compose up -d --build
```

详见 `deploy/`。
