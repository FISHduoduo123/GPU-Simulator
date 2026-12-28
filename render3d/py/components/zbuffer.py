"""Z 缓冲部件：4bit 深度（16 级），256×128 像素 = 8192 半字。

布局（与帧缓冲地址同构）：
- 像素线性索引 p = (x<<7)|y，帧缓冲地址 = 0x8000 | p
- ZBUF 每半字存 4 个像素的 4bit 深度：半字 = p>>2，槽位 = (p&3)<<2
- 深度约定：数值越大越近（0 = 最远/未写，15 = 最近）
- 深度测试：新深度 > 已存深度 才通过；通过则写颜色并把 Z 更新为新深度

ZBUF 占 8192 半字，放在代码/数据区（帧缓冲 0x8000–0xFFFF 之外）。
"""

from pygen.errors import BuildError
from pygen.ir import U16, VReg

ZBUF_WORDS = 8192
DEPTH_MAX = 15


def alloc(k, name="ZBUF"):
    """声明 Z 缓冲数据表（``.space 8192``）。"""
    if not isinstance(name, str) or not name.isidentifier():
        raise BuildError("zbuffer.alloc: 数据表名必须是合法标识符: %r" % (name,))
    if any(d.name == name for d in k.data_items):
        raise BuildError("zbuffer.alloc: 数据表 %r 已存在" % name)
    k.space(name, ZBUF_WORDS)


def clear(k, name="ZBUF"):
    """清 Z 缓冲：8192 半字全写 0（最远/未写），结束 SYNC。"""
    base = k.address(name)
    zero = k.const(0)
    cnt = k.const(0)
    limit = k.const(ZBUF_WORDS)
    one = k.const(1)
    with k.while_(cnt != limit):
        k.str(zero, base, cnt)
        cnt += one
    k.sync()


def _depth(k, value):
    if isinstance(value, VReg):
        if value._k is not k or value.vtype != U16:
            raise BuildError("zbuffer: 深度必须是本 Kernel 的 U16 vreg 或 int")
        return value
    if isinstance(value, bool) or not isinstance(value, int):
        raise BuildError("zbuffer: 深度必须是 0..15 的 int 或 U16 vreg: %r" % (value,))
    if not (0 <= value <= DEPTH_MAX):
        raise BuildError("zbuffer: 深度必须在 0..15: %d" % value)
    return k.const(value)


def _color(k, value):
    if isinstance(value, VReg):
        if value._k is not k or value.vtype != U16:
            raise BuildError("zbuffer: 颜色必须是本 Kernel 的 U16 vreg 或 int")
        return value
    if isinstance(value, bool) or not isinstance(value, int):
        raise BuildError("zbuffer: 颜色必须是 RGB565 int 或 U16 vreg: %r" % (value,))
    return k.const(value & 0xFFFF)


def write(k, addr, depth, color, name="ZBUF"):
    """对帧缓冲像素地址 ``addr`` 做 4bit 深度测试：通过才写颜色并更新 Z。

    addr  : U16 vreg（帧缓冲地址 ``0x8000 | (x<<7) | y``）
    depth : U16 vreg 或 int（0..15，越大越近）
    color : RGB565 int 或 U16 vreg
    """
    if not isinstance(addr, VReg) or addr._k is not k or addr.vtype != U16:
        raise BuildError("zbuffer.write: addr 必须是本 Kernel 的 U16 vreg")
    dv = _depth(k, depth)
    col = _color(k, color)

    p = addr & k.const(0x7FFF)                       # 像素线性索引
    zw = k.address(name) + (p >> k.const(2))         # Z 半字地址
    shift = (p & k.const(3)) << k.const(2)           # 4bit 槽位
    old = k.ldr(zw, k.const(0))
    stored = (old >> shift) & k.const(DEPTH_MAX)
    with k.if_(dv > stored):
        k.str(col, addr, k.const(0))
        # 槽位替换：old + (dv − stored)<<shift（dv > stored 保证各槽位和 ≤15，无进位）
        delta = (dv - stored) << shift
        k.str(old + delta, zw, k.const(0))
