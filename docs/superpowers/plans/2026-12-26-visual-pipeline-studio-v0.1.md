# Pipeline Studio v0.1（可视化渲染管线工作台）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `tools/pipeline_studio/` 交付一个本地 Web 工作台：拖拽「清屏 → 平直三角形 → 上屏」管线，生成真实 pygen 多内核汇编并在 sim3d 上逐阶段执行，返回每阶段帧缓冲快照、指令数与可下载产物。

**Architecture:** 纯标准库 `ThreadingHTTPServer`（仅 `127.0.0.1`）+ 无构建步骤的单页前端。后端 `nodes`（注册表/校验/代码生成）→ `compiler`（拼 asm 调汇编器）→ `runner`（驱动 sim3d 逐内核执行、RGB565→PNG）；`cache` 按规范化管线哈希复用 `work/pipeline/<runId>/` 产物。pygen、汇编器、sim3d 一行不改，只导入/调用。

**Tech Stack:** Python 3.14 标准库（`http.server`、`zlib`、`struct`、`subprocess`、`hashlib`、`threading`、`unittest`）+ sim3d 已有的 numpy；前端原生 HTML/CSS/JS。

**设计依据：** `docs/superpowers/specs/2026-12-26-visual-pipeline-studio-design.md`

**施工须知（重要）：**
- 工作区里 `assembler/pygen/` 可能有其他会话的未提交改动（gouraud、lut_frame 等）。本计划**只新增/修改 `tools/pipeline_studio/` 与必要的文档**，绝不 `git add assembler/`、不 revert、不格式化它们。
- 我们只依赖 HEAD 已有的 `pygen.Kernel`、`fb.clear`、`fb.refresh`、`raster.flat_triangle`、`assembler/py/assembler.py`、`assembler/sim3d.py`。若其他会话的改动让 pygen 测试暂时失败，不代表本计划失败；本计划自己的测试必须全绿。
- 测试命令都在仓库根执行（`D:\Codes\GPU`）：`python -m unittest discover -s tools/pipeline_studio/tests -t . -v`。
- Windows 下 `tempfile.TemporaryDirectory` 清理偶发 `PermissionError`；测试产物统一写到 `work/pipeline_test/<用例名>/`（已被 `.gitignore` 的 `work/` 忽略），每个用例开头 `shutil.rmtree(..., ignore_errors=True)`，不用系统临时目录。

---

### Task 1：包骨架、HTML 转义与规范哈希

**Files:**
- Create: `tools/pipeline_studio/__init__.py`（空文件，一行注释即可）
- Create: `tools/pipeline_studio/cache.py`
- Test: `tools/pipeline_studio/tests/__init__.py`、`tools/pipeline_studio/tests/test_cache.py`

- [ ] **Step 1: 写失败测试**

```python
# tools/pipeline_studio/tests/test_cache.py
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

    def test_work_dir_layout(self):
        d = cache.run_dir("abc123", work_root=cache.DEFAULT_WORK_ROOT)
        self.assertEqual(d.name, "abc123")
        self.assertEqual(d.parent.name, "pipeline")

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m unittest tools.pipeline_studio.tests.test_cache -v`
Expected: `ModuleNotFoundError: No module named 'tools.pipeline_studio'`

- [ ] **Step 3: 实现 `cache.py`**

```python
"""运行结果缓存与产物目录。"""
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORK_ROOT = ROOT / "work" / "pipeline"


def canonical(nodes):
    """只保留影响执行结果的内容：有序的 type + params。"""
    return {"version": 1, "nodes": [{"type": n["type"], "params": n["params"]} for n in nodes]}


def pipeline_hash(nodes):
    text = json.dumps(canonical(nodes), sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def run_dir(run_id, work_root=None):
    return Path(work_root or DEFAULT_WORK_ROOT) / run_id


def load_result(run_id, work_root=None):
    """有完整 result.json 才视为命中。"""
    path = run_dir(run_id, work_root) / "result.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_result(run_id, result, work_root=None):
    d = run_dir(run_id, work_root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "result.json.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, d / "result.json")
```

`tests/__init__.py` 留空。不需要 `tools/__init__.py`（命名空间包即可）。

- [ ] **Step 4: 测试通过并提交**

Run: `python -m unittest tools.pipeline_studio.tests.test_cache -v` → 4 tests OK。
```bash
git add tools/pipeline_studio/__init__.py tools/pipeline_studio/cache.py tools/pipeline_studio/tests/__init__.py tools/pipeline_studio/tests/test_cache.py
git commit -m "feat(studio): cache 规范化哈希与产物目录"
```

---

### Task 2：节点注册表、校验与代码生成（`nodes.py`）

**Files:**
- Create: `tools/pipeline_studio/nodes.py`
- Test: `tools/pipeline_studio/tests/test_nodes.py`

**接口约定（后续任务依赖，名字不得改）：**
- `class NodeError(Exception)`：属性 `message`、`node_id`、`node_type`、`field`；方法 `to_dict()` → `{"nodeId","type","field","message"}`（值为 None 的键省略，`message` 必有）。
- `palette()` → `{"nodes": [{"type","title","description","params":[...],"rule": str|None}, ...]}`。
- `validate_pipeline(doc)` → `list[dict]`，每项 `{"id","type","params"}`，参数补全缺省值、坐标元组转列表；任何问题抛 `NodeError`。
- `generate_pipeline(nodes)` → `list[Kernel]`（已链好 `next_kernel` 且已 `k.done()`）。
- `kernel_name(index, type)` → `"pass_%02d_%s" % (index + 1, type)`。
- `EXAMPLE_PIPELINE`：清屏 → 三角形（(32,110),(224,110),(128,16), color 0x07E0）→ 上屏。

- [ ] **Step 1: 写失败测试**

