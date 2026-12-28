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

from pygen import Kernel, RegAllocError, U16  # noqa: E402
from pygen import regalloc  # noqa: E402


class TestLinearScan(unittest.TestCase):
    def test_disjoint_values_reuse_register(self):
        k = Kernel("t")
        a = k.const(1)
        b = a + 1          # a dies at this instruction, b is born
        c = b + 2          # b dies, c is born
        k.done()
        rm = regalloc.allocate(k)
        self.assertEqual(rm[a.id], rm[b.id])
        self.assertEqual(rm[b.id], rm[c.id])

    def test_overlapping_values_get_different_registers(self):
        k = Kernel("t")
        a = k.const(1)
        b = k.const(2)
        c = a + b
        k.done()
        rm = regalloc.allocate(k)
        self.assertNotEqual(rm[a.id], rm[b.id])
        self.assertLess(rm[a.id], 15)
        self.assertLess(rm[b.id], 15)
        self.assertLess(rm[c.id], 15)

    def test_loop_carried_value_stays_distinct_from_temp(self):
        k = Kernel("t")
        x = k.new_reg(U16, "x")
        k.set(x, 0)
        k.label("L")
        y = x + 1
        k.braf("L", y < 10)
        k.done()
        rm = regalloc.allocate(k)
        self.assertIn(x.id, rm)
        self.assertIn(y.id, rm)
        self.assertNotEqual(rm[x.id], rm[y.id])

    def test_exhaustion_raises(self):
        k = Kernel("t")
        vals = [k.const(i) for i in range(17)]
        total = vals[0]
        for v in vals[1:]:
            total = total + v
        k.done()
        with self.assertRaises(RegAllocError):
            regalloc.allocate(k)

    def test_all_registers_within_pool(self):
        k = Kernel("t")
        vals = [k.const(i) for i in range(10)]
        total = vals[0]
        for v in vals[1:]:
            total = total + v
        k.done()
        rm = regalloc.allocate(k)
        self.assertTrue(all(0 <= p <= 14 for p in rm.values()))


if __name__ == "__main__":
    unittest.main()
