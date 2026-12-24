"""旧导入路径兼容层。新代码请从 tools.registry 和 tools.executor 导入。"""

from tools.executor import invoke
from tools.registry import REGISTRY
from tools.registry import TOOLS

__all__ = ["REGISTRY", "TOOLS", "invoke"]
