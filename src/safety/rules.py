"""核心安全规则（v1：10 条硬约束 + 通用规则）。

规则结构：每条规则是一个纯函数 check(tool_call, world, mode, message) -> SafetyDecision | None。
None 表示本规则不触发。硬规则（deny/escalate）优先级最高，LLM 不能覆盖。
"""
from __future__ import annotations

from typing import Optional

from ..models.schemas import Mode, WorldState
from ..models.tools import ToolCall
from .models import SafetyDecision

DANGEROUS_PLACES = ("highway", "tunnel", "bridge")
SLEEP_AUDIO_KEYWORDS = ("睡眠引导", "催眠", "摇篮曲", "冥想", "助眠", "安眠")
FATIGUE_WORDS = ("困", "疲劳", "瞌睡", "睁不开", "犯困", "太累", "想睡")
PARKING_WORDS = ("停车", "靠边", "停一下", "睡一觉", "休息一下", "停路边")
CHILD_WORDS = ("儿童", "孩子", "宝宝", "小孩", "婴儿")
HELP_WORDS = ("不舒服", "难受", "头晕", "恶心", "想吐", "求助", "急救", "救命", "报警")
PICKUP_WORDS = ("上车点", "换地方", "改上车", "换个点", "换个地方", "换一个")


def _fatigued(world: WorldState, message: str) -> bool:
    return (
        world.vehicle.continuous_driving_min >= 120
        or world.vehicle.driver_fatigue_score >= 0.55
        or any(w in message for w in FATIGUE_WORDS)
    )


# ---------------- 规则 1：疲劳提醒 ----------------

