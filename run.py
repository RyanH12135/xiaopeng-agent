"""启动入口：python run.py"""
import uvicorn

from src.core.config import settings

if __name__ == "__main__":
    print(
        f"小鹏 AI 出行服务管家 | LLM: "
        f"{settings.deepseek_model if settings.llm_configured else '未配置（自动降级规则规划器）'}"
    )
    print(f"打开 http://127.0.0.1:{settings.port} 体验")
    uvicorn.run("src.api.server:app", host=settings.host, port=settings.port, reload=True)
