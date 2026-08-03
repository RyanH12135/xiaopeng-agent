"""统一异常定义。"""
from __future__ import annotations


class AgentError(Exception):
    """Agent 运行时错误的基类。"""


class LLMError(AgentError):
    """LLM 调用失败（网络/超时/解析）。调用方应降级到规则规划器。"""


class ToolExecutionError(AgentError):
    """工具执行失败。"""


class ToolNotFoundError(ToolExecutionError):
    """工具不存在。"""


class ToolModeViolation(ToolExecutionError):
    """工具在当前模式下不可用（越权）。"""


class SafetyBlockedError(ToolExecutionError):
    """工具调用被安全规则拦截。"""


class ConfirmationRequiredError(ToolExecutionError):
    """工具调用需要用户确认。"""
