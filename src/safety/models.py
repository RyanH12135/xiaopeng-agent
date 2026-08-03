"""安全层模型：决策、告警、禁止动作、确认请求。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..models.schemas import RiskLevel
from ..models.tools import ToolCall


class SafetyDecision(BaseModel):
    """安全检查的五级决策结果。"""

    status: Literal["allow", "modify", "confirm", "deny", "escalate"]
    risk_level: RiskLevel = RiskLevel.LOW
    triggered_rules: list[str] = Field(default_factory=list)
    reason: str = ""
    safe_alternative: Optional[str] = None
    modified_args: Optional[dict[str, Any]] = None  # status=modify 时替换后的参数


class SafetyAlert(BaseModel):
    """一条安全告警（面向用户可解释）。"""

    rule_id: str
    level: Literal["warning", "critical"] = "warning"
    message: str = ""


class ProhibitedAction(BaseModel):
    """一个被禁止的动作（工具名 + 参数条件）。"""

    tool_name: str
    parameter_condition: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class ConfirmationRequest(BaseModel):
    """二次确认请求。"""

    confirmation_id: str
    action: str
    prompt: str
    tool_call: ToolCall
    expires_at: Optional[datetime] = None


class SafetyResult(BaseModel):
    """一次安全 Gate 检查的汇总。"""

    decision: SafetyDecision
    alerts: list[SafetyAlert] = Field(default_factory=list)
    prohibited: list[ProhibitedAction] = Field(default_factory=list)


class AgentError(BaseModel):
    """Agent 内部错误记录。"""

    code: str
    message: str
