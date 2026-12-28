"""透视投影（persp）验证。

透视投影把 3D 顶点投影到 2D 屏幕：sx = ox + f2i(x·d/z)、sy = oy − f2i(y·d/z)。
用 pygen 的 hrecip + hfma + f2i 原语实现；与手写公式逐项对应。
"""
import os
import subprocess
import sys
import shutil
import unittest

PY = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RENDER3D = os.path.abspath(os.path.join(PY, ".."))
REPO = os.path.abspath(os.path.join(RENDER3D, ".."))
ASSEMBLER = os.path.join(REPO, "assembler")
sys.path.insert(0, ASSEMBLER)
sys.path.insert(0, PY)
sys.path.insert(0, RENDER3D)

from components import proj  # noqa: E402
from pygen import BuildError, Kernel, U16  # noqa: E402

import sim3d  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")


def _workdir(tag):
    d = os.path.join(REPO, "work", "persp_test", tag)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    return d


def _run(k, tag):
    """编译内核并跑到 DONE，返回内存副本。"""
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


class TestPerspTypes(unittest.TestCase):
    def test_rejects_bad_types(self):
        k = Kernel("t")
        with self.assertRaises(BuildError):
            proj.persp(k, 1.0, 0.0, "z", 64.0)   # z 不是数值/vreg
        with self.assertRaises(BuildError):
            proj.persp(k, True, 0.0, 1.0, 64.0)   # x 是 bool
        with self.assertRaises(BuildError):
            proj.persp(k, 1.0, 0.0, 1.0, "d")     # d 不是数值/vreg
        with self.assertRaises(BuildError):
            proj.persp(k, 1.0, 0.0, 1.0, 64.0, 128, "oy")   # oy 不是数值/vreg

    def test_emits_hrecip_hfma_hcvt(self):
        k = Kernel("t")
        proj.persp(k, 1.0, 0.0, 1.0, 64.0)
        text = k.emit()
        self.assertIn("HRECIP", text)
        self.assertIn("HFMA", text)
        self.assertIn("HCVT", text)


class TestPerspValue(unittest.TestCase):
    def test_persp_value_linear(self):
        """x=1, y=0, z=1, d=64, ox=128, oy=64 → sx=192, sy=64。"""
        k = Kernel("persp_test")
        x = k.fconst(1.0)
        y = k.fconst(0.0)
        z = k.fconst(1.0)
        sx, sy = proj.persp(k, x, y, z, 64.0)
        k.str(sx, k.const(0x8000), k.const(0))
        k.str(sy, k.const(0x8001), k.const(0))
        k.done()
        mem = _run(k, "linear")
        self.assertEqual(mem[0x8000], 192)
        self.assertEqual(mem[0x8001], 64)

    def test_persp_shrinks_with_distance(self):
        """z 加倍，投影坐标应缩小到原来的一半。"""
        k = Kernel("persp_test")
        x = k.fconst(1.0)
        y = k.fconst(0.0)
        z1 = k.fconst(1.0)
        z2 = k.fconst(2.0)
        sx1, sy1 = proj.persp(k, x, y, z1, 64.0)
        sx2, sy2 = proj.persp(k, x, y, z2, 64.0)
        k.str(sx1, k.const(0x8000), k.const(0))
        k.str(sx2, k.const(0x8001), k.const(0))
        k.done()
        mem = _run(k, "shrink")
        self.assertEqual(mem[0x8000], 192)   # z=1: sx=128+64=192
        self.assertEqual(mem[0x8001], 160)   # z=2: sx=128+32=160


if __name__ == "__main__":
    unittest.main()
