"""帧循环部件：帧计数（仅全局 tid==0 的线程 +1）与帧号读取。

对齐 render3d/kernels/spin.asm：
  - `FRAME` 为 `.DATA` 中 1 个半字的帧计数器（raw bits，整数语义）
  - `frame_tick` 对应 `LDI 1; SUB tid,0; SEL EQ?1:0; LDR FRAME; ADD; STR FRAME`
  - 自链下一帧由 ``Kernel(name, ..., next_kernel=name)`` 生成 `.CONFIG next_kernel`
"""

from pygen.errors import BuildError
from pygen.ir import U16, VReg


def global_tid(k, tid):
    """全局线程序号 0..15：``(tid>>8) + ((tid&255)<<1) + (block_x<<2) + (block_y<<3)``。"""
    if not isinstance(tid, VReg) or tid._k is not k or tid.vtype != U16:
        raise BuildError("frame: tid 必须是本 Kernel 的 U16 VReg（k.tid()）")
    return ((tid >> 8) + ((tid & 255) << 1)) + (k.block_x() << 2) + (k.block_y() << 3)


def frame_tick(k, tid, name="FRAME"):
    """帧计数器 +1：仅全局 tid==0 的线程加 1，其余加 0（无分歧）。

    ``name`` 在 `.DATA` 中不存在时自动 ``.space 1`` 创建；返回当前（自增后的）帧号 U16 vreg。
    """
    if not any(d.name == name for d in k.data_items):
        k.space(name, 1)
    gid = global_tid(k, tid)
    inc = k.sel(k.const(1), k.const(0), gid == 0)
    cur = k.ldr(k.address(name), 0)
    new = cur + inc
    k.str(new, k.address(name), 0)
    return new


def frame_read(k, name="FRAME"):
    """读取帧计数器（LDR）。"""
    if not any(d.name == name for d in k.data_items):
        raise BuildError("frame_read: 帧计数器 %r 尚未创建（先调用 frame_tick 或 k.space）" % name)
    return k.ldr(k.address(name), 0)
