"""pygen —— 渲染管线的 Python 汇编生成器（v0.5）。

Python 里以接近汇编的心智模型编写 GPU kernel：每条调用立即追加一条带虚拟寄存器的 IR 指令，
最后 :meth:`Kernel.emit` 做线性扫描寄存器分配并输出 `.asm` 文本，交给现有汇编器编码。
"""

from .builder import Cond, Kernel
from .errors import BuildError, PygenError, RegAllocError
from .ir import F16, Symbol, U16, VReg

__all__ = ["Kernel", "Cond", "VReg", "Symbol", "U16", "F16",
           "PygenError", "BuildError", "RegAllocError"]
__version__ = "0.5.0"
