"""pygen 错误类型。"""


class PygenError(Exception):
    """pygen 所有错误的基类。"""


class BuildError(PygenError):
    """构建内核时的错误：类型不匹配、标签未定义/重复、上下文未闭合、立即数越界等。"""


class RegAllocError(PygenError):
    """线性扫描寄存器分配失败：同时活跃的虚拟寄存器超过物理池大小。"""
