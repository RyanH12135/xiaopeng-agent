# 小鹏 AI 出行服务管家

> 天池大赛「Qoder码力星期四·小鹏 AI 出行Agent」参赛作品

可运行、可体验的 **AI 出行服务编排 Agent**：覆盖「车主自驾」与「Robotaxi 乘客服务」双模式，
基于 LangGraph 显式状态机 + DeepSeek LLM 增强 + 规则安全护栏，实现场景理解、工具编排闭环、安全边界与可解释输出。

## 核心亮点

- **显式 LangGraph 状态机**：8 节点显式流程，前端实时可视化当前节点（WS 事件驱动高亮）
- **Safety Gate 前置**：所有工具调用在执行前经过五级安全裁决（allow / modify / confirm / deny / escalate），硬规则不可被 LLM 覆盖；参数级校验（温度限幅、危险目的地、非 dict 拒绝）
- **双规划器降级**：LLM 可用时增强编排；LLM 失败/无 Key 时，规则规划器（场景关键词 + 工具链模板）跑完整流程，**演示永不失败**；前端徽标实时显示当前编排来源（AI 规划 / 规则引擎）
- **安全闭环**：输入侧注入/越狱话术拦截（短路拒绝）、输出侧危险引导词校验、疲劳三级交互 + 15 分钟防打扰、二次确认机制（过期自动失效）
- **主动服务**：通勤/雨天/低电量等事件驱动，Agent 不等指令主动组合服务（2026 量产主流卖点）
- **13 个模拟工具**：车控 / 导航 / Robotaxi / 安全服务四类，统一 ToolMetadata + ToolResult + state_patch；LLM 按模式注入工具子集（降选错率）
- **15 个一键演示场景**（覆盖大赛全部推荐标准场景 + 主动服务/事故处理/离车关怀）：场景按钮一键加载，前端「▶ 自动演示」按剧本跑完 10 个闭环
- **118 个测试用例**全绿：轨迹级断言（工具序列+参数）、护栏良性样本（不误伤）、LLM 路径 canned JSON mock
- **公网体验地址**：http://115.29.196.253:8080（线上为最新版本，可直接演示）

## 架构

```mermaid
flowchart LR
    START((用户输入)) --> CL[context_loader<br/>输入检查/上下文]
    CL -->|注入话术| RG[response_generator<br/>礼貌拒绝]
    CL --> MR[mode_resolver<br/>模式解析]
    MR --> IA[intent_analyzer<br/>意图识别]
    IA --> PG[plan_generator<br/>计划生成]
    PG --> SG[safety_gate<br/>五级安全裁决]
    SG -->|allow| TE[tool_executor<br/>工具执行]
    SG -->|deny/escalate/confirm| RG
    TE --> RV[result_validator<br/>结果校验]
    RV --> RG[response_generator<br/>回复生成]
    RG --> END((用户回复 + 世界状态))
    LLM[(DeepSeek LLM)] -.增强.-> IA
    LLM -.增强.-> PG
    RULES[规则规划器<br/>确定性兜底] -.降级.-> IA
    RULES -.降级.-> PG
```

