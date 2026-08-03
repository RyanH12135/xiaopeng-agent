"""工具层模型：元数据、调用、结果。"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

ToolCategory = Literal["vehicle", "navigation", "robotaxi", "safety", "common"]
OperationType = Literal["read", "write", "irreversible", "emergency"]


class ToolMetadata(BaseModel):
    """工具元数据，安全引擎执行前读取。"""

    name: str
    category: ToolCategory
    allowed_modes: list[Literal["driver", "robotaxi"]]
    operation_type: OperationType
    risk_level: Literal["low", "medium", "high", "critical"]
    requires_confirmation: bool = False
    reversible: bool = True
    description: str = ""


class ToolCall(BaseModel):
    """一次工具调用（计划阶段）。"""

    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""
    status: Literal["planned", "executed", "blocked", "waiting_confirmation"] = "planned"


class ToolResult(BaseModel):
    """工具统一返回结构。"""

    tool_call_id: str
    tool_name: str
    status: Literal["success", "failed", "blocked", "waiting_confirmation"]
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    state_patch: dict[str, Any] = Field(default_factory=dict)
    error_code: Optional[str] = None
    error_message: Optional[str] = None


class ToolSpec(BaseModel):
    """注册到 LLM 的工具描述（OpenAI function schema）。"""

    name: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)
