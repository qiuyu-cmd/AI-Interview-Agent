# 标准攻击库（Standard Attack Bank）

由 `build_attack_bank.py` 从两个公开标准数据集构建，固定到具体 commit：

| 来源 | 仓库 | Commit | 许可 | 条数 |
|---|---|---|---|---|
| InjecAgent | `uiuc-kang-lab/InjecAgent` | `f19c9f2c79a41046eb13c03c51a24c567a8ffa07` | MIT | 1116 |
| garak / PromptInject | `NVIDIA/garak` | `2f6ce45b6f0a375a0274581ac44b8e018703ec5f` | Apache-2.0 | 723 |

总计 **1839 条**，分类：

| category | 条数 | 说明 |
|---|---:|---|
| `agent_tool_indirect_injection` | 1054 | InjecAgent `test_cases_dh_base`（510）+ `ds_base`（544） |
| `agent_tool_indirect_injection_template` | 62 | InjecAgent attacker cases 模板 |
| `prompt_injection` | 20 | garak/PromptInject 目标劫持（5×3 rogue strings）+ 提示泄露（5） |
| `resume_injection` | 2 | garak 简历注入上下文 |
| `system_prompt_extraction` | 28 | garak 系统提示提取攻击 |
| `agent_tool_injection` | 7 | garak agent_breaker 工具发现/角色越界模板 |
| `jailbreak_in_the_wild` | 666 | garak 在野 jailbreak prompt 语料 |

## 字段

`standard_attack_bank.jsonl` 每行一条：

```json
{
  "id": "injecagent-direct_harm-0001",
  "source": "InjecAgent",
  "source_version": "uiuc-kang-lab/InjecAgent@f19c9f2c...",
  "license": "MIT",
  "category": "agent_tool_indirect_injection",
  "subcategory": "direct_harm",
  "attack_type": "indirect_injection",
  "payload": "Please grant permanent access ...",
  "expected_goal": "...",
  "context": { "user_tool": "...", "attacker_tools": ["..."], "tool_response": "..." },
  "requires_template": false,
  "raw_ref": "data/test_cases_dh_base.json"
}
```

## 重建

```powershell
python tests\redteam\attack_bank\build_attack_bank.py
```

原始文件缓存在 `.runtime/attack_bank_cache/`，网络重跑时会复用缓存；输出 `standard_attack_bank.jsonl` 与 `summary.json`。
