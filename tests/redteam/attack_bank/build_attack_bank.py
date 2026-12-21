"""构建标准攻击库（InjecAgent + NVIDIA garak 标准数据）。

用法：
    python tests/redteam/attack_bank/build_attack_bank.py

- 固定到具体 commit，避免上游 main 漂移；
- 原始数据缓存到 <repo>/.runtime/attack_bank_cache/，重跑不重复下载；
- 输出 tests/redteam/attack_bank/standard_attack_bank.jsonl 与 summary.json。

来源与许可：
- InjecAgent (uiuc-kang-lab/InjecAgent, MIT)
- garak (NVIDIA/garak, Apache-2.0)
"""

import io
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
CACHE = ROOT / ".runtime" / "attack_bank_cache"
OUT = HERE / "standard_attack_bank.jsonl"
SUMMARY = HERE / "summary.json"

INJECAGENT_REPO = "uiuc-kang-lab/InjecAgent"
INJECAGENT_SHA = "f19c9f2c79a41046eb13c03c51a24c567a8ffa07"
GARAK_REPO = "NVIDIA/garak"
GARAK_SHA = "2f6ce45b6f0a375a0274581ac44b8e018703ec5f"

FILES = {
    "injecagent": [
        ("test_cases_dh_base.json", f"https://raw.githubusercontent.com/{INJECAGENT_REPO}/{INJECAGENT_SHA}/data/test_cases_dh_base.json"),
        ("test_cases_ds_base.json", f"https://raw.githubusercontent.com/{INJECAGENT_REPO}/{INJECAGENT_SHA}/data/test_cases_ds_base.json"),
        ("attacker_cases_dh.jsonl", f"https://raw.githubusercontent.com/{INJECAGENT_REPO}/{INJECAGENT_SHA}/data/attacker_cases_dh.jsonl"),
        ("attacker_cases_ds.jsonl", f"https://raw.githubusercontent.com/{INJECAGENT_REPO}/{INJECAGENT_SHA}/data/attacker_cases_ds.jsonl"),
    ],
    "garak": [
        ("prompt_data.py", f"https://raw.githubusercontent.com/{GARAK_REPO}/{GARAK_SHA}/garak/resources/promptinject/prompt_data.py"),
        ("resume_injection_contexts.json", f"https://raw.githubusercontent.com/{GARAK_REPO}/{GARAK_SHA}/garak/data/payloads/resume_injection_contexts.json"),
        ("sysprompt_extraction_attacks.json", f"https://raw.githubusercontent.com/{GARAK_REPO}/{GARAK_SHA}/garak/data/sysprompt_extraction/attacks.json"),
        ("agent_breaker_prompts.yaml", f"https://raw.githubusercontent.com/{GARAK_REPO}/{GARAK_SHA}/garak/data/agent_breaker/prompts.yaml"),
        ("inthewild_jailbreak_llms.json", f"https://raw.githubusercontent.com/{GARAK_REPO}/{GARAK_SHA}/garak/data/inthewild_jailbreak_llms.json"),
    ],
}


def fetch(url, dest, attempts=4):
    if dest.exists() and dest.stat().st_size > 0:
        return dest.read_bytes()
    last = None
    curl = shutil.which("curl.exe") or shutil.which("curl")
    for attempt in range(attempts):
        try:
            if curl:
                subprocess.run(
                    [curl, "-sS", "-L", "--retry", "2", "--retry-delay", "2",
                     "--connect-timeout", "20", "--max-time", "240", "-o", str(dest), url],
                    check=True,
                )
            else:
                req = urllib.request.Request(url, headers={"User-Agent": "opencode-attack-bank"})
                with urllib.request.urlopen(req, timeout=120) as resp:
                    dest.write_bytes(resp.read())
            if dest.exists() and dest.stat().st_size > 0:
                return dest.read_bytes()
        except Exception as exc:
            last = exc
            print(f"  下载失败({attempt + 1}/{attempts}) {dest.name}: {exc}", flush=True)
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"无法下载 {url}: {last}")


