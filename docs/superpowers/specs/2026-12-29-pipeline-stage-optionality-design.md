# 渲染管线阶段可选性设计（pipeline stage optionality）

- 日期：2026-12-29
- 状态：设计已获用户确认（落盘待审）
- 位置：`render3d/py/components/pipeline.py`（新增）+ `render3d/py/components/solid.py`（小幅重构）
- 相关文档：[render3d README](../../../render3d/README.md)、[pygen 设计](2026-12-24-pygen-render-pipeline-design.md)

## 1. 背景与目标

当前 pygen 渲染管线的"一帧"由调用方手工拼装：`fb.clear` → `fb.rearm` → `frame.frame_tick` →
`solid.project_all` → `solid.painter_sort` → 逐面填充（`painter_loop` 内部）→ `fb.refresh`。
阶段顺序写死，无法只跑其中几段（如只投影不填充、不清屏做累积、不上屏做离线渲染）。

本次升级为**编译期阶段开关**：组装内核时按布尔参数决定发射哪些阶段的代码，缺省值等于当前完整管线行为。

## 2. 决策记录（用户确认）

| # | 问题 | 裁定 |
|---|---|---|
| D1 | 开关形态 | 编译期开关（组装内核时传参，生成对应 `.asm`），非运行期掩码 |
| D2 | 开关落点 | 新建 `components/pipeline.py` 统一组装一帧；`solid.painter_loop` 保持兼容 |
| D3 | 光栅化路径 | 复用 `solid.py` 现有 painter 路径（project→sort→逐面填充），不碰 pygen 核心 |
| D4 | 阶段集合 | 全部 8 阶段各自独立开关：clear / rearm / tick / project / sort / cull / raster / refresh |

## 3. API

```python
pipeline.frame(k, tid, *,
               clear=True, rearm=True, tick=True,
               project=True, sort=True, cull=False,
               raster=True, refresh=True)
```

- `k`：`Kernel` 实例；`tid`：`k.tid()` 返回的 U16 vreg（与 `fb.clear` / `frame.frame_tick` 同风格，必传并校验）
- `k.done()` 仍由调用方负责；数据表仍由调用方 `solid.emit_tables(k)` + `lut.add_rotation_tables(k)` 准备
- 所有开关必须是 `bool`，否则 `BuildError`

### 3.1 阶段语义（按发射顺序）

| 阶段 | 缺省 | 开启时发射 | 关闭时 |
|---|---|---|---|
| `clear` | True | `fb.clear(k, tid)`（清显存 + SYNC） | 跳过清屏，画在上一帧内容上（累积/残影） |
| `rearm` | True | `fb.rearm(k)`（`0x0000=0` 重臂 REFRESH） | 不写控制端口 |
| `tick` | True | `frame.frame_tick(k, tid)`（FRAME++，tid==0；自动建表） | 不自增；`project=True` 时用 `frame.frame_read(k)` 读当前帧号（静态场景，先确保 FRAME 存在）；`project=False` 时不触碰 FRAME |
| `project` | True | `solid.project_all(k, frame)` | 跳过投影 |
| `sort` | True | `solid.painter_sort(k)` | 跳过画家排序，按 FACETAB 原序逐面画（调试用） |
| `cull` | False | 开启背面剔除（透传给 `paint_faces`） | 不剔除（缺省） |
| `raster` | True | `solid.paint_faces(k, cull=cull)`（逐面填充 + SYNC） | 跳过填充 |
| `refresh` | True | `fb.refresh(k)`（`0x0000=1` 上屏） | 不上屏（离线渲染） |

`tick=True` 且 `project=False` 时仍执行帧计数自增（开关独立）；`tick=False` 且 `project=False` 时不触碰 FRAME。

### 3.2 依赖规则与校验

- `sort=True` 或 `raster=True` 要求 `project=True`（VSCR 由投影阶段生成），否则 `BuildError`
- `project=False` 且 `sort=False` 且 `raster=False`：合法（只剩帧生命周期阶段）
- `cull=True` 且 `raster=False`：cull 被忽略（无填充可剔除），不报错
- `tid` 非本 Kernel 的 U16 vreg、或任一开关非 bool → `BuildError`
- 缺省参数必须生成与现有显式组装**逐字节一致**的 `.asm`（见 §5.1）

