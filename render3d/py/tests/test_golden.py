import importlib.util
import os
import subprocess
import sys
import tempfile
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
EXAMPLE = os.path.join(RENDER3D, "examples", "tri_flat_gen.py")
HAND_ASM = os.path.join(REPO, "render3d", "asm", "kernels", "tri_flat.asm")


def load_example():
    spec = importlib.util.spec_from_file_location("pygen_example_tri_flat_gen", EXAMPLE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def assemble(asm_path, hex_path):
    return subprocess.run(
        [sys.executable, ASSEMBLER_PY, asm_path, hex_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ASSEMBLER,
    )


def run_hex(path, max_instr=3_000_000):
    """重置 sim3d 的模块级状态并执行到停机，返回 (内存副本, 执行条数)。"""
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


class TestGoldenTriFlat(unittest.TestCase):
    def test_framebuffer_equals_hand_written_tri_flat(self):
        mod = load_example()
        gen_text = mod.build().emit()
        with tempfile.TemporaryDirectory() as td:
            gen_asm = os.path.join(td, "tri_flat_gen.asm")
            with open(gen_asm, "w", encoding="utf-8", newline="\n") as f:
                f.write(gen_text)
            gen_hex = os.path.join(td, "tri_flat_gen.hex")
            gen_proc = assemble(gen_asm, gen_hex)
            self.assertEqual(gen_proc.returncode, 0, msg=gen_proc.stderr)
            hand_hex = os.path.join(td, "tri_flat_hand.hex")
            hand_proc = assemble(HAND_ASM, hand_hex)
            self.assertEqual(hand_proc.returncode, 0, msg=hand_proc.stderr)

            hand_mem, hand_n = run_hex(hand_hex)
            gen_mem, gen_n = run_hex(gen_hex)

        fb_hand = hand_mem[0x8000:0x10000]
        fb_gen = gen_mem[0x8000:0x10000]
        nonzero = sum(1 for v in fb_gen if v)
        self.assertGreater(nonzero, 1000)
        diff = [i for i, (a, b) in enumerate(zip(fb_hand, fb_gen)) if a != b]
        self.assertEqual(diff, [], msg="first diffs: %r" % diff[:10])
        # 生成的程序确实执行了（避免两边都空跑）
        self.assertGreater(gen_n, 1000)


if __name__ == "__main__":
    unittest.main()
