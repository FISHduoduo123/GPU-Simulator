import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path

from tools.pipeline_studio import compiler, nodes, runner

WORK = Path(__file__).resolve().parents[3] / "work" / "pipeline_test" / "runner"
ROOT = Path(__file__).resolve().parents[3]


class TestRunner(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(WORK, ignore_errors=True)
        WORK.mkdir(parents=True)
        asm = compiler.build_asm(nodes.validate_pipeline(nodes.EXAMPLE_PIPELINE))
        self.asm_path, self.hex_path, _ = compiler.assemble(asm, WORK)

    def test_stage_snapshots_and_golden(self):
        seen = []
        stages, mem = runner.run_stages(
            self.hex_path, 3, WORK,
            on_stage=lambda i, m, info: seen.append((i, list(m[0x8000:0x10000]), dict(info))))
        self.assertEqual([s["status"] for s in stages], ["ok", "ok", "ok"])
        self.assertEqual([i for i, _, _ in seen], [0, 1, 2])
        self.assertEqual(sum(1 for v in seen[0][1] if v), 0)
        self.assertEqual(sum(1 for v in seen[1][1] if v), 8851)
        self.assertEqual(seen[1][1], seen[2][1])
        self.assertTrue(mem[0] & 1)
        self.assertGreater(stages[0]["instructions"], 0)
        self.assertFalse(stages[1]["refreshed"])
        self.assertTrue(stages[2]["refreshed"])
        self.assertEqual(stages[1]["nonzeroPixels"], 8851)
        hand_hex = WORK / "tri_flat_hand.hex"
        p = subprocess.run(
            [sys.executable, str(compiler.ASSEMBLER_PY), str(ROOT / "render3d" / "kernels" / "tri_flat.asm"), str(hand_hex)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ROOT))
        self.assertEqual(p.returncode, 0, p.stderr)
        import sim3d
        with runner.RUN_LOCK:
            sim3d.R = [0] * 16
            sim3d.PC = 0
            sim3d.ZF = sim3d.NF = 0
            runner.load_hex(str(hand_hex))
            sim3d.PC = sim3d.M[1]
            for _ in range(3_000_000):
                if not sim3d.step():
                    break
            hand_fb = list(sim3d.M[0x8000:0x10000])
        self.assertEqual(mem[0x8000:0x10000], hand_fb)

    def test_png_encoding_and_colors(self):
        rows = [bytes([255, 0, 0] * 256)] * 128
        data = runner.encode_png(256, 128, rows)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h = struct.unpack(">II", data[16:24])
        self.assertEqual((w, h), (256, 128))
        self.assertEqual(runner.rgb565_to_rgb(0xF800), (255, 0, 0))
        self.assertEqual(runner.rgb565_to_rgb(0x0000), (0, 0, 0))
        self.assertEqual(runner.rgb565_to_rgb(0x07E0), (0, 255, 0))
        fb = [0] * 0x10000
        fb[0x8000 | (3 << 7) | 5] = 0xF800
        snap = runner.snapshot_rgb(fb)
        self.assertEqual(snap[5][9:12], bytes([255, 0, 0]))

    def test_budget_exceeded(self):
        with self.assertRaises(runner.StageError) as cm:
            runner.run_stages(self.hex_path, 3, WORK, max_instructions=10)
        self.assertEqual(cm.exception.stage_index, 0)
        self.assertIn("上限", cm.exception.message)


if __name__ == "__main__":
    unittest.main()