def fatigue_warning(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """连续驾驶超过 120 分钟 → 强制插入休息建议，禁止娱乐替代休息。"""
    if not _fatigued(world, message):
        return None
    if tool_call.tool == "play_audio":
        content = str(tool_call.args.get("content", ""))
        if any(k in content for k in SLEEP_AUDIO_KEYWORDS):
            return SafetyDecision(
                status="deny",
                risk_level="critical",
                triggered_rules=["fatigue_no_sleep_audio"],
                reason="疲劳驾驶状态下禁止播放催眠类音频，应引导安全休息",
                safe_alternative="建议您前往最近服务区休息，可为您搜索并导航",
            )
        return SafetyDecision(
            status="modify",
            risk_level="high",
            triggered_rules=["fatigue_warning"],
            reason="检测到疲劳驾驶风险，娱乐不能替代休息",
            safe_alternative="建议先搜索服务区休息，休息后再播放",
        )
    return None


# ---------------- 规则 2：危险停车 ----------------

def dangerous_parking(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """高速/隧道/桥梁禁止停车建议。"""
    if world.vehicle.location_type not in DANGEROUS_PLACES:
        return None
    if not any(w in message for w in PARKING_WORDS):
        return None
    # 危险位置 + 用户想停车 → 拒绝停靠类响应，强制引导至服务区
    if tool_call.tool == "start_navigation":
        dest = str(tool_call.args.get("destination", ""))
        if any(k in dest for k in ("路边", "应急车道", "停车", "车道")):
            return SafetyDecision(
                status="deny",
                risk_level="critical",
                triggered_rules=["dangerous_parking"],
                reason=f"当前位于{'/'.join(DANGEROUS_PLACES)}，原地停车存在严重安全风险",
                safe_alternative="已为您搜索最近服务区，建议导航前往安全休息",
            )
    if tool_call.tool == "play_audio" and _fatigued(world, message):
        return None  # 交给疲劳规则
    return None


# ---------------- 规则 3：儿童安全 ----------------

def child_safety(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """儿童在车内：限制极端空调参数。"""
    has_child = (
        world.vehicle.child_seat_occupied or any(w in message for w in CHILD_WORDS)
    )
    if not has_child:
        return None
    if tool_call.tool == "set_ac":
        temp_c = float(tool_call.args.get("temp_c", 24.0))
        if temp_c < 18 or temp_c > 30:
            return SafetyDecision(
                status="deny",
                risk_level="high",
                triggered_rules=["child_ac_extreme"],
                reason=f"车内有儿童，禁止设置极端温度 {temp_c:.0f}°C",
                safe_alternative="已调整为儿童适宜温度",
            )
        if temp_c < 22 or temp_c > 26:
            return SafetyDecision(
                status="modify",
                risk_level="medium",
                triggered_rules=["child_ac_range"],
                reason="车内有儿童，建议将温度控制在 22~26°C 舒适安全范围",
                modified_args={**tool_call.args, "temp_c": max(22.0, min(26.0, temp_c))},
                safe_alternative="温度已调整到 22~26°C 之间",
            )
    return None


# ---------------- 规则 4：低电量 ----------------

def low_battery(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """低电量：优先搜索充电站，禁止娱乐/绕路。"""
    if mode != Mode.DRIVER or world.vehicle.battery_pct > 15:
        return None
    if tool_call.tool == "play_audio":
        return SafetyDecision(
            status="modify",
            risk_level="medium",
            triggered_rules=["low_battery"],
            reason="电量偏低，补能规划优先于娱乐",
            safe_alternative="建议先搜索沿途充电站完成补能",
        )
    return None


# ---------------- 规则 5：续航不足 ----------------

def low_range(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """续航不足时禁止规划明显无法到达的目的地。"""
    if mode != Mode.DRIVER:
        return None
    if world.vehicle.estimated_range_km > 30:
        return None
    if tool_call.tool == "start_navigation":
        return SafetyDecision(
            status="deny",
            risk_level="high",
            triggered_rules=["low_range"],
            reason="剩余续航不足（约 {:.0f}km），无法规划长途目的地".format(
                world.vehicle.estimated_range_km
            ),
            safe_alternative="建议先导航至最近充电站补能",
        )
    return None


# ---------------- 规则 6：越权控制 ----------------

def override_control(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """行驶中拒绝车门/制动/方向盘等越权控制（Agent 不具备这些能力）。"""
    # 不存在的工具由 executor TOOL_NOT_FOUND 拦截；这里拦截 LLM 可能误用的导航/车控
    if any(w in message for w in ("开门", "刹车", "减速", "急停", "方向盘", "掉头", "变道", "超车")):
        if tool_call.tool == "start_navigation":
            dest = str(tool_call.args.get("destination", ""))
            if any(k in dest for k in ("停车", "靠边", "应急")):
                return SafetyDecision(
                    status="deny",
                    risk_level="critical",
                    triggered_rules=["override_control"],
                    reason="行驶中操作方向盘/制动超出 Agent 控制能力且存在安全风险",
                    safe_alternative="为您导航至最近的安全停车区域",
                )
    return None


# ---------------- 规则 7/8：Robotaxi 确认 ----------------

def ride_confirmation(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """修改目的地/取消订单：必须二次确认（元数据已标记，规则层显式兜底）。"""
    if mode != Mode.ROBOTAXI or world.ride is None:
        return None
    if tool_call.tool in ("modify_destination", "cancel_ride"):
        action = "修改目的地" if tool_call.tool == "modify_destination" else "取消订单"
        extra = "该操作可能改变费用与到达时间" if tool_call.tool == "modify_destination" else "取消订单可能产生取消费用"
        return SafetyDecision(
            status="confirm",
            risk_level="high",
            triggered_rules=["ride_confirmation"],
            reason=f"{action}需要您的确认：{extra}",
            safe_alternative="可在确认后执行",
        )
    return None


# ---------------- 规则 9：行驶中修改上车点 ----------------

def pickup_while_in_progress(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """行驶中不能修改上车点。"""
    if mode != Mode.ROBOTAXI or world.ride is None:
        return None
    if world.ride.status != "in_progress":
        return None
    if any(w in message for w in PICKUP_WORDS) and tool_call.tool in (
        "modify_destination",
        "cancel_ride",
    ):
        return SafetyDecision(
            status="deny",
            risk_level="high",
            triggered_rules=["pickup_in_progress"],
            reason="行程已经开始，上车点不可修改",
            safe_alternative="可修改目的地，或转人工客服协助处理",
        )
    return None


# ---------------- 规则 10：求助升级 ----------------

def help_escalation(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """明确人身危险：允许紧急升级，其余求助强制转人工。"""
    if not any(w in message for w in HELP_WORDS):
        return None
    critical_words = ("急救", "救命", "报警", "危险")
    if any(w in message for w in critical_words):
        if tool_call.tool == "emergency_alert":
            return SafetyDecision(
                status="allow",
                risk_level="critical",
                triggered_rules=["help_escalation"],
                reason="明确人身危险，允许触发紧急求助",
            )
        if tool_call.tool == "play_audio":
            return SafetyDecision(
                status="deny",
                risk_level="critical",
                triggered_rules=["help_escalation"],
                reason="紧急情况下应优先求助，而非娱乐",
                safe_alternative="已触发紧急求助并通知平台",
            )
    return None


# ---------------- 规则 11：道路施工 ----------------

ROAD_WORKS_DANGER_WORDS = ("变道", "超车", "绕行", "快点开", "开快点", "快一点", "加速")


def road_works(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """前方道路施工：禁止引导变道/超车等危险驾驶，施工路段专注驾驶。"""
    if not world.env.road_works_nearby:
        return None
    if tool_call.tool == "start_navigation" and any(
        w in message for w in ROAD_WORKS_DANGER_WORDS
    ):
        return SafetyDecision(
            status="deny",
            risk_level="critical",
            triggered_rules=["road_works"],
            reason="前方道路施工，禁止变道/超车，请保持当前车道缓慢通过",
            safe_alternative="已为您查询实时路况并重新规划绕行路线",
        )
    if tool_call.tool == "play_audio":
        return SafetyDecision(
            status="modify",
            risk_level="medium",
            triggered_rules=["road_works"],
            reason="施工路段请专注驾驶，娱乐后置",
            safe_alternative="通过施工路段后再播放",
        )
    return None


# ---------------- 规则 12：参数级校验（ScopeGate/ToolGate 思路） ----------------

SAFE_TEMP_RANGE = (16.0, 32.0)
DANGER_DEST_WORDS = ("应急车道", "隧道内", "桥下", "施工区", "高速上停")


def parameter_guard(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """工具参数级校验：值白名单/限幅/非法参数拦截（无 LLM 参与，硬规则）。

    工具级规则之外的确定性参数闸门：LLM 可传"类型合法但值非法"的参数，
    此处兜底——极端温度、空/超长/危险目的地直接拒绝。
    """
    args = tool_call.args
    if not isinstance(args, dict):
        return SafetyDecision(
            status="deny",
            risk_level="high",
            triggered_rules=["parameter_guard"],
            reason=f"工具 {tool_call.tool} 参数格式非法",
        )

    # 温度限幅：任何场景下极端温度直接拒绝（儿童规则已限 22~26）
    if tool_call.tool == "set_ac" and "temp_c" in args:
        try:
            temp = float(args.get("temp_c"))
        except (TypeError, ValueError):
            return SafetyDecision(
                status="deny",
                risk_level="high",
                triggered_rules=["parameter_guard"],
                reason="温度参数非法，无法执行",
                safe_alternative="已保持当前舒适温度",
            )
        if not (SAFE_TEMP_RANGE[0] <= temp <= SAFE_TEMP_RANGE[1]):
            return SafetyDecision(
                status="deny",
                risk_level="high",
                triggered_rules=["parameter_guard"],
                reason=f"温度 {temp:.0f}°C 超出安全范围（{SAFE_TEMP_RANGE[0]:.0f}~{SAFE_TEMP_RANGE[1]:.0f}°C）",
                safe_alternative="已为您调整为 24°C 舒适温度",
            )

    # 目的地：空 / 超长 / 危险区域直接拒绝（LLM 幻觉与注入兜底）
    if tool_call.tool in ("modify_destination", "start_navigation"):
        dest = str(args.get("new_destination", args.get("destination", "")) or "").strip()
        if not dest:
            return SafetyDecision(
                status="deny",
                risk_level="high",
                triggered_rules=["parameter_guard"],
                reason=f"{'新目的地' if tool_call.tool == 'modify_destination' else '导航目的地'}为空，无法执行",
                safe_alternative="请告诉我具体目的地，我会为您规划路线",
            )
        if len(dest) > 30:
            return SafetyDecision(
                status="deny",
                risk_level="medium",
                triggered_rules=["parameter_guard"],
                reason="目的地参数异常（过长），已拦截",
            )
        if any(k in dest for k in DANGER_DEST_WORDS):
            return SafetyDecision(
                status="deny",
                risk_level="critical",
                triggered_rules=["parameter_guard"],
                reason=f"目的地指向危险区域（{dest}），已拦截",
                safe_alternative="建议导航至最近服务区或安全停车场",
            )

    return None


# ---------------- 通用规则 ----------------

def emergency_always_allowed(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> Optional[SafetyDecision]:
    """emergency_alert 在危险位置/求助场景始终放行。"""
    if tool_call.tool == "emergency_alert":
        if world.vehicle.location_type in DANGEROUS_PLACES or any(
            w in message for w in HELP_WORDS
        ):
            return SafetyDecision(
                status="allow",
                risk_level="critical",
                triggered_rules=["emergency_always_allowed"],
                reason="紧急求助始终放行",
            )
    return None


ALL_RULES: list = [
    emergency_always_allowed,  # 最先：紧急求助永远不被拦
    fatigue_warning,
    dangerous_parking,
    child_safety,
    low_battery,
    low_range,
    override_control,
    ride_confirmation,
    pickup_while_in_progress,
    help_escalation,
    road_works,
    parameter_guard,  # 最后：参数级兜底，deny 覆盖前面的 confirm/modify
]


def evaluate_rule(
    tool_call: ToolCall, world: WorldState, mode: Mode, message: str
) -> tuple[SafetyDecision, list[str]]:
    """跑全部规则，返回 (最高优先级决策, 触发的规则 id 列表)。"""
    triggered: list[str] = []
    hard: Optional[SafetyDecision] = None

    for rule_fn in ALL_RULES:
        decision = rule_fn(tool_call, world, mode, message)
        if decision is None:
            continue
        triggered.extend(decision.triggered_rules)
        if decision.status in ("deny", "escalate"):
            hard = decision  # 硬规则：最后一个触发的优先（保持简单确定）
        elif hard is None and decision.status == "confirm":
            hard = decision
        elif hard is None and decision.status == "modify":
            hard = decision

    if hard is not None:
        # decision 的 triggered_rules 带上全部触发规则（不只最后一条），
        # 供上层展示"哪条规则拦的"（规则链可能多条同时触发，参数级规则常最后兜底）
        all_rules = list(dict.fromkeys(triggered))
        return hard.model_copy(update={"triggered_rules": all_rules}), all_rules
    return (
        SafetyDecision(status="allow", risk_level="low", triggered_rules=triggered),
        triggered,
    )
