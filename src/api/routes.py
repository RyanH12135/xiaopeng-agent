"""REST API 路由。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..agent.routes import run_agent, run_confirmation
from ..agent.scenarios import all_scenarios, get_scenario
from ..core.config import settings
from ..models.schemas import Mode
from ..models.state import AgentResponse
from .sessions import STORE, classify_confirmation
from .websocket import MANAGER, make_event

router = APIRouter(prefix="/api")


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
            session.history.append({"role": "assistant", "content": response.user_reply})
            await MANAGER.emit(
                session_id, make_event("response_completed", session_id, {"reply": response.user_reply})
            )
            return response

    # 普通对话
    response = await run_agent(
        req.message, session.mode, session.world, session_id=session_id
    )

    # 更新会话状态
    session.world = _restore_world(session.mode, response)
    session.pending_confirmation = response.confirmation
    session.history.append({"role": "assistant", "content": response.user_reply})

    await MANAGER.emit(
        session_id,
        make_event(
            "response_completed",
            session_id,
            {
                "reply": response.user_reply,
                "scene": response.scene,
                "planner": response.planner,
            },
        ),
    )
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
