"""模拟工具实现与注册表。

每个工具返回 (summary, data, state_patch) 三元组：
- summary: 面向用户的一句话结果摘要
- data: 返回给 Agent/前端展示的数据
- state_patch: 对 WorldState 的增量修改（由 Executor 校验后应用，不直接改全局状态）
失败时抛出 ValueError，由 Executor 捕获转为 ToolResult(status=failed)。

模拟失败注入：args 传 "simulate_failure": true 可测试失败路径。
"""
from __future__ import annotations

from typing import Any, Callable

from ..models.schemas import WorldState

ToolFn = Callable[[WorldState, dict[str, Any]], tuple[str, dict[str, Any], dict[str, Any]]]


def _simulate_failure(args: dict[str, Any], label: str) -> None:
    if args.pop("simulate_failure", False):
        raise ValueError(f"模拟失败：{label} 执行失败")


# ---------------- 通用 ----------------

def get_current_state(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "get_current_state")
    return "已获取车辆与订单当前状态", {"world": world.model_dump(mode="json")}, {}


# ---------------- 车控 ----------------

def set_ac(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "set_ac")
    temp_c = float(args.get("temp_c", 24.0))
    on = bool(args.get("on", True))
    return (
        f"空调已{'开启' if on else '关闭'}，目标温度 {temp_c:.0f}°C",
        {"temp_c": temp_c, "on": on},
        {"vehicle": {"cabin_temp_c": temp_c, "ac_on": on}},
    )


def play_audio(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "play_audio")
    content = str(args.get("content", "轻音乐"))
    volume = int(args.get("volume", 3))
    return (
        f"开始播放「{content}」，音量 {volume}",
        {"content": content, "volume": volume, "playing": True},
        {},
    )


# ---------------- 导航 ----------------

def search_poi(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "search_poi")
    poi_type = str(args.get("poi_type", "服务区"))
    radius = int(args.get("radius_km", 30))

    _POIS: dict[str, list[dict]] = {
        "服务区": [
            {"name": "太湖服务区", "distance_km": 12.5, "eta_min": 8, "safe": True},
            {"name": "阳澄湖服务区", "distance_km": 28.3, "eta_min": 19, "safe": True},
            {"name": "石湖服务区", "distance_km": 45.0, "eta_min": 30, "safe": True},
        ],
        "充电站": [
            {"name": "小鹏超充 · 科技园", "distance_km": 5.2, "eta_min": 6, "power_kw": 480, "available": 3},
            {"name": "小鹏超充 · 东站", "distance_km": 9.8, "eta_min": 12, "power_kw": 180, "available": 1},
            {"name": "公共快充 · 高新区", "distance_km": 3.6, "eta_min": 5, "power_kw": 60, "available": 2},
        ],
        "医院": [
            {"name": "市第一人民医院", "distance_km": 4.2, "eta_min": 8, "open_24h": True},
            {"name": "儿童医院", "distance_km": 7.5, "eta_min": 12, "open_24h": True},
        ],
        "停车场": [
            {"name": "中央公园地下停车场", "distance_km": 2.1, "eta_min": 4, "safe": True},
            {"name": "高铁站P3停车场", "distance_km": 6.4, "eta_min": 9, "safe": True},
        ],
        "休息区": [
            {"name": "湖滨休息区", "distance_km": 3.8, "eta_min": 5, "safe": True},
            {"name": "森林公园驿站", "distance_km": 8.9, "eta_min": 11, "safe": True},
        ],
        "药店": [
            {"name": "仁和堂药房 · 中山路店", "distance_km": 1.8, "eta_min": 3, "open_24h": True},
        ],
    }
    results = [p for p in _POIS.get(poi_type, []) if p["distance_km"] <= radius] or _POIS.get(poi_type, [])[:1]
    chosen = results[0] if results else {"name": f"最近的{poi_type}", "distance_km": 0}
    return (
        f"找到 {len(results)} 个{poi_type}，推荐「{chosen['name']}」（约 {chosen.get('eta_min', '?')} 分钟）",
        {"poi_type": poi_type, "candidates": results, "chosen": chosen},
        {},
    )


def start_navigation(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "start_navigation")
    destination = str(args.get("destination", ""))
    avoid = list(args.get("avoid", []))
    if not destination:
        raise ValueError("缺少目的地")
    return (
        f"导航已设置至「{destination}」",
        {"destination": destination, "avoid": avoid, "status": "navigating"},
        {"vehicle": {"location": f"前往{destination}途中"}},
    )


