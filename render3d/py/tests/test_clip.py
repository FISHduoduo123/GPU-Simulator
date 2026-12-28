"""屏幕裁剪（screen clipping）验证。

像素地址 addr = 0x8000 | (x<<7) | y 要求 x∈[0,255]、y∈[0,127]；越界会环绕写到错误地址。
裁剪后：三角形整体越界时帧缓冲应为空（不写任何像素）；屏幕内三角形应正常绘制（裁剪为无操作）。
"""
import os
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

import sim3d  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")


def _workdir(tag):
    d = os.path.join(REPO, "work", "clip_test", tag)
    os.makedirs(d, exist_ok=True)
    return d


def _run(k, tag):
    d = _workdir(tag)
    asm_path = os.path.join(d, k.name + ".asm")
    hex_path = os.path.join(d, k.name + ".hex")
    k.write_asm(asm_path)
    proc = subprocess.run(
        [sys.executable, ASSEMBLER_PY, asm_path, hex_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ASSEMBLER)
    assert proc.returncode == 0, proc.stderr
    sim3d.R = [0] * 16
    sim3d.PC = 0
    sim3d.ZF = 0
    sim3d.NF = 0
    sim3d.load_hex(hex_path)
    sim3d.PC = sim3d.M[1]
    n = 0
    while n < 5_000_000:
        n += 1
        if not sim3d.step():
            break
    return list(sim3d.M)


def _build_flat(tri, color=0x07E0, name="clip_flat"):
    from pygen import Kernel
    from components import fb, raster
    k = Kernel(name, grid=(4, 4), warp=(2, 2))
    tid = k.tid()
    fb.clear(k, tid)
    raster.flat_triangle(k, tri[0], tri[1], tri[2], color=color)
    fb.refresh(k)
    k.done()
    return k


def _build_gouraud(tri, colors, name="clip_gouraud"):
    from pygen import Kernel
    from components import fb, raster
    k = Kernel(name, grid=(4, 4), warp=(2, 2))
    tid = k.tid()
    fb.clear(k, tid)
    raster.gouraud_triangle(k, tri[0], tri[1], tri[2], colors=colors)
    fb.refresh(k)
    k.done()
    return k


_RGB = ((31.0, 0.0, 0.0), (0.0, 31.0, 0.0), (0.0, 0.0, 31.0))


class TestClip(unittest.TestCase):
    def test_flat_offscreen_y_empty(self):
        """三角形整体在屏幕下方（y>127）：裁剪后帧缓冲应为空。"""
        mem = _run(_build_flat(((10, 200), (100, 200), (50, 300))), "flat_offy")
        self.assertEqual(sum(1 for v in mem[0x8000:0x10000] if v), 0,
                         "越界(Y)三角形不应写任何像素")

    def test_flat_offscreen_x_empty(self):
        """三角形整体在屏幕右方（x>255）：裁剪后帧缓冲应为空。"""
        mem = _run(_build_flat(((300, 10), (400, 10), (350, 100))), "flat_offx")
        self.assertEqual(sum(1 for v in mem[0x8000:0x10000] if v), 0,
                         "越界(X)三角形不应写任何像素")

    def test_flat_onscreen_still_draws(self):
        """屏幕内三角形应正常绘制（裁剪对屏内三角形是无操作）。"""
        mem = _run(_build_flat(((32, 110), (224, 110), (128, 16))), "flat_on")
        self.assertGreater(sum(1 for v in mem[0x8000:0x10000] if v), 1000,
                           "屏幕内三角形应被绘制")

    def test_gouraud_offscreen_empty(self):
        """Gouraud 三角形整体越界：裁剪后帧缓冲应为空。"""
        mem = _run(_build_gouraud(((10, 200), (100, 200), (50, 300)), _RGB), "gouraud_off")
        self.assertEqual(sum(1 for v in mem[0x8000:0x10000] if v), 0,
                         "越界 Gouraud 三角形不应写任何像素")

    def test_gouraud_onscreen_still_draws(self):
        """屏幕内 Gouraud 三角形应正常绘制。"""
        mem = _run(_build_gouraud(((32, 110), (224, 110), (128, 16)), _RGB), "gouraud_on")
        self.assertGreater(sum(1 for v in mem[0x8000:0x10000] if v), 1000,
                           "屏幕内 Gouraud 三角形应被绘制")


if __name__ == "__main__":
    unittest.main()
