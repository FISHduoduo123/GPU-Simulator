#!/usr/bin/env python3
"""v0.3 示例：用 pygen 生成与手写 render3d/kernels/tetra.asm 功能等价的线框四面体。

用法：
    python render3d/examples/tetra_gen.py [输出.asm]

不给输出路径时把 `.asm` 文本打印到 stdout。
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assembler")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py")))

from pygen import Kernel                       # noqa: E402
from components import draw, proj        # noqa: E402

# 顶点（fp16，y 向上；z 保留不用）与手写 tetra.asm 的 VT 表一致
VT = [0.0, 52.0, 0.0,
      -56.0, -36.0, 40.0,
      52.0, -44.0, 28.0,
      18.0, -12.0, -52.0]

# 6 条棱：(a, b, RGB565)，顺序与手写一致
EDGES = [
    (0, 1, 0xF800),   # A→B 红
    (0, 2, 0x07E0),   # A→C 绿
    (0, 3, 0x001F),   # A→D 蓝
    (1, 2, 0xFFE0),   # B→C 黄
    (1, 3, 0xF81F),   # B→D 品红
    (2, 3, 0x07FF),   # C→D 青
]

OX, OY = 128, 64


def build():
    k = Kernel("tetra_gen", grid=(4, 4), warp=(2, 2))
    k.data("VT", VT)
    k.space("VSCR", 8)

    # 只放行 block(0,0) 的核 0，其余线程 HLT
    gid = (k.tid() | k.block_x()) | k.block_y()
    with k.if_(gid != 0):
        k.hlt()

    # 装配 + 正交投影 4 个顶点 → VSCR[2i], VSCR[2i+1]
    for i in range(4):
        # VT 为扁平 (x, y, z) 三连：顶点 i 的 x/y 在偏移 3i / 3i+1（z 保留不用）
        x = k.as_f16(k.ldr(k.address("VT"), 3 * i))
        y = k.as_f16(k.ldr(k.address("VT"), 3 * i + 1))
        sx, sy = proj.ortho(k, x, y, OX, OY)
        k.str(sx, k.address("VSCR"), 2 * i)
        k.str(sy, k.address("VSCR"), 2 * i + 1)

    # 6 条棱：每次现读端点（地址/端点都用完即死），避免长生命周期占用物理寄存器
    for a, b, color in EDGES:
        ax = k.ldr(k.address("VSCR"), 2 * a)
        ay = k.ldr(k.address("VSCR"), 2 * a + 1)
        bx = k.ldr(k.address("VSCR"), 2 * b)
        by = k.ldr(k.address("VSCR"), 2 * b + 1)
        draw.line(k, ax, ay, bx, by, color)

    k.done()
    return k


def main(argv):
    k = build()
    if len(argv) > 1:
        k.write_asm(argv[1])
        print("wrote", argv[1])
    else:
        sys.stdout.write(k.emit())


if __name__ == "__main__":
    main(sys.argv)
