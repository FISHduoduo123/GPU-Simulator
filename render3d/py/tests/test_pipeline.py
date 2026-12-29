"""pipeline 阶段可选性验证。

缺省 pipeline.frame 与显式完整组装逐字节一致（golden 经 test_spin 传递）；
各开关独立控制对应阶段的发射；非法组合 / 非 bool 入参抛 BuildError。
"""
import os
import re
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

from components import fb, frame, lut, pipeline, solid  # noqa: E402
from pygen import Kernel  # noqa: E402
from pygen.errors import BuildError  # noqa: E402

import sim3d  # noqa: E402

from _workdir import workdir  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")


def _kernel(name="spin_pipe"):
    k = Kernel(name, grid=(4, 4), warp=(2, 2), next_kernel=name)
    solid.emit_tables(k)
    lut.add_rotation_tables(k)
    return k


def build(**opts):
    """pipeline.frame 组装（缺省 + 覆盖 opts）。"""
    k = _kernel()
    pipeline.frame(k, k.tid(), **opts)
    k.done()
    return k


def build_explicit():
    """显式完整组装（= pipeline.frame 缺省）：clear+rearm+tick+painter_loop+refresh。"""
    k = _kernel()
    tid = k.tid()
    fb.clear(k, tid)
    fb.rearm(k)
    fr = frame.frame_tick(k, tid)
    solid.painter_loop(k, fr)
    fb.refresh(k)
    k.done()
    return k


def assemble_run(text, tag, pre_run=None):
    """写 asm → 汇编 → sim3d 跑到 DONE；返回 (内存副本, 指令数, FRAME 地址)。

    pre_run(sim3d)：load_hex 之后、执行之前回调（用于预写显存哨兵）。
    """
    with workdir("pipeline_" + tag) as td:
        asm = os.path.join(td, "k.asm")
        hexf = os.path.join(td, "k.hex")
        with open(asm, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        proc = subprocess.run(
            [sys.executable, ASSEMBLER_PY, asm, hexf],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=ASSEMBLER)
        assert proc.returncode == 0, proc.stderr
        sim3d.R = [0] * 16
        sim3d.PC = 0
        sim3d.ZF = 0
        sim3d.NF = 0
        sim3d.load_hex(hexf)
        sim3d.PC = sim3d.M[1]
        if pre_run is not None:
            pre_run(sim3d)
        n = 0
        while n < 10_000_000:
            n += 1
            if not sim3d.step():
                break
        mem = list(sim3d.M)
        m = re.search(r"\|\s*FRAME\s*\|\s*([0-9A-Fa-f]{4})\s*\|", proc.stdout)
        faddr = int(m.group(1), 16) if m else None
    return mem, n, faddr


def fb_of(mem):
    return mem[0x8000:0x10000]


class TestPipelineDefault(unittest.TestCase):
    def test_default_asm_matches_explicit_composition(self):
        """缺省 pipeline.frame 与显式完整组装逐字节一致（golden 经 test_spin 传递）。"""
        self.assertEqual(build().emit(), build_explicit().emit())


class TestPipelineStages(unittest.TestCase):
    def test_clear_false_preserves_sentinel(self):
        """clear=False：跑前写入空白像素的哨兵值在跑完仍保留（未清屏）。"""
        def plant(sim):
            sim.M[0x8000] = 0x1234          # (x=0,y=0) 角落，八棱锥不覆盖
        mem, _, _ = assemble_run(build(clear=False).emit(), "clear_off", pre_run=plant)
        self.assertEqual(mem[0x8000], 0x1234, "clear=False 不应清掉哨兵")

    def test_tick_false_keeps_frame_zero(self):
        """tick=False：FRAME 不自增（保持 0）；缺省 tick=True 会自增到 1。"""
        mem_off, _, faddr = assemble_run(build(tick=False).emit(), "tick_off")
        self.assertIsNotNone(faddr)
        self.assertEqual(mem_off[faddr], 0, "tick=False 后 FRAME 应为 0")
        mem_on, _, faddr_on = assemble_run(build(tick=True).emit(), "tick_on")
        self.assertEqual(mem_on[faddr_on], 1, "缺省 tick=True 后 FRAME 应为 1")

    def test_refresh_false_skips_ctrl_write(self):
        """refresh=False：不写 0x0000=1（控制端口保持 rearm 写入的 0）；缺省写 1。"""
        mem_off, _, _ = assemble_run(build(refresh=False).emit(), "refresh_off")
        self.assertEqual(mem_off[0], 0, "refresh=False 后 0x0000 应为 0")
        mem_on, _, _ = assemble_run(build(refresh=True).emit(), "refresh_on")
        self.assertEqual(mem_on[0], 1, "refresh=True 后 0x0000 应为 1")

    def test_raster_false_blank(self):
        """raster=False：清屏后无填充，帧缓冲全零。"""
        mem, _, _ = assemble_run(build(raster=False).emit(), "raster_off")
        self.assertTrue(all(v == 0 for v in fb_of(mem)), "raster=False 帧缓冲应为全零")

    def test_sort_false_changes_draw_order(self):
        """sort=False：按 FACETAB 原序画，帧缓冲非空且与缺省（排序后）不同。"""
        mem_def, _, _ = assemble_run(build().emit(), "sort_default")
        mem_nos, _, _ = assemble_run(build(sort=False).emit(), "sort_off")
        self.assertGreater(sum(1 for v in fb_of(mem_nos) if v), 100, "sort=False 帧缓冲不应为空")
        self.assertNotEqual(fb_of(mem_def), fb_of(mem_nos), "sort=False 画序应与缺省不同")

    def test_cull_passthrough_reduces_instructions(self):
        """cull=True 透传：指令数少于未剔除，且凸体可见画面不变。"""
        mem_c, n_c, _ = assemble_run(build(cull=True).emit(), "cull_on")
        mem_u, n_u, _ = assemble_run(build(cull=False).emit(), "cull_off")
        self.assertLess(n_c, n_u, "cull=True 指令数应少于 cull=False")
        self.assertEqual(fb_of(mem_c), fb_of(mem_u), "凸体剔除背面不改变可见画面")


class TestPipelineValidation(unittest.TestCase):
    def test_raster_requires_project(self):
        k = _kernel()
        with self.assertRaises(BuildError):
            pipeline.frame(k, k.tid(), project=False, raster=True)

    def test_sort_requires_project(self):
        k = _kernel()
        with self.assertRaises(BuildError):
            pipeline.frame(k, k.tid(), project=False, sort=True)

    def test_non_bool_flag_rejected(self):
        k = _kernel()
        with self.assertRaises(BuildError):
            pipeline.frame(k, k.tid(), clear=1)      # int 非 bool

    def test_bad_tid_rejected(self):
        k = _kernel()
        with self.assertRaises(BuildError):
            pipeline.frame(k, 123)                    # 非 VReg


class TestPipelineInstructionCount(unittest.TestCase):
    def test_fewer_stages_fewer_instructions(self):
        """阶段越少指令越少：缺省 > raster=False > 仅生命周期阶段。"""
        _, n_full, _ = assemble_run(build().emit(), "mono_full")
        _, n_noraster, _ = assemble_run(build(raster=False).emit(), "mono_noraster")
        _, n_life, _ = assemble_run(
            build(project=False, sort=False, raster=False).emit(), "mono_life")
        self.assertLess(n_noraster, n_full)
        self.assertLess(n_life, n_noraster)


if __name__ == "__main__":
    unittest.main()
