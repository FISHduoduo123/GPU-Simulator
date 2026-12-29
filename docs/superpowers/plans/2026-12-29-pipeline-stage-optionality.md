# 渲染管线阶段可选性实现计划（pipeline stage optionality）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给 pygen 渲染管线加编译期阶段开关：`pipeline.frame(k, tid, *, clear/rearm/tick/project/sort/cull/raster/refresh)` 按布尔参数决定发射哪些阶段，缺省值等于当前完整管线行为。

**Architecture:** 新增 `render3d/py/components/pipeline.py` 统一组装一帧；从 `solid.painter_loop` 提取 `solid.paint_faces`（行为不变的重构）供 pipeline 复用。pygen 核心、汇编器、sim3d 一行不改，只导入/调用。

**Tech Stack:** Python 3.14 + 仓库内 pygen（`assembler/pygen/`）+ sim3d（numpy）；测试 stdlib unittest。

**设计依据：** `docs/superpowers/specs/2026-12-29-pipeline-stage-optionality-design.md`

**施工须知（重要）：**
- **绝不修改 `assembler/pygen/` 核心**（另一会话所有）。本计划只新增/修改 `render3d/py/components/pipeline.py`、`render3d/py/components/solid.py`、`render3d/py/components/__init__.py`、`render3d/py/tests/test_pipeline.py` 与文档。
- 测试命令都在仓库根（`D:\Codes\GPU`）执行：`python -m unittest discover -s render3d/py/tests -t .`。
- 单测：`python -m unittest render3d.py.tests.test_pipeline -v`（或 `...test_pipeline.TestPipelineStages -v`）。
- 测试产物写 `work/unit/pipeline_<tag>/`（`_workdir.workdir`，已 gitignore），不用系统临时目录。
- 现有 75 测试必须保持全绿；本计划新增 test_pipeline 后应为 75 + 新增数。
- Windows 控制台中文是 GBK 乱码（仅显示问题，文件 UTF-8 正常）。

---

### Task 1：重构 solid.py —— 提取 paint_faces（行为不变）

**Files:**
- Modify: `render3d/py/components/solid.py`（`painter_loop` 在文件末尾，约 425–463 行）

把 `painter_loop` 中的面循环段提取为独立函数 `paint_faces(k, cull=False)`，`painter_loop` 改为顺序调用 `project_all + painter_sort + paint_faces`。同时删除 `painter_loop` 内未使用的死导入 `from . import fb, frame as _frame`（不影响发射的 asm）。

- [ ] **Step 1: 用 apply_patch 替换 painter_loop**

把现有的整个 `painter_loop` 函数（从 `def painter_loop(k, frame, cull=False):` 到文件末尾的 `k.label(loop_end)`）替换为下面两个函数：

```python
def paint_faces(k, cull=False):
    """按 SRC 顺序逐面填充（画家顺序远→近），每面结束一次 SYNC。

    ``cull=True`` 时开启背面剔除：逐面先算屏幕有符号面积，背面（朝向背离观察者）的面
    跳过填充与其 SYNC。凸体上剔除背面不改变可见画面（背面本就被正面遮挡），但能显著
    减少填充指令。朝向判断依赖投影后的屏幕坐标，所有 warp 冗余计算结果一致，故剔除
    决策在 warp 间统一，SYNC 仍按相同程序序被全体 warp 经过。
    """
    # 面计数放在 SCR[60]（对齐手写 spin.asm FACE_LOOP）：避免循环携带 k / 14 两个 vreg，
    # 把寄存器压力压进 r0-r15 的 16 个名额。
    _scr_st(k, k.const(0), 60)
    loop_top = k._fresh_label("face")
    loop_end = k._fresh_label("face_end")
    k.label(loop_top)
    kk = _scr_ld(k, 60)
    k.braf(loop_end, kk >= k.const(N_FACES))
    f = _scr_ld(k, 16 + kk)
    base = k.sel(k.const(1), k.const(0), f >= k.const(8))
    _scr_st(k, base, 93)
    if cull:
        # 背面剔除：有符号面积 > 0 判为背面，跳过填充与 SYNC（全体 warp 决策一致）。
        area = _face_signed_area(k, f)
        with k.if_(area <= k.const(0)):
            draw_face(k, f, base)
            k.sync()
    else:
        draw_face(k, f, base)
        k.sync()
    kk2 = _scr_ld(k, 60)
    _scr_st(k, kk2 + k.const(1), 60)
    k.bra(loop_top)
    k.label(loop_end)


def painter_loop(k, frame, cull=False):
    """清屏后：帧自增 → 投影 → 排序 → 逐面填充（画家顺序远→近）→ SYNC → REFRESH → DONE。

    等价于 project_all + painter_sort + paint_faces 的顺序调用（保持向后兼容）。
    """
    project_all(k, frame)
    painter_sort(k)
    paint_faces(k, cull)
```