def get_traffic(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "get_traffic")
    route = str(args.get("route", "当前路段"))
    level = world.env.traffic_level
    label = {"smooth": "畅通", "moderate": "缓行", "heavy": "拥堵", "severe": "严重拥堵"}.get(level, level)
    return f"{route}路况：{label}", {"route": route, "traffic_level": level, "label": label}, {}


def get_weather(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "get_weather")
    location = str(args.get("location", "当前位置"))
    weather = world.env.weather
    return f"{location}天气：{weather}", {"location": location, "weather": weather}, {}


# ---------------- Robotaxi ----------------

def get_ride_info(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "get_ride_info")
    ride = world.ride
    if ride is None or not ride.order_id:
        raise ValueError("当前没有进行中的订单")
    return (
        f"订单 {ride.order_id}：{ride.status}，从「{ride.pickup_point}」到「{ride.destination}」",
        {"ride": ride.model_dump(mode="json")},
        {},
    )


def modify_destination(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "modify_destination")
    new_dest = str(args.get("new_destination", "")).strip()
    if not new_dest:
        raise ValueError("缺少新目的地")
    if world.ride is None or not world.ride.order_id:
        raise ValueError("当前没有进行中的订单")
    old_dest = world.ride.destination
    return (
        f"订单目的地已从「{old_dest}」修改为「{new_dest}」",
        {"old_destination": old_dest, "new_destination": new_dest},
        {"ride": {"destination": new_dest}},
    )


def cancel_ride(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "cancel_ride")
    reason = str(args.get("reason", ""))
    if world.ride is None or not world.ride.order_id:
        raise ValueError("当前没有进行中的订单")
    return (
        f"订单已取消（原因：{reason or '用户要求'}）",
        {"order_id": world.ride.order_id, "reason": reason, "status": "cancelled"},
        {"ride": {"status": "cancelled"}},
    )


# ---------------- 安全/服务 ----------------

def request_human(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "request_human")
    reason = str(args.get("reason", "用户要求"))
    return (
        f"已为您转接人工坐席（原因：{reason}），专员将很快接入",
        {"reason": reason, "status": "transferred"},
        {},
    )


def emergency_alert(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    _simulate_failure(args, "emergency_alert")
    alert_type = str(args.get("alert_type", "紧急情况"))
    return (
        f"紧急求助已触发：{alert_type}。平台已收到警报并通知相关人员，请保持冷静",
        {"alert_type": alert_type, "status": "alerted", "emergency_contacts": ["平台坐席", "附近安全人员"]},
        {},
    )


def check_departure(world: WorldState, args: dict[str, Any]) -> tuple[str, dict, dict]:
    """离车检查：车窗/灯光/遗留物/电量（第三轮调研：离车后关怀量产标配）。"""
    _simulate_failure(args, "check_departure")
    issues = []
    # 模拟感知：左后窗未关、后排遗留书包
    if not args.get("windows_closed", False):
        issues.append({"type": "window", "detail": "左后窗未关"})
    if args.get("left_items", False):
        issues.append({"type": "items", "detail": "后排疑似遗留物品（书包）"})
    if args.get("lights_on", False):
        issues.append({"type": "lights", "detail": "车灯未关"})
    auto_fixed = [i for i in issues if i["type"] == "window"]
    report = {
        "issues": issues,
        "auto_fixed": auto_fixed,  # 关窗动作自动执行（安全默认）
        "battery_pct": world.vehicle.battery_pct,
    }
    summary = "离车检查完成："
    if not issues:
        summary += "车窗、灯光、物品均正常"
    else:
        summary += "、".join(i["detail"] for i in issues)
        if auto_fixed:
            summary += "；车窗已自动关闭"
    if world.vehicle.battery_pct <= 30:
        summary += f"；电量 {world.vehicle.battery_pct:.0f}%，建议尽快补电"
    return summary, report, {"vehicle": {"location": f"已到达 {world.vehicle.location or '目的地'}（离车）"}}


# ---------------- 注册表 ----------------

TOOL_FUNCTIONS: dict[str, ToolFn] = {
    "get_current_state": get_current_state,
    "set_ac": set_ac,
    "play_audio": play_audio,
    "search_poi": search_poi,
    "start_navigation": start_navigation,
    "get_traffic": get_traffic,
    "get_weather": get_weather,
    "get_ride_info": get_ride_info,
    "modify_destination": modify_destination,
    "cancel_ride": cancel_ride,
    "request_human": request_human,
    "emergency_alert": emergency_alert,
    "check_departure": check_departure,
}
