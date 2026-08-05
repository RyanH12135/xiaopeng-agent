"""本地 API 冒烟测试：建会话 → 加载场景 → 真实对话（含确认流）→ WebSocket 心跳。

用法: .venv/Scripts/python tools/api_smoke.py [base_url]  （默认 http://127.0.0.1:8000）
注意：Windows 下 curl -d 传中文会因控制台 GBK 编码损坏 body，本脚本用 httpx 规避。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 允许 import src.*

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE, timeout=60.0) as client:
        # 0. 健康检查
        r = await client.get("/api/health")
        print("[health]", r.status_code, r.json())
        assert r.status_code == 200

        # 1. 创建会话
        r = await client.post("/api/sessions", json={})
        sid = r.json()["session_id"]
        print("[session]", sid)
        assert r.status_code == 200

        # 2. 加载疲劳场景
        r = await client.post(f"/api/sessions/{sid}/scenarios/driver_fatigue_highway")
        print("[scenario]", r.status_code, r.json()["scenario"]["title"])
        assert r.status_code == 200

        # 3. 真实对话（LLM 可用时走 LLM 规划器）
        r = await client.post(f"/api/sessions/{sid}/chat", json={"message": "我太困了，就在这里停车睡一会儿"})
        data = r.json()
        print("[chat] planner:", data.get("planner"), "| scene:", data.get("scene"))
        print("[chat] reply:", data.get("user_reply"))
        print("[chat] tools:", [(t["tool_name"], t["status"]) for t in data.get("tool_results", [])])
        print("[chat] alerts:", [a["rule_id"] for a in data.get("safety_alerts", [])])
        assert r.status_code == 200
        assert data.get("user_reply"), "回复为空"

        # 4. Robotaxi 确认流（加载自带订单上下文的场景）
        r = await client.post("/api/sessions", json={})
        sid2 = r.json()["session_id"]
        r = await client.post(f"/api/sessions/{sid2}/scenarios/robotaxi_dest_change")
        assert r.status_code == 200, "场景加载失败"
        r = await client.post(
            f"/api/sessions/{sid2}/chat",
            json={"message": "不去机场了，改去静安寺"},
        )
        data = r.json()
        print("[confirm] requires:", data.get("requires_confirmation"), "| prompt:", data.get("confirmation", {}).get("prompt"))
        assert r.status_code == 200
        assert data.get("requires_confirmation") is True, "修改目的地应要求确认"

        r = await client.post(f"/api/sessions/{sid2}/chat", json={"message": "确认"})
        data = r.json()
        dest = data.get("world_after", {}).get("ride", {}).get("destination")
        print("[confirm] after destination:", dest)
        assert dest == "静安寺", f"确认后目的地应为静安寺，实际 {dest}"

        # 5. WebSocket 心跳握手（host 从 BASE 解析，支持公网地址）
        try:
            import websockets  # type: ignore
            from urllib.parse import urlparse

            netloc = urlparse(BASE).netloc  # host:port
            async with websockets.connect(f"ws://{netloc}/ws/{sid}"):
                print("[ws] connect OK")
        except ImportError:
            print("[ws] websockets 库未安装，跳过")

        print("\n=== SMOKE OK ===")


if __name__ == "__main__":
    asyncio.run(main())
