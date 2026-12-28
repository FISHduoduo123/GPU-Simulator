"""纹理三角形支持 Z 缓冲（4bit 深度）的集成验证。

纹理三角形的像素写入支持可选 depth 参数：给出时逐像素走 Z 缓冲
（新深度 > 已存深度才写），depth=None 保持直写行为（golden 不受影响）。

Gouraud 暂不支持 depth：其像素循环峰值活跃 12 个寄存器，再加 Z 测试临时量
超过 16 个物理寄存器，pygen spill 对循环携带值不收敛（已知局限）。
"""
import os
import shutil
import subprocess
import sys
import unittest

PY = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RENDER3D = os.path.abspath(os.path.join(PY, ".."))
REPO = os.path.abspath(os.path.join(RENDER3D, ".."))
ASSEMBLER = os.path.join(REPO, "assembler")
sys.path.insert(0, ASSEMBLER)
sys.path.insert(0, PY)
sys.path.insert(0, RENDER3D)

from components import raster, zbuffer  # noqa: E402
from pygen import Kernel  # noqa: E402

import sim3d  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")

TRI = [(20, 110), (230, 110), (125, 20)]


def _workdir(tag):
    d = os.path.join(REPO, "work", "zbuf_integration", tag)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    return d


def _run(k, tag):
    d = _workdir(tag)
    asm_path = os.path.join(d, k.name + ".asm")
    hex_path = os.path.join(d, k.name + ".hex")
    k.write_asm(asm_path)
    proc = subprocess.run(
        [sys.executable, ASSEMBLER_PY, asm_path, hex_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=ASSEMBLER)
    assert proc.returncode == 0, proc.stderr
    sim3d.R = [0] * 16
    sim3d.PC = 0
    sim3d.ZF = 0
    sim3d.NF = 0
    sim3d.load_hex(hex_path)
    sim3d.PC = sim3d.M[1]
    for _ in range(5_000_000):
        if not sim3d.step():
            break
    return list(sim3d.M)


def _fb(mem):
    return mem[0x8000:0x10000]


class TestGouraudNoDepth(unittest.TestCase):
    def test_gouraud_rejects_depth(self):
        """Gouraud 像素循环寄存器已满，暂不支持 depth（显式拒绝，不留崩溃 API）。"""
        k = Kernel("gouraud_nodepth")
        with self.assertRaises(TypeError):
            raster.gouraud_triangle(k, *TRI, colors=[(31, 0, 0)] * 3,
                                    prefix="g", depth=10)


class TestTexturedZbuffer(unittest.TestCase):
    def test_nearer_wins_when_drawn_second(self):
        """纹理近（depth=10 红）先画，远（depth=5 蓝）后画 → 蓝被拒绝，红保留。"""
        k = Kernel("tex_z")
        zbuffer.alloc(k)
        zbuffer.clear(k)
        k.data("TEX", [0xF800])
        raster.textured_triangle(k, *TRI, uvs=[(0.0, 0.0), (1.0, 0.0), (0.5, 1.0)],
                                 texture="TEX", tex_w=1, tex_h=1, prefix="tznear", depth=10)
        raster.textured_triangle(k, *TRI, uvs=[(0.0, 0.0), (1.0, 0.0), (0.5, 1.0)],
                                 texture="TEX", tex_w=1, tex_h=1, prefix="tzfar", depth=5)
        k.done()
        mem = _run(k, "tex_near_second")
        fb = _fb(mem)
        nz = {v for v in fb if v}
        self.assertGreater(sum(1 for v in fb if v), 1000)
        self.assertEqual(nz, {0xF800})

    def test_depth_none_direct_write(self):
        """depth=None 直写：能跑出红（回归，不影响直写行为）。"""
        k = Kernel("tex_none")
        zbuffer.alloc(k)
        zbuffer.clear(k)
        k.data("TEX", [0xF800])
        raster.textured_triangle(k, *TRI, uvs=[(0.0, 0.0), (1.0, 0.0), (0.5, 1.0)],
                                 texture="TEX", tex_w=1, tex_h=1, prefix="tnone", depth=None)
        k.done()
        mem = _run(k, "tex_none")
        fb = _fb(mem)
        nz = {v for v in fb if v}
        self.assertGreater(sum(1 for v in fb if v), 1000)
        self.assertEqual(nz, {0xF800})


if __name__ == "__main__":
    unittest.main()
