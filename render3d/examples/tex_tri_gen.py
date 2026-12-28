#!/usr/bin/env python3
"""纹理映射三角形示例：一个棋盘格纹理的三角形（2×2 纹理 → 红/绿/蓝/黄四色）。

用法：
    python render3d/examples/tex_tri_gen.py [输出.asm]

不给输出路径时把 `.asm` 文本打印到 stdout。
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assembler")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py")))

from pygen import Kernel                       # noqa: E402
from components import fb, raster              # noqa: E402

# 2×2 棋盘格纹理（RGB565）：(0,0)红 (1,0)绿 (0,1)蓝 (1,1)黄
TEX = [0xF800, 0x07E0, 0x001F, 0xFFE0]

# 三角形顶点（屏幕坐标）与对应纹理坐标（覆盖 2×2 整张纹理）
TRI = [(20, 110), (230, 110), (125, 20)]
UVS = [(0.0, 0.0), (2.0, 0.0), (1.0, 2.0)]


def build():
    k = Kernel("tex_tri", grid=(4, 4), warp=(2, 2), next_kernel="tex_tri")
    k.data("TEX", TEX)
    tid = k.tid()
    fb.clear(k, tid)
    raster.textured_triangle(k, *TRI, uvs=UVS, texture="TEX", tex_w=2, tex_h=2)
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
