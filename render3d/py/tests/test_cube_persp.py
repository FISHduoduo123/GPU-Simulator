"""cube_persp 内核端到端验证：现场汇编 render3d/asm/kernels/cube_persp.asm → 模拟器逐像素对拍参考模型。

透视投影（proj.persp 契约）：sx = OX + f2i(X·d/Z)、sy = OY − f2i(Y·d/Z)，d=128，Z = z2+tz（相机深度恒>0）。
16 个立方体 4 排纵深（tz=288/224/160/96），OFFTAB 远→近排序，每立方体内 12 面画家排序 + Gouraud。
内核在渲染前执行 FRAME++，故实际渲染帧 = frame0+1（参考模型已对齐）。
"""
import os
import sys
import unittest

PY = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RENDER3D = os.path.abspath(os.path.join(PY, ".."))
REPO = os.path.abspath(os.path.join(RENDER3D, ".."))
ASSEMBLER = os.path.join(REPO, "assembler")
VERIFY = os.path.join(PY, "verify")
sys.path.insert(0, ASSEMBLER)
sys.path.insert(0, PY)
sys.path.insert(0, RENDER3D)
sys.path.insert(0, VERIFY)

from _verify_lib import run_frame, collect_sim_fb, diff_fbs  # noqa: E402
from verify_cube_persp import build, render_ref  # noqa: E402


class TestCubePersp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hex_path, cls.frame_addr = build()

    def _check(self, frame0):
        sim, n, err = run_frame(frame0, self.hex_path, self.frame_addr)
        self.assertIsNone(err, "frame0=%d 模拟失败：%s" % (frame0, err))
        sim_fb = collect_sim_fb(sim)
        self.assertGreater(len(sim_fb), 5000, "frame0=%d 画面像素过少" % frame0)
        ref_fb = render_ref(frame0)
        diff, first = diff_fbs(sim_fb, ref_fb)
        self.assertEqual(
            diff, 0,
            msg="frame0=%d 差异=%d 例: %r" % (frame0, diff, first))

    def test_frame0_matches_reference(self):
        """frame0=0（实际渲染帧 1，近静止姿态）逐像素一致。"""
        self._check(0)

    def test_rotated_frame_matches_reference(self):
        """frame0=7（实际渲染帧 8：θ=45°、φ=22.5°）逐像素一致，覆盖旋转+透视除法。"""
        self._check(7)


if __name__ == "__main__":
    unittest.main()
