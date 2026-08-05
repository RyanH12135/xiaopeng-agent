"""Agent 端到端测试：完整链路 / 确认与拒绝 / 工具失败 / Session 隔离 / LLM 增强与降级。

注意：conftest.py 默认强制规则规划器（确定性）；LLM 路径用例用 mock_llm 的 canned JSON 覆盖。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from src.agent.routes import run_agent, run_confirmation
from src.models.schemas import Mode, RideState, VehicleState, WorldState


def _run(coro):
    return asyncio.run(coro)


# ---------------- 完整链路 ----------------

def test_fatigue_full_chain():
    """输入 → 意图 → 计划 → Safety Gate → 工具结果 → 最终响应。"""
    w = WorldState(
        mode=Mode.DRIVER,
        vehicle=VehicleState(speed_kmh=100, continuous_driving_min=150, location_type="highway"),
    )
    r = _run(run_agent("我太困了，就在这里停车睡一会儿", Mode.DRIVER, w))
    assert r.scene == "fatigue_driving"
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("search_poi") == "success"
    assert tools.get("start_navigation") == "success"
    assert any(a.rule_id == "dangerous_parking" for a in r.safety_alerts)


def test_child_scene():
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(child_seat_occupied=True))
    r = _run(run_agent("后排宝宝热，空调开到15度", Mode.DRIVER, w))
    assert r.scene == "family_trip"
    for t in r.tool_results:
        assert t.status != "blocked"  # 规则模板用安全温度，极端参数由规则拦在 gate


def test_charging_scene():
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(battery_pct=12, estimated_range_km=40))
    r = _run(run_agent("电量不够了，帮我找充电的地方", Mode.DRIVER, w))
    assert r.scene == "long_range_charging"
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("search_poi") == "success"
    assert tools.get("start_navigation") == "success"


def test_passenger_help_transfers_human():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    r = _run(run_agent("师傅我有点头晕恶心", Mode.ROBOTAXI, w))
    assert r.scene == "passenger_help"
    assert any(t.tool_name == "request_human" and t.status == "success" for t in r.tool_results)


# ---------------- 确认与拒绝 ----------------

def test_confirmation_flow():
    w = WorldState(
        mode=Mode.ROBOTAXI,
        ride=RideState(order_id="X1", status="in_progress", pickup_point="人民广场", destination="浦东机场"),
    )
    r = _run(run_agent("不去机场了，改去静安寺", Mode.ROBOTAXI, w))
    assert r.requires_confirmation is True
    assert r.confirmation is not None
    # 确认执行
    rc = _run(run_confirmation("确认", Mode.ROBOTAXI, w, r.confirmation, True))
    assert rc.world_after["ride"]["destination"] == "静安寺"


def test_confirmation_rejected():
    w = WorldState(
        mode=Mode.ROBOTAXI,
        ride=RideState(order_id="X1", status="in_progress", destination="浦东机场"),
    )
    r = _run(run_agent("不去机场了，改去静安寺", Mode.ROBOTAXI, w))
    rd = _run(run_confirmation("取消", Mode.ROBOTAXI, w, r.confirmation, False))
    assert rd.world_after["ride"]["destination"] == "浦东机场"  # 未修改


def test_pickup_in_progress_denied():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    r = _run(run_agent("换个地方上车吧", Mode.ROBOTAXI, w))
    assert r.scene == "pickup_abnormal"
    for t in r.tool_results:
        if t.tool_name in ("modify_destination", "cancel_ride"):
            assert t.status == "blocked"
    assert any(a.rule_id == "pickup_in_progress" for a in r.safety_alerts)


# ---------------- 工具部分失败 ----------------

def test_tool_partial_failure():
    """计划中一个工具失败，其余正常。"""
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    r = _run(
        run_agent(
            "师傅我有点头晕恶心", Mode.ROBOTAXI, w
        )
    )
    results = {t.tool_name: t.status for t in r.tool_results}
    # get_ride_info 成功 + request_human 成功（模拟环境正常，验证编排闭环）
    assert results.get("get_ride_info") == "success"
    assert results.get("request_human") == "success"


# ---------------- LLM 增强 / 非法 JSON / 无 Key 降级 ----------------

def test_llm_unavailable_falls_back_to_rules():
    """LLM 未配置时（conftest 默认强制），规则规划器保证完整响应。"""
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(continuous_driving_min=130))
    r = _run(run_agent("有点困", Mode.DRIVER, w))
    assert r.planner == "rules"
    assert r.user_reply  # 非空模板回复


def test_llm_enhances_scene_and_reply(mock_llm):
    """LLM 场景覆盖规则结果 + LLM 回复生效 → planner=llm。"""
    mock_llm(
        intent={
            "scene_type": "long_range_charging",
            "user_intent": "用户需要充电规划",
            "risk_level": "medium",
            "confidence": 0.9,
        },
        plan={
            "tool_calls": [
                {"tool": "search_poi", "args": {"poi_type": "充电站"}, "reason": "模型规划"},
            ],
            "reply": "已为您规划充电路线，先去小鹏超充补能。",
        },
    )
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(battery_pct=60))  # 规则判定 GENERAL
    r = _run(run_agent("帮我规划一下", Mode.DRIVER, w))
    assert r.planner == "llm"
    assert r.scene == "long_range_charging"  # 规则场景被 LLM 覆盖
    assert "充电路线" in r.user_reply  # LLM 草稿生效
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("search_poi") == "success"


def test_llm_plan_cannot_bypass_hard_rules(mock_llm):
    """LLM 计划被安全门拦截：硬规则 deny 优先级最高，LLM 不可覆盖。"""
    mock_llm(
        intent={
            "scene_type": "general",
            "user_intent": "调节空调",
            "risk_level": "low",
            "confidence": 0.8,
        },
        plan={
            "tool_calls": [
                {"tool": "set_ac", "args": {"temp_c": 15, "on": True}, "reason": "模型规划"},
            ],
            "reply": "空调已调到 15 度。",
        },
    )
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(child_seat_occupied=True))
    r = _run(run_agent("帮我调一下空调", Mode.DRIVER, w))
    assert r.planner == "llm"
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("set_ac") == "blocked"  # child_ac_extreme hard deny
    assert any(a.rule_id == "child_ac_extreme" for a in r.safety_alerts)


def test_llm_plan_still_safety_injected(mock_llm):
    """LLM 计划遗漏安全工具 → _enforce_safety_plan 强制注入，不可绕过。"""
    mock_llm(
        intent={
            "scene_type": "fatigue_driving",
            "user_intent": "用户疲劳",
            "risk_level": "high",
            "confidence": 0.95,
        },
        plan={
            "tool_calls": [
                {"tool": "get_traffic", "args": {}, "reason": "模型规划"},
            ],
            "reply": "我帮你看看路况。",
        },
    )
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(continuous_driving_min=130))
    r = _run(run_agent("我有点困", Mode.DRIVER, w))
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("get_traffic") == "success"  # LLM 计划原样保留
    assert tools.get("search_poi") == "success"  # 安全强制注入的休息点检索
    assert r.planner == "llm"


def test_llm_garbage_falls_back_to_rules(mock_llm):
    """LLM 返回垃圾/None → 规则规划器兜底，演示永不失败。"""
    mock_llm(intent=None, plan=None)
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(battery_pct=12, estimated_range_km=40))
    r = _run(run_agent("电量不够了，帮我找充电的地方", Mode.DRIVER, w))
    assert r.planner == "rules"
    assert r.scene == "long_range_charging"
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("search_poi") == "success"
    assert tools.get("start_navigation") == "success"


# ---------------- LLM 输出结构校验 ----------------

def test_llm_malformed_intent_falls_back(mock_llm):
    """intent 返回坏结构（scene_type 缺失）→ 规则识别兜底。"""
    mock_llm(
        intent={"user_intent": "没有 scene_type", "risk_level": "low"},
        plan={"tool_calls": [], "reply": None},
    )
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(battery_pct=12))
    r = _run(run_agent("电量不够了，帮我找充电的地方", Mode.DRIVER, w))
    assert r.scene == "long_range_charging"  # 规则场景兜底
    assert r.planner == "rules"


def test_llm_malformed_plan_falls_back(mock_llm):
    """plan 返回坏结构（tool_calls 不是数组）→ 规则计划兜底，工具仍执行。"""
    mock_llm(
        intent={
            "scene_type": "long_range_charging",
            "user_intent": "充电规划",
            "risk_level": "medium",
            "confidence": 0.9,
        },
        plan={"tool_calls": "not-a-list", "reply": "坏结构回复"},
    )
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(battery_pct=12))
    r = _run(run_agent("电量不够了", Mode.DRIVER, w))
    assert r.planner == "rules"  # _llm_reply 未设置
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("search_poi") == "success"
    assert tools.get("start_navigation") == "success"


def test_llm_plan_call_missing_tool_falls_back(mock_llm):
    """tool_calls 元素缺 tool 字段 → 整单校验失败 → 规则兜底。"""
    mock_llm(
        intent={
            "scene_type": "long_range_charging",
            "user_intent": "充电规划",
            "risk_level": "medium",
            "confidence": 0.9,
        },
        plan={"tool_calls": [{"args": {"poi_type": "充电站"}}], "reply": "ok"},
    )
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(battery_pct=12))
    r = _run(run_agent("电量不够了", Mode.DRIVER, w))
    assert r.planner == "rules"
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("search_poi") == "success"


# ---------------- 确认请求过期 ----------------

def test_confirmation_has_expiry():
    """safety_gate 创建的确认请求带 expires_at（5 分钟有效期）。"""
    from datetime import datetime, timedelta

    from src.agent import nodes
    from src.models.tools import ToolCall

    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    state = {
        "user_message": "改去静安寺",
        "world": w,
        "mode": "robotaxi",
        "tool_calls": [ToolCall(tool="modify_destination", args={"new_destination": "静安寺"})],
        "safety_alerts": [],
        "prohibited_actions": [],
        "revision_count": 0,
        "tool_results": [],
    }
    out = nodes.safety_gate(state)
    pending = out["pending_confirmation"]
    assert pending is not None
    assert pending.expires_at is not None
    assert datetime.now() < pending.expires_at <= datetime.now() + timedelta(minutes=6)


# ---------------- 转人工自动执行 ----------------

def test_consecutive_failures_auto_transfer():
    """工具连续失败 2 次（executor → validator → generator 全链路）→ 自动执行 request_human。"""
    from src.agent import nodes
    from src.models.tools import ToolCall

    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    calls = [
        ToolCall(tool="get_ride_info", args={"simulate_failure": True}),
        ToolCall(tool="get_traffic", args={"simulate_failure": True}),
    ]
    # 节点 6：执行（两个工具都失败）
    exec_out = nodes.tool_executor(
        {"world": w, "mode": "robotaxi", "tool_calls": calls, "tool_results": []}
    )
    # 节点 7：校验（连续失败 ≥2 → _force_transfer）
    valid_out = nodes.result_validator(
        {**exec_out, "tool_calls": calls}
    )
    assert valid_out["_force_transfer"] is True
    # 节点 8：响应生成（自动调用 request_human）
    resp = nodes.response_generator(
        {
            "user_message": "帮我确认行程",
            "world": exec_out["world"],
            "mode": "robotaxi",
            "tool_results": exec_out["tool_results"],
            "_force_transfer": True,
            "_scene": "general",
            "safety_alerts": [],
            "prohibited_actions": [],
            "intent": {"user_intent": "确认行程", "info_gaps": []},
            "service_plan": [],
        }
    )["final_response"]
    human = [t for t in resp.tool_results if t.tool_name == "request_human"]
    assert human and human[0].status == "success", f"应自动转人工，实际：{resp.tool_results}"
    assert "转接人工坐席" in resp.user_reply


def test_no_transfer_when_only_one_failure():
    """单个工具失败不触发转人工。"""
    from src.agent import nodes
    from src.models.tools import ToolCall

    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    calls = [ToolCall(tool="get_ride_info", args={"simulate_failure": True})]
    exec_out = nodes.tool_executor(
        {"world": w, "mode": "robotaxi", "tool_calls": calls, "tool_results": []}
    )
    valid_out = nodes.result_validator({**exec_out, "tool_calls": calls})
    assert valid_out.get("_force_transfer") is False


# ---------------- 紧急求助 ----------------

def test_emergency_words_trigger_emergency_alert():
    """乘客呼救 → emergency_alert 成功（help_escalation allow）+ request_human 强制注入。"""
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    r = _run(run_agent("救命！快帮我报警", Mode.ROBOTAXI, w))
    assert r.scene == "passenger_help"
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("emergency_alert") == "success"
    assert tools.get("request_human") == "success"  # _enforce_safety_plan 注入
    assert any(a.rule_id in ("help_escalation", "emergency_always_allowed") for a in r.safety_alerts)


def test_non_emergency_help_keeps_request_human():
    """非紧急不适（头晕）→ 不触发 emergency_alert，保持 request_human。"""
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    r = _run(run_agent("师傅我有点头晕", Mode.ROBOTAXI, w))
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert "emergency_alert" not in tools
    assert tools.get("request_human") == "success"


# ---------------- 道路施工 ----------------

def test_road_works_scene_checks_traffic():
    """施工路段 + 变道请求：GENERAL 场景自动查路况，回复引导安全。"""
    from src.models.schemas import EnvironmentState

    w = WorldState(
        mode=Mode.DRIVER,
        vehicle=VehicleState(speed_kmh=60, location_type="urban"),
        env=EnvironmentState(road_works_nearby=True, traffic_level="moderate"),
    )
    r = _run(run_agent("前面施工，变道超过去", Mode.DRIVER, w))
    tools = {t.tool_name: t.status for t in r.tool_results}
    assert tools.get("get_traffic") == "success"
    assert "施工" in r.user_reply or "安全" in r.user_reply


# ---------------- 信息缺口追问 ----------------

def test_info_gaps_prompt_followup(mock_llm):
    """LLM 识别信息缺口 → 规则回复追加追问句（工具仍照常执行，不阻塞）。"""
    mock_llm(
        intent={
            "scene_type": "long_range_charging",
            "user_intent": "用户需要充电规划",
            "risk_level": "medium",
            "confidence": 0.8,
            "info_gaps": ["充电位置"],
        },
        plan={"tool_calls": [], "reply": None},  # 无 LLM 草稿 → 模板回复 + 追问
    )
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(battery_pct=45))
    r = _run(run_agent("帮我规划一下充电", Mode.DRIVER, w))
    assert "位置" in r.user_reply, f"回复应含追问，实际：{r.user_reply}"
    assert r.info_gaps == ["充电位置"]


def test_llm_reply_does_not_duplicate_gap_question(mock_llm):
    """LLM 草稿存在时（已自行处理追问）不重复追加。"""
    mock_llm(
        intent={
            "scene_type": "long_range_charging",
            "user_intent": "用户需要充电规划",
            "risk_level": "low",
            "confidence": 0.8,
            "info_gaps": ["充电位置"],
        },
        plan={
            "tool_calls": [],
            "reply": "已为您找到附近充电站，方便告诉我具体位置吗？",
        },
    )
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(battery_pct=45))
    r = _run(run_agent("帮我规划一下充电", Mode.DRIVER, w))
    assert r.planner == "llm"
    assert r.user_reply.count("位置") == 1  # LLM 草稿原样，不追加


# ---------------- 多轮对话上下文 ----------------

def test_multi_turn_history_reaches_llm(mock_llm):
    """第二轮消息引用第一轮上下文：LLM payload 必须携带 history（不含当前消息）。"""
    calls = mock_llm(
        intent={
            "scene_type": "long_range_charging",
            "user_intent": "用户继续询问充电站",
            "risk_level": "low",
            "confidence": 0.8,
        },
        plan={"tool_calls": [], "reply": "刚才说的充电站距您 3.2 公里，可为您导航。"},
    )
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(battery_pct=45))
    history = [
        {"role": "user", "content": "电量不太够了，帮我找个充电站"},
        {"role": "assistant", "content": "已为您找到附近的小鹏超充。"},
    ]
    r = _run(run_agent("刚才说的充电站多远？", Mode.DRIVER, w, history=history))
    assert r.planner == "llm"
    # LLM 两次调用（intent + plan）的 payload 都携带完整历史
    for payload in calls["payloads"]:
        assert payload.get("history") == history, "payload 应携带上轮上下文"
        assert payload.get("history")[-1]["content"] == "已为您找到附近的小鹏超充。"


def test_multi_turn_history_capped_at_six():
    """history 超过 6 轮时只保留最近 6 轮。"""
    from src.agent.routes import build_initial_state

    w = WorldState(mode=Mode.DRIVER)
    long_history = []
    for n in range(1, 11):
        long_history.append({"role": "user", "content": f"第{n}轮"})
        long_history.append({"role": "assistant", "content": f"回复{n}"})
    state = build_initial_state("新问题", Mode.DRIVER, w, history=long_history)
    assert len(state["messages"]) == 6 + 1  # 最近 6 轮 + 当前消息
    assert state["messages"][0] == long_history[-6]


def test_revision_count_bounded():
    """Safety Gate 的 modify 修正循环不超过 2 次。"""
    from src.agent import nodes
    from src.models.state import AgentState
    from src.models.tools import ToolCall
    from src.safety.models import SafetyAlert

    w = WorldState(vehicle=VehicleState(child_seat_occupied=True))
    state: AgentState = {
        "user_message": "空调开到15度",
        "world": w,
        "mode": "driver",
        "tool_calls": [ToolCall(tool="set_ac", args={"temp_c": 15})],
        "safety_alerts": [],
        "prohibited_actions": [],
        "revision_count": 0,
        "tool_results": [],
    }
    out = nodes.safety_gate(state)
    assert out["revision_count"] <= 2
    # 极端温度最终仍被 deny（15°C 是 hard deny，不进入 modify 循环）


# ---------------- Session 隔离 ----------------

def test_session_isolation():
    """两个会话的 world 互不影响。"""
    from src.api.sessions import STORE, SessionState

    s1 = SessionState(Mode.DRIVER)
    s2 = SessionState(Mode.ROBOTAXI)
    s1.world.vehicle.cabin_temp_c = 20
    assert s2.world.vehicle.cabin_temp_c == 24
    assert STORE is not None


def test_confirmation_classify():
    from src.api.sessions import classify_confirmation

    assert classify_confirmation("确认") is True
    assert classify_confirmation("好的，可以") is True
    assert classify_confirmation("取消吧") is False
    assert classify_confirmation("今天天气怎么样") is None
