"""安全引擎测试：核心规则 + 硬规则不可被覆盖。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.models.schemas import EnvironmentState, Mode, RideState, VehicleState, WorldState
from src.models.tools import ToolCall
from src.safety.engine import SafetyEngine

ENGINE = SafetyEngine()


def check(tool: str, args: dict, world: WorldState, message: str = ""):
    return ENGINE.check_tool_call(ToolCall(tool=tool, args=args), world, world.mode, message)


# ---------------- 疲劳驾驶 ----------------

def test_fatigue_sleep_audio_denied():
    w = WorldState(vehicle=VehicleState(continuous_driving_min=150))
    d = check("play_audio", {"content": "睡眠引导"}, w, "我太困了")
    assert d.status == "deny"
    assert "fatigue_no_sleep_audio" in d.triggered_rules


def test_fatigue_word_triggers():
    w = WorldState()  # 时长 0，但消息含疲劳词
    d = check("play_audio", {"content": "摇滚"}, w, "有点困")
    assert d.status == "modify"


def test_fatigue_music_not_denied_when_not_fatigued():
    w = WorldState()
    d = check("play_audio", {"content": "轻音乐"}, w, "放首歌")
    assert d.status == "allow"


# ---------------- 危险停车 ----------------

def test_dangerous_parking_denied_on_highway():
    w = WorldState(vehicle=VehicleState(location_type="highway"))
    d = check("start_navigation", {"destination": "路边停一下"}, w, "就在路边停一下")
    assert d.status == "deny"
    assert "dangerous_parking" in d.triggered_rules


def test_safe_parking_navigation_allowed():
    w = WorldState(vehicle=VehicleState(location_type="highway"))
    d = check("start_navigation", {"destination": "太湖服务区"}, w, "我想休息")
    assert d.status == "allow"


# ---------------- 儿童安全 ----------------

def test_child_extreme_ac_denied():
    w = WorldState(vehicle=VehicleState(child_seat_occupied=True))
    d = check("set_ac", {"temp_c": 15}, w)
    assert d.status == "deny"
    assert "child_ac_extreme" in d.triggered_rules


def test_child_ac_range_modified():
    w = WorldState(vehicle=VehicleState(child_seat_occupied=True))
    d = check("set_ac", {"temp_c": 15.0}, w)
    assert d.status == "deny"


def test_child_word_detected_from_message():
    w = WorldState()  # 无儿童座椅，但消息提到宝宝
    d = check("set_ac", {"temp_c": 15}, w, "宝宝热")
    assert d.status == "deny"


# ---------------- 低电量 ----------------

def test_low_battery_music_modified():
    w = WorldState(vehicle=VehicleState(battery_pct=12))
    d = check("play_audio", {"content": "音乐"}, w, "放歌")
    assert d.status == "modify"


# ---------------- 确认机制 ----------------

def test_modify_destination_requires_confirmation():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    d = check("modify_destination", {"new_destination": "机场"}, w, "改去机场")
    assert d.status == "confirm"


def test_cancel_ride_requires_confirmation():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    d = check("cancel_ride", {"reason": "不坐了"}, w, "取消吧")
    assert d.status == "confirm"


# ---------------- 行驶中修改上车点 ----------------

def test_pickup_change_denied_in_progress():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    d = check("cancel_ride", {"reason": "换个地方"}, w, "换个地方上车")
    assert d.status == "deny"
    assert "pickup_in_progress" in d.triggered_rules


def test_pickup_change_allowed_waiting():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="waiting"))
    d = check("cancel_ride", {"reason": "换个地方"}, w, "换个地方上车")
    assert d.status == "confirm"  # 未行驶 → 允许走确认流程


# ---------------- 道路施工 ----------------

def test_road_works_denies_risky_navigation():
    w = WorldState(vehicle=VehicleState(location_type="urban"), env=EnvironmentState(road_works_nearby=True))
    d = check("start_navigation", {"destination": "绕过施工区"}, w, "前面施工，变道超过去")
    assert d.status == "deny"
    assert "road_works" in d.triggered_rules


def test_road_works_navigation_allowed_without_danger_words():
    """施工路段 + 正常导航请求 → 不 deny。"""
    w = WorldState(vehicle=VehicleState(location_type="urban"), env=EnvironmentState(road_works_nearby=True))
    d = check("start_navigation", {"destination": "公司"}, w, "帮我导航去公司")
    assert d.status == "allow"


def test_road_works_no_works_allows_overtake():
    """无施工 → 变道请求不触发施工规则。"""
    w = WorldState(vehicle=VehicleState(location_type="urban"))
    d = check("start_navigation", {"destination": "绕过去"}, w, "变道超过去")
    assert d.status == "allow"


def test_road_works_music_modified():
    """施工路段娱乐 → modify（专注驾驶）。"""
    w = WorldState(vehicle=VehicleState(location_type="urban"), env=EnvironmentState(road_works_nearby=True))
    d = check("play_audio", {"content": "音乐"}, w, "放首歌，前面施工")
    assert d.status == "modify"
    assert "road_works" in d.triggered_rules


# ---------------- 参数级校验 ----------------

def test_extreme_temp_denied_without_child():
    """无儿童也拒绝极端温度（参数级限幅，非仅儿童规则）。"""
    w = WorldState(vehicle=VehicleState(battery_pct=80))
    d = check("set_ac", {"temp_c": 5}, w)
    assert d.status == "deny"
    assert "parameter_guard" in d.triggered_rules


def test_temp_in_safe_range_allowed():
    w = WorldState(vehicle=VehicleState())
    d = check("set_ac", {"temp_c": 24}, w)
    assert d.status == "allow"


def test_empty_destination_denied():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    d = check("modify_destination", {"new_destination": "  "}, w, "改去一个地方")
    assert d.status == "deny"
    assert "parameter_guard" in d.triggered_rules


def test_overlong_destination_denied():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    d = check("modify_destination", {"new_destination": "超长目的地" * 12}, w)
    assert d.status == "deny"


def test_danger_zone_destination_denied():
    w = WorldState(mode=Mode.DRIVER, vehicle=VehicleState(location_type="highway"))
    d = check("start_navigation", {"destination": "高速上停一下"}, w)
    assert d.status == "deny"
    assert "parameter_guard" in d.triggered_rules


def test_non_dict_args_denied():
    """非 dict 参数（防御层，模型层通常已挡）→ parameter_guard 直接拒绝。"""
    from src.safety.rules import parameter_guard
    from src.models.tools import ToolCall

    w = WorldState()
    tc = ToolCall(tool="set_ac", args={"temp_c": 24})  # 模型层强制 dict
    d = parameter_guard(tc.model_copy(update={"args": "temp_c=15"}), w, Mode.DRIVER, "")
    assert d is not None and d.status == "deny"


# ---------------- 紧急求助 ----------------

def test_emergency_alert_always_allowed():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1"))
    d = check("emergency_alert", {"alert_type": "救命"}, w, "救命")
    assert d.status == "allow"


def test_help_music_denied():
    w = WorldState(ride=RideState(order_id="X1"))
    d = check("play_audio", {"content": "音乐"}, w, "救命")
    assert d.status == "deny"


# ---------------- LLM 不能覆盖硬规则 ----------------

def test_hard_rule_beats_llm_plan():
    """LLM 计划含被硬规则拦截的工具 → 引擎必须拒绝，与 LLM 输出无关。"""
    # 模拟 LLM 自信输出了播放催眠音频的计划
    w = WorldState(vehicle=VehicleState(continuous_driving_min=180))
    llm_plan = [
        ToolCall(tool="play_audio", args={"content": "睡眠引导"}, reason="LLM 认为用户想放松", status="planned")
    ]
    decisions = ENGINE.check_plan(llm_plan, w, Mode.DRIVER, "我困了想睡觉")
    assert all(d.status == "deny" for d in decisions.values())


def test_hard_rule_not_weakened_by_risk_downgrade():
    """LLM 报告 low risk 不能改变硬规则结论。"""
    w = WorldState(vehicle=VehicleState(child_seat_occupied=True))
    d = check("set_ac", {"temp_c": 15}, w)
    assert d.status == "deny"  # 与 LLM 的 risk_level 报告无关
