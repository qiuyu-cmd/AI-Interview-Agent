"""运行配置：路径、环境变量与模型/语音服务凭据。"""

import os
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
# 模型与语音运行时目录；可用环境变量覆盖。
RUNTIME = Path(os.getenv("INTERVIEW_RUNTIME", r"E:\AI-Interview-Agent-runtime"))
LOCAL = ROOT / ".runtime"
LOCAL.mkdir(exist_ok=True)

config = dotenv_values(ROOT / ".env", interpolate=False)

# 语音服务为本地固定配置。
LK_URL = "ws://127.0.0.1:7880"
LK_KEY = "interview"


def get(name, default=""):
    """环境变量优先，其次 .env，最后默认值。"""
    return os.environ.get(name) or config.get(name) or default


BASE = get("AGENT_SECURITY_DEMO_LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")
MODEL = get("AGENT_SECURITY_DEMO_LLM_MODEL", "deepseek-flash")
KEY = get("AGENT_SECURITY_DEMO_LLM_API_KEY").strip()

# LiveKit 密钥只在本地生成与读取，不入库。
secret_file = LOCAL / "livekit.secret"
LK_SECRET = (
    secret_file.read_text(encoding="ascii").strip() if secret_file.exists() else ""
)
