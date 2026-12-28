"""背面剔除（backface culling）验证。

凸体（八棱锥）上剔除背面不应改变可见画面：culled 帧缓冲应与手写 spin.asm 逐半字相等；
同时剔除应明显减少执行的指令数（真正跳过了背面填充）。
"""
import importlib.util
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
HAND_ASM = os.path.join(REPO, "render3d", "asm", "kernels", "spin.asm")


def _workdir(tag):
    """仓库内 work/ 下的独立工作目录（已 gitignore），避开沙箱对系统临时目录的写限制。"""
    d = os.path.join(REPO, "work", "cull_test", tag)
    os.makedirs(d, exist_ok=True)
    return d


def build_spin(cull):
    """按 spin_gen 的结构构建八棱锥内核；cull 控制是否开启背面剔除。"""
    from pygen import Kernel
    from components import fb, frame, lut, solid
    k = Kernel("spin_cull", grid=(4, 4), warp=(2, 2), next_kernel="spin_cull")
    solid.emit_tables(k)
    lut.add_rotation_tables(k)
    tid = k.tid()
    fb.clear(k, tid)
    fr = frame.frame_tick(k, tid)
    solid.painter_loop(k, fr, cull=cull)
    fb.refresh(k)
    k.done()
    return k


def assemble(asm_path, hex_path):
    return subprocess.run(
        [sys.executable, ASSEMBLER_PY, asm_path, hex_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=ASSEMBLER,
    )


def run_hex(path, max_instr=10_000_000):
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


def run_kernel_text(asm_text, hex_path):
    """写 asm → 汇编成 hex → 跑，返回 (内存副本, 执行条数)。"""
    asm_path = os.path.splitext(hex_path)[0] + ".asm"
    with open(asm_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(asm_text)
    proc = assemble(asm_path, hex_path)
    assert proc.returncode == 0, proc.stderr
    return run_hex(hex_path)


class TestCull(unittest.TestCase):
    def test_culled_framebuffer_equals_hand_written(self):
        """开启剔除后，凸体帧缓冲应与手写 spin.asm 逐半字相等（背面本就被遮挡）。"""
        culled_asm = build_spin(cull=True).emit()
        culled_mem, culled_n = run_kernel_text(culled_asm, os.path.join(_workdir("fb"), "spin_cull.hex"))

        hand_hex = os.path.join(_workdir("fb"), "spin_hand.hex")
        hand_proc = assemble(HAND_ASM, hand_hex)
        self.assertEqual(hand_proc.returncode, 0, msg=hand_proc.stderr)
        hand_mem, _ = run_hex(hand_hex)

        fb_hand = hand_mem[0x8000:0x10000]
        fb_cull = culled_mem[0x8000:0x10000]

        nonzero = sum(1 for v in fb_cull if v)
        self.assertGreater(nonzero, 1000, "culled 渲染内容过少，剔除可能误删了正面")
        diff = [i for i, (a, b) in enumerate(zip(fb_hand, fb_cull)) if a != b]
        self.assertEqual(diff, [], msg="culled 与手写帧缓冲不一致，first diffs: %r" % diff[:10])
        self.assertGreater(culled_n, 1000)

    def test_culling_reduces_instruction_count(self):
        """剔除应减少指令数（跳过了背面填充），但不改变画面。"""
        unculled_mem, n_unculled = run_kernel_text(
            build_spin(cull=False).emit(), os.path.join(_workdir("instr"), "spin_nocull.hex"))
        culled_mem, n_culled = run_kernel_text(
            build_spin(cull=True).emit(), os.path.join(_workdir("instr"), "spin_cull.hex"))

        self.assertLess(n_culled, n_unculled,
                        "culled(%d) 未少于 unculled(%d)，剔除未生效" % (n_culled, n_unculled))
        self.assertGreater(n_culled, 1000)
        fb_unc = unculled_mem[0x8000:0x10000]
        fb_cul = culled_mem[0x8000:0x10000]
        self.assertEqual(fb_unc, fb_cul, "culled 与 unculled 帧缓冲不一致")


if __name__ == "__main__":
    unittest.main()