```python
# tools/pipeline_studio/tests/test_nodes.py
import unittest
from tools.pipeline_studio import nodes

def tri(color=0x07E0):
    return {"id": "t1", "type": "flat_triangle",
            "params": {"v0": [32, 110], "v1": [224, 110], "v2": [128, 16], "color": color}}

class TestNodes(unittest.TestCase):
    def test_validate_fills_defaults_and_keeps_order(self):
        out = nodes.validate_pipeline(nodes.EXAMPLE_PIPELINE)
        self.assertEqual([n["type"] for n in out], ["clear", "flat_triangle", "present"])
        self.assertEqual(out[1]["params"]["color"], 0x07E0)
        self.assertIsInstance(out[1]["params"]["v0"], list)

    def test_validate_rejects_bad_input(self):
        cases = [
            ({}, None),                                   # 缺 nodes
            ({"version": 2, "nodes": []}, None),          # version
            ({"version": 1, "nodes": []}, None),          # 空管线
            ({"version": 1, "nodes": [{"id": "a", "type": "nope", "params": {}}]}, "a"),
        ]
        for doc, node_id in cases:
            with self.subTest(doc=doc):
                with self.assertRaises(nodes.NodeError) as cm:
                    nodes.validate_pipeline(doc)
                self.assertEqual(cm.exception.node_id, node_id)
                self.assertIn("message", cm.exception.to_dict())

    def test_param_errors_point_to_node_and_field(self):
        bad = {"id": "tri", "type": "flat_triangle",
               "params": {"v0": [32, 110], "v1": [224, 110], "v2": [128, 16], "color": 0x10000}}
        with self.assertRaises(nodes.NodeError) as cm:
            nodes.validate_pipeline({"version": 1, "nodes": [tri(), bad]})
        self.assertEqual(cm.exception.node_id, "tri")
        self.assertEqual(cm.exception.field, "color")
        for patch, field in [({"v0": [256, 0]}, "v0"), ({"v0": [1]}, "v0"),
                             ({"v1": [3, True]}, "v1"), ({"color": "green"}, "color"),
                             ({"color": 1.5}, "color")]:
            with self.subTest(field=field, patch=patch):
                doc = {"version": 1, "nodes": [{"id": "x", "type": "flat_triangle",
                                                "params": {**tri()["params"], **patch}}]}
                with self.assertRaises(nodes.NodeError) as cm:
                    nodes.validate_pipeline(doc)
                self.assertEqual(cm.exception.field, field)

    def test_present_only_at_end(self):
        doc = {"version": 1, "nodes": [
            {"id": "p", "type": "present", "params": {}}, tri()]}
        with self.assertRaises(nodes.NodeError) as cm:
            nodes.validate_pipeline(doc)
        self.assertEqual(cm.exception.node_id, "p")

    def test_generate_chain_and_done(self):
        ks = nodes.generate_pipeline(nodes.validate_pipeline(nodes.EXAMPLE_PIPELINE))
        self.assertEqual([k.name for k in ks], ["pass_01_clear", "pass_02_flat_triangle", "pass_03_present"])
        self.assertEqual([k.next_kernel for k in ks], ["pass_02_flat_triangle", "pass_03_present", None])
        for k in ks:
            self.assertEqual(k.instrs[-1].op, "DONE")
        asm = ks[1].emit()
        self.assertTrue(asm.startswith("// generated by pygen"))
        self.assertTrue(all(any(i.op == "DONE" for i in k.instrs) for k in ks))

    def test_palette_lists_three_nodes(self):
        self.assertEqual([n["type"] for n in nodes.palette()["nodes"]], ["clear", "flat_triangle", "present"])

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认失败** → `ImportError` / `AttributeError`。

- [ ] **Step 3: 实现 `nodes.py`**

```python
"""节点注册表：参数校验 + pygen 代码生成。后端是参数权威。"""
import os
import sys

_ASSEMBLER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assembler"))
if _ASSEMBLER_DIR not in sys.path:
    sys.path.insert(0, _ASSEMBLER_DIR)

from pygen import Kernel                      # noqa: E402
from pygen.components import fb, raster       # noqa: E402

DEFAULT_GRID = (4, 4)
DEFAULT_WARP = (2, 2)
KERNEL_TYPES = ("clear", "flat_triangle", "present")
X_MAX, Y_MAX, COLOR_MAX = 255, 127, 0xFFFF


class NodeError(Exception):
    def __init__(self, message, node_id=None, node_type=None, field=None):
        super().__init__(message)
        self.message, self.node_id, self.node_type, self.field = message, node_id, node_type, field

    def to_dict(self):
        d = {"message": self.message}
        if self.node_id is not None: d["nodeId"] = self.node_id
        if self.node_type is not None: d["type"] = self.node_type
        if self.field is not None: d["field"] = self.field
        return d


def kernel_name(index, node_type):
    return "pass_%02d_%s" % (index + 1, node_type)