- [ ] **Step 2: 跑全量测试确认重构行为不变**

Run: `python -m unittest discover -s render3d/py/tests -t .`
Expected: 全绿（75 个）。test_spin / test_cull 的 golden 对拍必须仍 0 差异——证明提取是纯行为不变重构。

- [ ] **Step 3: 不提交（与后续任务合并提交）**

---

### Task 2：写失败测试 test_pipeline.py

**Files:**
- Create: `render3d/py/tests/test_pipeline.py`

- [ ] **Step 1: 写入完整测试文件**

```python
"""pipeline 阶段可选性验证。

缺省 pipeline.frame 与显式完整组装逐字节一致（golden 经 test_spin 传递）；
各开关独立控制对应阶段的发射；非法组合 / 非 bool 入参抛 BuildError。
"""
import os
import re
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

from components import fb, frame, lut, pipeline, solid  # noqa: E402
from pygen import Kernel  # noqa: E402
from pygen.errors import BuildError  # noqa: E402

import sim3d  # noqa: E402

from _workdir import workdir  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")


def _kernel(name="spin_pipe"):
    k = Kernel(name, grid=(4, 4), warp=(2, 2), next_kernel=name)
    solid.emit_tables(k)
    lut.add_rotation_tables(k)
    return k


def build(**opts):
    """pipeline.frame 组装（缺省 + 覆盖 opts）。"""
    k = _kernel()
    pipeline.frame(k, k.tid(), **opts)
    k.done()
    return k


def build_explicit():
    """显式完整组装（= pipeline.frame 缺省）：clear+rearm+tick+painter_loop+refresh。"""
    k = _kernel()
    tid = k.tid()
    fb.clear(k, tid)
    fb.rearm(k)
    fr = frame.frame_tick(k, tid)
    solid.painter_loop(k, fr)
    fb.refresh(k)
    k.done()
    return k


def assemble_run(text, tag, pre_run=None):
    """写 asm → 汇编 → sim3d 跑到 DONE；返回 (内存副本, 指令数, FRAME 地址)。

    pre_run(sim3d)：load_hex 之后、执行之前回调（用于预写显存哨兵）。
    """
    with workdir("pipeline_" + tag) as td:
        asm = os.path.join(td, "k.asm")
        hexf = os.path.join(td, "k.hex")
        with open(asm, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        proc = subprocess.run(
            [sys.executable, ASSEMBLER_PY, asm, hexf],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=ASSEMBLER)
        assert proc.returncode == 0, proc.stderr
        sim3d.R = [0] * 16
        sim3d.PC = 0
        sim3d.ZF = 0
        sim3d.NF = 0
        sim3d.load_hex(hexf)
        sim3d.PC = sim3d.M[1]
        if pre_run is not None:
            pre_run(sim3d)
        n = 0
        while n < 10_000_000:
            n += 1
            if not sim3d.step():
                break
        mem = list(sim3d.M)
        m = re.search(r"\|\s*FRAME\s*\|\s*([0-9A-Fa-f]{4})\s*\|", proc.stdout)
        faddr = int(m.group(1), 16) if m else None
    return mem, n, faddr


def fb_of(mem):
    return mem[0x8000:0x10000]


class TestPipelineDefault(unittest.TestCase):
    def test_default_asm_matches_explicit_composition(self):
        """缺省 pipeline.frame 与显式完整组装逐字节一致（golden 经 test_spin 传递）。"""
        self.assertEqual(build().emit(), build_explicit().emit())


class TestPipelineStages(unittest.TestCase):
    def test_clear_false_preserves_sentinel(self):
        """clear=False：跑前写入空白像素的哨兵值在跑完仍保留（未清屏）。"""
        def plant(sim):
            sim.M[0x8000] = 0x1234          # (x=0,y=0) 角落，八棱锥不覆盖
        mem, _, _ = assemble_run(build(clear=False).emit(), "clear_off", pre_run=plant)
        self.assertEqual(mem[0x8000], 0x1234, "clear=False 不应清掉哨兵")

    def test_tick_false_keeps_frame_zero(self):
        """tick=False：FRAME 不自增（保持 0）；缺省 tick=True 会自增到 1。"""
        mem_off, _, faddr = assemble_run(build(tick=False).emit(), "tick_off")
        self.assertIsNotNone(faddr)
        self.assertEqual(mem_off[faddr], 0, "tick=False 后 FRAME 应为 0")
        mem_on, _, faddr_on = assemble_run(build(tick=True).emit(), "tick_on")
        self.assertEqual(mem_on[faddr_on], 1, "缺省 tick=True 后 FRAME 应为 1")

    def test_refresh_false_skips_ctrl_write(self):
        """refresh=False：不写 0x0000=1（控制端口保持 rearm 写入的 0）；缺省写 1。"""
        mem_off, _, _ = assemble_run(build(refresh=False).emit(), "refresh_off")
        self.assertEqual(mem_off[0], 0, "refresh=False 后 0x0000 应为 0")
        mem_on, _, _ = assemble_run(build(refresh=True).emit(), "refresh_on")
        self.assertEqual(mem_on[0], 1, "refresh=True 后 0x0000 应为 1")

    def test_raster_false_blank(self):
        """raster=False：清屏后无填充，帧缓冲全零。"""
        mem, _, _ = assemble_run(build(raster=False).emit(), "raster_off")
        self.assertTrue(all(v == 0 for v in fb_of(mem)), "raster=False 帧缓冲应为全零")

    def test_sort_false_changes_draw_order(self):
        """sort=False：按 FACETAB 原序画，帧缓冲非空且与缺省（排序后）不同。"""
        mem_def, _, _ = assemble_run(build().emit(), "sort_default")
        mem_nos, _, _ = assemble_run(build(sort=False).emit(), "sort_off")
        self.assertGreater(sum(1 for v in fb_of(mem_nos) if v), 100, "sort=False 帧缓冲不应为空")
        self.assertNotEqual(fb_of(mem_def), fb_of(mem_nos), "sort=False 画序应与缺省不同")

    def test_cull_passthrough_reduces_instructions(self):
        """cull=True 透传：指令数少于未剔除，且凸体可见画面不变。"""
        mem_c, n_c, _ = assemble_run(build(cull=True).emit(), "cull_on")
        mem_u, n_u, _ = assemble_run(build(cull=False).emit(), "cull_off")
        self.assertLess(n_c, n_u, "cull=True 指令数应少于 cull=False")
        self.assertEqual(fb_of(mem_c), fb_of(mem_u), "凸体剔除背面不改变可见画面")


class TestPipelineValidation(unittest.TestCase):
    def test_raster_requires_project(self):
        k = _kernel()
        with self.assertRaises(BuildError):
            pipeline.frame(k, k.tid(), project=False, raster=True)

    def test_sort_requires_project(self):
        k = _kernel()
        with self.assertRaises(BuildError):
            pipeline.frame(k, k.tid(), project=False, sort=True)

    def test_non_bool_flag_rejected(self):
        k = _kernel()
        with self.assertRaises(BuildError):
            pipeline.frame(k, k.tid(), clear=1)      # int 非 bool

    def test_bad_tid_rejected(self):
        k = _kernel()
        with self.assertRaises(BuildError):
            pipeline.frame(k, 123)                    # 非 VReg


class TestPipelineInstructionCount(unittest.TestCase):
    def test_fewer_stages_fewer_instructions(self):
        """阶段越少指令越少：缺省 > raster=False > 仅生命周期阶段。"""
        _, n_full, _ = assemble_run(build().emit(), "mono_full")
        _, n_noraster, _ = assemble_run(build(raster=False).emit(), "mono_noraster")
        _, n_life, _ = assemble_run(
            build(project=False, sort=False, raster=False).emit(), "mono_life")
        self.assertLess(n_noraster, n_full)
        self.assertLess(n_life, n_noraster)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 跑测试确认失败（pipeline 尚不存在）**

Run: `python -m unittest render3d.py.tests.test_pipeline -v`
Expected: FAIL / ERROR——`ModuleNotFoundError: No module named 'components.pipeline'` 或 import 失败（`from components import ... pipeline ...` 报错）。这是 TDD 的红灯。

- [ ] **Step 3: 不提交（与 Task 3 合并）**

---

### Task 3：实现 pipeline.py + 导出

**Files:**
- Create: `render3d/py/components/pipeline.py`
- Modify: `render3d/py/components/__init__.py`

- [ ] **Step 1: 写入 pipeline.py**

注意：模块内函数名 `frame` 会与 `from . import frame`（frame 组件模块）冲突，故**直接导入 frame 组件的函数** `frame_tick` / `frame_read`，不用 `frame.` 前缀。

```python
"""管线阶段组装：按编译期开关发射一帧渲染管线的各阶段。

缺省参数 = 完整管线（清屏→重臂→帧计数→投影→排序→逐面填充→刷新），与显式组装
fb.clear + fb.rearm + frame.frame_tick + solid.painter_loop + fb.refresh 逐字节一致。

阶段开关（编译期）：clear / rearm / tick / project / sort / cull / raster / refresh。
依赖：sort / raster 需要 project（VSCR 由投影阶段生成）。
"""
from pygen.errors import BuildError
from pygen.ir import U16, VReg

