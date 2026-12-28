#!/usr/bin/env python3
"""v0.4 示例：用 pygen 生成与手写 render3d/kernels/spin.asm 功能等价的八棱锥双轴旋转 + Gouraud 填充。

用法：
    python render3d/examples/spin_gen.py [输出.asm]

不给输出路径时把 `.asm` 文本打印到 stdout。
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assembler")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py")))

from pygen import Kernel                       # noqa: E402
from components import fb, frame, lut, solid  # noqa: E402


def build():
    k = Kernel("spin", grid=(4, 4), warp=(2, 2), next_kernel="spin")
    solid.emit_tables(k)
    lut.add_rotation_tables(k)
    tid = k.tid()
    fb.clear(k, tid)
    fr = frame.frame_tick(k, tid)
    solid.painter_loop(k, fr)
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
