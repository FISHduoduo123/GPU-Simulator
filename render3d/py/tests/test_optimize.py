import os
import sys
import unittest

PY = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RENDER3D = os.path.abspath(os.path.join(PY, ".."))
REPO = os.path.abspath(os.path.join(RENDER3D, ".."))
ASSEMBLER = os.path.join(REPO, "assembler")
sys.path.insert(0, ASSEMBLER)
sys.path.insert(0, PY)
sys.path.insert(0, RENDER3D)

from pygen import Kernel  # noqa: E402
from pygen.optimize import optimize  # noqa: E402


class TestOptimize(unittest.TestCase):
    def test_self_mov_eliminated(self):
        # 构建器明确写出来的自赋值 MOV，优化后必须消失
        k = Kernel("t")
        v = k.const(3)
        k.set(v, v)            # MOV dst src（dst==src）→ 自指 MOV
        k.str(v, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        text = k.emit()
        self.assertNotIn("MOV", text)

    def test_copy_propagation_removes_redundant_mov(self):
        # x = MOV y（单写）→ x 的使用点直接改指 y：MOV 消失
        k = Kernel("t")
        a = k.const(5)
        x = k.mov(a)
        z = x + k.const(1)
        k.str(z, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        text = k.emit()
        self.assertNotIn("MOV", text)
        self.assertRegex(text, r"ADD r\d+ r\d+ r\d+")

    def test_dead_pure_ops_eliminated(self):
        # 目标全死的纯运算无可见效果 → 消失；SUB 即便死也不消除（标志来源）
        k = Kernel("t")
        a = k.const(3)
        b = a + k.const(4)      # 死代码（未使用）
        c = a - k.const(2)      # SUB：即使死也保留（设置标志）
        d = k.const(0)
        k.str(d, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        text = k.emit()
        self.assertNotIn("ADD r", text)
        self.assertIn("SUB r", text)

    def test_swap_pattern_preserved(self):
        # 多写的 swap 图（xa/xb/tmp 各多次）不得被错误传播
        k = Kernel("t")
        xa = k.const(1)
        xb = k.const(2)
        tmp = k.new_reg("U16", "tmp")
        with k.if_(xa > xb):
            k.set(tmp, xa)
            k.set(xa, xb)
            k.set(xb, tmp)
        k.str(xa, k.address("TBL"), 0)
        k.str(xb, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        text = k.emit()
        # tmp/xa/xb 在同分支内不再被不同地址写入（若 swap 被错误消除，MOV 数会暴减）
        self.assertRegex(text, r"MOV r\d+ r\d+")

    def test_optimize_idempotent(self):
        k = Kernel("t")
        a = k.const(3)
        b = k.mov(a)
        c = k.mov(b)
        k.str(c, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        before = len(k.instrs)
        optimize(k)
        mid = len(k.instrs)
        optimize(k)
        after = len(k.instrs)
        self.assertEqual(mid, after)
        self.assertLess(mid, before)


if __name__ == "__main__":
    unittest.main()
