import os
from pathlib import Path
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path(os.getenv("INTERVIEW_RUNTIME", r"E:\AI-Interview-Agent-runtime"))
LOCAL = ROOT / ".runtime"
LOCAL.mkdir(exist_ok=True)
config = dotenv_values(ROOT / ".env", interpolate=False)


def get(name, default=""):
    return os.environ.get(name) or config.get(name) or default


BASE = get("AGENT_SECURITY_DEMO_LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")
MODEL = get("AGENT_SECURITY_DEMO_LLM_MODEL", "deepseek-flash")
KEY = get("AGENT_SECURITY_DEMO_LLM_API_KEY").strip()
LK_URL = "ws://127.0.0.1:7880"
LK_KEY = "interview"
secret_file = LOCAL / "livekit.secret"
LK_SECRET = (
    secret_file.read_text(encoding="ascii").strip() if secret_file.exists() else ""
)
