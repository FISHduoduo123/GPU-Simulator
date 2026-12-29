"""管线包（build_package）验证：产物齐全 + manifest 金标与实测一致 + SHA256 可校验 + 真机可加载。

Rust 二进制缺失时 skipTest（不阻塞纯 Python 测试）。
"""
import json
import os
import sys
import unittest

PY = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RENDER3D = os.path.abspath(os.path.join(PY, ".."))
REPO = os.path.abspath(os.path.join(RENDER3D, ".."))
ASSEMBLER = os.path.join(REPO, "assembler")
VERIFY = os.path.join(PY, "verify")
PKG = os.path.join(PY, "package")
sys.path.insert(0, ASSEMBLER)
sys.path.insert(0, PY)
sys.path.insert(0, RENDER3D)
sys.path.insert(0, VERIFY)
sys.path.insert(0, PKG)

import build_package as bp  # noqa: E402
from verify_hw import find_exe, run_rust  # noqa: E402


class TestPackage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = find_exe()
        if cls.exe is None:
            raise unittest.SkipTest("未找到 gpu.exe（cargo build --release 后重试）")
        cls.dist = os.path.join(REPO, "work", "unit", "package_test")
        cls.ok, cls.msg, cls.pkg_dir = bp.build_package(
            "pkg_test", {}, dist_root=cls.dist, exe=cls.exe, force=True)

    def test_build_ok(self):
        self.assertTrue(self.ok, self.msg)

    def test_artifacts_present(self):
        self.assertTrue(os.path.isfile(os.path.join(self.pkg_dir, "pkg_test.hex")))
        self.assertTrue(os.path.isfile(os.path.join(self.pkg_dir, "manifest.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.pkg_dir, "SHA256SUMS")))

    def test_manifest_fields(self):
        m = json.load(open(os.path.join(self.pkg_dir, "manifest.json"), encoding="utf-8"))
        self.assertEqual(m["name"], "pkg_test")
        self.assertEqual(m["image"]["cfg_base"], "0x0001")
        self.assertEqual(m["display"]["width"], 256)
        self.assertEqual(m["display"]["height"], 128)
        self.assertGreater(m["expected"]["nonzero_pixels"], 0)
        self.assertGreater(m["expected"]["instructions"], 0)

    def test_sha256_matches(self):
        hexp = os.path.join(self.pkg_dir, "pkg_test.hex")
        m = json.load(open(os.path.join(self.pkg_dir, "manifest.json"), encoding="utf-8"))
        self.assertEqual(bp.sha256_file(hexp), m["sha256"])

    def test_package_hex_loads_on_rust(self):
        hexp = os.path.join(self.pkg_dir, "pkg_test.hex")
        rust = run_rust(self.exe, hexp, "pkg_test_fb")
        nz = sum(1 for v in rust.values() if v)
        self.assertGreater(nz, 0, "打包的 .hex 在真机上未产生画面")


if __name__ == "__main__":
    unittest.main()
