"""LLM 输出结构校验：坏结构 → 规则规划器兜底（演示永不失败）。

llm_json 只保证"能解析出 JSON"；此处校验语义结构。任何字段非法/缺失
（tool_calls 不是数组、scene_type 不是字符串等）→ ValidationError → 视为 None。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class LLMIntent(BaseModel):
    """intent_analysis 任务的输出结构。"""

    scene_type: str
    user_intent: str = ""
    risk_level: str = "low"
    confidence: float = 0.6
    info_gaps: list[str] = Field(default_factory=list)


class LLMPlanCall(BaseModel):
    """计划中的单次工具调用。"""

    tool: str
    args: dict = Field(default_factory=dict)
    reason: str = ""


class LLMPlan(BaseModel):
    """plan 任务的输出结构（tool_calls 必须为数组）。"""

    tool_calls: list[LLMPlanCall] = Field(default_factory=list)
    reply: str = ""
    scene_type: str = ""
