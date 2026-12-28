"""纹理映射三角形（textured_triangle）验证。

textured_triangle：在 gouraud 光栅化骨架上，把「插值颜色」换成「插值 (u,v) → 采样 RGB565 纹理」。
- 1×1 纹理：整片三角形用同一颜色 → 验证整条路径
- 2×2 纹理：区域覆盖 4 色 → 验证采样覆盖全部 texel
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

from components import raster  # noqa: E402
from pygen import Kernel  # noqa: E402

import sim3d  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")


def _workdir(tag):
    d = os.path.join(REPO, "work", "tex_test", tag)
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


class TestTexturedSolid(unittest.TestCase):
    def test_single_texel_fills_triangle(self):
        """1×1 纹理（单色 0xF800）→ 三角形区域全是该颜色。"""
        k = Kernel("tex_solid")
        k.data("TEX", [0xF800])
        raster.textured_triangle(
            k, (10, 100), (200, 100), (100, 20),
            uvs=[(0.0, 0.0), (1.0, 0.0), (0.5, 1.0)],
            texture="TEX", tex_w=1, tex_h=1)
        k.done()
        mem = _run(k, "solid")
        fb = _fb(mem)
        nz = [v for v in fb if v]
        self.assertGreater(len(nz), 1000)
        self.assertEqual(set(nz), {0xF800})


class TestTexturedChecker(unittest.TestCase):
    def test_2x2_texture_samples_all_four_colors(self):
        """2×2 纹理（红/绿/蓝/黄）→ 三角形区域出现全部 4 种颜色。"""
        k = Kernel("tex_checker")
        k.data("TEX", [0xF800, 0x07E0, 0x001F, 0xFFE0])   # (0,0)红 (1,0)绿 (0,1)蓝 (1,1)黄
        raster.textured_triangle(
            k, (20, 110), (230, 110), (125, 20),
            uvs=[(0.0, 0.0), (2.0, 0.0), (1.0, 2.0)],
            texture="TEX", tex_w=2, tex_h=2)
        k.done()
        mem = _run(k, "checker")
        fb = _fb(mem)
        colors = {v for v in fb if v}
        self.assertEqual(colors, {0xF800, 0x07E0, 0x001F, 0xFFE0})


if __name__ == "__main__":
    unittest.main()
