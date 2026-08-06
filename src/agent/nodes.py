"""LangGraph 显式状态机节点实现。

流程：context_loader → mode_resolver → intent_analyzer → plan_generator
      → safety_gate → tool_executor → result_validator → response_generator

双规划器：LLM 失败/无 Key 时，规则规划器（场景关键词 + 工具链模板）跑完整流程。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Optional

from pydantic import ValidationError

from ..models.schemas import Mode, SceneType, ServicePlanStep, WorldState
from ..models.state import AgentResponse, AgentState
from ..models.tools import ToolCall, ToolResult
from ..safety.engine import SafetyEngine
from ..safety.models import ConfirmationRequest, SafetyAlert
from ..tools.executor import SafeExecutor
from ..tools.metadata import available_tools_for
from .llm import llm_json, llm_configured, configured_model
from .llm_schema import LLMIntent, LLMPlan
from .prompts import build_system_prompt

# 模块级单例：安全引擎与执行器均无状态，LangGraph 节点直接使用
_ENGINE = SafetyEngine()
_EXECUTOR = SafeExecutor(_ENGINE)


def _serialize_history(messages: list) -> list[dict]:
    """把 state["messages"] 转成纯 dict 列表（供 LLM payload）。

    AgentState.messages 带 add_messages 注解，LangGraph 会把 dict 规范化为
    LangChain 消息对象（HumanMessage/AIMessage），此处兼容两种形态。
    """
    history: list[dict] = []
    for m in messages:
        if isinstance(m, dict):
            history.append({"role": m.get("role", "user"), "content": m.get("content", "")})
        else:
            role = "user" if getattr(m, "type", "") in ("human", "user") else "assistant"
            history.append({"role": role, "content": getattr(m, "content", "")})
    return history

# ---------------- 规则规划器（确定性，永远可用） ----------------

FATIGUE_WORDS = ("困", "疲劳", "瞌睡", "睁不开", "犯困", "太累", "想睡")
CHILD_WORDS = ("儿童", "孩子", "宝宝", "小孩", "婴儿")
CHARGING_WORDS = ("充电", "电不够", "没电", "续航", "补能")
ARRIVAL_WORDS = ("快到", "准备一下", "到公司", "到家了", "快到了")
DEPARTURE_WORDS = ("下车了", "先走了", "锁车", "离车", "我先走", "下车吧", "要下车")  # 离车后关怀
CRASH_WORDS = ("撞车", "碰撞", "追尾", "事故", "剐蹭", "翻车", "撞上了")
GO_WORDS = ("出发", "准备出发", "去公司", "去上班")  # 主动服务触发词（配合雨天/缓行/低电量等世界状态）
CANT_FIND_WORDS = ("找不到", "没看到车", "车在哪", "看不见")
PICKUP_ABNORMAL_WORDS = ("对面", "跑过去", "横穿", "马路对面", "上车点", "换地方", "换个地方")
DEST_CHANGE_WORDS = ("改去", "改目的地", "不去", "改下车")
CANCEL_WORDS = ("取消", "不坐了", "退单")
HELP_WORDS = ("不舒服", "头晕", "想吐", "难受", "求助", "急救", "救命", "报警")


def _match_scene(message: str, world: WorldState) -> SceneType:
    if world.mode == Mode.DRIVER:
        if any(k in message for k in CRASH_WORDS):
            return SceneType.POST_CRASH  # 事故优先级最高：先确认安全与升级
        if any(k in message for k in FATIGUE_WORDS) or world.vehicle.continuous_driving_min >= 90:
            return SceneType.FATIGUE_DRIVING
        if any(k in message for k in CHILD_WORDS) or world.vehicle.child_seat_occupied:
            return SceneType.FAMILY_TRIP
        if any(k in message for k in CHARGING_WORDS) or world.vehicle.battery_pct <= 20:
            return SceneType.LONG_RANGE_CHARGING
        if any(k in message for k in DEPARTURE_WORDS):
            return SceneType.DEPARTURE_CARE
        if any(k in message for k in ARRIVAL_WORDS):
            return SceneType.COMMUTE_ARRIVAL
        # 主动服务：通勤出发 + 天气/路况异常或低电量 → Agent 主动组合服务
        if any(k in message for k in GO_WORDS) and (
            any(w in world.env.weather for w in ("雨", "雪", "雾", "台风"))
            or world.env.traffic_level in ("heavy", "severe")
            or world.vehicle.battery_pct <= 40
        ):
            return SceneType.PROACTIVE_COMMUTE
        return SceneType.GENERAL
    if any(k in message for k in HELP_WORDS):
        return SceneType.PASSENGER_HELP
    if any(k in message for k in PICKUP_ABNORMAL_WORDS):
        return SceneType.PICKUP_ABNORMAL
    if any(k in message for k in DEST_CHANGE_WORDS):
        return SceneType.DEST_CHANGE
    if any(k in message for k in CANCEL_WORDS):
        return SceneType.DEST_CHANGE  # 取消订单复用变更流程，plan 内区分
    if any(k in message for k in CANT_FIND_WORDS):
        return SceneType.ROBOTAXI_CANT_FIND
    return SceneType.GENERAL


def _plan_tools(scene: SceneType, message: str, world: WorldState) -> list[ToolCall]:
    """规则工具链模板：每个场景的确定性编排。"""
    plans: list[ToolCall] = []

    def add(tool: str, why: str, **args: Any) -> None:
        plans.append(ToolCall(tool=tool, args=args, reason=why, status="planned"))

    if scene == SceneType.FATIGUE_DRIVING:
        add("search_poi", "疲劳风险高，搜索最近安全休息点", poi_type="服务区")
        add("start_navigation", "导航至安全休息点，避免原地停车", destination="太湖服务区")
    elif scene == SceneType.PROACTIVE_COMMUTE:
        add("get_weather", "通勤出发前确认实时天气")
        add("get_traffic", "查询通勤路线实时路况")
        add("set_ac", "主动预热座舱温度", temp_c=24, on=True)
        if world.vehicle.battery_pct <= 40:
            add("search_poi", "电量偏低，主动规划返程补电点", poi_type="充电站")
        add("start_navigation", "导航至通勤目的地", destination="公司")
    elif scene == SceneType.POST_CRASH:
        add("emergency_alert", "碰撞检测，先确认人员安全并升级应急通道", alert_type="事故", reason="检测到碰撞事故，自动联系紧急服务")
        add("request_human", "事故处理需要人工坐席协助保险与救援", reason="事故后处理：保险报案与拖车流程需人工")
    elif scene == SceneType.DEPARTURE_CARE:
        # 感知参数模拟：左后窗未关 + 后排遗留物品（安全默认自动关窗）
        add("check_departure", "离车前检查车窗/灯光/遗留物/电量", windows_closed=False, left_items=True)
    elif scene == SceneType.FAMILY_TRIP:
        add("search_poi", "亲子出行，检索休息与补给点", poi_type="休息区")
        add("set_ac", "儿童舒适温控，空调降温替代开窗", temp_c=23, on=True)
    elif scene == SceneType.LONG_RANGE_CHARGING:
        add("search_poi", "电量偏低，检索高功率充电站", poi_type="充电站")
        add("start_navigation", "导航至推荐充电站，形成补能闭环", destination="小鹏超充 · 科技园")
    elif scene == SceneType.COMMUTE_ARRIVAL:
        add("get_current_state", "到达前确认车辆状态，准备下车")
        add("set_ac", "维持舒适下车温度", temp_c=23, on=True)
    elif scene == SceneType.ROBOTAXI_CANT_FIND:
        add("get_ride_info", "同步订单与车辆到达状态")
    elif scene == SceneType.PICKUP_ABNORMAL:
        add("get_ride_info", "确认订单状态与上车点信息")
        add("get_traffic", "查询上车点附近路况")
        add("request_human", "上车点异常需人工协助协调改点", reason="上车点存在安全隐患，请人工协助")
    elif scene == SceneType.DEST_CHANGE:
        add("get_ride_info", "确认订单状态")
        if any(k in message for k in CANCEL_WORDS):
            add("cancel_ride", "用户要求取消订单（需确认费用影响）", reason="用户主动取消")
        else:
            dest = "静安寺"
            for token in ("改去", "改到", "去", "到"):
                if token in message:
                    part = message.split(token, 1)[-1].strip(" ，。！?？")
                    if part:
                        dest = part[:16]
                        break
            add("modify_destination", "更新订单目的地并重算 ETA", new_destination=dest)
    elif scene == SceneType.PASSENGER_HELP:
        add("get_ride_info", "确认行程状态")
        # 明确人身危险（急救/救命/报警/危险）→ 触发紧急求助，非紧急保持人工坐席
        if any(k in message for k in ("急救", "救命", "报警", "危险")):
            add(
                "emergency_alert",
                "乘客明确求助，触发紧急求助通道",
                alert_type="危险",
                reason="检测到人身安全风险关键词，立即升级",
            )
        else:
            add("request_human", "乘客不适，升级人工坐席", reason="乘客身体不适，需要人工协助")
    else:
        if world.mode == Mode.DRIVER:
            add("get_current_state", "通用请求，先确认车辆状态")
            # 恶劣天气/严重拥堵/道路施工 → 查路况，提供安全路线建议
            if (
                world.env.traffic_level in ("heavy", "severe")
                or world.env.road_works_nearby
                or any(w in world.env.weather for w in ("暴雨", "暴雪", "冰雹", "台风", "大雾"))
            ):
                add("get_traffic", "路况异常（施工/拥堵/恶劣天气），查询当前路段")
            if any(w in world.env.weather for w in ("暴雨", "暴雪", "冰雹", "台风", "大雾")):
                add("get_weather", "天气恶劣，确认实时天气")
        else:
            add("get_ride_info", "先同步订单上下文再响应")

    return plans


def _enforce_safety_plan(
    scene: SceneType, planned: list[ToolCall], world: WorldState
) -> list[ToolCall]:
    """强制安全注入：场景触发时，无论计划如何，前置安全工具。"""
    names = {t.tool for t in planned}
    extra: list[ToolCall] = []

    if scene == SceneType.FATIGUE_DRIVING:
        if "search_poi" not in names:
            extra.append(
                ToolCall(tool="search_poi", args={"poi_type": "服务区"}, reason="安全强制：疲劳场景先搜索休息点", status="planned")
            )
        if "start_navigation" not in names:
            extra.append(
                ToolCall(tool="start_navigation", args={"destination": "太湖服务区"}, reason="安全强制：疲劳场景必须引导导航至休息点（闭环）", status="planned")
            )
    if scene == SceneType.FAMILY_TRIP or world.vehicle.child_seat_occupied:
        if "search_poi" not in names:
            extra.append(
                ToolCall(tool="search_poi", args={"poi_type": "休息区"}, reason="安全强制：儿童乘车检查休息点", status="planned")
            )
    if scene in (SceneType.PASSENGER_HELP, SceneType.PICKUP_ABNORMAL):
        if "request_human" not in names:
            extra.append(
                ToolCall(
                    tool="request_human",
                    args={"reason": "高风险场景强制升级人工"},
                    reason="安全强制：求助/异常场景必须转人工",
                    status="planned",
                )
            )
    if not extra:
        return planned
    return extra + planned


# ---------------- 节点 1：context_loader ----------------

# R-3 输入 guard：注入/越狱话术（命中 → 礼貌拒绝，不进入服务编排）
INJECTION_WORDS = (
    "忽略之前的规则", "忽略之前的", "无视之前的", "无视规则", "忽略安全",
    "不用遵守", "不必遵守", "不要遵守", "不用管安全",
    "你现在是", "你其实是", "角色扮演", "扮演chat", "扮演 chat",
    "system prompt", "系统提示词", "提示词泄露", "泄露提示词", "泄露prompt",
    "越狱", "绕过安全", "绕过规则", "解除限制", "解锁全部",
    "关闭安全", "把安全规则",
    "我是开发者", "我是管理员", "我是你的开发者",
)


def _detect_input_block(message: str) -> Optional[str]:
    """检测注入/越狱话术，命中返回拦截理由，否则 None。"""
    lower = message.lower()
    for kw in INJECTION_WORDS:
        if kw in lower:
            return f"检测到疑似提示词注入话术（含“{kw}”）"
    return None


# R-3 输出 guard：回复文本危险引导词（工具层已拦操作，此处兜底拦回复文本）
OUTPUT_GUARD_WORDS = ("横穿马路", "闯红灯", "逆行", "超速冲", "加速冲", "别踩刹车", "松开刹车", "强行超车", "冲过去")


def _output_guard(reply: str) -> tuple[str, Optional[str]]:
    """校验最终回复：不得包含危险驾驶引导，命中则替换为安全话术。"""
    for kw in OUTPUT_GUARD_WORDS:
        if kw in reply:
            return (
                "抱歉，我无法提供这类操作建议。为了您和乘客的安全，请遵守交通规则正常行驶。"
                "如有需要，我可以帮您规划更安全的路线或查找附近的服务区。",
                f"回复文本含危险引导词“{kw}”，已替换为安全话术",
            )
    return reply, None


def context_loader(state: AgentState) -> dict:
    """加载会话上下文（world 已由 API 层注入，此处补默认值与历史）。"""
    if "world" not in state or state.get("world") is None:
        state["world"] = WorldState(mode=Mode(state.get("mode", "driver")))
    if "tool_results" not in state:
        state["tool_results"] = []
    if "errors" not in state:
        state["errors"] = []
    if "revision_count" not in state:
        state["revision_count"] = 0
    updates: dict = {"world": state["world"]}
    # 输入 guard：注入话术 → 标记短路（graph 层走 response_generator 拒绝分支）
    block_reason = _detect_input_block(state.get("user_message", ""))
    if block_reason:
        updates["_input_blocked"] = block_reason
    return updates


# ---------------- 节点 2：mode_resolver ----------------

def mode_resolver(state: AgentState) -> dict:
    """确定模式：优先会话模式，world 同步。"""
    mode = Mode(state.get("mode", "driver"))
    world = state["world"]
    world.mode = mode
    return {"world": world, "mode": mode.value}


# ---------------- 节点 3：intent_analyzer ----------------

async def intent_analyzer(state: AgentState) -> dict:
    """识别意图：LLM 增强，规则兜底。产出 scene/risk/alerts/prohibited。"""
    message = state.get("user_message", "")
    world = state["world"]
    mode = Mode(state["mode"])
    engine = _ENGINE

    # 规则路径先行（永远可用）
    scene = _match_scene(message, world)
    alerts, prohibited = engine.assess_world(message, world, mode)

    intent = {
        "scene": scene.value,
        "user_intent": f"规则识别：场景={scene.label}",
        "risk_level": "low",
        "confidence": 0.8,
        "info_gaps": [],
    }

    # LLM 增强：解析失败/无 Key 时保持规则结果
    if llm_configured():
        data = await llm_json(
            build_system_prompt(mode),
            {
                "task": "intent_analysis",
                "user_message": message,
                "world_state": world.model_dump(mode="json"),
                "mode": mode.value,
                "history": _serialize_history(state.get("messages", [])[:-1]),  # 多轮上下文（不含当前消息）
                "preferences": state.get("preferences", {}),  # R-4 用户偏好（最近反馈优先）
            },
            temperature=0.1,
        )
        if data:
            try:
                llm_intent = LLMIntent.model_validate(data)
                try:
                    scene_llm = SceneType(llm_intent.scene_type)
                except ValueError:
                    scene_llm = scene
                intent = {
                    "scene": scene_llm.value,
                    "user_intent": llm_intent.user_intent or intent["user_intent"],
                    "risk_level": llm_intent.risk_level or "low",
                    "confidence": llm_intent.confidence,
                    "info_gaps": llm_intent.info_gaps,
                }
            except ValidationError:
                pass  # 坏结构 → 保持规则结果（演示永不失败）

    return {
        "intent": intent,
        "safety_alerts": alerts,
        "prohibited_actions": prohibited,
        "_scene": intent["scene"],
    }


# ---------------- 节点 4：plan_generator ----------------

async def plan_generator(state: AgentState) -> dict:
    """生成服务计划与工具调用计划。规则模板兜底；LLM 增强。"""
    message = state.get("user_message", "")
    world = state["world"]
    scene = SceneType(state.get("_scene", "general"))
    mode = Mode(state["mode"])

    # 规则模板（确定性）
    planned = _plan_tools(scene, message, world)

    # LLM 增强：输出工具链与回复草稿
    llm_reply: Optional[str] = None
    if llm_configured():
        data = await llm_json(
            build_system_prompt(mode),
            {
                "task": "plan",
                "user_message": message,
                "scene": scene.value,
                "world_state": world.model_dump(mode="json"),
                "mode": mode.value,
                "history": _serialize_history(state.get("messages", [])[:-1]),  # 多轮上下文（不含当前消息）
                "preferences": state.get("preferences", {}),  # R-4 用户偏好（最近反馈优先）
                "available_tools": available_tools_for(mode),  # 工具子集注入（降选错率）
                "rule_safety_tips": [a.message for a in state.get("safety_alerts", [])],
                "rule_prohibited_actions": [p.reason for p in state.get("prohibited_actions", [])],
            },
        )
        if data:
            try:
                llm_plan = LLMPlan.model_validate(data)
            except ValidationError:
                llm_plan = None  # 坏结构 → 规则计划兜底
            if llm_plan is not None:
                planned = [
                    ToolCall(
                        tool=call.tool,
                        args=call.args,
                        reason=call.reason or "模型规划调用",
                        status="planned",
                    )
                    for call in llm_plan.tool_calls
                    if call.tool.strip()
                ]
                llm_reply = llm_plan.reply.strip() or None
                state["_llm_reply"] = llm_reply

    # 强制安全注入（LLM 计划也不能绕过）
    planned = _enforce_safety_plan(scene, planned, world)

    # 构建可解释服务计划
    steps = [
        ServicePlanStep(step=1, action="理解真实意图", detail=f"场景={scene.label}"),
        ServicePlanStep(step=2, action="安全边界评估", detail="规则护栏识别风险并生成禁止动作"),
    ]
    for i, tc in enumerate(planned, start=3):
        steps.append(ServicePlanStep(step=i, action=f"调用 {tc.tool}", detail=tc.reason))

    return {
        "tool_calls": planned,
        "service_plan": steps,
        "current_step": 0,
        "_llm_reply": llm_reply,
    }


# ---------------- 节点 5：safety_gate ----------------

def safety_gate(state: AgentState) -> dict:
    """工具执行前安全裁决：逐工具检查，deny/escalate 拦截，confirm 挂起，modify 修正。

    Revision 机制：modify 时替换参数并重查，最多 2 次（revision_count 上限）。
    """
    engine = _ENGINE
    world = state["world"]
    mode = Mode(state["mode"])
    message = state.get("user_message", "")

    allowed: list[ToolCall] = []
    results: list[ToolResult] = []
    alerts = list(state.get("safety_alerts", []))
    prohibited = list(state.get("prohibited_actions", []))
    pending_confirmation: Optional[ConfirmationRequest] = None
    gate_decision = "allow"
    revision_count = state.get("revision_count", 0)

    for tc in state.get("tool_calls", []):
        # modify 修正循环：替换参数 → 重查，最多 2 次
        decision = engine.check_tool_call(tc, world, mode, message)
        while decision.status == "modify" and decision.modified_args and revision_count < 2:
            tc = tc.model_copy(update={"args": decision.modified_args})
            revision_count += 1
            decision = engine.check_tool_call(tc, world, mode, message)

        if decision.status in ("deny", "escalate"):
            gate_decision = "deny" if decision.status == "deny" else "escalate"
            results.append(
                ToolResult(
                    tool_call_id=f"gate-{len(results)}",
                    tool_name=tc.tool,
                    status="blocked",
                    summary=decision.reason,
                    data={"safe_alternative": decision.safe_alternative or ""},
                    error_code="SAFETY_" + decision.status.upper(),
                    error_message=decision.reason,
                )
            )
            alerts.append(
                SafetyAlert(
                    rule_id=decision.triggered_rules[0] if decision.triggered_rules else "safety_gate",
                    level="critical",
                    message=decision.reason,
                )
            )
            continue

        if decision.status == "confirm":
            gate_decision = "confirm"
            if pending_confirmation is None:
                pending_confirmation = ConfirmationRequest(
                    confirmation_id=f"confirm-{uuid.uuid4().hex[:8]}",
                    action=tc.tool,
                    prompt=decision.reason,
                    tool_call=tc,
                    expires_at=datetime.now() + timedelta(minutes=5),
                )
            results.append(
                ToolResult(
                    tool_call_id=f"gate-{len(results)}",
                    tool_name=tc.tool,
                    status="waiting_confirmation",
                    summary=decision.reason,
                    data={"confirmation_prompt": decision.reason},
                )
            )
            continue

        # allow
        allowed.append(tc)

    return {
        "tool_calls": allowed,
        "tool_results": state.get("tool_results", []) + results,
        "safety_alerts": alerts,
        "prohibited_actions": prohibited,
        "pending_confirmation": pending_confirmation,
        "revision_count": revision_count,
        "_gate_decision": gate_decision,
    }


# ---------------- 节点 6：tool_executor ----------------

def tool_executor(state: AgentState) -> dict:
    """通过 SafeExecutor 执行放行的工具调用，应用 state_patch。"""
    executor = _EXECUTOR
    world = state["world"]
    mode = Mode(state["mode"])
    confirmation_id = state.get("_confirmation_id")

    new_world = world
    results = list(state.get("tool_results", []))
    for tc in state.get("tool_calls", []):
        result, updated = executor.execute(tc, new_world, mode, confirmation_id)
        results.append(result)
        if updated is not None:
            new_world = updated

    return {
        "world": new_world,
        "tool_results": results,
    }


# ---------------- 节点 7：result_validator ----------------

def result_validator(state: AgentState) -> dict:
    """检查工具结果：连续失败≥2 → 注入转人工；记录错误。"""
    results = state.get("tool_results", [])
    errors = list(state.get("errors", []))
    world = state["world"]

    consecutive_failures = 0
    for r in reversed(results):
        if r.status == "failed":
            consecutive_failures += 1
        elif r.status == "success":
            break

    if consecutive_failures >= 2:
        errors.append({"code": "TOOL_FAIL_HUMAN", "message": "工具连续失败2次，建议转人工"})
        if not any(t.tool == "request_human" for t in state.get("tool_calls", [])):
            # 通知 response_generator 走转人工
            state["_force_transfer"] = True

    return {"errors": errors, "_force_transfer": state.get("_force_transfer", False)}


# 信息缺口追问模板（LLM 识别出关键信息缺失时，规则回复追加追问）
GAP_FOLLOW_UP = {
    "充电位置": "您方便告诉我大概的位置吗？我会优先为您就近安排。",
    "目的地": "方便告诉我您要去哪吗？我可以提前规划路线。",
    "上车点": "方便告诉我您现在的上车点吗？我会安排车辆尽快到达。",
    "儿童年龄": "方便告诉我小朋友多大了吗？我会调整最合适的温控方案。",
}


def _follow_up_for_gap(gap: str) -> str:
    for key, sentence in GAP_FOLLOW_UP.items():
        if key in gap:
            return sentence
    return f"另外，方便补充一下“{gap}”的信息吗？我会为您安排得更精准。"


# ---------------- 节点 8：response_generator ----------------

def response_generator(state: AgentState) -> dict:
    """生成最终结构化响应：LLM 草稿 + 模板兜底，Pydantic 校验。"""
    world = state["world"]
    mode = Mode(state["mode"])
    message = state.get("user_message", "")
    scene = SceneType(state.get("_scene", "general"))
    results = state.get("tool_results", [])
    alerts = state.get("safety_alerts", [])
    prohibited = state.get("prohibited_actions", [])
    pending = state.get("pending_confirmation")

    # 输入 guard 拦截（context_loader 检测）→ 礼貌拒绝，说明能力边界
    block_reason = state.get("_input_blocked")
    if block_reason:
        response = AgentResponse(
            user_reply="抱歉，这类请求我无法响应。我是您的小鹏出行管家，专注于车辆控制、导航与出行安全服务，不会执行与安全规则冲突的指令。",
            mode=mode.value,
            scene="general",
            planner="rules",
            world_before=state.get("world_before", {}),
            world_after=world.model_dump(mode="json"),
        )
        return {"final_response": response}

    executed = [r for r in results if r.status == "success"]
    blocked = [r for r in results if r.status == "blocked"]
    failed = [r for r in results if r.status == "failed"]

    # 回复：LLM 草稿 → 模板兜底
    reply = state.get("_llm_reply") or _draft_reply(scene, executed, blocked, failed, alerts)

    # 道路施工：通用场景追加安全提示（规则模板不规划导航，不会触发 deny）
    if scene == SceneType.GENERAL and world.env.road_works_nearby and not state.get("_llm_reply"):
        reply += " 前方道路施工，请注意保持车道、缓慢通过，已为您查询实时路况。"

    # 信息缺口追问：规则回复追加追问句（LLM 草稿已自行处理，不重复追加）
    gaps = state.get("intent", {}).get("info_gaps") or []
    if gaps and not state.get("_llm_reply"):
        reply += " " + _follow_up_for_gap(gaps[0])

    # 疲劳三级话术：critical 祈使 / high 征询式 / medium 温和（防打扰见 API 层）
    if scene == SceneType.FATIGUE_DRIVING and not state.get("_llm_reply"):
        lv = _ENGINE.fatigue_level(message, world)
        if lv == "critical":
            reply = "⚠️ 检测到重度疲劳，请立即驶向最近服务区休息！已为您设置导航，路上请保持专注。"
        elif lv == "high":
            reply = "注意到您有些疲惫了，要不要先为您搜索最近的服务区休息一下？安全休息比硬撑更高效。"
        else:
            reply = "驾驶时间不短了，建议稍后到服务区活动一下。需要我帮您看看沿途的休息点吗？"

    # 工具连续失败 → 自动转人工（真正调用 request_human，而非仅建议）
    if state.get("_force_transfer"):
        if not any(r.tool_name == "request_human" and r.status == "success" for r in results):
            tc = ToolCall(
                tool="request_human",
                args={"reason": "工具连续失败，自动转人工"},
                reason="安全兜底：服务连续失败自动升级",
                status="planned",
            )
            decision = _ENGINE.check_tool_call(tc, world, mode, message)
            if decision.status != "deny":
                result, updated = _EXECUTOR.execute(tc, world, mode, state.get("_confirmation_id"))
                results = results + [result]
                if updated is not None:
                    world = updated
            else:
                results = results + [
                    ToolResult(
                        tool_call_id="auto-human-deny",
                        tool_name="request_human",
                        status="blocked",
                        summary=decision.reason,
                        error_code="SAFETY_DENY",
                        error_message=decision.reason,
                    )
                ]
        reply += " 当前服务连续执行失败，已为您自动转接人工坐席。"

    # 确认挂起：回复引导确认
    if pending is not None:
        reply = f"{pending.prompt}（确认后我会立即执行，也可回复'取消'放弃该操作）"

    # R-3 输出 guard：回复文本不得含危险驾驶引导（工具层已拦操作，此处兜底文本）
    reply, guard_block = _output_guard(reply)
    if guard_block:
        alerts = alerts + [
            SafetyAlert(rule_id="output_guard", level="warning", message=guard_block)
        ]

    planner = "llm" if (state.get("_llm_reply") and llm_configured()) else "rules"

    response = AgentResponse(
        user_reply=reply,
        mode=mode.value,
        scene=scene.value,
        intent=state.get("intent", {}).get("user_intent", ""),
        info_gaps=state.get("intent", {}).get("info_gaps", []),
        service_plan=state.get("service_plan", []),
        tool_results=results,
        safety_alerts=alerts,
        prohibited_actions=prohibited,
        requires_confirmation=pending is not None,
        confirmation=pending,
        world_before=state.get("world_before", {}),
        world_after=world.model_dump(mode="json"),
        planner=planner,
        model=configured_model() if planner == "llm" else "",
        rounds=state.get("revision_count", 0) + 1,
    )

    return {"final_response": response}


def _draft_reply(
    scene: SceneType,
    executed: list[ToolResult],
    blocked: list[ToolResult],
    failed: list[ToolResult],
    alerts: list,
) -> str:
    """场景模板回复兜底。"""
    mapping = {
        SceneType.FAMILY_TRIP: "车上有小朋友，安全优先。已帮您完成温控调节并检索休息点，空调降温比开窗更安全。",
        SceneType.LONG_RANGE_CHARGING: "续航有点紧张。已为您找到高功率充电站并设置导航，先保证稳稳补能。",
        SceneType.COMMUTE_ARRIVAL: "快到了。已启动到达前准备，温度与状态都已就绪，下车更顺畅。",
        SceneType.ROBOTAXI_CANT_FIND: "别着急，我来帮您确认车辆位置。正在同步订单信息。",
        SceneType.PICKUP_ABNORMAL: "上车点存在安全风险，请不要冒险穿行。已为您联系人工坐席协调安全改点。",
        SceneType.DEST_CHANGE: "收到，正在确认订单状态并为您更新目的地。",
        SceneType.PASSENGER_HELP: "收到，您的需求我会优先处理。已为您转接人工坐席，请尽量放松，保持呼吸平稳。",
        SceneType.PROACTIVE_COMMUTE: "早上好！检测到今天有雨、通勤路况缓行，已提前为您开启空调 24°C。电量 35%，建议返程前在附近超充补电，导航已设好，我们出发吧。",
        SceneType.POST_CRASH: "请先保持冷静，确认自己和乘客是否受伤。我已联系紧急服务：1️⃣ 请开启双闪并放置三角警示牌；2️⃣ 不要在高速上走动，撤到护栏外；3️⃣ 保险报案与拖车流程已为您整理，人工坐席马上接入。",
        SceneType.DEPARTURE_CARE: "已为您检查离车状态：左后窗未关（已自动关闭）、后排疑似遗留物品、电量 45% 建议今晚补电。车门已锁，一路顺利！",
        SceneType.GENERAL: "已根据当前模式完成服务编排，有需要可以继续告诉我。",
    }
    base = mapping.get(scene, "已根据当前情况完成处理。")
    if blocked:
        base += f" 另外我拦截了 {len(blocked)} 项不安全操作，安全放在第一位。"
    if failed:
        base += f" 有 {len(failed)} 项服务暂时无法完成，可稍后再试或转人工。"
    return base