```

参数表用声明式描述，`palette()` 与校验共用：

```python
_POINT = {"kind": "point", "xmax": X_MAX, "ymax": Y_MAX}
_NODE_DEFS = {
    "clear": {
        "title": "清屏 Clear", "description": "16 线程协作把整张帧缓冲写 0，结束后 SYNC。",
        "params": {}, "rule": None,
    },
    "flat_triangle": {
        "title": "平直三角形 Flat Triangle",
        "description": "按顶点 y 排序后用 fp16 边插值逐行填充，单色 RGB565。",
        "params": {"v0": {**_POINT, "default": [32, 110]}, "v1": {**_POINT, "default": [224, 110]},
                   "v2": {**_POINT, "default": [128, 16]},
                   "color": {"kind": "int", "min": 0, "max": COLOR_MAX, "default": 0x07E0}},
        "rule": None,
    },
    "present": {
        "title": "上屏 Refresh", "description": "写控制端口 0x0000 = 1 触发刷新；不改变帧缓冲像素。只能放在链尾。",
        "params": {}, "rule": "只能位于管线末尾（上屏必须是最后一个 pass）。",
    },
}
```

校验逻辑（写在实现里）：

- `doc` 必须是 dict；`doc.get("version") == 1`；`nodes` 必须是 list 且非空；每项必须是 dict，`type` 在 `_NODE_DEFS` 中。
- `id`：字符串、非空则沿用；否则按位置生成 `"node_%d" % (i + 1)`，不报错。不合法字符不必拒绝（内核名由 `kernel_name` 生成，与 id 无关）。
- `params` 缺省为 `{}`，必须是 dict；未知参数键忽略。对声明中的每个参数：缺省则填 `default` 的副本；`point` 必须为长度 2 的 list/tuple，两个元素都是 `int` 且非 `bool`，`0 <= x <= 255`、`0 <= y <= 127`，规范化为 `[x, y]`；`int` 同理检查类型与 `min/max`。出错抛 `NodeError("参数 color 必须是 0..65535 的整数", node_id, type, "color")` 这类消息。
- 链尾规则：`present` 且 `i != len(nodes) - 1` → `NodeError(..., node_id, "present", None)`。

`generate_pipeline(nodes)`：

```python
def generate_pipeline(nodes):
    names = [kernel_name(i, n["type"]) for i, n in enumerate(nodes)]
    kernels = []
    for i, n in enumerate(nodes):
        k = Kernel(names[i], grid=DEFAULT_GRID, warp=DEFAULT_WARP,
                   next_kernel=names[i + 1] if i + 1 < len(names) else None)
        if n["type"] == "clear":
            fb.clear(k, k.tid())
        elif n["type"] == "flat_triangle":
            p = n["params"]
            raster.flat_triangle(k, tuple(p["v0"]), tuple(p["v1"]), tuple(p["v2"]), p["color"])
        elif n["type"] == "present":
            fb.refresh(k)
        else:  # validate 之后不可达，防御
            raise NodeError("未知节点类型: %r" % (n["type"],), n.get("id"), n.get("type"))
        k.done()
        kernels.append(k)
    return kernels
```

`palette()` 从 `_NODE_DEFS` 导出（不要泄露 `default` 以外的内部键；把每个参数导出为 `{"name","kind","default","min","max","xmax","ymax"}` 中适用的键）。`EXAMPLE_PIPELINE = {"version": 1, "nodes": [...]}` 使用上面三个节点，id 为 `"n_clear_1"`、`"n_tri_1"`、`"n_present_1"`。

- [ ] **Step 4: 仅跑本模块测试** `python -m unittest tools.pipeline_studio.tests.test_nodes -v` → 全绿。若报 `BuildError`/`RegAllocError`，打印 `cm.exception` 与节点参数定位（pygen 在 `tri_flat_gen` 示例同样参数下是验证过可生成的）。
- [ ] **Step 5: 提交** `git add tools/pipeline_studio/nodes.py tools/pipeline_studio/tests/test_nodes.py && git commit -m "feat(studio): 节点注册表、参数校验与 pygen 代码生成"`

---

### Task 3：编译管线到 `.asm` / `.hex`（`compiler.py`）

**Files:**
- Create: `tools/pipeline_studio/compiler.py`
- Test: `tools/pipeline_studio/tests/test_compiler.py`

**接口约定：**
- `class CompileError(Exception)`：`message`、`node_id`、`node_type`、`kernel`、`stage_index`。
- `build_asm(nodes)` → 多内核 asm 文本（纯函数，不落盘）。
- `assemble(asm_text, out_dir)` → `Path` 到 `.hex`；写 `pipeline.asm`、`pipeline.hex`；返回 `(asm_path, hex_path, asm_text)`；失败抛 `CompileError`。
- `ASSEMBLER_PY = ROOT / "assembler" / "py" / "assembler.py"`。

- [ ] **Step 1: 失败测试**

```python
# tools/pipeline_studio/tests/test_compiler.py
import re, shutil, unittest
from pathlib import Path
from tools.pipeline_studio import compiler, nodes

WORK = Path(__file__).resolve().parents[3] / "work" / "pipeline_test" / "compiler"

