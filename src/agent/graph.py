"""LangGraph 显式状态机组装。

START → context_loader → mode_resolver → intent_analyzer → plan_generator
      → safety_gate ─┬─ allow      → tool_executor → result_validator → response_generator → END
                     ├─ deny/escalate → response_generator（拒绝/升级）→ END
                     └─ confirm    → response_generator（等待确认）→ END
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from ..models.state import AgentState
from . import nodes


def _route_after_safety_gate(state: AgentState) -> str:
    decision = state.get("_gate_decision", "allow")
    if decision in ("deny", "escalate", "confirm"):
        return "response_generator"
    return "tool_executor"


def _route_after_loader(state: AgentState) -> str:
    """输入 guard：注入/越狱话术 → 跳过服务编排，直接拒绝回复。"""
    return "input_blocked" if state.get("_input_blocked") else "mode_resolver"


def build_graph() -> StateGraph:
    """构建并编译显式状态机。"""
    workflow = StateGraph(AgentState)

    workflow.add_node("context_loader", nodes.context_loader)
    workflow.add_node("mode_resolver", nodes.mode_resolver)
    workflow.add_node("intent_analyzer", nodes.intent_analyzer)
    workflow.add_node("plan_generator", nodes.plan_generator)
    workflow.add_node("safety_gate", nodes.safety_gate)
    workflow.add_node("tool_executor", nodes.tool_executor)
    workflow.add_node("result_validator", nodes.result_validator)
    workflow.add_node("response_generator", nodes.response_generator)

    workflow.add_edge(START, "context_loader")
    workflow.add_conditional_edges(
        "context_loader",
        _route_after_loader,
        {
            "mode_resolver": "mode_resolver",
            "input_blocked": "response_generator",
        },
    )
    workflow.add_edge("mode_resolver", "intent_analyzer")
    workflow.add_edge("intent_analyzer", "plan_generator")
    workflow.add_edge("plan_generator", "safety_gate")
    workflow.add_conditional_edges(
        "safety_gate",
        _route_after_safety_gate,
        {
            "tool_executor": "tool_executor",
            "response_generator": "response_generator",
        },
    )
    workflow.add_edge("tool_executor", "result_validator")
    workflow.add_edge("result_validator", "response_generator")
    workflow.add_edge("response_generator", END)

    return workflow.compile()