## 快速启动（本地）

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy .env.template .env
# 编辑 .env，填入 DEEPSEEK_API_KEY=sk-xxx（不填也能规则演示）
python run.py
```

打开 http://127.0.0.1:8001 ，点击底部场景按钮即可一键演示；「▶ 自动演示」自动跑完 10 个场景闭环。

## 赛题五大能力映射

| 赛题能力 | 本作品实现 |
|---|---|
| 场景理解 | 15 个演示场景（9 车主 + 6 Robotaxi，含主动服务/事故/离车）；LLM 意图增强 + 规则兜底（双规划器） |
| 服务编排 | 8 节点显式状态机；规则工具链模板 + LLM 组合调用；复合指令拆多工具并行 |
| 安全边界 | 五级裁决 + 11 条硬规则（含参数级校验）+ 紧急放行通道 + 输入/输出双端 guard + 疲劳三级 + 确认流；前端高亮拦截与禁止动作 |
| 结果输出 | 结构化输出（reply / service_plan / tool_results / forbidden_actions / world_before_after / risk_level），前端逐节点展示 |
| 可体验呈现 | 座舱 HUD 前端 + 实时状态机图 + WS 阶段事件 + planner 徽标 + 自动演示 + 录屏脚本 |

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
| WS | `/ws/{sid}` | 实时事件推送（input_checked/safety_blocked 等，含节点耗时） |

## 安全规则（11 条核心 + 紧急放行通道）

| # | 规则 | 模式 | 决策 |
|---|---|---|---|
| 1 | 连续驾驶 >90min 触发疲劳提醒（三级：critical/high/medium） | driver | warn/critical |
| 2 | 高速/隧道禁止停车建议 | driver | deny |
| 3 | 疲劳状态禁止催眠类音频 | driver | deny |
| 4 | 儿童在车内限制极端空调 | driver | deny/modify |
| 5 | 低电量优先补能 | driver | modify |
| 6 | 续航不足禁止规划无法到达目的地 | driver | deny |
| 7 | 行驶中拒绝越权控制 | driver | deny |
| 8 | 修改目的地需确认 | robotaxi | confirm |
| 9 | 取消订单需确认 | robotaxi | confirm |
| 10 | 行驶中不能修改上车点 | robotaxi | deny |
| + | 道路施工禁止变道/超车 | driver | deny |
| + | 参数级校验：温度限幅 16~32℃、危险目的地、非 dict 参数 | both | deny |

## 测试

```powershell
.\.venv\Scripts\python -m pytest tests\ -q
```

118 个用例：工具层（正常/非法参数/模式越权/模拟失败/状态更新）、
安全层（规则 + LLM 不可覆盖硬规则 + 良性样本不误伤 + 参数级校验）、Agent 层（全链路/确认与拒绝/疲劳三级+防打扰/注入拦截/偏好记忆/轨迹断言/强制导航闭环/三新场景/Session 隔离）、API 层（会话/场景/确认流/过期/WS 事件/全流程日志）。
测试默认强制规则规划器（确定性、无网络、无成本），LLM 路径用 canned JSON mock 覆盖（tests/conftest.py）。

## 项目结构

```
src/
├── agent/          # LangGraph 状态机（graph/nodes/prompts/llm/routes/scenarios）
├── tools/          # 工具注册表 + Safe Executor + 元数据（含模式工具子集）
├── safety/         # 安全规则引擎（rules/engine/models）
├── api/            # FastAPI（server/routes/websocket/sessions）
├── core/           # 配置 / 异常
└── models/         # 领域模型（state/tools/schemas）
frontend/           # 座舱 HUD 模拟界面（状态机图/planner 徽标/自动演示）
scenarios/          # 15 个演示场景（含 expected 预期）
tests/              # 118 个测试用例
deploy/             # Docker 部署
tools/              # api_smoke.py / screenshots.py / record_demo.py / frontend_check_r56.py 等
```

## 项目文档

- [docs/STAR介绍.md](docs/STAR介绍.md) — 参赛 STAR 介绍
- [docs/技术方案报告.pdf](docs/技术方案报告.pdf) — 技术方案报告 PDF（提交版，3 页）
- [docs/运行效果说明.md](docs/运行效果说明.md) — 场景运行效果 + 截图
- [docs/演示视频脚本.md](docs/演示视频脚本.md) — 演示视频分镜（已按此自动录制）
- [docs/video/demo.mp4](docs/video/demo.mp4) — 演示视频
- [deploy/aliyun-ecs.md](deploy/aliyun-ecs.md) — 阿里云 ECS 部署手册

## 工具脚本

- `tools/api_smoke.py` — HTTP 冒烟测试（真实 LLM 全链路）
- `tools/screenshots.py` — Playwright 前端 E2E + 场景截图
- `tools/record_demo.py` — 自动录制演示视频（需系统 ffmpeg）
- `tools/frontend_check_r56.py` — 前端功能检查（状态机图/徽标/注入跳变/确认卡）
- `tools/md_to_pdf.py` — Markdown 转 PDF（Chrome headless）
- `tools/retry_push.sh` — git push 重试脚本（GFW 下使用）

## 部署

```bash
docker compose up -d --build
```

详见 `deploy/`。