class TestCompiler(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(WORK, ignore_errors=True); WORK.mkdir(parents=True)

    def test_multi_kernel_asm(self):
        asm = compiler.build_asm(nodes.validate_pipeline(nodes.EXAMPLE_PIPELINE))
        self.assertEqual(len(re.findall(r"^\.kernel ", asm, re.M)), 3)
        self.assertIn(".kernel pass_01_clear :", asm)
        self.assertIn("next_kernel = pass_02_flat_triangle", asm)
        self.assertIn("next_kernel = pass_03_present", asm)
        self.assertNotIn("next_kernel = None", asm)
        self.assertEqual(asm.count("// generated by pygen"), 1)

    def test_assemble_and_launch_table(self):
        asm_path, hex_path, _ = compiler.assemble(compiler.build_asm(
            nodes.validate_pipeline(nodes.EXAMPLE_PIPELINE)), WORK)
        self.assertTrue(asm_path.is_file() and hex_path.is_file())
        mem = {}
        for line in hex_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("//"): continue
            a, rest = line.split(":", 1)
            for i, w in enumerate(rest.split()): mem[int(a, 16) + i] = int(w, 16)
        # 三个启动列表在 1, 7, 13，每项 6 半字：code_start, next, grid_x, grid_y, block_x, block_y
        for i in range(3):
            self.assertNotEqual(mem[1 + 6 * i], 0)            # code_start
        # 汇编器把 next_kernel 解析为下一个内核的入口地址；最后一个 next = 0
        self.assertEqual(mem[2], mem[7])
        self.assertEqual(mem[8], mem[13])
        self.assertEqual(mem[14], 0)

    def test_assembler_error_is_reported(self):
        with self.assertRaises(compiler.CompileError) as cm:
            compiler.assemble(".kernel bad :\n  THIS_IS_NOT_AN_OP r1\n", WORK)
        self.assertTrue(cm.exception.message.strip())
        self.assertIsNone(cm.exception.stage_index)

- [ ] **Step 2: 运行失败** → `ImportError`。
- [ ] **Step 3: 实现**

```python
import os
import subprocess
import sys
from pathlib import Path
from . import nodes

ROOT = Path(__file__).resolve().parents[2]
ASSEMBLER_PY = ROOT / "assembler" / "py" / "assembler.py"


class CompileError(Exception):
    def __init__(self, message, node_id=None, node_type=None, kernel=None, stage_index=None):
        super().__init__(message)
        self.message, self.node_id, self.node_type = message, node_id, node_type
        self.kernel, self.stage_index = kernel, stage_index


def _strip_header(text):
    lines = text.splitlines()
    while lines and (lines[0].startswith("//") or not lines[0].strip()):
        lines.pop(0)
    return "\n".join(lines).rstrip() + "\n"


def build_asm(nodes_list):
    names = [nodes.kernel_name(i, n["type"]) for i, n in enumerate(nodes_list)]
    try:
        kernels = nodes.generate_pipeline(nodes_list)
        parts = [_strip_header(k.emit()) for k in kernels]
    except nodes.NodeError:
        raise
    except Exception as exc:  # pygen BuildError / RegAllocError 等
        # 定位：逐内核重放太贵，直接按异常类名给总览；若异常消息含内核名则据此映射
        idx = next((i for i, nm in enumerate(names) if nm in str(exc)), 0)
        n = nodes_list[idx]
        raise CompileError("%s: %s" % (type(exc).__name__, exc), n.get("id"), n["type"], names[idx], idx) from exc
    return "\n".join(parts)


def assemble(asm_text, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    asm_path, hex_path = out_dir / "pipeline.asm", out_dir / "pipeline.hex"
    asm_path.write_text(asm_text, encoding="utf-8", newline="\n")
    proc = subprocess.run([sys.executable, str(ASSEMBLER_PY), str(asm_path), str(hex_path)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ASSEMBLER_PY.parent.parent))
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "汇编器失败").strip()
        raise CompileError(msg[-4000:])
    return asm_path, hex_path, asm_text
```

更精确的失败阶段定位：改为单独调用 `nodes.generate_pipeline` 里的每步不易做，因此采用「异常消息含内核名则映射，否则归到 stage 0 并在消息前缀 `pygen 代码生成失败`」。这满足"尽量给出 nodeId"。

- [ ] **Step 4: 跑测试** → 全绿。同时人工确认 asm 里有 `DONE`、启动列表的 `next` 字段指向下一个内核入口、最后一个为 0。
- [ ] **Step 5: 提交** `git add tools/pipeline_studio/compiler.py tools/pipeline_studio/tests/test_compiler.py && git commit -m "feat(studio): 多内核 asm 生成与汇编调用"`

---

### Task 4：sim3d 分段执行、快照与 PNG（`runner.py`）

**Files:**
- Create: `tools/pipeline_studio/runner.py`
- Test: `tools/pipeline_studio/tests/test_runner.py`

**接口约定：**
- `class StageError(Exception)`：`message`、`stage_index`、`kernel`、`instructions`。
- `rgb565_to_rgb(word)` → `(r8, g8, b8)`；`encode_png(width, height, rgb_rows)` → `bytes`，其中 `rgb_rows` 是每行长度 `width*3` 的 `bytes`。
- `snapshot_rgb(memory)` → `list[bytes]`（128 行，每行 256×3 字节），地址 `0x8000 | (x << 7) | y`，`y` 为行、`x` 为列。
- `nonzero_pixels(memory)` → int。
- `run_stages(hex_path, kernel_count, out_dir, max_instructions=3_000_000, on_stage=None)` → `(stages, final_memory)`；`on_stage(index, memory, info)` 可选回调（每阶段成功结束时调用，用于写 PNG）。任何阶段出错抛 `StageError`（已完成阶段已通过回调写出；函数也可把 `stages_done` 挂在异常上）。
- 模块级 `RUN_LOCK = threading.Lock()`，`run_stages` 全程持锁（sim3d 状态是模块全局变量）。

- [ ] **Step 1: 失败测试**

```python
# tools/pipeline_studio/tests/test_runner.py
import shutil, struct, unittest
from pathlib import Path
from tools.pipeline_studio import compiler, nodes, runner

WORK = Path(__file__).resolve().parents[3] / "work" / "pipeline_test" / "runner"
ROOT = Path(__file__).resolve().parents[3]

class TestRunner(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(WORK, ignore_errors=True); WORK.mkdir(parents=True)
        asm = compiler.build_asm(nodes.validate_pipeline(nodes.EXAMPLE_PIPELINE))
        self.asm_path, self.hex_path, _ = compiler.assemble(asm, WORK)

    def test_stage_snapshots_and_golden(self):
        seen = []
        stages, mem = runner.run_stages(self.hex_path, 3, WORK,
            on_stage=lambda i, m, info: seen.append((i, list(m[0x8000:0x10000]), dict(info))))
        self.assertEqual([s["type"] for s in stages], ["clear", "flat_triangle", "present"])
        self.assertEqual([i for i, _, _ in seen], [0, 1, 2])
        self.assertEqual(sum(1 for v in seen[0][1] if v), 0)          # Clear 后全 0
        self.assertEqual(sum(1 for v in seen[1][1] if v), 8851)       # 三角形后 8851 非零
        self.assertEqual(seen[1][1], seen[2][1])                      # Refresh 不改像素
        self.assertTrue(mem[0] & 1)                                   # REFRESH 写控制端口
        self.assertGreater(stages[0]["instructions"], 0)
        self.assertTrue(stages[1]["refreshed"] is False and stages[2]["refreshed"] is True)
        # 与手写 tri_flat 最终帧缓冲逐半字相等
        hand_hex = WORK / "tri_flat_hand.hex"
        import subprocess, sys
        p = subprocess.run([sys.executable, str(compiler.ASSEMBLER_PY), str(ROOT / "render3d" / "kernels" / "tri_flat.asm"), str(hand_hex)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(compiler.ASSEMBLER_PY.parent.parent))
        self.assertEqual(p.returncode, 0, p.stderr)
        import sim3d
        with runner.RUN_LOCK:
            sim3d.R = [0] * 16; sim3d.PC = 0; sim3d.ZF = sim3d.NF = 0
            sim3d.load_hex(str(hand_hex)); sim3d.PC = sim3d.M[1]
            for _ in range(3_000_000):
                if not sim3d.step(): break
            hand_fb = list(sim3d.M[0x8000:0x10000])
        self.assertEqual(mem[0x8000:0x10000], hand_fb)

    def test_png_roundtrip(self):
        rows = [bytes([255, 0, 0] * 256)] * 128
        data = runner.encode_png(256, 128, rows)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h = struct.unpack(">II", data[16:24]); self.assertEqual((w, h), (256, 128))
        self.assertEqual(runner.rgb565_to_rgb(0xF800), (255, 0, 0))
        self.assertEqual(runner.rgb565_to_rgb(0x0000), (0, 0, 0))
        self.assertEqual(runner.rgb565_to_rgb(0x07E0), (0, 255, 0))

    def test_budget_exceeded(self):
        with self.assertRaises(runner.StageError) as cm:
            runner.run_stages(self.hex_path, 3, WORK, max_instructions=10)
        self.assertEqual(cm.exception.stage_index, 0)
        self.assertIn("上限", cm.exception.message)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认失败**。
- [ ] **Step 3: 实现 `runner.py`** 关键点：

```python
import os, struct, sys, threading, zlib
from pathlib import Path

_ASSEMBLER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assembler"))
if _ASSEMBLER_DIR not in sys.path:
    sys.path.insert(0, _ASSEMBLER_DIR)
import sim3d  # noqa: E402

RUN_LOCK = threading.Lock()
FB_START, FB_WORDS, WIDTH, HEIGHT = 0x8000, 0x8000, 256, 128


class StageError(Exception):
    def __init__(self, message, stage_index, kernel=None, instructions=0, stages_done=None):
        super().__init__(message)
        self.message, self.stage_index, self.kernel = message, stage_index, kernel
        self.instructions, self.stages_done = instructions, stages_done or []


def rgb565_to_rgb(word):
    r, g, b = (word >> 11) & 0x1F, (word >> 5) & 0x3F, word & 0x1F
    return ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))


