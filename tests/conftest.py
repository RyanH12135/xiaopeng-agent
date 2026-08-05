"""测试公共配置：默认强制规则规划器，LLM 路径用 mock 确定性覆盖。

背景：本地 .env 配置了真实 DEEPSEEK_API_KEY，若测试直接跑 LLM 路径，
结果依赖模型输出且慢（42 用例曾因网络调用耗时 53s）。测试套件必须确定、快速、无成本。

策略：
- autouse fixture 默认把 llm_configured 置 False → 全部用例走规则规划器（确定性）
- mock_llm fixture 以 canned JSON 模拟 llm_json → 覆盖 LLM 增强路径（场景覆盖/安全门/兜底）
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _force_rules_planner(monkeypatch):
    """默认关闭 LLM：规则规划器行为完全确定。"""
    monkeypatch.setattr("src.agent.nodes.llm_configured", lambda: False)


@pytest.fixture
def mock_llm(monkeypatch):
    """启用 LLM 路径：按 task 分发 canned 响应，无网络调用。

    用法：
        mock_llm(
            intent={"scene_type": "long_range_charging", "user_intent": "...", ...},
            plan={"tool_calls": [...], "reply": "..."},
        )
    返回 calls 字典可断言调用次数/task 序列/payload 内容（如 history）。
    """
    def _configure(*, intent=None, plan=None) -> dict:
        responses = {"intent_analysis": intent, "plan": plan}
        calls = {"n": 0, "tasks": [], "payloads": []}

        async def fake_llm_json(system, payload, *, temperature=None):
            task = str(payload.get("task", ""))
            calls["tasks"].append(task)
            calls["n"] += 1
            calls["payloads"].append(payload)
            return responses.get(task)

        monkeypatch.setattr("src.agent.nodes.llm_configured", lambda: True)
        monkeypatch.setattr("src.agent.nodes.llm_json", fake_llm_json)
        return calls

    return _configure
