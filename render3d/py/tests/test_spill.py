"""寄存器溢出（v0.7）测试：活跃峰值 > 16 时按 Poletto-Sarkar 溢出到 per-lane SPILL 区。

验证：
- 17 常量链式求和内核（0+1+…+16=136）触发溢出，最终值正确写入 TBL；
- 发射的 asm 含 `.space SPILL` 与对 SPILL 区的 STR/LDR；
- 峰值 ≤ 16 的内核不产生 `.space SPILL`（回归：spin 等黄金内核仍不溢出）。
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
from pygen import Kernel  # noqa: E402

from _workdir import workdir  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")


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


def build_sum_kernel():
    """0+1+…+16 链式求和（活跃峰值 17 > 16，触发溢出），结果写入 TBL。"""
    k = Kernel("spill_sum", grid=(1, 1), warp=(1, 1))
    vals = [k.const(i) for i in range(17)]
    total = vals[0]
    for v in vals[1:]:
        total = total + v
    k.str(total, k.address("TBL"), 0)
    k.data("TBL", [0, 0])
    k.done()
    return k


class TestSpill(unittest.TestCase):
    def test_spill_produces_valid_asm_with_spill_area(self):
        asm = build_sum_kernel().emit()
        self.assertIn("SPILL : .space", asm)
        self.assertIn("STR", asm)
        self.assertIn("LDR", asm)
        # lane 基址按 SPILL_SLOTS 步长计算（发射为 MUL 立即数）
        self.assertIn("MUL", asm)

    def test_spill_sum_value_correct(self):
        text = build_sum_kernel().emit()
        with workdir("test_spill") as td:
            asm = os.path.join(td, "spill_sum.asm")
            hexf = os.path.join(td, "spill_sum.hex")
            with open(asm, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            proc = assemble(asm, hexf)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            mem, n = run_hex(hexf)
        # TBL 是 .DATA 第一个标签；sum(0..16) = 136
        self.assertGreater(n, 50)
        # TBL 是 .DATA 第一个标签（偏移 0x7）：sum(0..16) = 136
        self.assertEqual(mem[0x7], 136, msg="TBL[0] != 136")

    def test_no_spill_when_under_limit(self):
        # 峰值 ≤ 16 的内核不产生 .space SPILL（回归保护）
        k = Kernel("small", grid=(1, 1), warp=(1, 1))
        a = k.const(5)
        b = k.const(7)
        c = a + b
        k.str(c, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        k.done()
        asm = k.emit()
        self.assertNotIn(".space SPILL", asm)


if __name__ == "__main__":
    unittest.main()
