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

from components import fb, raster  # noqa: E402
from pygen import Kernel  # noqa: E402

from _workdir import workdir  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")


def build_tri_flat():
    k = Kernel("tri_flat_gen", grid=(4, 4), warp=(2, 2))
    tid = k.tid()
    fb.clear(k, tid)
    raster.flat_triangle(k, (32, 110), (224, 110), (128, 16), color=0x07E0)
    fb.refresh(k)
    k.done()
    return k


def compile_asm(asm_text, out_dir, stem):
    asm_path = os.path.join(out_dir, stem + ".asm")
    hex_path = os.path.join(out_dir, stem + ".hex")
    with open(asm_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(asm_text)
    proc = subprocess.run(
        [sys.executable, ASSEMBLER_PY, asm_path, hex_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ASSEMBLER,
    )
    return proc, asm_path, hex_path


class TestCompile(unittest.TestCase):
    def test_example_compiles_without_warnings(self):
        k = build_tri_flat()
        text = k.emit()
        self.assertIn(".kernel tri_flat_gen :", text)
        with workdir("test_compile") as td:
            proc, asm_path, hex_path = compile_asm(text, td, "tri_flat_gen")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            # 成功时 stderr 只有一行“汇编完成”摘要；告警/错误会追加在 stderr 里
            self.assertNotIn("警告", proc.stderr)
            self.assertNotIn("告警", proc.stderr)
            self.assertIn("汇编完成", proc.stderr)
            self.assertTrue(os.path.exists(hex_path))


if __name__ == "__main__":
    unittest.main()