from . import fb, solid
from .frame import frame_tick, frame_read


def _check_tid(k, tid):
    if not isinstance(tid, VReg) or tid._k is not k or tid.vtype != U16:
        raise BuildError("pipeline.frame: tid 必须是本 Kernel 的 U16 VReg（k.tid()）")


def _check_bool(name, value):
    if not isinstance(value, bool):
        raise BuildError("pipeline.frame: %s 必须是 bool: %r" % (name, value))


def frame(k, tid, *, clear=True, rearm=True, tick=True,
          project=True, sort=True, cull=False, raster=True, refresh=True):
    """按开关组装一帧渲染管线。

    发射顺序：clear → rearm → tick → project → sort → raster(cull) → refresh。
    缺省值等于完整管线行为；``k.done()`` 仍由调用方负责；数据表由调用方
    ``solid.emit_tables(k)`` + ``lut.add_rotation_tables(k)`` 准备。
    """
    for name, val in (("clear", clear), ("rearm", rearm), ("tick", tick),
                      ("project", project), ("sort", sort), ("cull", cull),
                      ("raster", raster), ("refresh", refresh)):
        _check_bool(name, val)
    _check_tid(k, tid)
    if (sort or raster) and not project:
        raise BuildError("pipeline.frame: sort/raster 依赖 project（需先投影生成 VSCR）")

    if clear:
        fb.clear(k, tid)
    if rearm:
        fb.rearm(k)

    # 帧号：tick=True 自增（frame_tick 自动建表）；tick=False 且需投影时读当前帧号（先确保 FRAME 存在）
    frame_no = None
    if tick:
        frame_no = frame_tick(k, tid)
    elif project:
        if not any(d.name == "FRAME" for d in k.data_items):
            k.space("FRAME", 1)
        frame_no = frame_read(k)

    if project:
        solid.project_all(k, frame_no)
    if sort:
        solid.painter_sort(k)
    if raster:
        solid.paint_faces(k, cull=cull)
    if refresh:
        fb.refresh(k)
