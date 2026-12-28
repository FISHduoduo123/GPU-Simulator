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

from pygen import BuildError, F16, Kernel, U16  # noqa: E402


class TestOpsAndTypes(unittest.TestCase):
    def test_int_binop_emits_add(self):
        k = Kernel("t")
        a = k.const(1)
        b = a + 2
        k.str(b, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        text = k.emit()
        self.assertRegex(text, r"ADD r\d+ r\d+ r\d+")
        self.assertEqual(b.vtype, U16)
        self.assertGreater(b.id, a.id)

    def test_in_place_update_keeps_vreg(self):
        k = Kernel("t")
        x = k.const(1)
        x += 2
        last = k.instrs[-1]
        self.assertEqual(last.op, "ADD")
        self.assertIs(last.dst[0], x)
        self.assertIs(last.srcs[0], x)

    def test_f16_add_emits_hadd(self):
        k = Kernel("t")
        a = k.fconst(1.5)
        b = a + k.fconst(0.25)
        self.assertEqual(b.vtype, F16)
        k.str(b, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        self.assertIn("HADD", k.emit())

    def test_mixed_types_rejected(self):
        k = Kernel("t")
        a = k.fconst(1.0)
        b = k.const(2)
        with self.assertRaises(BuildError):
            a + b
        with self.assertRaises(BuildError):
            b + 1.5
        with self.assertRaises(BuildError):
            b + a

    def test_const_range(self):
        k = Kernel("t")
        with self.assertRaises(BuildError):
            k.const(0x10000)
        with self.assertRaises(BuildError):
            k.const(-0x8001)
        v = k.const(-1)                      # -1 → 16bit 位模式 0xFFFF
        self.assertEqual(k.instrs[-1].args[1], 0xFFFF)

    def test_fconst_fp16_bits_and_overflow(self):
        k = Kernel("t")
        v = k.fconst(1.5)
        self.assertEqual(k.instrs[-1].op, "LDI")
        self.assertEqual(k.instrs[-1].args[1], 0x3E00)
        self.assertEqual(v.vtype, F16)
        with self.assertRaises(BuildError):
            k.fconst(70000.0)

    def test_fpu_helpers(self):
        k = Kernel("t")
        a = k.i2f(k.const(3))
        self.assertEqual(a.vtype, F16)
        r = k.hrecip(a)
        self.assertEqual(r.vtype, F16)
        f = k.f2i(a)
        self.assertEqual(f.vtype, U16)
        h = k.hfma(a, a, a)
        self.assertEqual(h.vtype, F16)
        mx = k.hmax(a, a)
        self.assertEqual(mx.vtype, F16)
        mn = k.hmin(a, a)
        self.assertEqual(mn.vtype, F16)
        k.str(h, k.address("TBL"), 0)
        k.str(mx, k.address("TBL"), 0)
        k.str(mn, k.address("TBL"), 0)
        k.str(r, k.address("TBL"), 0)
        k.str(f, k.address("TBL"), 0)
        k.data("TBL", [0, 0])
        text = k.emit()
        for op in ("HCVT", "HRECIP", "HFMA", "HMAX", "HMIN"):
            self.assertIn(op, text)


class TestConditions(unittest.TestCase):
    def _branch(self, build_cond):
        k = Kernel("t")
        a = k.const(1)
        b = k.const(2)
        k.braf("T", build_cond(a, b))
        k.label("T")
        k.done()
        return k

    def test_condition_codes_never_gt_or_le(self):
        for fn in (lambda a, b: a < b, lambda a, b: a > b, lambda a, b: a <= b,
                   lambda a, b: a >= b, lambda a, b: a == b, lambda a, b: a != b):
            k = self._branch(fn)
            braf = [i for i in k.instrs if i.op == "BRAF"][0]
            self.assertIn(braf.args[1], (0, 1, 2, 3, 5))
            self.assertNotIn(braf.args[1], (4,))
            sub = [i for i in k.instrs if i.op == "SUB"][-1]
            self.assertEqual(sub.op, "SUB")

    def test_gt_swaps_operands(self):
        k = Kernel("t")
        a = k.const(1)
        b = k.const(2)
        k.braf("T", a > b)
        k.label("T")
        sub = [i for i in k.instrs if i.op == "SUB"][-1]
        self.assertIs(sub.srcs[0], b)
        self.assertIs(sub.srcs[1], a)

    def test_le_normalizes_to_ge_swapped(self):
        k = Kernel("t")
        a = k.const(1)
        b = k.const(2)
        k.braf("T", a <= b)
        k.label("T")
        braf = [i for i in k.instrs if i.op == "BRAF"][0]
        self.assertEqual(braf.args[1], 5)
        sub = [i for i in k.instrs if i.op == "SUB"][-1]
        self.assertIs(sub.srcs[0], b)
        self.assertIs(sub.srcs[1], a)


class TestControlFlow(unittest.TestCase):
    def test_if_else_structure(self):
        k = Kernel("t")
        a = k.const(1)
        b = k.const(2)
        with k.if_(a < b):
            k.nop()
        with k.else_():
            k.sync()
        k.done()
        text = k.emit()
        then_end = text.index("NOP")
        else_lbl = text.index("_else_1:")
        sync_pos = text.index("SYNC")
        end_lbl = text.index("_end_2:")
        self.assertLess(then_end, else_lbl)
        self.assertLess(else_lbl, sync_pos)
        self.assertLess(sync_pos, end_lbl)
        self.assertIn("BRAF _else_1", text)
        self.assertIn("BRA _end_2", text)

    def test_if_without_else_closes_on_next_statement(self):
        k = Kernel("t")
        a = k.const(1)
        with k.if_(a == 1):
            k.nop()
        k.sync()
        k.done()
        text = k.emit()
        self.assertRegex(text, r"_end_\d+:")
        self.assertLess(text.index("_end_2:"), text.index("SYNC"))

    def test_while_loop_labels(self):
        k = Kernel("t")
        x = k.const(0)
        with k.while_(x < 5):
            x += 1
        k.done()
        text = k.emit()
        self.assertIn("_while_1:", text)
        self.assertIn("_wend_2:", text)
        self.assertIn("BRA _while_1", text)
        self.assertIn("BRAF _wend_2", text)

    def test_unclosed_loop_raises(self):
        k = Kernel("t")
        a = k.const(0)
        with self.assertRaises(BuildError):
            with k.while_(a < 5):
                k.nop()
                k.emit()
        # 异常退出后帧已弹出，内核可继续封口
        k.emit()

    def test_undefined_label_raises(self):
        k = Kernel("t")
        k.bra("NOPE")
        with self.assertRaises(BuildError):
            k.emit()

    def test_duplicate_label_raises(self):
        k = Kernel("t")
        k.label("A")
        with self.assertRaises(BuildError):
            k.label("A")

    def test_else_without_if_raises(self):
        k = Kernel("t")
        with self.assertRaises(BuildError):
            with k.else_():
                k.nop()

    def test_brk_outside_loop_raises(self):
        k = Kernel("t")
        with self.assertRaises(BuildError):
            k.brk()


class TestDataAndConfig(unittest.TestCase):
    def test_data_and_config_in_text(self):
        k = Kernel("demo", grid=(2, 4), warp=(2, 2), next_kernel="demo")
        k.data("pts", [1, 0x1234, 3])
        k.data("halves", [1.5])
        k.space("buf", 4)
        v = k.const(7)
        k.sync()
        k.done()
        text = k.emit()
        self.assertIn(".DATA", text)
        self.assertIn("pts : .half 1, 4660, 3", text)
        self.assertIn("halves : .half 15872", text)
        self.assertIn("buf : .space 4", text)
        self.assertIn(".kernel demo :", text)
        self.assertIn("grid_x = 2", text)
        self.assertIn("grid_y = 4", text)
        self.assertIn("next_kernel = demo", text)
        self.assertIn("SYNC", text)
        self.assertIn("DONE", text)

    def test_invalid_kernel_args(self):
        with self.assertRaises(BuildError):
            Kernel("bad name")
        with self.assertRaises(BuildError):
            Kernel("t", grid=(3, 4), warp=(2, 2))
        with self.assertRaises(BuildError):
            Kernel("t", grid=(0, 4), warp=(2, 2))


if __name__ == "__main__":
    unittest.main()
