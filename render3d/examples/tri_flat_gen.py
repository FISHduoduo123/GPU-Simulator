#!/usr/bin/env python3
"""v0.1 示例：用 pygen 生成与手写 render3d/kernels/tri_flat.asm 功能等价的 tri_flat。

用法：
    python render3d/examples/tri_flat_gen.py [输出.asm]

不给输出路径时把 `.asm` 文本打印到 stdout。
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assembler")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py")))

from pygen import Kernel                       # noqa: E402
from components import fb, raster        # noqa: E402


def build():
    k = Kernel("tri_flat_gen", grid=(4, 4), warp=(2, 2))
    tid = k.tid()
    fb.clear(k, tid)
    raster.flat_triangle(k, (32, 110), (224, 110), (128, 16), color=0x07E0)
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
