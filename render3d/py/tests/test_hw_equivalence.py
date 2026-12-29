"""真机等价性验证（CI）：pygen 生成内核 sim3d ↔ Rust gpu run 逐半字 0 差异。

复用 verify/verify_hw.py 的对拍逻辑；至少覆盖 default（八棱锥）主向量。
Rust 二进制缺失时 skipTest（不阻塞纯 Python 测试）。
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

from verify_hw import find_exe, check_vector  # noqa: E402


class TestHwEquivalence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = find_exe()
        if cls.exe is None:
            raise unittest.SkipTest("未找到 gpu.exe（cargo build --release 后重试）")

    def test_default_matches_rust(self):
        """缺省八棱锥管线：sim3d 与 Rust 真机逐半字 0 差异。"""
        ok, desc = check_vector(self.exe, "hw_default", {})
        self.assertTrue(ok, desc)

    def test_cull_matches_rust(self):
        """cull=True：凸体剔除背面不改变可见画面，与缺省一致。"""
        ok, desc = check_vector(self.exe, "hw_cull", {"cull": True})
        self.assertTrue(ok, desc)


if __name__ == "__main__":
    unittest.main()
