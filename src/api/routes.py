"""REST API 路由。"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..agent.routes import run_agent_stream, run_confirmation
from ..agent.scenarios import all_scenarios, get_scenario
from ..core.config import settings
from ..models.schemas import Mode
from ..models.state import AgentResponse
from .sessions import STORE, classify_confirmation
from .websocket import MANAGER, make_event

router = APIRouter(prefix="/api")

# 节点 → WebSocket 阶段事件映射（不含思维链，只推送可解释摘要）
_NODE_EVENT_MAP = {
    "context_loader": "input_checked",
    "intent_analyzer": "intent_detected",
    "plan_generator": "plan_created",
    "safety_gate": "safety_checked",
    "tool_executor": "tool_completed",
    "result_validator": "validated",
    "response_generator": "response_completed",
}


def _log_file() -> Path:
    """全流程日志文件（JSONL，按天分文件）。"""
    d = settings.log_dir
    d.mkdir(parents=True, exist_ok=True)
    return d / f"runs_{datetime.now():%Y-%m-%d}.jsonl"


def _append_run_log(record: dict) -> None:
    """追加一条全流程运行日志；日志失败不影响服务。"""
    try:
        with open(_log_file(), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


def _world_delta(before: dict, after: dict) -> dict:
    """递归对比 world_before/after，返回变化路径 → 新值（回放状态变化）。"""
    delta: dict = {}

    def walk(a, b, path: str = "") -> None:
        if isinstance(a, dict) and isinstance(b, dict):
            for k in set(a) | set(b):
                walk(a.get(k), b.get(k), f"{path}.{k}" if path else k)
        elif a != b:
            delta[path or "<root>"] = b

    walk(before or {}, after or {})
    return delta


def _run_log_base(session_id: str, session, message: str) -> dict:
    """构造日志公共字段。"""
    return {
        "ts": datetime.now().isoformat(),
        "session_id": session_id,
        "mode": session.mode.value,
        "scenario": session.active_scenario,
        "user_message": message,
    }


def _extract_preferences(response: AgentResponse, prefs: dict) -> dict:
    """R-4 用户偏好记忆：成功执行的确定性反馈写入会话偏好（最近反馈优先覆盖）。

    仅记忆用户明确设定的合理值：空调 22~26°C、成功修改的目的地。
    """
    for t in response.tool_results:
        if t.status != "success" or not isinstance(t.data, dict):
            continue
        if t.tool_name == "set_ac":
            tc = t.data.get("temp_c")
            if isinstance(tc, (int, float)) and 22 <= tc <= 26:
                prefs["ac_temp"] = tc
        elif t.tool_name == "modify_destination":
            nd = str(t.data.get("new_destination", "")).strip()
            if nd:
                prefs["last_dest"] = nd
    return prefs


def _stage_summary(node: str, updates: dict) -> dict:
    """把节点状态子集转成可解释摘要（不包含模型思考过程）。"""
    if node == "context_loader":
        reason = updates.get("_input_blocked")
        return {"blocked": bool(reason), "reason": reason or ""}
    if node == "intent_analyzer":
        intent = updates.get("intent", {}) or {}
        return {
            "scene": intent.get("scene", "general"),
            "risk_level": intent.get("risk_level", "low"),
            "intent": intent.get("user_intent", ""),
        }
    if node == "plan_generator":
        calls = updates.get("tool_calls", [])
        return {"plan_steps": len(calls), "tools": [t.tool for t in calls]}
    if node == "safety_gate":
        blocked = [
            r.tool_name for r in updates.get("tool_results", []) if r.status == "blocked"
        ]
        return {
            "gate_decision": updates.get("_gate_decision", "allow"),
            "alerts": len(updates.get("safety_alerts", [])),
            "blocked": blocked,
        }
    if node == "tool_executor":
        done = [
            {"tool": r.tool_name, "status": r.status}
            for r in updates.get("tool_results", [])
            if r.status in ("success", "failed", "blocked", "waiting_confirmation")
        ]
        return {"tools": done}
    if node == "result_validator":
        return {"errors": len(updates.get("errors", []))}
    if node == "response_generator":
        resp = updates.get("final_response")
        if resp is None:
            return {}
        return {
            "reply": resp.user_reply,
            "scene": resp.scene,
            "planner": resp.planner,
            "requires_confirmation": resp.requires_confirmation,
        }
    return {}


class CreateSessionRequest(BaseModel):
    mode: Mode = Mode.DRIVER


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    confirmation_id: Optional[str] = None


class ModeRequest(BaseModel):
    mode: Mode


# ---------------- 会话 ----------------

@router.post("/sessions")
def create_session(req: CreateSessionRequest):
    session = STORE.create(req.mode)
    return {"session_id": session.session_id, "mode": session.mode.value}


@router.get("/sessions/{session_id}/state")
def get_state(session_id: str):
    session = STORE.get(session_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    return {
        "session_id": session.session_id,
        "mode": session.mode.value,
        "world": session.world.model_dump(mode="json"),
        "pending_confirmation": session.pending_confirmation.model_dump(mode="json")
        if session.pending_confirmation
        else None,
        "active_scenario": session.active_scenario,
    }


@router.post("/sessions/{session_id}/reset")
def reset_session(session_id: str):
    session = STORE.get(session_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    session.reset()
    return {"status": "ok", "session_id": session_id}


@router.post("/sessions/{session_id}/mode")
def set_mode(session_id: str, req: ModeRequest):
    session = STORE.get(session_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    session.mode = req.mode
    session.world.mode = req.mode
    session.pending_confirmation = None
    return {"status": "ok", "mode": req.mode.value}


# ---------------- 场景 ----------------

@router.get("/scenarios")
def list_scenarios():
    return [
        {
            "id": s.id,
            "title": s.title,
            "mode": s.mode.value,
            "description": s.description,
            "sample_utterance": s.sample_utterance,
        }
        for s in all_scenarios()
    ]


@router.post("/sessions/{session_id}/scenarios/{scenario_id}")
def activate_scenario(session_id: str, scenario_id: str):
    session = STORE.get(session_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    card = get_scenario(scenario_id)
    if card is None:
        raise HTTPException(404, f"Scenario {scenario_id} not found")
    session.mode = card.mode
    session.world = card.world.clone()
    session.pending_confirmation = None
    session.active_scenario = scenario_id
    return {
        "status": "ok",
        "scenario": {
            "id": card.id,
            "title": card.title,
            "mode": card.mode.value,
            "sample_utterance": card.sample_utterance,
        },
        "world": card.world.model_dump(mode="json"),
    }


# ---------------- 对话 ----------------

@router.post("/sessions/{session_id}/chat", response_model=AgentResponse)
async def chat(session_id: str, req: ChatRequest):
    session = STORE.get(session_id)
    if session is None:
        raise HTTPException(404, "Session not found")

    session.history.append({"role": "user", "content": req.message})
    await MANAGER.emit(
        session_id, make_event("agent_started", session_id, {"message": req.message})
    )

    # 确认流程：存在待确认操作且用户回复为确认/取消
    if session.pending_confirmation is not None:
        # 确认请求过期（5 分钟）→ 丢弃，需重新发起操作
        if (
            session.pending_confirmation.expires_at is not None
            and datetime.now() > session.pending_confirmation.expires_at
        ):
            session.pending_confirmation = None
            if classify_confirmation(req.message) is not None:
                response = AgentResponse(
                    user_reply="您之前的操作确认已过期，请重新发起该操作，我会再次为您确认。",
                    mode=session.mode.value,
                    scene="general",
                    planner="rules",
                    world_before=session.world.model_dump(mode="json"),
                    world_after=session.world.model_dump(mode="json"),
                )
                session.history.append({"role": "assistant", "content": response.user_reply})
                await MANAGER.emit(
                    session_id,
                    make_event("response_completed", session_id, {"reply": response.user_reply}),
                )
                _append_run_log(
                    {**_run_log_base(session_id, session, req.message), "kind": "confirmation_expired"}
                )
                return response
            # 用户发了新内容 → 当作普通对话继续
        verdict = classify_confirmation(req.message)
        if verdict is not None:
            response = await run_confirmation(
                req.message,
                session.mode,
                session.world,
                session.pending_confirmation,
                confirmed=verdict,
                session_id=session_id,
            )
            session.pending_confirmation = None
            session.world = _restore_world(session.mode, response)
            _extract_preferences(response, session.preferences)  # 确认流同样记忆偏好
            session.history.append({"role": "assistant", "content": response.user_reply})
            await MANAGER.emit(
                session_id, make_event("response_completed", session_id, {"reply": response.user_reply})
            )
            _append_run_log(
                {
                    **_run_log_base(session_id, session, req.message),
                    "kind": "confirmation",
                    "confirmed": verdict,
                    "reply": response.user_reply,
                    "tools": [t.model_dump(mode="json") for t in response.tool_results],
                    "world_delta": _world_delta(response.world_before, response.world_after),
                }
            )
            return response

    # 普通对话（携带多轮历史，支持连续追问；流式推送阶段事件）
    run_log: dict = {
        **_run_log_base(session_id, session, req.message),
        "kind": "chat",
        "stages": [],
    }
    last_node_at = time.monotonic()

    async def _on_node(node: str, updates: dict) -> None:
        nonlocal last_node_at
        now = time.monotonic()
        event = _NODE_EVENT_MAP.get(node)
        if event is None:
            return
        summary = _stage_summary(node, updates)
        summary["duration_ms"] = int((now - last_node_at) * 1000)  # 节点耗时（演示观感）
        last_node_at = now
        run_log["stages"].append({"node": node, "event": event, "summary": summary})
        await MANAGER.emit(session_id, make_event(event, session_id, summary))
        # R-5 安全拦截独立事件：deny/escalate 时前端高亮是哪些规则拦截的
        if (
            node == "safety_gate"
            and summary.get("gate_decision") in ("deny", "escalate")
            and summary.get("blocked")
        ):
            await MANAGER.emit(
                session_id,
                make_event(
                    "safety_blocked",
                    session_id,
                    {"decision": summary["gate_decision"], "blocked": summary["blocked"]},
                ),
            )

    response = await run_agent_stream(
        req.message,
        session.mode,
        session.world,
        session_id=session_id,
        history=session.history,
        on_node=_on_node,
        preferences=session.preferences,
    )

    # 更新会话状态
    session.world = _restore_world(session.mode, response)
    session.pending_confirmation = response.confirmation
    _extract_preferences(response, session.preferences)  # R-4 偏好记忆
    session.history.append({"role": "assistant", "content": response.user_reply})

    # 防打扰（产品级做法：首次强提醒后 15 分钟内，任何疲劳提醒都降级为温和提示）
    if response.scene == "fatigue_driving":
        now = datetime.now()
        last = session.last_fatigue_critical_at
        in_window = last is not None and now < last + timedelta(minutes=15)
        has_critical = any(
            a.rule_id == "fatigue_warning" and a.level == "critical" for a in response.safety_alerts
        )
        if in_window and any(a.rule_id == "fatigue_warning" for a in response.safety_alerts):
            for a in response.safety_alerts:
                if a.rule_id == "fatigue_warning":
                    a.level = "warning"
            response.user_reply += "（已提醒过，请尽快休息）"
            session.history[-1] = {"role": "assistant", "content": response.user_reply}
            run_log["fatigue_anti_spam"] = True
        elif has_critical:
            session.last_fatigue_critical_at = now

    # 全流程运行日志落盘（状态机节点流/工具结果/安全裁决/世界变化/规划器来源）
    run_log.update(
        {
            "planner": response.planner,
            "model": response.model,
            "scene": response.scene,
            "rounds": response.rounds,
            "reply": response.user_reply,
            "tools": [t.model_dump(mode="json") for t in response.tool_results],
            "safety": {
                "alerts": [a.model_dump(mode="json") for a in response.safety_alerts],
                "prohibited": [p.model_dump(mode="json") for p in response.prohibited_actions],
            },
            "world_delta": _world_delta(response.world_before, response.world_after),
            "requires_confirmation": response.requires_confirmation,
            "preferences": dict(session.preferences),
        }
    )
    _append_run_log(run_log)
    return response


def _restore_world(mode: Mode, response: AgentResponse):
    """从响应回填会话 world（世界状态由工具执行结果更新）。"""
    from ..models.schemas import WorldState

    return WorldState.model_validate(response.world_after)


# ---------------- 健康检查 ----------------

@router.get("/health")
def health():
    return {
        "status": "healthy",
        "llm_configured": settings.llm_configured,
        "model": settings.deepseek_model if settings.llm_configured else "rules-fallback",
        "sessions": STORE.count(),
    }
