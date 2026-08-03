"""WebSocket 事件推送：只发送可解释摘要（执行阶段/服务计划/安全决策/工具结果），
不发送模型思维链。"""
from __future__ import annotations

from typing import Optional

from fastapi import WebSocket, WebSocketDisconnect

from ..models.schemas import AgentEvent


class ConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[str, list[WebSocket]] = {}

    async def connect(self, session_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.setdefault(session_id, []).append(ws)

    def disconnect(self, session_id: str, ws: WebSocket) -> None:
        conns = self._connections.get(session_id, [])
        if ws in conns:
            conns.remove(ws)

    async def emit(self, session_id: str, event: AgentEvent) -> None:
        conns = self._connections.get(session_id, [])
        payload = event.model_dump(mode="json")
        for ws in list(conns):
            try:
                await ws.send_json(payload)
            except Exception:
                self.disconnect(session_id, ws)


MANAGER = ConnectionManager()


def make_event(event: str, session_id: str, data: dict) -> AgentEvent:
    return AgentEvent(event=event, session_id=session_id, data=data)
