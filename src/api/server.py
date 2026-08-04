"""FastAPI 应用组装。"""
from __future__ import annotations

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from ..core.config import ROOT_DIR, settings
from .routes import router
from .websocket import MANAGER

app = FastAPI(title="小鹏 AI 出行服务管家", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注意：WebSocket 路由必须在 mount("/") 之前注册，
# 否则 /ws/* 会被 StaticFiles 前缀匹配吞掉（assert scope["type"] == "http" 崩溃）。
@app.websocket("/ws/{session_id}")
async def websocket_endpoint(ws: WebSocket, session_id: str):
    await MANAGER.connect(session_id, ws)
    try:
        while True:
            await ws.receive_text()  # 心跳/占位，事件由服务端主动推送
    except WebSocketDisconnect:
        MANAGER.disconnect(session_id, ws)


app.include_router(router)

# 前端静态资源（生产模式由 Nginx 托管，此处便于本地一体化启动）
_frontend = ROOT_DIR / "frontend"
if _frontend.exists():
    app.mount(
        "/",
        StaticFiles(directory=str(_frontend), html=True),
        name="frontend",
    )
