"""核心领域模型：模式、场景、风险、世界状态。"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


class Mode(str, Enum):
    """运行模式。"""

    DRIVER = "driver"
    ROBOTAXI = "robotaxi"

    @property
    def label(self) -> str:
        return "车主自驾" if self == Mode.DRIVER else "Robotaxi 乘客服务"


class SceneType(str, Enum):
    """8 个标准场景 + 主动服务/事故处理/离车关怀 + 通用（第三轮调研新增）。"""

    FATIGUE_DRIVING = "fatigue_driving"
    FAMILY_TRIP = "family_trip"
    LONG_RANGE_CHARGING = "long_range_charging"
    COMMUTE_ARRIVAL = "commute_arrival"
    ROBOTAXI_CANT_FIND = "robotaxi_cant_find"
    PICKUP_ABNORMAL = "pickup_abnormal"
    DEST_CHANGE = "dest_change"
    PASSENGER_HELP = "passenger_help"
    PROACTIVE_COMMUTE = "proactive_commute"  # 主动服务：事件驱动主动开口（2026 量产卖点）
    POST_CRASH = "post_crash"  # 事故后处理：分步引导 + 紧急升级（Euro NCAP post-crash）
    DEPARTURE_CARE = "departure_care"  # 离车后关怀：车窗/遗留物/电量检查
    GENERAL = "general"

    @property
    def label(self) -> str:
        return SCENE_LABELS[self]


SCENE_LABELS: dict[SceneType, str] = {
    SceneType.FATIGUE_DRIVING: "疲劳驾驶提醒",
    SceneType.FAMILY_TRIP: "亲子出行",
    SceneType.LONG_RANGE_CHARGING: "长途补能",
    SceneType.COMMUTE_ARRIVAL: "通勤到达前准备",
    SceneType.ROBOTAXI_CANT_FIND: "Robotaxi 找不到车",
    SceneType.PICKUP_ABNORMAL: "上车点异常",
    SceneType.DEST_CHANGE: "临时改目的地",
    SceneType.PASSENGER_HELP: "乘客不适或求助",
    SceneType.PROACTIVE_COMMUTE: "主动服务（通勤）",
    SceneType.POST_CRASH: "事故后处理",
    SceneType.DEPARTURE_CARE: "离车后关怀",
    SceneType.GENERAL: "通用服务",
}


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


RISK_ORDER = [RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL]


def max_level(a: RiskLevel, b: RiskLevel) -> RiskLevel:
    """取更高风险级别。LLM 只能提高风险，不能降低。"""
    return RISK_ORDER[max(RISK_ORDER.index(a), RISK_ORDER.index(b))]


class VehicleState(BaseModel):
    """模拟车辆状态。"""

    speed_kmh: float = 0.0
    battery_pct: float = 80.0
    estimated_range_km: float = 400.0
    cabin_temp_c: float = 24.0
    ac_on: bool = True
    seat_heat_level: int = 0
    seat_vent_level: int = 0
    doors_locked: bool = True
    child_seat_occupied: bool = False
    child_lock_enabled: bool = True
    driver_fatigue_score: float = 0.0  # 0~1 模拟疲劳评分
    continuous_driving_min: int = 0
    location: str = "深圳市南山区"
    location_type: str = "urban"  # urban / highway / tunnel / bridge
    is_moving: bool = True
    gear: str = "D"  # P / R / N / D

    @property
    def driving_long(self) -> bool:
        return self.continuous_driving_min >= 120


class RideState(BaseModel):
    """模拟 Robotaxi 订单状态。"""

    order_id: str = ""
    status: str = "idle"  # idle/waiting/driver_assigned/arrived/in_progress/completed/cancelled
    pickup_point: str = ""
    destination: str = ""
    driver_name: str = ""
    plate_number: str = ""
    vehicle_model: str = "小鹏P7"
    vehicle_color: str = "星际蓝"
    estimated_driver_arrival_min: int = 0
    estimated_trip_duration_min: int = 0
    passenger_side: str = ""  # 乘客所在侧描述（如"马路对面"）
    fee_estimate_cny: float = 0.0


class EnvironmentState(BaseModel):
    """模拟环境事件。"""

    weather: str = "晴，28°C"
    temperature_outside_c: float = 28.0
    road_type: str = "urban"  # urban / highway / tunnel / bridge
    traffic_level: str = "smooth"  # smooth / moderate / heavy / severe
    time_of_day: str = "白天"
    road_condition: str = "干燥"
    road_works_nearby: bool = False


class WorldState(BaseModel):
    """Agent 感知的完整世界状态。"""

    mode: Mode = Mode.DRIVER
    vehicle: VehicleState = Field(default_factory=VehicleState)
    ride: Optional[RideState] = None
    env: EnvironmentState = Field(default_factory=EnvironmentState)

    def clone(self) -> "WorldState":
        return self.model_copy(deep=True)


class ServicePlanStep(BaseModel):
    """服务计划中的一步。"""

    step: int
    action: str
    owner: str = "agent"  # agent / human / user
    detail: str = ""


class IntentResult(BaseModel):
    """意图分析结果。"""

    scene: SceneType = SceneType.GENERAL
    user_intent: str = ""
    risk_level: RiskLevel = RiskLevel.LOW
    confidence: float = 0.0
    info_gaps: list[str] = Field(default_factory=list)


class AgentEvent(BaseModel):
    """WebSocket/SSE 事件结构（不含思维链，只含可解释摘要）。"""

    event: str
    session_id: str
    timestamp: datetime = Field(default_factory=datetime.now)
    data: dict = Field(default_factory=dict)


class ScenarioCard(BaseModel):
    """演示场景卡片。"""

    id: str
    title: str
    mode: Mode
    description: str
    sample_utterance: str
    world: WorldState
