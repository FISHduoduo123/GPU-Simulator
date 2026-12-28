"""正交投影部件（对齐 render3d/kernels/tetra.asm 的 `_vtx_proj_` 宏）。"""

from pygen.errors import BuildError
from pygen.ir import F16, U16, VReg


def _f16(k, value):
    if isinstance(value, VReg):
        if value._k is not k or value.vtype != F16:
            raise BuildError("proj: 顶点坐标必须是本 Kernel 的 F16 vreg 或 float")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BuildError("proj: 顶点坐标必须是 F16 vreg 或数值: %r" % (value,))
    return k.fconst(float(value))


def _u16(k, value):
    if isinstance(value, VReg):
        if value._k is not k or value.vtype != U16:
            raise BuildError("proj: 屏幕中心必须是本 Kernel 的 U16 vreg 或 int")
        return value
    if isinstance(value, bool) or not isinstance(value, int):
        raise BuildError("proj: 屏幕中心必须是 int: %r" % (value,))
    return k.const(value)


def ortho(k, x, y, ox=128, oy=64):
    """正交投影：``sx = ox + f2i(x)``、``sy = oy - f2i(y)``，返回 (sx, sy) 两个 U16 vreg。

    x/y 为 F16 vreg 或 float；ox/oy 为 U16 vreg 或 int（默认 128 / 64，对齐 tetra.asm 的 OX/OY）。
    """
    fx = _f16(k, x)
    fy = _f16(k, y)
    oxv = _u16(k, ox)
    oyv = _u16(k, oy)
    sx = oxv + k.f2i(fx)
    sy = oyv - k.f2i(fy)
    return sx, sy
