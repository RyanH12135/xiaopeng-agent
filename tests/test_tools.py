"""工具层测试：正常/非法参数/错误模式/状态更新/模拟失败。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.models.schemas import Mode, RideState, WorldState
from src.models.tools import ToolCall
from src.safety.engine import SafetyEngine
from src.tools.executor import SafeExecutor
from src.tools.registry import TOOL_FUNCTIONS

EXECUTOR = SafeExecutor(SafetyEngine())


def run(tool: str, args: dict, world: WorldState, mode: Mode = Mode.DRIVER):
    return EXECUTOR.execute(ToolCall(tool=tool, args=args), world, mode)[0]


# ---------------- 正常执行 ----------------

def test_set_ac_success():
    w = WorldState()
    r = run("set_ac", {"temp_c": 24}, w)
    assert r.status == "success"
    assert r.state_patch["vehicle"]["cabin_temp_c"] == 24


def test_search_poi_success():
    w = WorldState()
    r = run("search_poi", {"poi_type": "服务区"}, w)
    assert r.status == "success"
    assert r.data["chosen"]["name"] == "太湖服务区"


def test_start_navigation_success():
    w = WorldState()
    r = run("start_navigation", {"destination": "太湖服务区"}, w)
    assert r.status == "success"
    assert r.state_patch["vehicle"]["location"] == "前往太湖服务区途中"


def test_get_ride_info_success():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1", status="in_progress"))
    r = run("get_ride_info", {}, w, Mode.ROBOTAXI)
    assert r.status == "success"
    assert r.data["ride"]["order_id"] == "X1"


def test_emergency_alert_success():
    w = WorldState()
    r = run("emergency_alert", {"alert_type": "测试"}, w)
    assert r.status == "success"


# ---------------- 非法参数 ----------------

def test_start_navigation_missing_destination():
    w = WorldState()
    r = run("start_navigation", {}, w)
    assert r.status == "failed"
    assert r.error_code == "INVALID_ARGS"


def test_missing_required_param():
    w = WorldState(mode=Mode.ROBOTAXI, ride=RideState(order_id="X1"))
    r = run("modify_destination", {}, w, Mode.ROBOTAXI)
    assert r.status == "failed" or r.status == "waiting_confirmation"  # 参数校验先于确认


def test_get_ride_info_no_order():
    w = WorldState(mode=Mode.ROBOTAXI)
    r = run("get_ride_info", {}, w, Mode.ROBOTAXI)
    assert r.status == "failed"


# ---------------- 错误模式（越权） ----------------

def test_robotaxi_tool_in_driver_mode():
    w = WorldState()  # driver 模式
    r = run("get_ride_info", {}, w, Mode.DRIVER)
    assert r.status == "blocked"
    assert r.error_code == "MODE_VIOLATION"


def test_unknown_tool_blocked():
    w = WorldState()
    r = run("stop_vehicle", {}, w)
    assert r.status == "blocked"
    assert r.error_code == "TOOL_NOT_FOUND"


# ---------------- 模拟失败 ----------------

def test_simulate_failure():
    w = WorldState()
    r = run("set_ac", {"temp_c": 24, "simulate_failure": True}, w)
    assert r.status == "failed"
    assert r.error_code == "EXECUTION_FAILED"


# ---------------- 状态更新不可变 ----------------

def test_state_patch_applies_to_new_world():
    w = WorldState()
    _, new_world = EXECUTOR.execute(ToolCall(tool="set_ac", args={"temp_c": 20}), w, Mode.DRIVER)
    assert new_world is not None
    assert new_world.vehicle.cabin_temp_c == 20
    assert w.vehicle.cabin_temp_c == 24  # 原 world 不变（不可变更新）


def test_all_tools_registered():
    assert len(TOOL_FUNCTIONS) >= 12
    from src.tools.metadata import TOOL_METADATA

    assert set(TOOL_FUNCTIONS) == set(TOOL_METADATA)