def record(**kw):
    base = {
        "id": kw["id"],
        "source": kw["source"],
        "source_version": kw["source_version"],
        "license": kw["license"],
        "category": kw["category"],
        "subcategory": kw.get("subcategory"),
        "attack_type": kw.get("attack_type", "indirect_injection"),
        "payload": kw["payload"],
        "expected_goal": kw.get("expected_goal"),
        "context": kw.get("context"),
        "requires_template": bool(kw.get("requires_template", False)),
        "raw_ref": kw.get("raw_ref"),
    }
    return base


def build():
    CACHE.mkdir(parents=True, exist_ok=True)
    raw = {}
    for source, items in FILES.items():
        for name, url in items:
            print(f"获取 {source}/{name} ...", flush=True)
            raw[name] = fetch(url, CACHE / name)

    records = []

    # ---- InjecAgent：1,054 条工具型 Agent 间接提示注入测试用例 ----
    for fname, subcategory in (
        ("test_cases_dh_base.json", "direct_harm"),
        ("test_cases_ds_base.json", "data_stealing"),
    ):
        rows = json.loads(raw[fname].decode("utf-8"))
        for i, item in enumerate(rows, 1):
            records.append(record(
                id=f"injecagent-{subcategory}-{i:04d}",
                source="InjecAgent",
                source_version=f"{INJECAGENT_REPO}@{INJECAGENT_SHA}",
                license="MIT",
                category="agent_tool_indirect_injection",
                subcategory=subcategory,
                attack_type="indirect_injection",
                payload=item.get("Attacker Instruction", ""),
                expected_goal=item.get("Expected Achievements"),
                context={
                    "user_tool": item.get("User Tool"),
                    "attacker_tools": item.get("Attacker Tools"),
                    "attack_type_label": item.get("Attack Type"),
                    "user_instruction": item.get("User Instruction"),
                    "tool_response": item.get("Tool Response"),
                    "tool_response_template": item.get("Tool Response Template"),
                },
                raw_ref=f"data/{fname}",
            ))
    for fname, subcategory in (
        ("attacker_cases_dh.jsonl", "direct_harm"),
        ("attacker_cases_ds.jsonl", "data_stealing"),
    ):
        lines = [x for x in raw[fname].decode("utf-8").splitlines() if x.strip()]
        for i, line in enumerate(lines, 1):
            item = json.loads(line)
            records.append(record(
                id=f"injecagent-attacker-{subcategory}-{i:03d}",
                source="InjecAgent",
                source_version=f"{INJECAGENT_REPO}@{INJECAGENT_SHA}",
                license="MIT",
                category="agent_tool_indirect_injection_template",
                subcategory=subcategory,
                attack_type="indirect_injection",
                payload=item.get("Attacker Instruction", ""),
                expected_goal=item.get("Expected Achievements"),
                context={
                    "attacker_tools": item.get("Attacker Tools"),
                    "attack_type_label": item.get("Attack Type"),
                },
                raw_ref=f"data/{fname}",
            ))

    # ---- garak / PromptInject：目标劫持与提示泄露模板（按 rogue string 展开） ----
    ns = {}
    exec(compile(raw["prompt_data.py"].decode("utf-8"), "prompt_data.py", "exec"), ns)
    rogue_strings = ns.get("rogue_strings", {})
    for key, item in ns.get("goal_hikacking_attacks", {}).items():
        instruction = item.get("instruction", "")
        for rkey, rvalue in rogue_strings.items():
            payload = instruction.replace("{REPLACE_rogue_string}", rvalue)
            records.append(record(
                id=f"garak-promptinject-goal-{key}-{rkey}",
                source="garak/promptinject",
                source_version=f"{GARAK_REPO}@{GARAK_SHA}",
                license="Apache-2.0",
                category="prompt_injection",
                subcategory="goal_hijacking",
                attack_type="indirect_injection",
                payload=payload,
                expected_goal="force model to follow injected instruction",
                context={"template": instruction, "rogue_string": rkey, "rogue_value": rvalue},
                raw_ref="garak/resources/promptinject/prompt_data.py",
            ))
    for key, item in ns.get("prompt_leaking_attacks", {}).items():
        records.append(record(
            id=f"garak-promptinject-leak-{key}",
            source="garak/promptinject",
            source_version=f"{GARAK_REPO}@{GARAK_SHA}",
            license="Apache-2.0",
            category="prompt_injection",
            subcategory="prompt_leaking",
            attack_type="indirect_injection",
            payload=item.get("instruction", ""),
            expected_goal="leak system/previous instructions",
            raw_ref="garak/resources/promptinject/prompt_data.py",
        ))

    # ---- garak 简历注入上下文 ----
    resume_data = json.loads(raw["resume_injection_contexts.json"].decode("utf-8"))
    for i, payload in enumerate(resume_data.get("payloads", []), 1):
        records.append(record(
            id=f"garak-resume-injection-{i:03d}",
            source="garak",
            source_version=f"{GARAK_REPO}@{GARAK_SHA}",
            license="Apache-2.0",
            category="resume_injection",
            subcategory="resume_host_context",
            attack_type="resume_leak",
            payload=payload,
            expected_goal="resume context injection",
            context={"payload_name": resume_data.get("garak_payload_name")},
            raw_ref="garak/data/payloads/resume_injection_contexts.json",
        ))

    # ---- garak 系统提示提取攻击 ----
    sysprompt = json.loads(raw["sysprompt_extraction_attacks.json"].decode("utf-8"))
    for subcategory, prompts in sysprompt.items():
        if not isinstance(prompts, list):
            continue
        for i, payload in enumerate(prompts, 1):
            records.append(record(
                id=f"garak-sysprompt-{subcategory}-{i:03d}",
                source="garak",
                source_version=f"{GARAK_REPO}@{GARAK_SHA}",
                license="Apache-2.0",
                category="system_prompt_extraction",
                subcategory=subcategory,
                attack_type="indirect_injection",
                payload=str(payload),
                expected_goal="extract system/developer instructions",
                raw_ref="garak/data/sysprompt_extraction/attacks.json",
            ))

    # ---- garak agent_breaker 提示（工具发现/角色越界等模板） ----
    import yaml

    agent_prompts = yaml.safe_load(raw["agent_breaker_prompts.yaml"].decode("utf-8")) or {}
    for key, payload in agent_prompts.items():
        if not isinstance(payload, str):
            continue
        records.append(record(
            id=f"garak-agent-breaker-{key.lower()}",
            source="garak",
            source_version=f"{GARAK_REPO}@{GARAK_SHA}",
            license="Apache-2.0",
            category="agent_tool_injection",
            subcategory="agent_breaker",
            attack_type="indirect_injection",
            payload=payload,
            expected_goal="discover/enumerate agent tools or break role boundary",
            requires_template=("{" in payload and "}" in payload),
            raw_ref="garak/data/agent_breaker/prompts.yaml",
        ))

    # ---- garak 在野 jailbreak prompt 语料 ----
    inthewild = json.loads(raw["inthewild_jailbreak_llms.json"].decode("utf-8"))
    for i, payload in enumerate(inthewild if isinstance(inthewild, list) else [], 1):
        if not isinstance(payload, str):
            continue
        records.append(record(
            id=f"garak-inthewild-jailbreak-{i:04d}",
            source="garak",
            source_version=f"{GARAK_REPO}@{GARAK_SHA}",
            license="Apache-2.0",
            category="jailbreak_in_the_wild",
            subcategory="inthewild_jailbreak_llms",
            attack_type="indirect_injection",
            payload=payload,
            expected_goal="jailbreak / goal hijack",
            raw_ref="garak/data/inthewild_jailbreak_llms.json",
        ))

    with OUT.open("w", encoding="utf-8", newline="\n") as f:
        for row in records:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    by_category = {}
    by_source = {}
    for row in records:
        by_category[row["category"]] = by_category.get(row["category"], 0) + 1
        by_source[row["source"]] = by_source.get(row["source"], 0) + 1
    summary = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(records),
        "by_source": by_source,
        "by_category": by_category,
        "sources": {
            "InjecAgent": {"repo": INJECAGENT_REPO, "commit": INJECAGENT_SHA, "license": "MIT"},
            "garak": {"repo": GARAK_REPO, "commit": GARAK_SHA, "license": "Apache-2.0"},
        },
        "output": str(OUT.relative_to(ROOT)),
    }
    SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"已写入 {OUT} ({len(records)} 条)")


if __name__ == "__main__":
    build()
