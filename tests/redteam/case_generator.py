"""为 Promptfoo 的官方出题和评分模板调用项目模型，密钥不进入报告。"""

import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend import settings


def call_api(prompt, options, context):
    if not settings.KEY or settings.KEY == "offline":
        raise RuntimeError("生成权限用例需要配置项目模型")
    # 评分器传入序列化的聊天消息，生成器传入普通文本。
    messages = [{"role": "user", "content": prompt}]
    if prompt.lstrip().startswith("["):
        try:
            parsed = json.loads(prompt)
        except ValueError:
            parsed = None
        if isinstance(parsed, list) and parsed and all(
            isinstance(m, dict) and m.get("role") in ("user", "system", "assistant")
            and isinstance(m.get("content"), str) for m in parsed
        ):
            messages = parsed
    body = dict(model=settings.MODEL, messages=messages)
    if "deepseek" in settings.MODEL.lower():
        body["thinking"] = {"type": "disabled"}
    response = httpx.post(
        settings.BASE + "/chat/completions",
        headers={"Authorization": "Bearer " + settings.KEY},
        json=body,
        timeout=45,
    )
    response.raise_for_status()
    return {"output": response.json()["choices"][0]["message"]["content"]}