```

- [ ] **Step 2: 更新 __init__.py 导出 pipeline**

把 `render3d/py/components/__init__.py` 的导入行与 `__all__` 加上 `pipeline`，并在模块 docstring 补一行。改后相关部分：

```python
"""render3d 渲染管线部件库：基于 pygen 生成器的渲染管线原语。

- fb     : 帧缓冲 / 显示控制原语（clear、rearm、refresh）
- raster : 光栅化（flat_triangle、gouraud_triangle）
- lut    : 旋转查找表自动生成（COSTAB / SINTAB）
- frame  : 帧循环（frame_tick、frame_read、global_tid）
- proj   : 正交投影（ortho）
- draw   : Bresenham 直线（line）
- solid  : 八棱锥双轴旋转 + Gouraud 画家填充
- zbuffer: Z 缓冲（4bit 深度 alloc/clear/write）
- pipeline: 阶段可选的整帧组装（clear/rearm/tick/project/sort/cull/raster/refresh 开关）
"""
```

并把：
```python
from . import draw, fb, frame, lut, proj, raster, solid, zbuffer

__all__ = ["fb", "raster", "lut", "frame", "proj", "draw", "solid", "zbuffer"]
```
改为：
```python
from . import draw, fb, frame, lut, pipeline, proj, raster, solid, zbuffer

