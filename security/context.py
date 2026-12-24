"""跨 HTTP、工作流、工具调用共享的上下文，保持独立以避免循环依赖。"""

from contextvars import ContextVar

# 当前活跃主体；由认证中间件写入， authorize 只读取。
principal = ContextVar("principal", default=None)
# 当前节点执行上下文 (state, ctx)；由 execution/acting 上下文管理器绑定。
node = ContextVar("agent_node", default=None)
# 最近一次策略决策结果；供审计日志读取。
latest = ContextVar("last_decision", default=None)
