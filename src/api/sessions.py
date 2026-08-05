"""内存 Session 存储：session 隔离，比赛演示版不引入数据库。"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from ..models.schemas import Mode, WorldState
from ..safety.models import ConfirmationRequest

CONFIRM_WORDS = ("确认", "同意", "好的", "可以", "确定", "是的", "行")
CANCEL_WORDS = ("取消", "不要", "不了", "算了", "不用", "放弃")


class SessionState:
    """单会话状态。"""

    def __init__(self, mode: Mode) -> None:
        self.session_id: str = f"session-{uuid.uuid4().hex[:10]}"
        self.mode: Mode = mode
        self.world: WorldState = WorldState(mode=mode)
        self.pending_confirmation: Optional[ConfirmationRequest] = None
        self.history: list[dict] = []
        self.active_scenario: Optional[str] = None
        self.created_at: datetime = datetime.now()
        self.last_fatigue_critical_at: Optional[datetime] = None  # 防打扰：15 分钟内不重复强提醒
        # R-4 用户偏好记忆：成功执行的确定性反馈（最近优先覆盖），LLM payload 注入
        self.preferences: dict = {"ac_temp": None, "last_dest": None}

    def reset(self) -> None:
        self.world = WorldState(mode=self.mode)
        self.pending_confirmation = None
        self.history = []
        self.active_scenario = None
        self.last_fatigue_critical_at = None
        # 偏好是用户画像，重置会话不重置


class SessionStore:
    """内存会话仓库。"""

    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}

    def create(self, mode: Mode) -> SessionState:
        session = SessionState(mode)
        self._sessions[session.session_id] = session
        return session

    def get(self, session_id: str) -> Optional[SessionState]:
        return self._sessions.get(session_id)

    def get_or_create(self, session_id: str, mode: Mode = Mode.DRIVER) -> SessionState:
        session = self._sessions.get(session_id)
        if session is None:
            session = SessionState(mode)
            self._sessions[session.session_id] = session
        return session

    def delete(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None

    def count(self) -> int:
        return len(self._sessions)


STORE = SessionStore()


def classify_confirmation(message: str) -> Optional[bool]:
    """判定用户消息是否为确认/取消回复（无确认上下文时返回 None）。"""
    msg = message.strip()
    if any(w in msg for w in CANCEL_WORDS):
        return False
    if any(w in msg for w in CONFIRM_WORDS):
        return True
    return None
