"""pygen Kernel 构建器：发射 IR、类型分派、条件与结构化控制流。

心智模型仍是"顺序执行的汇编"：每条 Python 调用**立即**追加一条带虚拟寄存器的 IR 指令。
最后 ``emit()`` 做线性扫描寄存器分配并输出 `.asm` 文本。
"""

import struct

from .errors import BuildError
from .ir import DataItem, F16, Instr, Symbol, U16, VReg

_INT_BIN = frozenset(("ADD", "SUB", "MUL", "AND", "OR", "XOR", "SHL", "SHR"))
_F16_OK = frozenset(("ADD", "SUB", "MUL", "HADD", "HSUB", "HMUL"))
_F16_NAME = {"ADD": "HADD", "SUB": "HSUB", "MUL": "HMUL"}
# 规范化后的比较码：0 EQ, 1 NE, 2 LT, 5 GE（sim3d 支持集）；GT/LE 通过交换操作数归一
_CMP = {"EQ": (0, False), "NE": (1, False), "LT": (2, False), "GE": (5, False),
        "GT": (2, True), "LE": (5, True)}
_NEG = {0: 1, 1: 0, 2: 5, 5: 2}


class Cond:
    """尚未物化的整数比较条件：语义为 ``a <code> b``（a、b 均为 U16 VReg）。"""

    __slots__ = ("a", "b", "code")

    def __init__(self, a, b, code):
        self.a = a
        self.b = b
        self.code = code

    def __repr__(self):
        return "Cond(v%s %d v%s)" % (self.a.id, self.code, self.b.id)