## 4. 实现

### 4.1 `solid.py` 小幅重构（行为不变）

从 `painter_loop(k, frame, cull=False)` 中把面循环段（SCR[60] 初始化 → `face` 循环 → `face_end` 标签，
含可选背面剔除）原样提取为 `paint_faces(k, cull=False)`：

```python
def painter_loop(k, frame, cull=False):
    project_all(k, frame)
    painter_sort(k)
    paint_faces(k, cull)
```

发射的指令序列与重构前完全一致（同一调用顺序），现有 `test_spin` / `test_cull` golden 不受影响。

### 4.2 `pipeline.py`（新增）

```python
def frame(k, tid, *, clear=True, rearm=True, tick=True,
          project=True, sort=True, cull=False, raster=True, refresh=True):
    # 1) 校验：bool 开关 + tid vreg + 依赖规则
    # 2) clear  → fb.clear(k, tid)
    # 3) rearm  → fb.rearm(k)
    # 4) 帧号（tick 与 project 独立）：
    #    tick=True            → frame.frame_tick(k, tid)（自动建表，返回自增帧号）
    #    tick=False & project=True → 确保 FRAME 存在后 frame.frame_read(k)
    #    tick=False & project=False → 不触碰 FRAME，frame_no 用不到
    # 5) project → solid.project_all(k, frame_no)
    # 6) sort    → solid.painter_sort(k)
    # 7) raster  → solid.paint_faces(k, cull=cull)
    # 8) refresh → fb.refresh(k)
```

`components/__init__.py` 导出 `pipeline`。

## 5. 测试（TDD，`render3d/py/tests/test_pipeline.py`）

### 5.1 缺省一致性

- `pipeline.frame(k, tid)`（缺省）的 `.asm` 与显式 `fb.clear + fb.rearm + frame.frame_tick + solid.painter_loop + fb.refresh` 的 `.asm` **逐字节一致**（缺省含 `rearm`，对应手写 spin.asm 的重臂步骤 `STR r0 r0 r0`；参照组装必须含 `fb.rearm` 才成立）
- 帧缓冲 golden 经传递性保证：test_spin 已证「显式组装帧缓冲 == 手写 spin.asm」，而缺省 asm 与显式组装逐字节一致 ⇒ 缺省帧缓冲 == 手写 spin.asm（无需在 test_pipeline 重复跑 golden）

### 5.2 各开关行为

| 用例 | 断言 |
|---|---|
| `clear=False` | 运行前手写显存哨兵值 `0x1234` 于空白区像素 → 跑完哨兵仍在；`clear=True` 时被清 0 |
| `tick=False` | 跑完 `FRAME==0`（在 kernel 尾部读 FRAME 写回显存读出）；缺省为 1 |
| `refresh=False` | 跑完 `M[0]==0`；缺省为 1 |
| `raster=False` | 帧缓冲全零（clear=True 时） |
| `sort=False` | 帧缓冲非空且与缺省不同（画序变化）；`project=True, sort=False, raster=True` 合法 |
| `cull=True` | 帧缓冲 == test_cull 剔除结果 == 手写 spin golden，且指令数 < 未剔除 |
| `project=False, sort=False, raster=False` | 合法；帧缓冲全零；指令数显著少于缺省 |
| 非法组合 | `raster=True,project=False`、`sort=True,project=False`、非 bool 开关 → `BuildError` |

### 5.3 指令数单调

阶段越少指令越少（缺省 > `raster=False` > 仅生命周期阶段）。

## 6. 文档

- `render3d/README.md`：组件表加 `pipeline` 行；新增"阶段可选性"小节（API + 语义表 + 依赖规则）
- `docs/CHANGELOG.md`：追加条目

## 7. 非目标

- 运行期阶段掩码/显存控制位（编译期开关已满足需求）
- 阶段重排/插入（顺序固定）
- 透视投影、Z 缓冲、剔除以外的阶段参数化（沿用现有组件能力）
- `raster.gouraud_triangle` 等通用三角形组件的阶段开关（本次只统一 `solid` painter 路径）
