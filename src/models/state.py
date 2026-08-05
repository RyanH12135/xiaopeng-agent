"""LangGraph AgentState 定义。"""
from __future__ import annotations

from typing import Annotated, Any, Literal, Optional, TypedDict

from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

from .schemas import IntentResult, ServicePlanStep, VehicleState, WorldState
from .tools import ToolCall, ToolResult
from ..safety.models import (
    AgentError,
    ConfirmationRequest,
    ProhibitedAction,
    SafetyAlert,
    SafetyResult,
)


class AgentResponse(BaseModel):
    """Agent 最终结构化输出。"""

    user_reply: str = ""
    mode: Literal["driver", "robotaxi"] = "driver"
    scene: str = "general"
    intent: str = ""
    info_gaps: list[str] = Field(default_factory=list)
    service_plan: list[ServicePlanStep] = Field(default_factory=list)
    tool_results: list[ToolResult] = Field(default_factory=list)
    safety_alerts: list[SafetyAlert] = Field(default_factory=list)
    prohibited_actions: list[ProhibitedAction] = Field(default_factory=list)
    requires_confirmation: bool = False
    confirmation: Optional[ConfirmationRequest] = None
    world_before: dict[str, Any] = Field(default_factory=dict)
    world_after: dict[str, Any] = Field(default_factory=dict)
    planner: str = "rules"  # rules / llm
    model: str = ""
    rounds: int = 1


class AgentState(TypedDict, total=False):
    """LangGraph 状态机数据流。"""

    # 会话
    session_id: str
    messages: Annotated[list[dict], add_messages]
    user_message: str

    # 运行上下文
    mode: Literal["driver", "robotaxi"]
    world: WorldState

    # 意图和计划
    intent: Optional[IntentResult]
    service_plan: list[ServicePlanStep]
    current_step: int

    # 工具执行
    tool_calls: list[ToolCall]
    tool_results: list[ToolResult]

    # 安全控制
    safety_result: Optional[SafetyResult]
    safety_alerts: list[SafetyAlert]
    prohibited_actions: list[ProhibitedAction]
    pending_confirmation: Optional[ConfirmationRequest]

    # 流程控制
    revision_count: int
    errors: list[AgentError]

    # 内部运行字段（graph 内部传递，非对外契约）
    _scene: str
    _gate_decision: str
    _llm_reply: Optional[str]
    _force_transfer: bool
    _confirmation_id: Optional[str]
    _input_blocked: Optional[str]  # R-3 输入 guard 拦截理由（None=未拦截）
    preferences: dict  # R-4 会话级用户偏好（ac_temp / last_dest），注入 LLM payload
    world_before: dict[str, Any]

    # 最终响应
    final_response: Optional[AgentResponse]