def snapshot_rgb(memory):
    rows = []
    for y in range(HEIGHT):
        row = bytearray(WIDTH * 3)
        for x in range(WIDTH):
            r, g, b = rgb565_to_rgb(memory[FB_START | (x << 7) | y])
            row[3 * x:3 * x + 3] = bytes((r, g, b))
        rows.append(bytes(row))
    return rows


def nonzero_pixels(memory):
    return sum(1 for v in memory[FB_START:FB_START + FB_WORDS] if v)


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def encode_png(width, height, rgb_rows):
    raw = b"".join(b"\x00" + row for row in rgb_rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b"")
```

`run_stages`：

```python
def run_stages(hex_path, kernel_count, out_dir, max_instructions=3_000_000, on_stage=None):
    stages = []
    with RUN_LOCK:
        sim3d.load_hex(str(hex_path))
        for i in range(kernel_count):
            base = 1 + 6 * i
            entry, grid_x, grid_y = sim3d.M[base], sim3d.M[base + 2], sim3d.M[base + 3]
            sim3d.R = [0] * 16
            sim3d.ZF = sim3d.NF = 0
            sim3d.PC = entry
            n = 0
            try:
                while n < max_instructions:
                    n += 1
                    if not sim3d.step():
                        break
                else:
                    raise RuntimeError("超过单内核指令预算 %d 条（可能为无限循环或预算不足）" % max_instructions)
            except Exception as exc:
                raise StageError(str(exc), i, kernel=None, instructions=n, stages_done=stages) from exc
            info = {"instructions": n, "nonzeroPixels": nonzero_pixels(sim3d.M), "refreshed": bool(sim3d.M[0] & 1)}
            if on_stage is not None:
                on_stage(i, sim3d.M, info)
            stages.append({"index": i, "status": "ok", **info})
        return stages, list(sim3d.M)