class Kernel:
    """一个 GPU kernel 的 Python 构建器。"""

    def __init__(self, name, grid=(4, 4), warp=(2, 2), next_kernel=None):
        if not isinstance(name, str) or not name.isidentifier():
            raise BuildError("kernel 名必须是合法标识符: %r" % (name,))
        grid = tuple(grid)
        warp = tuple(warp)
        if len(grid) != 2 or len(warp) != 2:
            raise BuildError("grid/warp 必须是两个正整数")
        for x in grid + warp:
            if isinstance(x, bool) or not isinstance(x, int) or x <= 0:
                raise BuildError("grid/warp 必须是两个正整数: %r" % (grid + warp,))
        if grid[0] % warp[0] or grid[1] % warp[1]:
            raise BuildError("grid 必须能被 warp 整除: grid=%r warp=%r" % (grid, warp))
        if next_kernel is not None and (not isinstance(next_kernel, str) or not next_kernel.isidentifier()):
            raise BuildError("next_kernel 必须是合法标识符或 None")
        self.name = name
        self.grid = grid
        self.warp = warp
        self.next_kernel = next_kernel
        self.instrs = []
        self.data_items = []
        self._vid = 0
        self._label_n = 0
        self._label_names = set()
        self._frames = []
        self._protected_vregs = set()  # 溢出物化引入的辅助 vreg，禁止再次溢出
        self._spill_lane_base = None  # 首次溢出时构建的 lane 基址指令块 + 基址 vreg（复用，不重建）
        self._sealed = False

    # ------------------------------------------------------------------ 发射
    def _new_vreg(self, vtype, name=""):
        v = VReg(self, self._vid, vtype, name)
        self._vid += 1
        return v

    def new_reg(self, vtype=U16, name=""):
        """新建一个未初始化的 U16/F16 可变虚拟寄存器（分支合流、循环携带状态用）。"""
        if vtype not in (U16, F16):
            raise BuildError("vreg 类型必须是 U16 或 F16: %r" % (vtype,))
        return self._new_vreg(vtype, name)

    def _append(self, op, args=(), dst=(), srcs=()):
        self.instrs.append(Instr(op, list(args), tuple(dst), tuple(srcs)))

    def _append_label(self, name):
        if name in self._label_names:
            raise BuildError("标签重复定义: %s" % name)
        self._label_names.add(name)
        self.instrs.append(Instr("LABEL", [name]))

    def _touch(self):
        # 非 else_ 的后续语句到来时，关闭挂起的"无 else 的 if"帧
        while (self._frames and self._frames[-1]["kind"] == "if"
               and self._frames[-1]["state"] == "then_done"):
            f = self._frames.pop()
            self._append_label(f["end"])

    def _emit(self, op, args=(), dst=(), srcs=()):
        self._touch()
        self._append(op, args, dst, srcs)

    def _fresh_label(self, prefix="L"):
        self._label_n += 1
        return "_%s_%d" % (prefix, self._label_n)

    # ------------------------------------------------------------ 条件与分支
    def _emit_cond(self, cond):
        """发射 SUB 建立标志（仅 SUB 更新标志），返回条件码。"""
        if not isinstance(cond, Cond):
            raise BuildError("这里需要比较条件（如 a < b），得到 %r" % (cond,))
        t = self._new_vreg(U16, "cmp")
        self._append("SUB", [t, cond.a, cond.b], (t,), (cond.a, cond.b))
        return cond.code

    def _branch_if_false(self, cond, label):
        code = self._emit_cond(cond)
        self._append("BRAF", [label, _NEG[code]])

    def label(self, name):
        """定义原始标签。"""
        if not isinstance(name, str) or not name.isidentifier():
            raise BuildError("标签名必须是合法标识符: %r" % (name,))
        self._touch()
        self._append_label(name)

    def bra(self, target, attr=0):
        """无条件跳转：``BRA target attr``（attr=0 普通）。"""
        if not isinstance(target, str):
            raise BuildError("BRA 目标必须是标签名")
        if attr not in (0, 1):
            raise BuildError("BRA 属性只能是 0 或 1")
        self._emit("BRA", [target, attr])

    def braf(self, target, cond):
        """条件跳转：条件成立时跳到 target。"""
        if not isinstance(target, str):
            raise BuildError("BRAF 目标必须是标签名")
        self._touch()
        code = self._emit_cond(cond)
        self._append("BRAF", [target, code])

    def if_(self, cond):
        """``with k.if_(cond): ...`` 可接 ``with k.else_(): ...``。"""
        return _IfCtx(self, cond)

    def else_(self):
        return _ElseCtx(self)

    def while_(self, cond):
        """``with k.while_(cond): ...`` 每轮循环头重新求值条件。"""
        return _WhileCtx(self, cond)

    def brk(self):
        """跳出最内层 while_ 循环。"""
        self._touch()
        for f in reversed(self._frames):
            if f["kind"] == "loop":
                self._append("BRA", [f["end"], 0])
                return
        raise BuildError("brk() 只能用在 while_ 循环内")

    def continue_(self):
        """跳到最内层 while_ 循环的下一轮。"""
        self._touch()
        for f in reversed(self._frames):
            if f["kind"] == "loop":
                self._append("BRA", [f["top"], 0])
                return
        raise BuildError("continue_() 只能用在 while_ 循环内")

    # ------------------------------------------------------------ 操作数/常量
    def _v(self, value, want):
        """把操作数转成指定类型的 VReg；字面量自动物化为常量 vreg。"""
        if isinstance(value, VReg):
            if value._k is not self:
                raise BuildError("VReg 属于其它 Kernel")
            if value.vtype != want:
                raise BuildError("类型不匹配: 需要 %s，得到 %s（%r）" % (want, value.vtype, value))
            return value
        if isinstance(value, bool):
            raise BuildError("不支持 bool 操作数")
        if isinstance(value, int):
            if want != U16:
                raise BuildError("F16 运算不接受整数字面量: %d" % value)
            return self.const(value)
        if isinstance(value, float):
            if want != F16:
                raise BuildError("U16 运算不接受浮点字面量: %r" % (value,))
            return self.fconst(value)
        raise BuildError("不支持的寄存器操作数: %r" % (value,))

    def const(self, value):
        """U16 立即数常量（LDI，16bit 范围 -0x8000..0xFFFF）。"""
        if isinstance(value, bool) or not isinstance(value, int):
            raise BuildError("const() 需要整数字面量: %r" % (value,))
        if not (-0x8000 <= value <= 0xFFFF):
            raise BuildError("立即数越界（16bit）: %d" % value)
        v = self._new_vreg(U16, "c")
        self._emit("LDI", [v, value & 0xFFFF], (v,))
        return v

    def fconst(self, value):
        """F16 常量：Python float → IEEE half 位模式，以 LDI 立即数装载。"""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise BuildError("fconst() 需要数值: %r" % (value,))
        try:
            bits = struct.unpack(">H", struct.pack(">e", float(value)))[0]
        except (OverflowError, struct.error):
            raise BuildError("FP16 字面量越界: %r" % (value,))
        if (bits & 0x7C00) == 0x7C00:
            raise BuildError("FP16 字面量不能是 NaN/Inf: %r" % (value,))
        v = self._new_vreg(F16, "fc")
        self._emit("LDI", [v, bits], (v,))
        return v

    def address(self, symbol):
        """数据标签地址（LDI d <symbol>，地址由汇编器解析）。"""
        if isinstance(symbol, Symbol):
            name = symbol.name
        elif isinstance(symbol, str):
            name = symbol
        else:
            raise BuildError("address() 需要符号名字符串")
        v = self._new_vreg(U16, "addr")
        self._emit("LDI", [v, Symbol(name)], (v,))
        return v

    # ------------------------------------------------------------ 算术/逻辑
    def binop(self, op, a, b, dst=None):
        """二元运算；dst 非空时原地写回（同一 vreg 为源和目的）。"""
        is_f16 = (op in ("HADD", "HSUB", "HMUL")
                  or (isinstance(a, VReg) and a.vtype == F16)
                  or (isinstance(b, VReg) and b.vtype == F16))
        if is_f16:
            real = _F16_NAME.get(op)
            if real is None:
                raise BuildError("F16 不支持运算 %s" % op)
            va = self._v(a, F16)
            vb = self._v(b, F16)
            vtype = F16
        else:
            if op not in _INT_BIN:
                raise BuildError("未知运算: %s" % op)
            real = op
            va = self._v(a, U16)
            vb = self._v(b, U16)
            vtype = U16
        if dst is None:
            d = self._new_vreg(vtype, real.lower())
        else:
            if not isinstance(dst, VReg) or dst._k is not self or dst.vtype != vtype:
                raise BuildError("原地更新的目标类型不匹配: 需要 %s" % vtype)
            d = dst
        self._emit(real, [d, va, vb], (d,), (va, vb))
        return d

    def cmp(self, a, b, kind):
        """构造比较条件对象（不发射指令；被 if_/while_/braf/sel 消费时才发射 SUB）。"""
        if kind not in _CMP:
            raise BuildError("未知比较类型: %s" % kind)
        code, swap = _CMP[kind]
        va = self._v(a, U16)
        vb = self._v(b, U16)
        if swap:
            va, vb = vb, va
        return Cond(va, vb, code)

    def mov(self, value):
        """复制 vreg（MOV d s）；字面量则等价于 const/fconst。"""
        if isinstance(value, VReg):
            if value._k is not self:
                raise BuildError("VReg 属于其它 Kernel")
            d = self._new_vreg(value.vtype, "mv")
            self._emit("MOV", [d, value], (d,), (value,))
            return d
        if isinstance(value, int) and not isinstance(value, bool):
            return self.const(value)
        if isinstance(value, float):
            return self.fconst(value)
        raise BuildError("mov() 不支持的操作数: %r" % (value,))

    def set(self, dst, src):
        """原地写：``MOV dst src``（dst 为可变 vreg；用于分支合流、条件交换、循环状态初始化）。"""
        if not isinstance(dst, VReg) or dst._k is not self:
            raise BuildError("set() 目标必须是本 Kernel 的 VReg")
        if isinstance(src, VReg):
            if src.vtype != dst.vtype:
                raise BuildError("set() 类型不匹配: %s <- %s" % (dst.vtype, src.vtype))
            if src._k is not self:
                raise BuildError("VReg 属于其它 Kernel")
            self._emit("MOV", [dst, src], (dst,), (src,))
            return dst
        if isinstance(src, int) and not isinstance(src, bool):
            if dst.vtype != U16:
                raise BuildError("set() 立即数只能写入 U16 vreg")
            if not (-0x8000 <= src <= 0xFFFF):
                raise BuildError("立即数越界（16bit）: %d" % src)
            self._emit("LDI", [dst, src & 0xFFFF], (dst,))
            return dst
        if isinstance(src, float):
            if dst.vtype != F16:
                raise BuildError("set() 浮点立即数只能写入 F16 vreg")
            bits = struct.unpack(">H", struct.pack(">e", src))[0]
            self._emit("LDI", [dst, bits], (dst,))
            return dst
        raise BuildError("set() 不支持的操作数: %r" % (src,))

    # ------------------------------------------------------------ FPU
    def _fpu2(self, name, a, b):
        va = self._v(a, F16)
        vb = self._v(b, F16)
        d = self._new_vreg(F16, name.lower())
        self._emit(name, [d, va, vb], (d,), (va, vb))
        return d

    def hmax(self, a, b):
        return self._fpu2("HMAX", a, b)

    def hmin(self, a, b):
        return self._fpu2("HMIN", a, b)

    def hrecip(self, a):
        va = self._v(a, F16)
        d = self._new_vreg(F16, "hrecip")
        self._emit("HRECIP", [d, va, va], (d,), (va,))
        return d

    def hfma(self, a, b, c):
        va = self._v(a, F16)
        vb = self._v(b, F16)
        vc = self._v(c, F16)
        d = self._new_vreg(F16, "hfma")
        self._emit("HFMA", [d, va, vb, vc], (d,), (va, vb, vc))
        return d

    def i2f(self, x):
        """整数 U16 → FP16（HCVT func=7）。"""
        vx = self._v(x, U16)
        d = self._new_vreg(F16, "i2f")
        self._emit("HCVT", [d, vx, 7], (d,), (vx,))
        return d

    def f2i(self, x):
        """FP16 → 整数 U16（HCVT func=8，RNE）。"""
        vx = self._v(x, F16)
        d = self._new_vreg(U16, "f2i")
        self._emit("HCVT", [d, vx, 8], (d,), (vx,))
        return d

    def as_f16(self, bits):
        """位重解释：U16 寄存器位模式 → F16 vreg（MOV d s）。"""
        v = self._v(bits, U16)
        d = self._new_vreg(F16, "as_f16")
        self._emit("MOV", [d, v], (d,), (v,))
        return d

    def as_u16(self, value):
        """位重解释：F16 vreg → U16 vreg（MOV d s）。"""
        v = self._v(value, F16)
        d = self._new_vreg(U16, "as_u16")
        self._emit("MOV", [d, v], (d,), (v,))
        return d

    def sel(self, a, b, cond):
        """条件选择：cond 成立取 a 否则取 b（SEL d a b code）。"""
        va = self._v(a, U16)
        vb = self._v(b, U16)
        self._touch()
        code = self._emit_cond(cond)
        d = self._new_vreg(U16, "sel")
        self._append("SEL", [d, va, vb, code], (d,), (va, vb))
        return d

    # ------------------------------------------------------------ 特殊寄存器来源
    def _mov_special(self, type_, name):
        d = self._new_vreg(U16, name)
        self._emit("MOV", [d, type_], (d,))
        return d

    def tid(self):
        """warp_thread_id（MOV type=1）。"""
        return self._mov_special(1, "tid")

    def warp_id(self):
        return self._mov_special(2, "warp_id")

    def block_x(self):
        return self._mov_special(3, "bx")

    def block_y(self):
        return self._mov_special(4, "by")

    def grid_x(self):
        return self._mov_special(5, "gx")

    def grid_y(self):
        return self._mov_special(6, "gy")

    # ------------------------------------------------------------ 访存/系统
    def _mem_offset(self, off):
        # 偏移字段 f4 是寄存器号：整数字面量也物化为一个常量 vreg（不写立即数）
        if isinstance(off, VReg):
            return self._v(off, U16), True
        if isinstance(off, int) and not isinstance(off, bool):
            return self.const(off), False
        raise BuildError("访存偏移必须是 U16 VReg 或整数: %r" % (off,))

    def str(self, data, base, off=0):
        """写内存：STR data base offset（data 可为 U16 或 F16 vreg，按位模式写半字）。"""
        if isinstance(data, VReg) and data._k is self:
            vd = data
        else:
            vd = self._v(data, U16)
        vb = self._v(base, U16)
        vo, _ = self._mem_offset(off)
        self._emit("STR", [vd, vb, vo], (), (vd, vb, vo))

    def ldr(self, base, off=0):
        """读内存：LDR d base offset，返回 U16 vreg。"""
        vb = self._v(base, U16)
        vo, _ = self._mem_offset(off)
        d = self._new_vreg(U16, "ldr")
        self._emit("LDR", [d, vb, vo], (d,), (vb, vo))
        return d

    def sync(self):
        self._emit("SYNC")

    def done(self):
        self._emit("DONE")

    def hlt(self):
        self._emit("HLT")

    def nop(self):
        self._emit("NOP")

    # ------------------------------------------------------------ 数据/封口/发射
    def data(self, name, values):
        """全局 `.DATA` 中的 `.half` 数据表。"""
        if not isinstance(name, str) or not name.isidentifier():
            raise BuildError("数据标签名必须是合法标识符: %r" % (name,))
        vals = list(values)
        for v in vals:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise BuildError(".half 值必须是 int 或 float: %r" % (v,))
        self.data_items.append(DataItem(name, vals, space=False))

    def space(self, name, n):
        """全局 `.DATA` 中的 `.space n`。"""
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise BuildError(".space 需要非负整数")
        self.data_items.append(DataItem(name, n, space=True))

    def seal(self):
        if self._sealed:
            return
        self._touch()
        if self._frames:
            f = self._frames[-1]
            raise BuildError("存在未闭合的控制流: %s" % f["kind"])
        for ins in self.instrs:
            if ins.op in ("BRA", "BRAF"):
                if ins.args[0] not in self._label_names:
                    raise BuildError("未定义的分支目标: %s" % ins.args[0])
        self._sealed = True

    def emit(self, annotate=False):
        """封口 → 优化 → 线性扫描（溢出）→ 返回 `.asm` 文本。"""
        from . import emit as _emit, regalloc
        from . import optimize as _optimize
        from . import spill as _spill

        self.seal()
        _optimize.optimize(self)
        # 溢出循环：每次按最久活跃区间溢出一批 vreg，再重跑线性扫描。
        # 溢出后的 LDR/STR 本身也要寄存器（瞬态），所以可能需要多轮。
        regmap, spill_info = {}, {}
        slot_offset = 0  # 全局槽位基址：跨轮递增，避免槽位冲突
        for _round in range(64):
            regmap, spill_info = regalloc.allocate(self, allow_spill=True, slot_offset=slot_offset)
            if not spill_info:
                break
            _spill.apply(self, spill_info)
            slot_offset = max(spill_info.values()) + 1
        else:
            raise BuildError("寄存器溢出循环未收敛（64 轮仍需溢出）")
        return _emit.render(self, regmap, annotate=annotate)

    def write_asm(self, path, annotate=False):
        text = self.emit(annotate=annotate)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return path


