"""帧缓冲 / 显示控制部件：协作清屏（CLEAR）与上屏刷新（REFRESH）。

语义对齐 render3d/kernels/tri_flat.asm 的手写实现：
  - 显存 0x8000..0xFFFF 映射 256x128 RGB565：addr = 0x8000 | (x<<7) | y
  - 控制端口 0x0000：bit0 = REFRESH（写 1 触发上屏）
"""

from pygen.errors import BuildError
from pygen.ir import U16, VReg

FB_BASE = 0x8000
FB_WORDS = 0x8000                 # 显存半字数 32768
THREADS = 16
WORDS_PER_THREAD = FB_WORDS // THREADS   # 2048


def clear(k, tid):
    """16 线程协作清屏：每线程写 2048 个半字 0，地址步长 16 半字，结束 SYNC。

    tid: ``k.tid()`` 返回的 warp_thread_id（U16 VReg）。
    每线程首地址偏移 = ``(tid>>8) + ((tid&255)<<1) + (block_x<<2) + (block_y<<3)``。
    """
    if not isinstance(tid, VReg) or tid._k is not k or tid.vtype != U16:
        raise BuildError("fb.clear: tid 必须是本 Kernel 的 U16 VReg（k.tid()）")
    zero = k.const(0)
    lo = tid & 255
    hi = tid >> 8
    off = (hi + (lo << 1)) + (k.block_x() << 2) + (k.block_y() << 3)
    addr = k.const(FB_BASE) + off
    cnt = k.const(0)
    limit = k.const(WORDS_PER_THREAD)
    step = k.const(THREADS)
    one = k.const(1)
    with k.while_(cnt != limit):
        k.str(zero, addr, 0)
        addr += step
        cnt += one
    k.sync()


def refresh(k):
    """写显存控制端口 0x0000 = 1（REFRESH，0→1 边沿触发上屏）。"""
    one = k.const(1)
    zero = k.const(0)
    k.str(one, zero, 0)


def rearm(k):
    """重臂 REFRESH：写 0x0000 = 0（0→1 边沿才触发上屏，每帧开头调用）。"""
    zero = k.const(0)
    k.str(zero, zero, 0)
