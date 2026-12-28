#!/usr/bin/env python3
"""Z 缓冲示例：两个重叠三角形，近（红，depth=10）先画、远（绿，depth=5）后画。

没有 Z 缓冲时后画的绿会盖住红；有 Z 缓冲时远的被拒绝，红保留。

用法：
    python render3d/examples/zbuf_gen.py [输出.asm]

不给输出路径时把 `.asm` 文本打印到 stdout。
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assembler")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py")))

from pygen import Kernel                          # noqa: E402
from components import fb, raster, zbuffer         # noqa: E402

TRI = [(20, 110), (230, 110), (125, 20)]


def build():
    k = Kernel("zbuf_demo", grid=(4, 4), warp=(2, 2), next_kernel="zbuf_demo")
    tid = k.tid()
    zbuffer.alloc(k)
    zbuffer.clear(k)
    fb.clear(k, tid)
    raster.flat_triangle(k, *TRI, color=0xF800, depth=10)   # 红 近（先画）
    raster.flat_triangle(k, *TRI, color=0x07E0, depth=5)    # 绿 远（后画，应被拒绝）
    fb.refresh(k)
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
