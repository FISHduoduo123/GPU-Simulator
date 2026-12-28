import os
import re
import struct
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

from pygen import BuildError, Kernel, U16  # noqa: E402
from components import fb, frame, lut  # noqa: E402

from _workdir import workdir  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")
SPIN_ASM = os.path.join(REPO, "render3d", "asm", "kernels", "spin.asm")


def _bits(x):
    return struct.unpack(">H", struct.pack(">e", float(x)))[0]


class TestLut(unittest.TestCase):
    def test_tables_match_spin_asm_bit_exact(self):
        src = open(SPIN_ASM, encoding="utf-8").read()
        cos_vals, sin_vals = lut.sin_cos_tables(64)
        for name, got in (("COSTAB", cos_vals), ("SINTAB", sin_vals)):
            m = re.search(r"^%s:\s*\.half\s+([^\n]+)" % name, src, re.M)
            self.assertIsNotNone(m, msg=name)
            ref = [float(x) for x in m.group(1).split(",")]
            self.assertEqual(len(got), 64)
            self.assertEqual([_bits(v) for v in got], [_bits(v) for v in ref], msg=name)

    def test_add_rotation_tables(self):
        k = Kernel("t")
        lut.add_rotation_tables(k)
        self.assertEqual([d.name for d in k.data_items], ["COSTAB", "SINTAB"])
        self.assertEqual(len(k.data_items[0].values), 64)
        text = k.emit()
        self.assertIn("COSTAB : .half", text)
        self.assertIn("SINTAB : .half", text)
        with self.assertRaises(BuildError):
            lut.add_rotation_tables(k)

    def test_bad_length(self):
        with self.assertRaises(BuildError):
            lut.sin_cos_tables(0)


class TestFrameAndFb(unittest.TestCase):
    def _compile(self, asm_text, stem):
        with workdir("test_lut_frame") as td:
            asm_path = os.path.join(td, stem + ".asm")
            hex_path = os.path.join(td, stem + ".hex")
            with open(asm_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(asm_text)
            proc = subprocess.run(
                [sys.executable, ASSEMBLER_PY, asm_path, hex_path],
                capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ASSEMBLER,
            )
            return proc, os.path.exists(hex_path)

    def test_frame_tick_and_self_chain_compile(self):
        k = Kernel("loop", grid=(2, 2), warp=(2, 2), next_kernel="loop")
        tid = k.tid()
        fb.rearm(k)
        fr = frame.frame_tick(k, tid)
        self.assertEqual(fr.vtype, U16)
        self.assertIn("FRAME", [d.name for d in k.data_items])
        loaded = frame.frame_read(k)
        self.assertEqual(loaded.vtype, U16)
        fb.refresh(k)
        k.done()
        text = k.emit()
        self.assertIn("next_kernel = loop", text)
        self.assertRegex(text, r"\n    SEL r\d+ r\d+ r\d+ 0\n")
        self.assertRegex(text, r"\n    LDR r\d+ r\d+ r\d+\n")
        self.assertRegex(text, r"\n    STR r\d+ r\d+ r\d+\n")
        proc, ok = self._compile(text, "loop_probe")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertNotIn("告警", proc.stderr)
        self.assertTrue(ok)

    def test_frame_read_missing_table_raises(self):
        k = Kernel("t")
        with self.assertRaises(BuildError):
            frame.frame_read(k)

    def test_fb_rearm_writes_zero(self):
        k = Kernel("t")
        fb.rearm(k)
        text = k.emit()
        self.assertRegex(text, r"\n    STR r\d+ r\d+ r\d+\n")
        self.assertNotIn("DONE", text)


if __name__ == "__main__":
    unittest.main()
