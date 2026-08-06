"""全局配置：从环境变量读取，无 Key 时自动降级规则规划器。"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")


class Settings:
    """运行时配置。"""

    def __init__(self) -> None:
        self.deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "").strip()
        self.deepseek_base_url: str = os.getenv(
            "DEEPSEEK_BASE_URL", "https://api.deepseek.com"
        ).rstrip("/")
        self.deepseek_model: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
        self.llm_timeout_sec: float = float(os.getenv("LLM_TIMEOUT_SEC", "45"))
        self.llm_temperature: float = float(os.getenv("LLM_TEMPERATURE", "0.2"))
        self.max_agent_rounds: int = int(os.getenv("MAX_AGENT_ROUNDS", "3"))
        self.max_revisions: int = int(os.getenv("MAX_REVISIONS", "2"))
        self.fatigue_threshold_min: int = int(os.getenv("FATIGUE_THRESHOLD_MIN", "120"))
        self.log_dir: Path = Path(os.getenv("LOG_DIR", str(ROOT_DIR / "logs")))  # 全流程运行日志
        self.host: str = os.getenv("HOST", "0.0.0.0")
        self.port: int = int(os.getenv("PORT", "8000"))

    @property
    def llm_configured(self) -> bool:
        """是否有可用的 LLM Key。"""
        return bool(self.deepseek_api_key)


settings = Settings()
