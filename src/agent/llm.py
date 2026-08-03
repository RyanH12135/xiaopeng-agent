"""DeepSeek LLM 客户端：OpenAI 兼容接口 + JSON 容错提取。

失败（无 Key/网络/超时/解析失败）一律返回 None，调用方降级到规则规划器。
演示永不因 LLM 故障中断。
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

import httpx

from ..core.config import settings


def llm_configured() -> bool:
    return settings.llm_configured


def configured_model() -> str:
    return settings.deepseek_model


def _extract_json(text: str) -> Optional[dict[str, Any]]:
    """容错提取 JSON：剥 code fence → 直接解析 → 正则抓取第一个 {...}。"""
    text = text.strip()
    text = re.sub(
        r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.MULTILINE
    ).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


async def llm_json(
    system: str,
    user_payload: dict[str, Any],
    *,
    temperature: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """调用 DeepSeek 并返回 JSON dict；任何失败返回 None。"""
    if not llm_configured():
        return None

    temp = temperature if temperature is not None else settings.llm_temperature
    url = f"{settings.deepseek_base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": settings.deepseek_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        "temperature": temp,
        "response_format": {"type": "json_object"},
    }

    try:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_sec) as client:
            resp = await client.post(url, headers=headers, json=body)
            if resp.status_code >= 400:
                # 兼容部分网关不支持 response_format 的情况，重试一次
                body.pop("response_format", None)
                resp = await client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            return _extract_json(content)
    except Exception:
        return None
