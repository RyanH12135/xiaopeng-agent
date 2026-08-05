"""Agent 入口：run_agent / run_agent_stream / run_confirmation，供 API 层调用。"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Optional

from ..models.schemas import Mode, WorldState
from ..models.state import AgentResponse
from ..safety.models import ConfirmationRequest
from .graph import build_graph

_graph = None


def _get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


def build_initial_state(
    message: str,
    mode: Mode,
    world: WorldState,
    session_id: str = "session-default",
    confirmation_id: Optional[str] = None,
    pending_confirmation: Optional[ConfirmationRequest] = None,
    history: Optional[list[dict]] = None,
    preferences: Optional[dict] = None,
) -> dict[str, Any]:
    """构造图初始状态。

    history：最近对话轮次（不含当前消息），格式 [{"role": "user"/"assistant", "content": str}]，
    取最近 6 轮；连续追问/指代（"刚才说的充电站"）依赖它。
    preferences：会话级用户偏好（R-4，如空调温度/常用目的地），注入 LLM payload。
    """
    history = (history or [])[-6:]
    return {
        "session_id": session_id,
        "user_message": message,
        "messages": history + [{"role": "user", "content": message}],
        "mode": mode.value,
        "world": world,
        "tool_calls": [],
        "tool_results": [],
        "service_plan": [],
        "current_step": 0,
        "safety_alerts": [],
        "prohibited_actions": [],
        "pending_confirmation": pending_confirmation,
        "revision_count": 0,
        "errors": [],
        "intent": None,
        "safety_result": None,
        "final_response": None,
        "world_before": world.model_dump(mode="json"),
        "_confirmation_id": confirmation_id,
        "_llm_reply": None,
        "_force_transfer": False,
        "_gate_decision": "allow",
        "_scene": "general",
        "_input_blocked": None,
        "preferences": preferences or {},
    }


async def run_agent(
    message: str,
    mode: Mode,
    world: WorldState,
    session_id: str = "session-default",
    history: Optional[list[dict]] = None,
    preferences: Optional[dict] = None,
) -> AgentResponse:
    """跑完整 Agent 流程（单轮，可携带历史上下文）。"""
    state = build_initial_state(message, mode, world, session_id, history=history, preferences=preferences)
    result = await _get_graph().ainvoke(state)
    return result["final_response"]


async def run_agent_stream(
    message: str,
    mode: Mode,
    world: WorldState,
    session_id: str = "session-default",
    history: Optional[list[dict]] = None,
    on_node: Optional[Callable[[str, dict[str, Any]], Awaitable[None]]] = None,
    preferences: Optional[dict] = None,
) -> AgentResponse:
    """流式执行完整 Agent 流程：每完成一个节点回调 on_node(node_name, updates)。

    行为与 run_agent 完全一致，仅多出阶段回调（供 WebSocket 推送可解释进度）。
    """
    state = build_initial_state(message, mode, world, session_id, history=history, preferences=preferences)
    final: Optional[AgentResponse] = None
    async for chunk in _get_graph().astream(state, stream_mode="updates"):
        for node_name, updates in chunk.items():
            if on_node is not None:
                await on_node(node_name, updates)
            if node_name == "response_generator":
                final = updates.get("final_response")
    return final or (
        await run_agent(message, mode, world, session_id, history=history, preferences=preferences)
    )


async def run_confirmation(
    message: str,
    mode: Mode,
    world: WorldState,
    pending: ConfirmationRequest,
    confirmed: bool,
    session_id: str = "session-default",
) -> AgentResponse:
    """处理确认消息：confirmed=True 放行该工具调用，False 放弃。"""
    if not confirmed:
        from ..models.state import AgentResponse as AR

        return AR(
            user_reply="好的，已取消该操作。有需要可以随时告诉我。",
            mode=mode.value,
            scene="general",
            planner="rules",
            world_after=world.model_dump(mode="json"),
            world_before=world.model_dump(mode="json"),
        )
    state = build_initial_state(
        message,
        mode,
        world,
        session_id,
        confirmation_id=pending.confirmation_id,
        pending_confirmation=pending,
    )
    # 直接执行待确认的工具调用（绕过 plan/safety 再次 confirm，但仍过 deny 检查）
    from ..models.tools import ToolCall
    from .nodes import _ENGINE, _EXECUTOR

    new_world = world
    tool_result = None
    tool_call = pending.tool_call
    # 仍先过安全门（deny 仍拦截，仅放行 confirm）
    decision = _ENGINE.check_tool_call(tool_call, new_world, mode, message)
    if decision.status == "deny":
        from ..models.tools import ToolResult

        tool_result = ToolResult(
            tool_call_id="confirm-deny",
            tool_name=tool_call.tool,
            status="blocked",
            summary=decision.reason,
            error_code="SAFETY_DENY",
            error_message=decision.reason,
        )
        reply = f"该操作被安全规则拦截：{decision.reason}"
    else:
        result, updated = _EXECUTOR.execute(tool_call, new_world, mode, pending.confirmation_id)
        tool_result = result
        if updated is not None:
            new_world = updated
        reply = result.summary if result.status == "success" else result.summary

    return AgentResponse(
        user_reply=reply,
        mode=mode.value,
        scene=state["_scene"],
        intent="确认执行：{}".format(tool_call.tool),
        tool_results=[tool_result] if tool_result else [],
        planner="rules",
        world_before=world.model_dump(mode="json"),
        world_after=new_world.model_dump(mode="json"),
    )
