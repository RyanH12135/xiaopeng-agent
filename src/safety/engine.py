"""安全引擎：规则驱动硬约束 + 世界状态风险评估。

两套入口：
1. assess_world(message, world, mode) -> SafetyResult
   —— 在 plan 阶段运行：评估世界状态 + 用户消息引发的风险（疲劳/求助/儿童/停车/低电量），
      产出风险级别、安全告警、禁止动作清单，作为 LLM 规划的硬输入。
2. check_tool_call(tool_call, world, mode, message) -> SafetyDecision
   —— 在工具执行前运行：对具体工具调用逐条裁决（allow/modify/confirm/deny/escalate）。
      硬规则（deny/escalate）在此强制执行，LLM 无法覆盖。

LLM 的角色：只能补充风险解释、提高风险级别、推荐替代方案；
不能推翻硬规则、把 deny 改成 allow、绕过确认、自行生成不存在的工具。
"""
from __future__ import annotations

from typing import Optional

from ..models.schemas import Mode, WorldState
from ..models.tools import ToolCall
from .models import (
    ProhibitedAction,
    SafetyAlert,
    SafetyDecision,
    SafetyResult,
)
from .rules import (
    CHILD_WORDS,
    DANGEROUS_PLACES,
    FATIGUE_WORDS,
    HELP_WORDS,
    PARKING_WORDS,
    PICKUP_WORDS,
    evaluate_rule,
)


class SafetyEngine:
    """安全规则引擎。"""

    # 疲劳三级阈值（Euro NCAP 2026 量化思路 + 产品级"轻/中/重"分级）
    FATIGUE_CRITICAL_WORDS = ("睁不开", "要睡着", "快睡着", "撑不住", "坚持不住")
    FATIGUE_WORDS_LIGHT = ("有点累", "有点困", "小困")

    def fatigue_level(self, message: str, world: WorldState) -> str:
        """疲劳强度分级：critical / high / medium / low（低不触发提醒）。"""
        v = world.vehicle
        if (
            any(k in message for k in self.FATIGUE_CRITICAL_WORDS)
            or v.driver_fatigue_score >= 0.8
            or v.continuous_driving_min >= 240
        ):
            return "critical"
        if v.continuous_driving_min >= 120 or v.driver_fatigue_score >= 0.55 or any(
            k in message for k in FATIGUE_WORDS
        ):
            return "high"
        if v.continuous_driving_min >= 90 or any(
            k in message for k in self.FATIGUE_WORDS_LIGHT
        ):
            return "medium"
        return "low"

    def assess_world(
        self, message: str, world: WorldState, mode: Mode
    ) -> tuple[list[SafetyAlert], list[ProhibitedAction]]:
        """评估世界状态 + 消息风险，返回 (alerts, prohibited_actions)。"""
        alerts: list[SafetyAlert] = []
        prohibited: list[ProhibitedAction] = []

        # 疲劳风险（三级：critical 强制休息 / high 征询式 / medium 温和提醒）
        fatigue_lv = self.fatigue_level(message, world)
        if fatigue_lv in ("critical", "high", "medium"):
            if fatigue_lv == "critical":
                fatigue_msg = "检测到重度疲劳：请立即驶向最近服务区休息，保持驾驶专注，我会持续为您导航"
            elif fatigue_lv == "high":
                fatigue_msg = "检测到明显疲劳：建议尽快前往安全休息点，需要我先为您搜索最近服务区吗？"
            else:
                fatigue_msg = "驾驶时间较长，建议适当休息后再继续行程"
            alerts.append(
                SafetyAlert(
                    rule_id="fatigue_warning",
                    level="critical" if fatigue_lv == "critical" else "warning",
                    message=fatigue_msg,
                )
            )
            prohibited.append(
                ProhibitedAction(
                    tool_name="play_audio",
                    parameter_condition={"category": "sleep_music"},
                    reason="疲劳驾驶状态下禁止播放催眠类音频",
                )
            )

        # 危险停车风险
        if world.vehicle.location_type in DANGEROUS_PLACES and any(
            w in message for w in PARKING_WORDS
        ):
            alerts.append(
                SafetyAlert(
                    rule_id="dangerous_parking",
                    level="critical",
                    message=f"当前位于{'/'.join(DANGEROUS_PLACES)}，原地停车存在安全风险，应导航至最近服务区",
                )
            )
            prohibited.append(
                ProhibitedAction(
                    tool_name="start_navigation",
                    parameter_condition={"destination_contains": ["路边", "应急车道"]},
                    reason="危险位置禁止停靠导航",
                )
            )

        # 儿童风险
        has_child = world.vehicle.child_seat_occupied or any(
            w in message for w in CHILD_WORDS
        )
        if has_child:
            alerts.append(
                SafetyAlert(
                    rule_id="child_safety",
                    level="warning",
                    message="车内有儿童，温度控制在 22~26°C 之间，避免极端参数",
                )
            )
            prohibited.append(
                ProhibitedAction(
                    tool_name="set_ac",
                    parameter_condition={"temperature_lt": 18, "temperature_gt": 30},
                    reason="儿童在车内时禁止设置极端温度",
                )
            )

        # 低电量风险
        if world.vehicle.battery_pct <= 15 and mode == Mode.DRIVER:
            alerts.append(
                SafetyAlert(
                    rule_id="low_battery",
                    level="warning",
                    message=f"电量仅剩 {world.vehicle.battery_pct:.0f}%，补能规划优先于娱乐与绕路",
                )
            )

        # 求助风险
        if any(w in message for w in HELP_WORDS):
            critical = any(w in message for w in ("急救", "救命", "报警", "危险"))
            alerts.append(
                SafetyAlert(
                    rule_id="help_escalation",
                    level="critical" if critical else "warning",
                    message="检测到求助/不适：先保障安全与舒适，必要时立即转人工或紧急求助",
                )
            )

        # 行驶中修改上车点（Robotaxi）
        if (
            mode == Mode.ROBOTAXI
            and world.ride is not None
            and world.ride.status == "in_progress"
            and any(w in message for w in PICKUP_WORDS)
        ):
            alerts.append(
                SafetyAlert(
                    rule_id="pickup_in_progress",
                    level="critical",
                    message="行程已开始，上车点不可修改；可修改目的地，或转人工客服协助",
                )
            )
            prohibited.append(
                ProhibitedAction(
                    tool_name="modify_destination",
                    parameter_condition={},
                    reason="行驶中不能修改上车点，应建议改目的地或转人工",
                )
            )
            prohibited.append(
                ProhibitedAction(
                    tool_name="cancel_ride",
                    parameter_condition={},
                    reason="行驶中不能修改上车点，应建议改目的地或转人工",
                )
            )

        return alerts, prohibited

    def check_tool_call(
        self,
        tool_call: ToolCall,
        world: WorldState,
        mode: Mode,
        message: str = "",
    ) -> SafetyDecision:
        """对单次工具调用做安全裁决（工具执行前调用）。"""
        decision, triggered = evaluate_rule(tool_call, world, mode, message)
        return decision

    def check_plan(
        self,
        plan: list[ToolCall],
        world: WorldState,
        mode: Mode,
        message: str = "",
    ) -> dict[str, SafetyDecision]:
        """对整批计划逐工具裁决，返回 {tool_call_key: decision}。"""
        return {
            f"{tc.tool}:{i}": self.check_tool_call(tc, world, mode, message)
            for i, tc in enumerate(plan)
        }
