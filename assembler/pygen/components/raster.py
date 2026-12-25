"""平直着色（flat）三角形光栅化部件。

算法对齐 render3d/kernels/tri_flat.asm 的手写实现：
  1. 顶点按 y 升序重排（三次条件交换）
  2. fp16 边插值：step = (x1-x0) * HRECIP(y1-y0) 等
  3. 行循环 row = y0 .. y2-1：左边界（row<y1 用 AB 边，否则 BC 边）、右边界恒为 AC 边；
     每行直接由插值出整数端点（f2i RNE），xl > xr 时交换
  4. addr = 0x8000 | (x<<7) | row；span 内逐像素写 color（地址每像素 +128），
     行末三条边 fp16 累加 step
  5. 结束 SYNC
"""

from ..errors import BuildError
from ..ir import U16, VReg


def _coord(k, value):
    """坐标/颜色输入 → 该 Kernel 的 U16 VReg（字面量物化为常量；VReg 先复制）。"""
    if isinstance(value, VReg):
        if value._k is not k or value.vtype != U16:
            raise BuildError("raster: 坐标/颜色必须是本 Kernel 的 U16 VReg 或 int")
        return k.mov(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise BuildError("raster: 坐标/颜色必须是 int 或 U16 VReg: %r" % (value,))
    return k.const(value & 0xFFFF)


def flat_triangle(k, v0, v1, v2, color):
    """在 kernel ``k`` 中发射一个平直着色三角形的光栅化代码。

    v0/v1/v2 : (x, y) 顶点坐标，int 字面量或 U16 VReg
    color    : RGB565 半字（int 或 U16 VReg）

    几何/颜色在组件入口被复制到内部可变 vreg，调用方的 vreg 不会被修改。
    结束时发射 SYNC（对齐手写 tri_flat 在 ROW_DONE 后的栅栏）。
    """
    x0, y0 = _coord(k, v0[0]), _coord(k, v0[1])
    x1, y1 = _coord(k, v1[0]), _coord(k, v1[1])
    x2, y2 = _coord(k, v2[0]), _coord(k, v2[1])
    col = _coord(k, color)

    # ---- 1) 顶点按 y 升序重排 ----
    tmp_sort = k.new_reg(U16, "swap")

    def cswap(xa, ya, xb, yb):
        with k.if_(ya > yb):
            k.set(tmp_sort, xa)
            k.set(xa, xb)
            k.set(xb, tmp_sort)
            k.set(tmp_sort, ya)
            k.set(ya, yb)
            k.set(yb, tmp_sort)

    cswap(x0, y0, x1, y1)
    cswap(x1, y1, x2, y2)
    cswap(x0, y0, x1, y1)

    # ---- 2) 边斜率（fp16） ----
    step_ab = k.i2f(x1 - x0) * k.hrecip(k.i2f(y1 - y0))
    step_ac = k.i2f(x2 - x0) * k.hrecip(k.i2f(y2 - y0))
    step_bc = k.i2f(x2 - x1) * k.hrecip(k.i2f(y2 - y1))
    x0f = k.i2f(x0)
    x1f = k.i2f(x1)
    left_ab = k.mov(x0f)       # AB 边当前 x（fp16，逐行累加 step_ab）
    right_ac = k.mov(x0f)      # AC 边当前 x（fp16，逐行累加 step_ac）
    left_bc = k.mov(x1f)       # BC 边当前 x（fp16，逐行累加 step_bc）

    row = k.mov(y0)

    # ---- 3) 行循环 ----
    with k.while_(row != y2):
        xl = k.new_reg(U16, "xl")
        with k.if_(row < y1):
            k.set(xl, k.f2i(left_ab))
        with k.else_():
            k.set(xl, k.f2i(left_bc))
        xr = k.f2i(right_ac)
        tmp_px = k.new_reg(U16, "swap2")
        with k.if_(xl >= xr):
            k.set(tmp_px, xl)
            k.set(xl, xr)
            k.set(xr, tmp_px)

        base = k.const(0x8000)
        addr_l = ((xl << 7) | base) | row
        addr_r = ((xr << 7) | base) | row
        with k.while_(addr_r >= addr_l):
            k.str(col, addr_l, k.const(0))
            addr_l += k.const(128)
        left_ab += step_ab
        right_ac += step_ac
        left_bc += step_bc
        row += k.const(1)
    k.sync()
