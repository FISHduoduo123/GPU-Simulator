import unittest

from tools.pipeline_studio import cache


class TestCache(unittest.TestCase):
    def test_hash_ignores_ids_and_view_state(self):
        a = [{"id": "n1", "type": "clear", "params": {}, "x": 10, "y": 20}]
        b = [{"id": "n9", "type": "clear", "params": {}}]
        self.assertEqual(cache.pipeline_hash(a), cache.pipeline_hash(b))

    def test_hash_changes_with_order_and_params(self):
        clear = {"id": "a", "type": "clear", "params": {}}
        tri = {"id": "b", "type": "flat_triangle",
               "params": {"v0": [32, 110], "v1": [224, 110], "v2": [128, 16], "color": 2016}}
        self.assertNotEqual(cache.pipeline_hash([clear, tri]), cache.pipeline_hash([tri, clear]))
        tri2 = {**tri, "params": {**tri["params"], "color": 0xF800}}
        self.assertNotEqual(cache.pipeline_hash([clear, tri]), cache.pipeline_hash([clear, tri2]))

    def test_hash_is_stable_across_key_order(self):
        p1 = [{"id": "a", "type": "flat_triangle", "params": {"color": 2016, "v0": [1, 2], "v1": [3, 4], "v2": [5, 6]}}]
        p2 = [{"id": "z", "type": "flat_triangle", "params": {"v2": [5, 6], "v1": [3, 4], "v0": [1, 2], "color": 2016}}]
        self.assertEqual(cache.pipeline_hash(p1), cache.pipeline_hash(p2))

    def test_work_dir_layout_and_roundtrip(self):
        import shutil
        from pathlib import Path
        root = Path(__file__).resolve().parents[3] / "work" / "pipeline_test" / "cache"
        shutil.rmtree(root, ignore_errors=True)
        d = cache.run_dir("abc123", work_root=root)
        self.assertEqual(d.name, "abc123")
        self.assertIsNone(cache.load_result("abc123", work_root=root))
        cache.save_result("abc123", {"status": "ok", "stages": []}, work_root=root)
        self.assertEqual(cache.load_result("abc123", work_root=root)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