```

注意 `kernel_count` 从调用方传入（启动列表数由编译器知道的节点数决定）。`kernel` 名字由服务层合并。`try/except` 不要包住 `StageError` 自身。测试里 `seen` 中 `info` 的 `nonzeroPixels` 对 Refresh 阶段应与三角形阶段相同。

- [ ] **Step 4: 跑测试**。sim3d 执行三段可能耗时几秒，属正常。若 `8851` 不符，检查是否拿到了正确的 `entry`（`M[1+6*i]`）。
- [ ] **Step 5: 提交** `git add tools/pipeline_studio/runner.py tools/pipeline_studio/tests/test_runner.py && git commit -m "feat(studio): sim3d 分段执行、帧缓冲快照与 PNG 编码"`

---

### Task 5：运行编排与 HTTP 服务（`server.py`）

**Files:**
- Create: `tools/pipeline_studio/server.py`
- Test: `tools/pipeline_studio/tests/test_server.py`

**接口约定：**
- `class StudioError(Exception)`：`kind`（`"validation"` / `"compile"` / `"request"`）、`payload`（dict，如 `{"nodeId","type","field","message"}`）。
- `run_pipeline(doc, work_root=None)` → 结果 dict（§5.3 结构），线程安全，给直接调用与 HTTP 共用：
  1. `nodes.validate_pipeline(doc)`；`NodeError` → 返回 `status:"failed"`、`error:{...NodeError}`、`stages:[]`、`runId:null`（不落盘）。注意：空/格式错误没有 nodeId 也返回 failed。
  2. `run_id = cache.pipeline_hash(valid)`；`cached = cache.load_result(run_id, work_root)`；命中则返回 `{**cached, "cached": True}`。
  3. 未命中：创建 `run_dir`；写 `pipeline.json`（规范化后的 `version/nodes`，含 id 便于回看）；`compiler.build_asm` → `compiler.assemble`；`CompileError` → 失败结果（带 `nodeId` 若可得），仍 `cache.save_result`。
  4. `runner.run_stages(hex, len(valid), run_dir, on_stage=...)`：回调里 `snapshot_rgb` → `encode_png` → 写 `stage_<i>.png`。`StageError` → 保留 `exc.stages_done` 已成功阶段，失败阶段条目 `{"index","nodeId","type","kernel","status":"failed","instructions","message"}`，总 `error:{"message","kernel","stageIndex","nodeId"}`。前面的阶段条目要补全 `nodeId/type/kernel/snapshot`。
  5. 成功：每阶段条目补 `nodeId/type/kernel/snapshot: "/api/runs/<runId>/stage_<i>.png"`；总 `totalInstructions`；`status:"ok"`；`runId`；`cached: False`；`stages`。
  6. `cached` 字段不写进磁盘的 result.json（读取时再置 True）。
- HTTP 路由（`do_GET` / `do_POST`）：
  - `GET /` → `static/index.html`；`GET /static/<name>` 仅白名单 `app.js`、`style.css`；正确 Content-Type（`text/html; charset=utf-8`、`application/javascript`、`text/css`、`application/json`、`image/png`）。
  - `GET /api/palette` → `nodes.palette()`。
  - `GET /api/example` → `nodes.EXAMPLE_PIPELINE`。
  - `POST /api/run`：`Content-Length` 上限 256×1024 字节，超限 413；JSON 解析失败 400 `{"status":"failed","error":{"message":"请求体不是合法 JSON"}}`；否则 `run_pipeline`，始终 200。
  - `GET /api/runs/<runId>/<name>`：`runId` 必须匹配 `^[0-9a-f]{64}$`；`name` 仅允许 `pipeline.asm`、`pipeline.hex`、`pipeline.json`、`stage_<数字>.png`，且解析后的路径必须位于 `run_dir.resolve()` 之下（防穿越）；不存在 404。PNG 为 `image/png`，asm/hex 为 `text/plain; charset=utf-8`。
- `create_server(host="127.0.0.1", port=0, work_root=None)` → `ThreadingHTTPServer` 子类实例，带 `.work_root`；`main(argv=None)` 解析 `--port`（默认 0，自动空闲端口）、`--open`（`webbrowser.open`）、`--work-root`，打印 `Pipeline Studio: http://127.0.0.1:<port>/`，`serve_forever()`，Ctrl+C 优雅退出。
- URL 中 runId 用 `cache.pipeline_hash` 的完整 64 位。日志 `log_message` 默认即可（可保留）。

- [ ] **Step 1: 写失败测试**

```python
# tools/pipeline_studio/tests/test_server.py
import http.client, json, shutil, threading, unittest
from pathlib import Path
from tools.pipeline_studio import nodes, server

WORK = Path(__file__).resolve().parents[3] / "work" / "pipeline_test" / "server"

class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(WORK, ignore_errors=True); WORK.mkdir(parents=True)
        cls.httpd = server.create_server(port=0, work_root=WORK)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close(); cls.thread.join(5)

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse(); data = r.read(); c.close()
        return r.status, r.getheader("Content-Type"), data

    def test_palette_and_example(self):
        st, _, data = self.req("GET", "/api/palette")
        self.assertEqual(st, 200)
        self.assertEqual([n["type"] for n in json.loads(data)["nodes"]], ["clear", "flat_triangle", "present"])
        st, _, data = self.req("GET", "/api/example")
        self.assertEqual(st, 200); self.assertIn("nodes", json.loads(data))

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
            self.assertEqual((st, ct[:9]), (200, "image/png")); self.assertTrue(png.startswith(b"\x89PNG"))
        st, _, asm = self.req("GET", "/api/runs/%s/pipeline.asm" % res["runId"])
        self.assertEqual(st, 200); self.assertIn(b"next_kernel = pass_02_flat_triangle", asm)
        # 同内容不同 id → 缓存命中
        doc = json.loads(payload)
        for i, n in enumerate(doc["nodes"]): n["id"] = "other_%d" % i
        st, _, data = self.req("POST", "/api/run", json.dumps(doc))
        res2 = json.loads(data); self.assertTrue(res2["cached"]); self.assertEqual(res2["runId"], res["runId"])

    def test_failures(self):
        st, _, data = self.req("POST", "/api/run", "{not json")
        self.assertEqual(st, 400); self.assertEqual(json.loads(data)["status"], "failed")
        bad = {"version": 1, "nodes": [{"id": "x", "type": "flat_triangle", "params": {"v0": [32,110], "v1": [224,110], "v2": [128,16], "color": 99999}}]}
        st, _, data = self.req("POST", "/api/run", json.dumps(bad))
        res = json.loads(data); self.assertEqual(res["status"], "failed"); self.assertEqual(res["error"]["field"], "color"); self.assertEqual(res["error"]["nodeId"], "x")
        st, _, _ = self.req("GET", "/api/runs/%s/..%%2F..%%2Fsecret" % ("0" * 64))
        self.assertIn(st, (400, 404))
        st, _, _ = self.req("GET", "/api/runs/not-a-hash/pipeline.asm")
        self.assertEqual(st, 404)

    def test_static_index(self):
        st, ct, data = self.req("GET", "/")
        self.assertEqual(st, 200); self.assertTrue(ct.startswith("text/html")); self.assertIn(b"Pipeline Studio", data)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认失败**。
- [ ] **Step 3: 实现 `server.py`**。要点：
  - `class StudioHandler(BaseHTTPRequestHandler)`，`do_GET/do_POST` 分派；用 `_send(status, content_type, body)` 统一写 headers。
  - `create_server` 动态构造 handler 子类持有 `work_root`（`type("BoundHandler", (StudioHandler,), {"work_root": work_root})`），返回 `ThreadingHTTPServer((host, port), BoundHandler)`；`daemon_threads = True`。
  - `run_pipeline` 内部把 `nodes.NodeError`、`compiler.CompileError`、`runner.StageError` 分别转成失败结果；未预期异常也返回 `{"status":"failed","error":{"message":"内部错误: ..."}}` 不抛给 HTTP 线程，但直接调用测试时不吞 traceback（记录日志）。
  - `on_stage` 回调里写入 `stage_<i>.png`；回调拿到的 `info` 与节点信息合并存列表。
  - 读静态文件用 `Path(__file__).parent / "static" / name`，`read_bytes()`。
  - 设置 `allow_reuse_address = True`。

- [ ] **Step 4: 跑测试** `python -m unittest tools.pipeline_studio.tests.test_server -v`。如果 `test_static_index` 失败是因为前端还没写，**先创建最小占位 `static/index.html`（仅 `<title>Pipeline Studio</title>`）让测试通过，Task 6 会替换为完整界面**——这是有意的分步，不算占位实现遗漏。
- [ ] **Step 5: 提交** `git add tools/pipeline_studio/server.py tools/pipeline_studio/tests/test_server.py tools/pipeline_studio/static/index.html && git commit -m "feat(studio): 运行编排、结果缓存与本地 HTTP 服务"`

---

### Task 6：单页前端（调色板、画布、检查器、胶片栏）

**Files:**
- Create/Replace: `tools/pipeline_studio/static/index.html`、`tools/pipeline_studio/static/style.css`、`tools/pipeline_studio/static/app.js`

前端不做单元测试框架，靠后端接口测试 + 人工验收。要求无第三方库、无构建、离线可用。页面标题含 `Pipeline Studio`。

- [ ] **Step 1: `index.html` 结构**
  - `<header>`：标题「Pipeline Studio · GPU 渲染管线工作台」；按钮 `#btn-run`「运行管线」、`#btn-example`「加载示例」、`#btn-export`「导出 JSON」、`#btn-import` + 隐藏 `<input type=file id=file-import accept=.json>`、`#btn-clear`「清空画布」；`#run-status` 状态文案。
  - `<main>` 三栏：`<aside id=palette>`（调色板卡片由 JS 生成）；`<section id=canvas-wrap>` 含 `<div id=canvas>`（节点绝对定位、SVG 箭头层 `#edges` 在下）与 `<footer id=filmstrip>`（阶段胶片栏）；`<aside id=inspector>`。
  - `<script src="/static/app.js" defer>`，`<link rel=stylesheet href="/static/style.css">`。
