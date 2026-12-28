"""Z 缓冲（4bit 深度）验证。

深度约定：数值越大越近（0 = 最远/未写，15 = 最近）；新深度 > 已存深度 才通过。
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
from pygen import Kernel, U16  # noqa: E402

import sim3d  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")


def _workdir(tag):
    d = os.path.join(REPO, "work", "zbuf_test", tag)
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


class TestZbuffer(unittest.TestCase):
    def test_write_depth_semantics_and_packing(self):
        """直接测 zbuffer.write：深度测试语义 + 同一半字 4 槽位互不破坏。"""
        k = Kernel("z_write")
        zbuffer.alloc(k)
        zbuffer.clear(k)
        a0 = k.const(0x8000)   # p=0 → ZBUF 半字 0 槽 0
        a1 = k.const(0x8001)   # p=1 → ZBUF 半字 0 槽 4
        zbuffer.write(k, a0, 5, 0xF800)    # 红 depth5 → 通过
        zbuffer.write(k, a1, 10, 0x07E0)   # 绿 depth10 → 通过（同半字另一槽）
        zbuffer.write(k, a0, 7, 0x001F)    # 蓝 depth7 > 5 → 覆盖
        zbuffer.write(k, a1, 8, 0xFFE0)    # 黄 depth8 < 10 → 拒绝
        k.done()
        mem = _run(k, "write")
        self.assertEqual(mem[0x8000], 0x001F)   # 蓝（7>5 覆盖红）
        self.assertEqual(mem[0x8001], 0x07E0)   # 绿（8<10 被拒，黄未写入）

    def test_write_rejects_out_of_range_depth(self):
        k = Kernel("z_range")
        zbuffer.alloc(k)
        with self.assertRaises(Exception):
            zbuffer.write(k, k.const(0x8000), 16, 0xF800)

    def test_nearer_wins_when_drawn_second(self):
        """远三角形（depth=5）先画，近三角形（depth=10）后画 → 近的覆盖远的。"""
        k = Kernel("z_near_second")
        zbuffer.alloc(k)
        zbuffer.clear(k)
        raster.flat_triangle(k, (20, 110), (230, 110), (125, 20), 0x07E0, depth=5)
        raster.flat_triangle(k, (20, 110), (230, 110), (125, 20), 0xF800, depth=10)
        k.done()
        mem = _run(k, "near_second")
        fb = mem[0x8000:0x10000]
        nz = {v for v in fb if v}
        self.assertGreater(sum(1 for v in fb if v), 1000)
        self.assertEqual(nz, {0xF800})

    def test_farther_rejected_when_drawn_second(self):
        """近三角形（depth=10）先画，远三角形（depth=5）后画 → 远的被拒绝，近的保留。"""
        k = Kernel("z_far_second")
        zbuffer.alloc(k)
        zbuffer.clear(k)
        raster.flat_triangle(k, (20, 110), (230, 110), (125, 20), 0xF800, depth=10)
        raster.flat_triangle(k, (20, 110), (230, 110), (125, 20), 0x07E0, depth=5)
        k.done()
        mem = _run(k, "far_second")
        fb = mem[0x8000:0x10000]
        nz = {v for v in fb if v}
        self.assertGreater(sum(1 for v in fb if v), 1000)
        self.assertEqual(nz, {0xF800})

    def test_equal_depth_keeps_first(self):
        """相同深度（都 depth=7）：新深度 > 已存深度 才通过 → 相等时不覆盖。"""
        k = Kernel("z_equal")
        zbuffer.alloc(k)
        zbuffer.clear(k)
        raster.flat_triangle(k, (20, 110), (230, 110), (125, 20), 0xF800, depth=7)
        raster.flat_triangle(k, (20, 110), (230, 110), (125, 20), 0x07E0, depth=7)
        k.done()
        mem = _run(k, "equal")
        fb = mem[0x8000:0x10000]
        nz = {v for v in fb if v}
        self.assertEqual(nz, {0xF800})


if __name__ == "__main__":
    unittest.main()
