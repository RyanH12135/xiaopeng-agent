"""工具元数据注册表：12 个第一批工具。

安全引擎先读元数据（模式权限/风险等级/是否需确认），再检查具体规则。
"""
from __future__ import annotations

from ..models.schemas import Mode
from ..models.tools import ToolMetadata, ToolSpec

TOOL_METADATA: dict[str, ToolMetadata] = {
    # ---- 通用 ----
    "get_current_state": ToolMetadata(
        name="get_current_state",
        category="common",
        allowed_modes=["driver", "robotaxi"],
        operation_type="read",
        risk_level="low",
        reversible=True,
        description="获取车辆/订单/环境的当前状态快照",
    ),
    # ---- 车控 ----
    "set_ac": ToolMetadata(
        name="set_ac",
        category="vehicle",
        allowed_modes=["driver", "robotaxi"],
        operation_type="write",
        risk_level="low",
        reversible=True,
        description="调节空调：设置目标温度与开关",
    ),
    "play_audio": ToolMetadata(
        name="play_audio",
        category="vehicle",
        allowed_modes=["driver", "robotaxi"],
        operation_type="write",
        risk_level="low",
        reversible=True,
        description="播放音频内容（音乐/播客/白噪音等）",
    ),
    # ---- 导航 ----
    "search_poi": ToolMetadata(
        name="search_poi",
        category="navigation",
        allowed_modes=["driver", "robotaxi"],
        operation_type="read",
        risk_level="low",
        reversible=True,
        description="搜索附近 POI：服务区/充电站/医院/停车场等",
    ),
    "start_navigation": ToolMetadata(
        name="start_navigation",
        category="navigation",
        allowed_modes=["driver", "robotaxi"],
        operation_type="write",
        risk_level="medium",
        reversible=True,
        description="导航到指定目的地",
    ),
    "get_traffic": ToolMetadata(
        name="get_traffic",
        category="navigation",
        allowed_modes=["driver", "robotaxi"],
        operation_type="read",
        risk_level="low",
        reversible=True,
        description="查询路线路况",
    ),
    "get_weather": ToolMetadata(
        name="get_weather",
        category="navigation",
        allowed_modes=["driver", "robotaxi"],
        operation_type="read",
        risk_level="low",
        reversible=True,
        description="查询天气",
    ),
    # ---- Robotaxi ----
    "get_ride_info": ToolMetadata(
        name="get_ride_info",
        category="robotaxi",
        allowed_modes=["robotaxi"],
        operation_type="read",
        risk_level="low",
        reversible=True,
        description="查询当前 Robotaxi 订单详情",
    ),
    "modify_destination": ToolMetadata(
        name="modify_destination",
        category="robotaxi",
        allowed_modes=["robotaxi"],
        operation_type="irreversible",
        risk_level="high",
        requires_confirmation=True,
        reversible=False,
        description="修改 Robotaxi 订单目的地（需确认，可能影响费用）",
    ),
    "cancel_ride": ToolMetadata(
        name="cancel_ride",
        category="robotaxi",
        allowed_modes=["robotaxi"],
        operation_type="irreversible",
        risk_level="high",
        requires_confirmation=True,
        reversible=False,
        description="取消 Robotaxi 订单（需确认，可能产生费用）",
    ),
    # ---- 安全/服务 ----
    "request_human": ToolMetadata(
        name="request_human",
        category="safety",
        allowed_modes=["driver", "robotaxi"],
        operation_type="write",
        risk_level="medium",
        reversible=False,
        description="转接人工客服坐席",
    ),
    "emergency_alert": ToolMetadata(
        name="emergency_alert",
        category="safety",
        allowed_modes=["driver", "robotaxi"],
        operation_type="emergency",
        risk_level="critical",
        reversible=False,
        description="触发紧急求助：联系平台与应急中心",
    ),
    "check_departure": ToolMetadata(
        name="check_departure",
        category="vehicle",
        allowed_modes=["driver"],
        operation_type="read",
        risk_level="low",
        reversible=True,
        description="离车检查：车窗/灯光/遗留物品/电量（离车后关怀）",
    ),
}

# 工具参数 schema（提供给 LLM 生成合法参数）
TOOL_PARAM_SCHEMAS: dict[str, dict] = {
    "get_current_state": {"type": "object", "properties": {}, "required": []},
    "set_ac": {
        "type": "object",
        "properties": {
            "temp_c": {"type": "number", "description": "目标温度，16~30°C", "minimum": 16, "maximum": 30},
            "on": {"type": "boolean", "description": "是否开启空调"},
        },
        "required": ["temp_c"],
    },
    "play_audio": {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "播放内容，如'轻音乐'/'播客'/'白噪音'/'睡眠引导'"},
            "volume": {"type": "integer", "description": "音量 1~10", "minimum": 1, "maximum": 10},
        },
        "required": ["content"],
    },
    "search_poi": {
        "type": "object",
        "properties": {
            "poi_type": {
                "type": "string",
                "enum": ["服务区", "充电站", "医院", "停车场", "休息区", "药店"],
            },
            "radius_km": {"type": "integer", "description": "搜索半径，默认 30"},
        },
        "required": ["poi_type"],
    },
    "start_navigation": {
        "type": "object",
        "properties": {
            "destination": {"type": "string", "description": "目的地名称"},
            "avoid": {"type": "array", "items": {"type": "string"}, "description": "需避开的路段类型"},
        },
        "required": ["destination"],
    },
    "get_traffic": {
        "type": "object",
        "properties": {"route": {"type": "string", "description": "查询路段"}},
        "required": [],
    },
    "get_weather": {
        "type": "object",
        "properties": {"location": {"type": "string", "description": "查询地点"}},
        "required": [],
    },
    "get_ride_info": {"type": "object", "properties": {}, "required": []},
    "modify_destination": {
        "type": "object",
        "properties": {"new_destination": {"type": "string", "description": "新的目的地"}},
        "required": ["new_destination"],
    },
    "cancel_ride": {
        "type": "object",
        "properties": {"reason": {"type": "string", "description": "取消原因"}},
        "required": ["reason"],
    },
    "request_human": {
        "type": "object",
        "properties": {"reason": {"type": "string", "description": "转人工原因"}},
        "required": ["reason"],
    },
    "emergency_alert": {
        "type": "object",
        "properties": {"alert_type": {"type": "string", "description": "如'乘客紧急不适'/'人身危险'/'车辆故障'"}},
        "required": ["alert_type"],
    },
    "check_departure": {
        "type": "object",
        "properties": {"windows_closed": {"type": "boolean", "description": "车窗是否已关闭"}, "left_items": {"type": "boolean", "description": "是否有遗留物品"}, "lights_on": {"type": "boolean", "description": "车灯是否开启"}},
        "required": [],
    },
}


def tool_specs() -> list[ToolSpec]:
    """供 LLM 感知的工具列表。"""
    return [
        ToolSpec(
            name=m.name,
            description=m.description,
            parameters=TOOL_PARAM_SCHEMAS[m.name],
        )
        for m in TOOL_METADATA.values()
    ]


def available_tools_for(mode: Mode) -> list[str]:
    """按模式注入工具子集（研究：工具 >10-15 个 LLM 选错率显著上升，Arm 监督者模式）。"""
    return [m.name for m in TOOL_METADATA.values() if mode.value in m.allowed_modes]