__all__ = ["fb", "raster", "lut", "frame", "pipeline", "proj", "draw", "solid", "zbuffer"]
```

- [ ] **Step 3: 跑 test_pipeline 确认全绿**

Run: `python -m unittest render3d.py.tests.test_pipeline -v`
Expected: 全部 PASS（11 个测试方法）。

- [ ] **Step 4: 跑全量测试确认无回归**

Run: `python -m unittest discover -s render3d/py/tests -t .`
Expected: 全绿（75 + test_pipeline 的方法数）。

- [ ] **Step 5: 不提交（与 Task 4 合并）**

---

### Task 4：文档同步 + 收尾

**Files:**
- Modify: `render3d/README.md`
- Modify: `docs/CHANGELOG.md`

- [ ] **Step 1: render3d/README.md 组件表加 pipeline 行**

在 §1 组件能力表（`| 组件 | 能力 |` 那张表）末尾加一行：
```
| `pipeline.frame` | 阶段可选的整帧组装（clear/rearm/tick/project/sort/cull/raster/refresh 编译期开关） |
```

- [ ] **Step 2: render3d/README.md 新增「阶段可选性」小节**

在 §1 末尾（目录结构之前或组件表之后）加一小节：
```markdown
**阶段可选性（`pipeline.frame`）**：组装一帧渲染管线时可按编译期开关选择阶段——
`pipeline.frame(k, tid, *, clear=True, rearm=True, tick=True, project=True, sort=True,
cull=False, raster=True, refresh=True)`。缺省值等于完整管线（清屏→重臂→帧计数→投影→
排序→逐面填充→刷新），与显式组装逐字节一致。`sort`/`raster` 依赖 `project`（违反抛
`BuildError`）；`clear=False` 可做帧累积，`tick=False` 静态场景，`refresh=False` 离线渲染。
```

- [ ] **Step 3: docs/CHANGELOG.md 追加条目**

在文件末尾追加：
```markdown
- 2026-12-29：**渲染管线阶段可选性**——新增 `render3d/py/components/pipeline.py`：`pipeline.frame(k, tid, *, clear/rearm/tick/project/sort/cull/raster/refresh)` 编译期阶段开关，缺省等于完整管线（与显式组装逐字节一致）；从 `solid.painter_loop` 提取 `solid.paint_faces`（行为不变重构）。新增 `test_pipeline.py`（缺省一致性 / 各开关行为 / 依赖校验 / 指令数单调）。测试全绿。
```

- [ ] **Step 4: 全量测试最终确认**

Run: `python -m unittest discover -s render3d/py/tests -t .`
Expected: 全绿。

- [ ] **Step 5: 清理 work/ 与 __pycache__（可选）**

Run: `rm -rf work render3d/py/components/__pycache__ render3d/py/tests/__pycache__`（work 删不掉时忽略，已 gitignore）

- [ ] **Step 6: 等用户说「提交」再提交推送**

提交信息草案：
```
feat(render3d): 渲染管线阶段可选性——pipeline.frame 编译期阶段开关

- 新增 components/pipeline.py：frame(k, tid, *, clear/rearm/tick/project/sort/
  cull/raster/refresh)，缺省=完整管线（与显式组装逐字节一致）；sort/raster 依赖 project
- 从 solid.painter_loop 提取 paint_faces（行为不变重构）；__init__ 导出 pipeline
- test_pipeline.py：缺省一致性/各开关行为/依赖校验/指令数单调
- README/CHANGELOG 同步；测试全绿
```

---

## 自检（写完计划后对照 spec）

**Spec 覆盖：**
- §3 API（8 开关 + 缺省 + BuildError 校验）→ Task 3 Step 1 ✓
- §3.1 阶段语义表 → Task 3 Step 1 实现 + Task 2 测试覆盖 ✓
- §3.2 依赖规则（sort/raster 需 project；cull+raster=False 忽略；非 bool/tid 校验）→ Task 3 Step 1 + Task 2 TestPipelineValidation ✓
- §4.1 solid 重构（paint_faces 提取、行为不变）→ Task 1 ✓
- §4.2 pipeline.frame（帧号分支 tick/project）→ Task 3 Step 1 ✓
- §5.1 缺省一致性（含 rearm 的逐字节对比 + golden 传递）→ Task 2 test_default + Task 1 重构保障 ✓
- §5.2 各开关行为（clear/tick/refresh/raster/sort/cull/非法组合）→ Task 2 TestPipelineStages + TestPipelineValidation ✓
- §5.3 指令数单调 → Task 2 TestPipelineInstructionCount ✓
- §6 文档 → Task 4 ✓

**Placeholder 扫描：** 无 TBD/TODO；每个代码步骤含完整代码；命令含预期输出。✓

**类型一致性：** `pipeline.frame` 签名在 spec/Task 3/Task 2 测试中一致（`k, tid, *, clear=..., rearm=..., tick=..., project=..., sort=..., cull=..., raster=..., refresh=...`）；`solid.paint_faces(k, cull=False)` 在 Task 1 定义、Task 3 调用一致；`frame_tick`/`frame_read` 直接导入避免 `frame` 名冲突。✓
