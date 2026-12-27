import http.client
import json
import shutil
import threading
import unittest
from pathlib import Path

from tools.pipeline_studio import nodes, server

WORK = Path(__file__).resolve().parents[3] / "work" / "pipeline_test" / "server"


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(WORK, ignore_errors=True)
        WORK.mkdir(parents=True)
        cls.httpd = server.create_server(port=0, work_root=WORK)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(5)

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read()
        ct = r.getheader("Content-Type")
        c.close()
        return r.status, ct, data

    def test_palette_and_example(self):
        st, _, data = self.req("GET", "/api/palette")
        self.assertEqual(st, 200)
        self.assertEqual([n["type"] for n in json.loads(data)["nodes"]], ["clear", "flat_triangle", "present"])
        st, _, data = self.req("GET", "/api/example")
        self.assertEqual(st, 200)
        self.assertIn("nodes", json.loads(data))

    def test_run_example_snapshots_and_cache(self):
        payload = json.dumps(nodes.EXAMPLE_PIPELINE)
        st, ct, data = self.req("POST", "/api/run", payload, {"Content-Type": "application/json"})
        self.assertEqual(st, 200)
        res = json.loads(data)
        self.assertEqual(res["status"], "ok", res)
        self.assertFalse(res["cached"])
        self.assertEqual([s["type"] for s in res["stages"]], ["clear", "flat_triangle", "present"])
        self.assertEqual(res["stages"][1]["nonzeroPixels"], 8851)
        self.assertGreater(res["totalInstructions"], 0)
        for s in res["stages"]:
            st, ct, png = self.req("GET", s["snapshot"])
            self.assertEqual((st, ct[:9]), (200, "image/png"))
            self.assertTrue(png.startswith(b"\x89PNG"))
        st, _, asm = self.req("GET", "/api/runs/%s/pipeline.asm" % res["runId"])
        self.assertEqual(st, 200)
        self.assertIn(b"next_kernel = pass_02_flat_triangle", asm)
        doc = json.loads(payload)
        for i, n in enumerate(doc["nodes"]):
            n["id"] = "other_%d" % i
        st, _, data = self.req("POST", "/api/run", json.dumps(doc))
        res2 = json.loads(data)
        self.assertTrue(res2["cached"])
        self.assertEqual(res2["runId"], res["runId"])

    def test_failures_and_traversal(self):
        st, _, data = self.req("POST", "/api/run", "{not json")
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(data)["status"], "failed")
        bad = {"version": 1, "nodes": [{"id": "x", "type": "flat_triangle", "params": {"v0": [32, 110], "v1": [224, 110], "v2": [128, 16], "color": 99999}}]}
        st, _, data = self.req("POST", "/api/run", json.dumps(bad))
        res = json.loads(data)
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["field"], "color")
        self.assertEqual(res["error"]["nodeId"], "x")
        st, _, _ = self.req("GET", "/api/runs/%s/..%%2F..%%2Fsecret" % ("0" * 64))
        self.assertIn(st, (400, 404))
        st, _, _ = self.req("GET", "/api/runs/not-a-hash/pipeline.asm")
        self.assertEqual(st, 404)
        big = "x" * (257 * 1024)
        st, _, _ = self.req("POST", "/api/run", big)
        self.assertEqual(st, 413)

    def test_static_index(self):
        st, ct, data = self.req("GET", "/")
        self.assertEqual(st, 200)
        self.assertTrue(ct.startswith("text/html"))
        self.assertIn("Pipeline Studio".encode("utf-8"), data)

    def test_failed_result_is_cached(self):
        bad = {"version": 1, "nodes": [{"id": "x", "type": "flat_triangle", "params": {"v0": [32, 110], "v1": [224, 110], "v2": [128, 16], "color": 70000}}]}
        res = server.run_pipeline(bad, work_root=WORK)
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["field"], "color")


if __name__ == "__main__":
    unittest.main()