- [ ] **Step 2: `style.css`**：暗色（背景 `#0f141a`、面板 `#171e27`、强调色 `#4fd1c5`）；三栏 grid（左 220px、右 320px、中自适应）；`#canvas` 相对定位、网格背景（`background-image: linear-gradient(...)` 细线）、最小高度；`.node` 绝对定位卡片、`.selected` 高亮、`.stale` 半透明/琥珀角标、`.failed` 红边；`.node img` 宽 192px 高 96px 像素化（`image-rendering: pixelated`）；拖拽时 `.dragging` 降低不透明度；窄屏（<1000px）横向可滚动即可，不追求移动端。
- [ ] **Step 3: `app.js` 状态与逻辑**

```js
const STORAGE_KEY = "pipeline-studio:v1";
const state = {
  palette: null,           // GET /api/palette 的 nodes
  nodes: [],               // {id, type, params, x, y}
  selected: null,          // node id
  result: null,            // 上次 /api/run 响应
  stale: false,            // 管线改动后置 true
  running: false,
  nextId: 1,
};
```

  函数清单（名字可微调，职责固定）：
  - `loadPalette()`：`fetch("/api/palette")` 存 `state.palette`，渲染调色板。
  - `loadExample()`：`fetch("/api/example")` → `adoptPipeline(doc)`，按顺序给节点默认位置 `x=40+i*240, y=60`。
  - `adoptPipeline(doc)`：调用 `/api/palette` 的参数缺省值补全后放入 `state.nodes`；清空 result/stale；`saveLocal()`；`renderAll()`。导入的 JSON 缺字段时尽量容错，未知 type 保留给后端报错也可以。
  - `saveLocal()`：`localStorage.setItem(STORAGE_KEY, JSON.stringify({nodes, nextId}))`；`restoreLocal()` 启动时调用，解析失败则加载示例。
  - `pipelineDoc()`：`{version:1, nodes: state.nodes.map(({id,type,params})=>({id,type,params}))}`（坐标不进运行时 JSON）。
  - `renderAll()`：重新渲染调色板高亮无关；渲染节点、箭头、检查器、胶片栏、状态栏。
  - `renderNodes()`：每个节点 `div.node[data-id]` 绝对定位 `left:x px; top:y px`；内容：标题（palette title）、参数摘要（如 `RGB565 #07E0` 或三角形顶点数）、若 `state.result` 有对应 stage 且当前未 stale：缩略图 `<img src=stage.snapshot>`、指令数文案「N 条指令（顺序解释器，非硬件周期）」与状态点；失败阶段显示 `✗` 与消息；`draggable=true`。点击 → `select(id)`。
  - 箭头：`renderEdges()` 清空并在画布 SVG 里为相邻 `nodes[i]→nodes[i+1]` 画带箭头的 `<path>`，从源卡片右缘中点到目标卡片左缘中点（坐标用元素 `offsetWidth/offsetHeight` 或固定卡片宽估算；用 `getBoundingClientRect` 相对画布）。为简化：节点高度固定约 190px、宽 220px，卡片矩形足够稳定。
  - **拖入**：调色板卡片 `dragstart` 设置 `e.dataTransfer.setData("application/x-node-type", type)`；`#canvas` `dragover` 调 `preventDefault()`；`drop` 时若 data 是节点类型 → 读 `e.clientX/Y` 相对画布坐标并在末尾（或插入到最近节点之后，简化：追加到链尾）新增节点 `{id:"n_"+nextId++, type, params: defaults, x, y}`；若 data 是 `application/x-node-id` → `moveNode(id, dropIndex)`：根据落点计算应插入的索引（按节点 y 中心排序或按 x 中点；因为链式布局，建议按 `y` 排序后比较落点 y），把节点从旧位置取出插入新索引。`removeLocal` 在 drop 后调用。
  - **节点内重排**：`.node` `dragstart` 设置 `application/x-node-id`；简单可靠做法：给每个节点加「↑ / ↓」两个小按钮调用 `moveByIndex(i, ±1)`，同时保留拖拽（drop 到画布空白处按落点坐标决定索引）。`moveNode` 后调用 `markDirty()`。
  - `markDirty()`：`state.stale = !!state.result`；`saveLocal()`；`renderAll()`。
  - `select(id)`：设置 `state.selected`，`renderAll()`。
  - `renderInspector()`：无选中显示提示；有选中显示节点标题、大图（若 stage 成功且不 stale，256×128 `image-rendering: pixelated`）、指令数口径说明、参数表单（point：两个 `input[type=number]`，int：一个 number；范围用 `min/max`，`step=1`）、「删除节点」按钮。输入 `change` 时解析整数更新 `node.params`（不合法则保留旧值并提示），`markDirty()`。另外显示只读的生成内核名 `pass_<i+1>` 说明。
  - `runPipeline()`：`state.running=true`，按钮禁用，状态「运行中…」；`POST /api/run`，body `JSON.stringify(pipelineDoc())`；无论 `res.status === "ok"` 或 `"failed"`：保存 `state.result=res`；成功则 `state.stale=false`，失败也 `stale=false`（展示失败快照/错误）；`renderAll()`。网络异常 → 状态栏显示错误。`finally` 恢复按钮。
  - 导出：`Blob([JSON.stringify(pipelineDoc(), null, 2)], {type:"application/json"})` + `URL.createObjectURL` 下载 `pipeline.json`。导入：读文件文本、`JSON.parse`、`adoptPipeline`。下载汇编：若 `state.result?.runId`，打开 `/api/runs/<id>/pipeline.asm`（`<a download>`）。清空画布前可 `confirm`。
  - 失败展示：`#run-status` 用红色显示 `error.message`（带 `nodeId`/`field` 时前缀），对应节点卡片红边并显示消息；若 `error.stageIndex` 存在，该阶段卡片失败样式。
  - 口径：任何出现指令数的位置都带「顺序解释器指令数，非硬件周期」或其缩写「非硬件周期」。

