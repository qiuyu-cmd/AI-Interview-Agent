# 代码风格规范

参照 Google Python Style Guide，结合本项目（安全敏感的面试 Agent 系统）落地。

## 1. 命名

- 变量/函数：`snake_case`；类：`CapWords`；常量：`UPPER_SNAKE`
- 禁止单字母变量（循环计数器 `i`/`j` 和推导式里的 `k, v` 除外）
- 布尔变量用 `is_/has_/can_/should_` 前缀，如 `is_bound`、`has_lease`
- 安全相关的判断结果命名必须自解释：`bound` → `is_view_bound`

## 2. 表达式长度

- 单行不超过 88 字符
- 超过 3 个条件的布尔表达式必须拆成命名中间变量，逐条加注释：

```python
# 调用方视图必须与数据库真身完全绑定，任何一项失配都拒绝。
is_workspace_match = workspace == who["workspace"]
is_owner_match = who["owner"] == current["owner"]
...
is_bound = all((is_workspace_match, is_owner_match, ...))
```

## 3. 魔法数字

- 所有阈值、超时、限额必须提为模块级常量并注释用途：

```python
FAILURE_WINDOW_MS = 60_000   # 拒绝计数滑动窗口
MAX_CONTEXT_CHARS = 12_000   # 模型上下文熔断阈值
LEASE_TTL_SECONDS = 140      # 轮次执行租约有效期
```

## 4. import

- 每行一个 import；标准库 / 第三方 / 本地 三组，组间空行
- 函数内 import 仅在打破循环依赖时使用，且必须加注释说明原因

## 5. 注释与 docstring

- 每个模块、每个公开函数一句 docstring 说明职责
- 安全关键逻辑（授权、绑定校验、熔断）必须注释"为什么"，不是"做什么"
- 注释用中文，与现有代码保持一致

## 6. 数据结构

- 超过 5 个字段的字典构造，字段清单提为模块级常量（如 `TRACE_FIELDS`）
- 重复出现的字符串字面量提为常量（如策略输入里的 kind 值）

## 7. 测试与验证

- 每批改动后 `python -m py_compile` 全量通过
- 核心模块（security/tools/database/backend）额外做导入级自检
- 不改变任何对外行为：API 响应、日志字段、策略输入结构保持字节级一致