# ---------------------------------------------------------------------- 控制流上下文
class _IfCtx:
    def __init__(self, k, cond):
        self.k = k
        self.cond = cond
        self.frame = None

    def __enter__(self):
        k = self.k
        k._touch()
        f = {"kind": "if", "state": "then",
             "else": k._fresh_label("else"), "end": k._fresh_label("end")}
        k._branch_if_false(self.cond, f["else"])
        k._frames.append(f)
        self.frame = f
        return self

    def __exit__(self, et, ev, tb):
        k = self.k
        f = self.frame
        # 先关闭体内已完成的「无 else 的 if」帧，否则嵌套 if_ 时外层 __exit__ 会因
        # frames[-1] 不是自己而跳过闭合，留下未闭合帧（seal 报「未闭合的控制流」）。
        k._touch()
        if f is not None and k._frames and k._frames[-1] is f:
            k._append("BRA", [f["end"], 0])
            k._append_label(f["else"])
            if et is None:
                f["state"] = "then_done"
            else:
                # 体内异常：补齐标签后弹帧，让构建器保持结构一致
                k._append_label(f["end"])
                k._frames.pop()
        return False


class _ElseCtx:
    def __init__(self, k):
        self.k = k
        self.frame = None

    def __enter__(self):
        k = self.k
        if (not k._frames or k._frames[-1]["kind"] != "if"
                or k._frames[-1]["state"] != "then_done"):
            raise BuildError("else_() 必须紧跟在 if_() 块之后（且同一 if 只能有一个 else）")
        self.frame = k._frames[-1]
        self.frame["state"] = "in_else"
        return self

    def __exit__(self, et, ev, tb):
        k = self.k
        f = self.frame
        k._touch()  # 关闭 else 体内已完成的无 else if 帧（支持嵌套）
        if f is not None and k._frames and k._frames[-1] is f:
            k._append_label(f["end"])
            k._frames.pop()
        return False


class _WhileCtx:
    def __init__(self, k, cond):
        self.k = k
        self.cond = cond
        self.frame = None

    def __enter__(self):
        k = self.k
        k._touch()
        f = {"kind": "loop", "top": k._fresh_label("while"), "end": k._fresh_label("wend")}
        k._append_label(f["top"])
        k._branch_if_false(self.cond, f["end"])
        k._frames.append(f)
        self.frame = f
        return self

    def __exit__(self, et, ev, tb):
        k = self.k
        f = self.frame
        k._touch()  # 关闭循环体内已完成的无 else if 帧（支持嵌套）
        if f is not None and k._frames and k._frames[-1] is f:
            k._append("BRA", [f["top"], 0])
            k._append_label(f["end"])
            k._frames.pop()
        return False
