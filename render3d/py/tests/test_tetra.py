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

from components import draw, proj  # noqa: E402
from pygen import BuildError, Kernel, U16  # noqa: E402

import sim3d  # noqa: E402

from _workdir import workdir  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")
HAND_ASM = os.path.join(REPO, "render3d", "asm", "kernels", "tetra.asm")

# 顶点（fp16，y 向上；z 保留不用）与手写 tetra.asm 的 VT 表一致
VT = [0.0, 52.0, 0.0,
      -56.0, -36.0, 40.0,
      52.0, -44.0, 28.0,
      18.0, -12.0, -52.0]

# 6 条棱：(a, b, RGB565)，顺序与手写一致
EDGES = [
    (0, 1, 0xF800),   # A→B 红
    (0, 2, 0x07E0),   # A→C 绿
    (0, 3, 0x001F),   # A→D 蓝
    (1, 2, 0xFFE0),   # B→C 黄
    (1, 3, 0xF81F),   # B→D 品红
    (2, 3, 0x07FF),   # C→D 青
]

OX, OY = 128, 64


def build_tetra():
    k = Kernel("tetra_gen", grid=(4, 4), warp=(2, 2))
    k.data("VT", VT)
    k.space("VSCR", 8)

    # 只放行 block(0,0) 的核 0，其余线程 HLT
    gid = (k.tid() | k.block_x()) | k.block_y()
    with k.if_(gid != 0):
        k.hlt()

    # 装配 + 正交投影 4 个顶点 → VSCR[2i], VSCR[2i+1]
    for i in range(4):
        x = k.as_f16(k.ldr(k.address("VT"), 3 * i))
        y = k.as_f16(k.ldr(k.address("VT"), 3 * i + 1))
        sx, sy = proj.ortho(k, x, y, OX, OY)
        k.str(sx, k.address("VSCR"), 2 * i)
        k.str(sy, k.address("VSCR"), 2 * i + 1)

    # 6 条棱：每次现读端点（地址/端点都用完即死），避免长生命周期占用物理寄存器
    for a, b, color in EDGES:
        ax = k.ldr(k.address("VSCR"), 2 * a)
        ay = k.ldr(k.address("VSCR"), 2 * a + 1)
        bx = k.ldr(k.address("VSCR"), 2 * b)
        by = k.ldr(k.address("VSCR"), 2 * b + 1)
        draw.line(k, ax, ay, bx, by, color)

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


class TestDrawLine(unittest.TestCase):
    def test_line_inputs_are_copied(self):
        k = Kernel("t")
        x0 = k.const(1)
        draw.line(k, x0, 2, 20, 30, 0xF800)
        text = k.emit()
        self.assertIn("STR", text)
        self.assertIn("BRAF", text)

    def test_line_rejects_bad_types(self):
        k = Kernel("t")
        with self.assertRaises(BuildError):
            draw.line(k, 1.5, 0, 10, 10, 0xF800)
        with self.assertRaises(BuildError):
            draw.line(k, 0, "x", 10, 10, 0xF800)

    def test_line_horizontal_and_vertical(self):
        for coords in ((5, 5, 60, 5), (30, 4, 30, 90), (10, 10, 10, 10)):
            k = Kernel("t")
            draw.line(k, *coords, color=0x001F)
            text = k.emit()
            self.assertIn("STR", text)  # 发射含 STR 即可


class TestTetraGolden(unittest.TestCase):
    def test_framebuffer_equals_hand_written_tetra(self):
        gen_text = build_tetra().emit()
        self.assertIn(".kernel tetra_gen :", gen_text)
        self.assertIn("VT : .half", gen_text)
        with workdir("test_tetra") as td:
            gen_asm = os.path.join(td, "tetra_gen.asm")
            with open(gen_asm, "w", encoding="utf-8", newline="\n") as f:
                f.write(gen_text)
            gen_hex = os.path.join(td, "tetra_gen.hex")
            gen_proc = assemble(gen_asm, gen_hex)
            self.assertEqual(gen_proc.returncode, 0, msg=gen_proc.stderr)
            self.assertNotIn("警告", gen_proc.stderr)
            self.assertNotIn("告警", gen_proc.stderr)
            hand_hex = os.path.join(td, "tetra_hand.hex")
            hand_proc = assemble(HAND_ASM, hand_hex)
            self.assertEqual(hand_proc.returncode, 0, msg=hand_proc.stderr)

            hand_mem, hand_n = run_hex(hand_hex)
            gen_mem, gen_n = run_hex(gen_hex)

        fb_hand = hand_mem[0x8000:0x10000]
        fb_gen = gen_mem[0x8000:0x10000]
        nonzero = sum(1 for v in fb_gen if v)
        self.assertEqual(nonzero, 458)                 # 手写 tetra 的 6 色线框共 458 像素
        distinct = {v for v in fb_gen if v}
        self.assertEqual(len(distinct), 6)             # 红/绿/蓝/黄/品红/青
        diff = [i for i, (a, b) in enumerate(zip(fb_hand, fb_gen)) if a != b]
        self.assertEqual(diff, [], msg="first diffs: %r" % diff[:10])
        self.assertGreater(gen_n, 1000)


if __name__ == "__main__":
    unittest.main()
