"""pygen 的纯数据 IR：VReg / Instr / Symbol / DataItem。"""

from dataclasses import dataclass

U16 = "U16"
F16 = "F16"


@dataclass(frozen=True)
class Symbol:
    """数据标签 / 符号引用（`LDI d name` 由汇编器解析为地址）。"""

    name: str


@dataclass
class Instr:
    """一条扁平 IR 指令。

    op     : 助记符（大写），或伪指令 "LABEL"（args=[标签名]）
    args   : 面向文本发射的操作数原子：VReg | int | Symbol | str
    dst    : 写寄存器（VReg 元组）
    srcs   : 读寄存器（VReg 元组）
    """

    op: str
    args: list
    dst: tuple = ()
    srcs: tuple = ()
    comment: str = ""


@dataclass
class DataItem:
    name: str
    values: object  # list[int | float]（.half）或 int（.space 半字数）
    space: bool = False


@dataclass
class KernelConfig:
    grid_x: int
    grid_y: int
    warp_thread_x: int
    warp_thread_y: int
    next_kernel: str | None = None


class VReg:
    """虚拟寄存器。

    运算符**立即**向所属 Kernel 追加 IR 指令（不是表达式树）。
    ``+=`` / ``-=`` 等为原地更新（同一 vreg 既是源也是目的），用于循环携带状态与分支合流；
    普通二元运算产生新的 vreg。
    ``== != < <= > >=`` 返回 :class:`pygen.builder.Cond`（延迟到分支/SEL 处物化为 SUB）。
    """

    __slots__ = ("id", "vtype", "name", "_k")
    __hash__ = None  # 不能作 dict key / set 成员：regalloc 一律用整数 id

    def __init__(self, k, vid, vtype, name=""):
        self._k = k
        self.id = vid
        self.vtype = vtype
        self.name = name

    def __repr__(self):
        return "VReg(%s:%s)" % (self.name or ("v%d" % self.id), self.vtype)

    # ---- 普通二元运算（产生新 vreg） ----
    def __add__(self, o):
        return self._k.binop("ADD", self, o)

    def __radd__(self, o):
        return self._k.binop("ADD", o, self)

    def __sub__(self, o):
        return self._k.binop("SUB", self, o)

    def __rsub__(self, o):
        return self._k.binop("SUB", o, self)

    def __mul__(self, o):
        return self._k.binop("MUL", self, o)

    def __rmul__(self, o):
        return self._k.binop("MUL", o, self)

    def __and__(self, o):
        return self._k.binop("AND", self, o)

    def __rand__(self, o):
        return self._k.binop("AND", o, self)

    def __or__(self, o):
        return self._k.binop("OR", self, o)

    def __ror__(self, o):
        return self._k.binop("OR", o, self)

    def __xor__(self, o):
        return self._k.binop("XOR", self, o)

    def __rxor__(self, o):
        return self._k.binop("XOR", o, self)

    def __lshift__(self, o):
        return self._k.binop("SHL", self, o)

    def __rshift__(self, o):
        return self._k.binop("SHR", self, o)

    # ---- 原地更新（写回同一 vreg） ----
    def __iadd__(self, o):
        return self._k.binop("ADD", self, o, dst=self)

    def __isub__(self, o):
        return self._k.binop("SUB", self, o, dst=self)

    def __imul__(self, o):
        return self._k.binop("MUL", self, o, dst=self)

    def __iand__(self, o):
        return self._k.binop("AND", self, o, dst=self)

    def __ior__(self, o):
        return self._k.binop("OR", self, o, dst=self)

    def __ixor__(self, o):
        return self._k.binop("XOR", self, o, dst=self)

    def __ilshift__(self, o):
        return self._k.binop("SHL", self, o, dst=self)

    def __irshift__(self, o):
        return self._k.binop("SHR", self, o, dst=self)

    # ---- 比较（返回 Cond，不立即发射指令） ----
    def __eq__(self, o):
        return self._k.cmp(self, o, "EQ")

    def __ne__(self, o):
        return self._k.cmp(self, o, "NE")

    def __lt__(self, o):
        return self._k.cmp(self, o, "LT")

    def __le__(self, o):
        return self._k.cmp(self, o, "LE")

    def __gt__(self, o):
        return self._k.cmp(self, o, "GT")

    def __ge__(self, o):
        return self._k.cmp(self, o, "GE")
