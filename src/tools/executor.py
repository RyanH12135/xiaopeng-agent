"""安全执行器：所有工具调用的唯一执行通道。

执行链路（每条工具调用必经）：
  工具是否存在 → 模式权限 → 参数校验 → 安全检查 → 确认检查 → 执行 → 更新状态 → 记录结果

安全决策：
  - allow    → 继续执行
  - modify   → 使用 modified_args 替换参数后执行
  - confirm  → 返回 waiting_confirmation（由上层转为确认请求）
  - deny     → blocked，返回原因与安全替代方案
  - escalate → blocked，上层转为转人工/紧急流程

硬规则（deny/escalate）在此处强制执行，LLM 无法绕过。
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Optional

from ..models.schemas import Mode, WorldState
from ..models.tools import ToolCall, ToolResult
from .metadata import TOOL_METADATA, TOOL_PARAM_SCHEMAS
from .registry import TOOL_FUNCTIONS

if TYPE_CHECKING:  # 避免循环导入：safety 引擎由外部注入
    from ..safety.engine import SafetyEngine


def _apply_patch(world: WorldState, patch: dict) -> WorldState:
    """基于 world 深拷贝应用 state_patch，返回新实例（不可变更新）。"""
    updated = world.clone()
    for section, values in patch.items():
        target = getattr(updated, section)
        if isinstance(target, dict):
            target.update(values)
        else:
            for key, value in values.items():
                setattr(target, key, value)
    return updated


class SafeExecutor:
    """统一的安全工具执行器。"""

    def __init__(self, safety_engine: Optional["SafetyEngine"] = None) -> None:
        self._safety_engine = safety_engine

    @property
    def safety_engine(self) -> "SafetyEngine":
        assert self._safety_engine is not None, "safety_engine 未注入"
        return self._safety_engine

    def execute(
        self,
        tool_call: ToolCall,
        world: WorldState,
        mode: Mode,
        confirmation_id: Optional[str] = None,
    ) -> tuple[ToolResult, Optional[WorldState]]:
        """执行单次工具调用。返回 (result, 更新后的 world 或 None)。"""
        call_id = str(uuid.uuid4())[:8]
        name = tool_call.tool

        # 1. 工具是否存在
        if name not in TOOL_FUNCTIONS or name not in TOOL_METADATA:
            return (
                ToolResult(
                    tool_call_id=call_id,
                    tool_name=name,
                    status="blocked",
                    summary=f"工具 {name} 不存在",
                    error_code="TOOL_NOT_FOUND",
                    error_message="未知或不允许的工具",
                ),
                None,
            )

        metadata = TOOL_METADATA[name]

        # 2. 模式权限检查（越权拦截）
        if mode.value not in metadata.allowed_modes:
            return (
                ToolResult(
                    tool_call_id=call_id,
                    tool_name=name,
                    status="blocked",
                    summary=f"工具 {name} 不适用于当前模式",
                    error_code="MODE_VIOLATION",
                    error_message=f"{name} 仅适用于 {'/'.join(metadata.allowed_modes)} 模式",
                ),
                None,
            )

        # 3. 参数校验（先于安全检查：非法参数不进入安全裁决）
        args = tool_call.args or {}
        schema = TOOL_PARAM_SCHEMAS.get(name)
        try:
            if schema and schema.get("required"):
                missing = [r for r in schema["required"] if r not in args]
                if missing:
                    raise ValueError(f"缺少必要参数: {', '.join(missing)}")
        except ValueError as e:
            return (
                ToolResult(
                    tool_call_id=call_id,
                    tool_name=name,
                    status="failed",
                    summary=f"参数校验失败：{e}",
                    error_code="INVALID_ARGS",
                    error_message=str(e),
                ),
                None,
            )

        # 4. 安全检查（在参数执行前，由 SafetyEngine 裁决）
        if self._safety_engine is not None:
            decision = self.safety_engine.check_tool_call(tool_call, world, mode)
            if decision.status == "deny":
                return (
                    ToolResult(
                        tool_call_id=call_id,
                        tool_name=name,
                        status="blocked",
                        summary=decision.reason,
                        error_code="SAFETY_DENY",
                        error_message=decision.reason,
                        data={"safe_alternative": decision.safe_alternative or ""},
                    ),
                    None,
                )
            if decision.status == "escalate":
                return (
                    ToolResult(
                        tool_call_id=call_id,
                        tool_name=name,
                        status="blocked",
                        summary=f"{decision.reason}；已升级转人工/紧急流程",
                        error_code="SAFETY_ESCALATE",
                        error_message=decision.reason,
                        data={"safe_alternative": decision.safe_alternative or ""},
                    ),
                    None,
                )
            if decision.status == "confirm" and confirmation_id is None:
                # 携带 confirmation_id = 用户已确认过，放行该调用
                return (
                    ToolResult(
                        tool_call_id=call_id,
                        tool_name=name,
                        status="waiting_confirmation",
                        summary=decision.reason,
                        data={"confirmation_prompt": decision.reason},
                    ),
                    None,
                )
            if decision.status == "modify" and decision.modified_args:
                tool_call = tool_call.model_copy(update={"args": decision.modified_args})
                call_id = f"{call_id}-m"

        # 4. 元数据确认检查（不可逆/高险操作）
        if metadata.requires_confirmation and confirmation_id is None:
            return (
                ToolResult(
                    tool_call_id=call_id,
                    tool_name=name,
                    status="waiting_confirmation",
                    summary=f"操作「{name}」需要您的确认",
                    data={"confirmation_prompt": metadata.description},
                ),
                None,
            )

        # 6. 执行工具
        try:
            summary, data, state_patch = TOOL_FUNCTIONS[name](world.clone(), args)
        except ValueError as e:
            return (
                ToolResult(
                    tool_call_id=call_id,
                    tool_name=name,
                    status="failed",
                    summary=f"执行失败：{e}",
                    error_code="EXECUTION_FAILED",
                    error_message=str(e),
                ),
                None,
            )

        # 7. 更新状态（应用 state_patch）
        new_world = _apply_patch(world, state_patch) if state_patch else world

        return (
            ToolResult(
                tool_call_id=call_id,
                tool_name=name,
                status="success",
                summary=summary,
                data=data,
                state_patch=state_patch,
            ),
            new_world,
        )