- [ ] **Step 4: 手工验收**：`python -m tools.pipeline_studio.server --port 0` 启动，浏览器打开打印的 URL：
  1. 页面自动加载示例（或点「加载示例」），画布出现三个节点与两条箭头；
  2. 点「运行管线」，清屏节点缩略图全黑、三角形节点为绿色三角形（8851 非零像素的等价画面）、上屏节点与三角形一致；指令数旁注明非周期；
  3. 修改颜色参数后节点/胶片栏标记「已过期」，重新运行后颜色变化；改为越界值（如 70000）运行，显示字段错误且定位到该节点；
  4. 从调色板拖入第二个三角形到画布，拖动/上下移调整顺序，确认箭头与结果序号随之改变；
  5. 刷新页面工程仍在；导出再导入 JSON 一致；下载 `.asm` 可读且含三段 `.kernel`；
  6. 浏览器控制台无报错；窗口宽度 1280×800 下三栏无横向滚动条。
- [ ] **Step 5: 提交** `git add tools/pipeline_studio/static/index.html tools/pipeline_studio/static/style.css tools/pipeline_studio/static/app.js && git commit -m "feat(studio): 单页可视化管线画布与阶段快照界面"`

---

### Task 7：使用说明与整体验收

**Files:**
- Create: `tools/pipeline_studio/README.md`

- [ ] **Step 1: 写 README**：定位（pass 级玻璃盒管线工作台）、快速开始（`python -m tools.pipeline_studio.server --port 0`，可选 `--open`）、界面操作、节点与约束、统计口径（顺序解释器指令数，非周期）、产物位置 `work/pipeline/<runId>/`、测试命令、设计文档链接、后续路线。不要宣称未实现的能力（无 DAG、无实时动画、无周期数）。
- [ ] **Step 2: 全量验证**（仓库根）：
  ```bash
  python -m unittest discover -s tools/pipeline_studio/tests -t . -v
  ```
  期望全部 OK（缓存、节点、编译器、运行器、服务）。如遇其他会话对 pygen 的并发改动导致失败，记录实际错误并在交付说明中列出，不自行修改 `assembler/`。
- [ ] **Step 3: 检查改动范围**：`git status --short` 确认本计划只新增 `tools/pipeline_studio/` 的文件；`git diff --stat` 不应出现 `assembler/`、`src/` 的改动归属我们。提交本任务：
  ```bash
  git add tools/pipeline_studio/README.md
  git commit -m "docs(studio): 使用说明与验收"
  ```
- [ ] **Step 4: 交付说明**：汇总测试结果、启动命令、已实现功能与已知限制（仅线性链、3 种节点、顺序解释器口径）。用 `present` 发布 README 或关键截图（如有）。

---

## 自检记录

- **规格覆盖**：D1–D7 分别落在节点注册表（Task 2）、服务与前端（Task 5/6）、runner 口径（Task 4）、README；§5.1 多内核拼接在 Task 3；§5.2 分段驱动与 PNG 在 Task 4；§6 接口在 Task 5；§8 错误处理分布 Task 2/3/4/5；§10 验收在 Task 4/5/6 与现有 golden 对照中。缓存、导入导出、本地保存、已过期标记、下载 asm/hex、路径防穿越、指令预算均有对应任务。
- **类型/命名一致性**：`NodeError(node_id, node_type, field, message)`、`CompileError(message, node_id, node_type, kernel, stage_index)`、`StageError(message, stage_index, kernel, instructions, stages_done)`、`cache.pipeline_hash/run_dir/load_result/save_result`、`runner.run_stages(...)->(stages, final_memory)`、`server.run_pipeline(doc, work_root)`、`server.create_server(port, work_root)` 在各任务中同名同参。
- **执行注意**：Task 3 的 `assemble(asm_text, out_dir)` 只接收文本、不知道节点映射，因此汇编器失败时 `node_id/node_type/kernel/stage_index` 为 `None`，服务层把它作为总览错误展示；pygen 代码生成阶段的失败会带定位。
- **施工顺序**：Task 1 → 7 顺序执行，每个 Task 独立跑绿并提交；前端不引入任何外部 CDN。
