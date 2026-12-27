"""本地 HTTP 服务：静态单页 + 管线运行 API（仅监听 127.0.0.1）。"""
import argparse
import json
import re
import sys
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import cache, compiler, nodes, runner

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY = 256 * 1024
RUN_PATH = re.compile(r"^/api/runs/([0-9a-f]{64})/([^/]+)$")
ARTIFACT = re.compile(r"^(stage_\d+\.png|pipeline\.(asm|hex|json))$")
STATIC_FILES = {"/": ("index.html", "text/html; charset=utf-8"),
                "/static/app.js": ("app.js", "application/javascript; charset=utf-8"),
                "/static/style.css": ("style.css", "text/css; charset=utf-8")}


def _stage_entry(i, n, names, run_id, info):
    return {"index": i, "nodeId": n["id"], "type": n["type"], "kernel": names[i],
            "status": "ok", "instructions": info["instructions"],
            "nonzeroPixels": info["nonzeroPixels"], "refreshed": info["refreshed"],
            "snapshot": "/api/runs/%s/stage_%d.png" % (run_id, i)}


def run_pipeline(doc, work_root=None):
    """校验 → 缓存 → 编译 → 分段执行，返回可直接 JSON 化的结果。"""
    try:
        valid = nodes.validate_pipeline(doc)
    except nodes.NodeError as e:
        return {"status": "failed", "runId": None, "cached": False, "stages": [], "error": e.to_dict()}
    run_id = cache.pipeline_hash(valid)
    cached = cache.load_result(run_id, work_root)
    if cached is not None:
        out = dict(cached)
        out["cached"] = True
        return out
    rd = cache.run_dir(run_id, work_root)
    rd.mkdir(parents=True, exist_ok=True)
    (rd / "pipeline.json").write_text(
        json.dumps({"version": 1, "nodes": valid}, ensure_ascii=False, indent=2), encoding="utf-8")
    names = [nodes.kernel_name(i, n["type"]) for i, n in enumerate(valid)]
    result = {"status": "ok", "runId": run_id, "cached": False, "stages": []}

    def save(res):
        cache.save_result(run_id, {k: v for k, v in res.items() if k != "cached"}, work_root)
        return res

    try:
        asm_text = compiler.build_asm(valid)
        _, hex_path, _ = compiler.assemble(asm_text, rd)
    except nodes.NodeError as e:
        result.update(status="failed", error=e.to_dict())
        return save(result)
    except compiler.CompileError as e:
        err = {"message": e.message}
        for key, val in (("nodeId", e.node_id), ("type", e.node_type), ("kernel", e.kernel), ("stageIndex", e.stage_index)):
            if val is not None:
                err[key] = val
        result.update(status="failed", error=err)
        return save(result)

    staged = []

    def on_stage(i, memory, info):
        png = runner.encode_png(runner.WIDTH, runner.HEIGHT, runner.snapshot_rgb(memory))
        (rd / ("stage_%d.png" % i)).write_bytes(png)
        staged.append(_stage_entry(i, valid[i], names, run_id, info))

    try:
        stages, _ = runner.run_stages(hex_path, len(valid), rd, on_stage=on_stage)
    except runner.StageError as e:
        done = []
        for s in e.stages_done:
            if s["index"] < len(staged):
                done.append(staged[s["index"]])
            else:
                done.append(_stage_entry(s["index"], valid[s["index"]], names, run_id, s))
        idx = e.stage_index
        n = valid[idx] if idx < len(valid) else {"id": None, "type": None}
        done.append({"index": idx, "nodeId": n["id"], "type": n["type"], "kernel": names[idx] if idx < len(names) else None,
                     "status": "failed", "instructions": e.instructions, "message": e.message})
        result.update(status="failed", stages=done,
                      error={"message": e.message, "stageIndex": idx, "nodeId": n["id"], "kernel": names[idx] if idx < len(names) else None})
        return save(result)
    result["stages"] = staged
    result["totalInstructions"] = sum(s["instructions"] for s in staged)
    return save(result)


class StudioHandler(BaseHTTPRequestHandler):
    work_root = None
    server_version = "PipelineStudio/0.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, ct, body):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, obj):
        self._send(status, "application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        path = urlparse(self.path).path
        if path in STATIC_FILES:
            name, ct = STATIC_FILES[path]
            f = STATIC_DIR / name
            if f.is_file():
                return self._send(200, ct, f.read_bytes())
            return self._send(404, "text/plain; charset=utf-8", "not found")
        if path == "/api/palette":
            return self._json(200, nodes.palette())
        if path == "/api/example":
            return self._json(200, nodes.EXAMPLE_PIPELINE)
        m = RUN_PATH.match(path)
        if m and ARTIFACT.match(m.group(2)):
            rd = cache.run_dir(m.group(1), self.work_root).resolve()
            target = (rd / m.group(2)).resolve()
            if target.parent != rd or not target.is_file():
                return self._send(404, "text/plain; charset=utf-8", "not found")
            ct = "image/png" if target.suffix == ".png" else "text/plain; charset=utf-8"
            return self._send(200, ct, target.read_bytes())
        self._send(404, "text/plain; charset=utf-8", "not found")

    def do_POST(self):
        if urlparse(self.path).path != "/api/run":
            return self._send(404, "text/plain; charset=utf-8", "not found")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            return self._json(413, {"status": "failed", "error": {"message": "请求体过大"}})
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return self._json(400, {"status": "failed", "error": {"message": "请求体不是合法 JSON"}})
        try:
            res = run_pipeline(doc, work_root=self.work_root)
        except Exception as exc:  # 未预期错误也返回结构化失败
            traceback.print_exc(file=sys.stderr)
            res = {"status": "failed", "error": {"message": "内部错误: %s" % exc}}
        self._json(200, res)


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(host="127.0.0.1", port=0, work_root=None):
    handler = type("BoundStudioHandler", (StudioHandler,), {"work_root": work_root})
    return StudioServer((host, port), handler)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pipeline Studio — 可视化渲染管线工作台")
    ap.add_argument("--port", type=int, default=0, help="监听端口（默认 0 = 自动选空闲端口）")
    ap.add_argument("--open", action="store_true", help="启动后用默认浏览器打开")
    ap.add_argument("--work-root", default=None, help="运行产物目录（默认 work/pipeline）")
    args = ap.parse_args(argv)
    httpd = create_server(port=args.port, work_root=args.work_root)
    url = "http://127.0.0.1:%d/" % httpd.server_address[1]
    print("Pipeline Studio: " + url, flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
