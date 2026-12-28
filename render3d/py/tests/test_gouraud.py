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

from pygen import Kernel, U16  # noqa: E402
from components import fb, raster  # noqa: E402

import sim3d  # noqa: E402

from _workdir import workdir  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")
HAND_ASM = os.path.join(REPO, "render3d", "asm", "kernels", "tri.asm")


COLORS = [(31.0, 0.0, 0.0), (0.0, 63.0, 0.0), (0.0, 0.0, 31.0)]


def build_tri_gouraud():
    k = Kernel("tri_gouraud_gen", grid=(4, 4), warp=(2, 2))
    tid = k.tid()
    fb.clear(k, tid)
    raster.gouraud_triangle(k, (32, 110), (224, 110), (128, 16), COLORS)
    fb.refresh(k)
    k.done()
    return k


def assemble(asm_path, hex_path):
    return subprocess.run(
        [sys.executable, ASSEMBLER_PY, asm_path, hex_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ASSEMBLER,
    )


def run_hex(path, max_instr=3_000_000):
    sim3d.R = [0] * 16
    sim3d.PC = 0
    sim3d.ZF = 0
    sim3d.NF = 0
    sim3d.load_hex(path)
    sim3d.PC = sim3d.M[1]
    n = 0
    while n < max_instr:
        n += 1
        if not sim3d.step():
            break
    return list(sim3d.M), n


class TestGouraudTri(unittest.TestCase):
    def test_component_helpers(self):
        k = Kernel("g", grid=(2, 2), warp=(2, 2))
        a = k.const(1)
        f = k.as_f16(a)
        self.assertEqual(f.vtype, "F16")
        u = k.as_u16(f)
        self.assertEqual(u.vtype, U16)
        k.str(u, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        text = k.emit()
        self.assertIn("TBL", text)
        self.assertRegex(text, r"STR r\d+ r\d+ r\d+")

    def test_gouraud_triangle_requires_three_colors(self):
        k = Kernel("g")
        with self.assertRaises(Exception):
            raster.gouraud_triangle(k, (0, 0), (10, 0), (0, 10), [(0.0, 0.0, 0.0)])

    def test_gouraud_framebuffer_equals_hand_written_tri(self):
        gen_text = build_tri_gouraud().emit()
        self.assertIn(".DATA", gen_text)
        self.assertIn("VCOL : .half", gen_text)
        with workdir("test_gouraud") as td:
            gen_asm = os.path.join(td, "tri_gouraud_gen.asm")
            with open(gen_asm, "w", encoding="utf-8", newline="\n") as f:
                f.write(gen_text)
            gen_hex = os.path.join(td, "tri_gouraud_gen.hex")
            gen_proc = assemble(gen_asm, gen_hex)
            self.assertEqual(gen_proc.returncode, 0, msg=gen_proc.stderr)
            self.assertNotIn("警告", gen_proc.stderr)
            self.assertNotIn("告警", gen_proc.stderr)
            hand_hex = os.path.join(td, "tri_hand.hex")
            hand_proc = assemble(HAND_ASM, hand_hex)
            self.assertEqual(hand_proc.returncode, 0, msg=hand_proc.stderr)

            hand_mem, hand_n = run_hex(hand_hex)
            gen_mem, gen_n = run_hex(gen_hex)

        fb_hand = hand_mem[0x8000:0x10000]
        fb_gen = gen_mem[0x8000:0x10000]
        nonzero = sum(1 for v in fb_gen if v)
        distinct = len(set(v for v in fb_gen if v))
        self.assertEqual(nonzero, 8851)
        self.assertGreater(distinct, 100)          # Gouraud：多色渐变，不是平色
        diff = [i for i, (a, b) in enumerate(zip(fb_hand, fb_gen)) if a != b]
        self.assertEqual(diff, [], msg="first diffs: %r" % diff[:10])
        self.assertGreater(gen_n, 1000)


if __name__ == "__main__":
    unittest.main()
