"""线段绘制部件：Bresenham 直线（对齐 render3d/kernels/tetra.asm 的 `_edge_draw_` 宏）。"""

from pygen.errors import BuildError
from pygen.ir import U16, VReg


def _u16(k, value):
    if isinstance(value, VReg):
        if value._k is not k or value.vtype != U16:
            raise BuildError("draw: 坐标/颜色必须是本 Kernel 的 U16 VReg 或 int")
        return k.mov(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise BuildError("draw: 坐标/颜色必须是 int 或 U16 VReg: %r" % (value,))
    return k.const(value & 0xFFFF)


def line(k, x0, y0, x1, y1, color):
    """Bresenham 画线（含两端点），逐像素写 RGB565 到 ``0x8000|(x<<7)|y``。

    全程用 ``SEL`` 数据选择（无控制发散），对齐手写 `_edge_draw_` 的误差更新顺序：
    e2=2*err；t1=e2+ay>0 则 err-=ay、x+=sx；t2=e2-ax<0 则 err+=ax、y+=sy；到终点退出。
    入参为 int 字面量或 U16 vreg；内部复制为可变寄存器，不修改调用方 vreg。
    """
    x = _u16(k, x0)
    y = _u16(k, y0)
    tx = _u16(k, x1)
    ty = _u16(k, y1)
    col = _u16(k, color)

    dx = tx - x
    sx = k.sel(-1, 1, dx < 0)        # sx = dx<0 ? -1 : 1
    ax = k.sel(0 - dx, dx, dx < 0)   # ax = |dx|
    dy = ty - y
    sy = k.sel(-1, 1, dy < 0)        # sy = dy<0 ? -1 : 1
    ay = k.sel(0 - dy, dy, dy < 0)   # ay = |dy|
    err = ax - ay

    loop = k._fresh_label("line")
    done = k._fresh_label("line_end")
    k.label(loop)
    addr = ((x << 7) | y) | k.const(0x8000)
    k.str(col, addr, 0)
    e2 = err + err
    t1 = e2 + ay
    sel_ay = k.sel(ay, k.const(0), t1 > 0)
    sel_sx = k.sel(sx, k.const(0), t1 > 0)
    err -= sel_ay
    x += sel_sx
    t2 = e2 - ax
    sel_ax = k.sel(ax, k.const(0), t2 < 0)
    sel_sy = k.sel(sy, k.const(0), t2 < 0)
    err += sel_ax
    y += sel_sy
    xeq = k.sel(1, 0, x == tx)
    yeq = k.sel(1, 0, y == ty)
    done_flag = xeq & yeq
    k.braf(done, done_flag != 0)
    k.bra(loop)
    k.label(done)
