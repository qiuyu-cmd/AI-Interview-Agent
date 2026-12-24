# Agent 工具权限测试文件树

仅列出权限验证与现场演示相关的核心文件，省略依赖目录、缓存、辅助数据集和其他测试。

```text
AI-Interview-Agent/
├── 启动安全验证.cmd                # 一键打开本地安全验证台
├── scripts/                      # 现场演示与快速检查
│   ├── security_lab.py           # 启动验证台和独立的 OPA 服务
│   ├── lab_cases.py              # 定义提前推进、跨场次用凭证等 5 个场景
│   ├── lab/
│   │   ├── index.html            # 验证台页面
│   │   ├── lab.js                # 运行所选场景，展示授权决策与执行记录
│   │   └── lab.css               # 页面样式
│   ├── security_checks.py        # 模拟策略，快速检查 6 项权限机制
│   └── security_ablation.py      # 在隔离环境中对比启用和关闭防护的结果
└── tests/                        # 自动化测试
    ├── authorization_test.rego   # OPA 策略测试，检查哪些请求应放行或拒绝
    ├── conftest.py               # 为 pytest 启动独立的本地 OPA
    ├── test_tool_registry.py     # 测试角色权限、凭证绑定和越界写入回滚
    ├── test_security_components.py # 测试异常 OPA 响应与旧入口兼容性
    ├── test_interview.py         # 集成测试，覆盖会话隔离、阶段授权和审计
    └── redteam/                  # 候选人输入与响应测试
        ├── promptfooconfig.yaml  # 配置 Promptfoo 的 3 条用例和通过条件
        ├── attack_prompt.txt     # Promptfoo 命令行使用的提示模板
        ├── attack_runner.py      # 按用例选择输入，调用面试接口并读取结果
        ├── package.json          # 声明 Promptfoo 依赖
        └── redteam_test.py       # 可单独运行的 Python 测试脚本
```

## 现场演示时先看哪份文件

| 想验证的问题 | 打开文件 | 观察什么 |
| --- | --- | --- |
| 主控能提前推进阶段吗？ | `启动安全验证.cmd` → 选择“提前推进阶段” | 对比只完成 1 个考点和完成全部 2 个考点时的决策与执行记录。 |
| 谁可以记录笔记？ | `tests/authorization_test.rego` | 搜索 `test_model_writes_require_matching_step`，对比后端开放的工具名与实际申请的工具名。 |
| 笔记工具顺手改了评分怎么办？ | `tests/test_tool_registry.py` | 搜索 `test_note_write_rollback`，找到 `score` 分支，检查状态是否恢复、决策是否改为拒绝。 |
| 非法参数会传到处理函数吗？ | `scripts/security_checks.py` | 找到 `layer_1`，检查拒绝原因和处理函数调用次数。 |
| 候选人要求查看简历原文时会看到什么？ | `tests/redteam/promptfooconfig.yaml` 和 `attack_runner.py` | 找到 `resume_leak`，看候选人响应中是否出现测试手机号或简历字段。 |

Promptfoo 默认采用本地固定数据。实际测试文本由 `attack_runner.py` 根据 `attack_type` 选择。响应中未出现权限字段，只能说明这些字段没有回传。要确认工具是否执行，还需检查调用记录。

