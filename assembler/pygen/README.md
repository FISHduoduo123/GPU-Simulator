# pygen —— 渲染管线的 Python 汇编生成器（v0.7）

Python 里以「像汇编的 Python」编写 GPU kernel：每条调用**立即**追加一条带虚拟寄存器的 IR 指令，
最后统一做线性扫描寄存器分配并输出 `.asm` 文本。24bit 编码、内存布局、SYNC 静态检查、`.hex`
生成全部交给现有汇编器（`assembler/compiler/py/assembler.py` 或 Rust 版），pygen 不复制编码逻辑。

设计文档：`docs/superpowers/specs/2026-12-24-pygen-render-pipeline-design.md`。

## 快速上手

```bash
# 用 pygen 生成 tri_flat 等价内核（构建逻辑内联在 render3d/py/tests/test_golden.py）
python -m unittest render3d.py.tests.test_golden

# 用现有 Python 汇编器编码（Rust 版同理）
python assembler/compiler/py/assembler.py work/pygen/tri_flat_gen.asm work/pygen/tri_flat_gen.hex

# 单元 + 编译 + golden 对拍（stdlib unittest，无需 pytest；路径为 render3d/py/tests）
python -m unittest discover -s render3d/py/tests -t .
```

验收（golden，均在 `render3d/py/sim3d.py` 解释器上逐半字比较帧缓冲 0x8000–0xFFFF）：

- v0.1 `flat_triangle` ↔ 手写 `tri_flat.asm`：8851 个非零像素，0 差异
- v0.2 `gouraud_triangle` ↔ 手写 `tri.asm`：8851 个非零像素、2021 种颜色，0 差异
- v0.3 `draw.line` + `proj.ortho` ↔ 手写 `tetra.asm`：458 像素、6 色线框，0 差异
- v0.4 `solid` ↔ 手写 `spin.asm`：3916 个非零像素，0 差异

## 示例

（示例程序已移除；以下为 API 用法，验证逻辑见 `render3d/py/tests/` 各 golden 测试。）

```python
import sys
sys.path.insert(0, "assembler")
sys.path.insert(0, "render3d/py")

from pygen import Kernel
from components import fb, raster

k = Kernel("tri_flat_gen", grid=(4, 4), warp=(2, 2))
tid = k.tid()
fb.clear(k, tid)                                                   # 协作清屏 + SYNC
raster.flat_triangle(k, (32, 110), (224, 110), (128, 16), color=0x07E0)
fb.refresh(k)                                                      # 写 0x0000 = 1
k.done()

asm_text = k.emit()                    # 或 k.emit(annotate=True) 行尾带 vreg→rN 注释
k.write_asm("tri_flat_gen.asm")
```

## 公开 API（`pygen`）

### Kernel

- `Kernel(name, grid=(4,4), warp=(2,2), next_kernel=None)`：生成 `.kernel` + `.CONFIG`；`next_kernel` 设置时输出自链
- 常量：`const(int)`（U16，LDI，-0x8000..0xFFFF）、`fconst(float)`（F16，IEEE half 位模式 LDI）、`address("sym")`（数据标签地址）
- 类型与运算：`VReg` 带 `U16` / `F16` 标签；U16 的 `+ - * & | ^ << >>`、F16 的 `+ - *` 立即发射对应 ALU/FPU 指令；类型混用报 `BuildError`
- 原地更新：`x += 1`、`x -= y`、`x &= mask` …（写回**同一个** vreg）；`k.set(dst, src)` 生成 `MOV dst src`。
  循环携带状态、`if_/else_` 合流**必须**用原地更新/`k.set`（Python 普通 `=` 只是重新绑定名字，不会生成写回）
- 比较：`a == b`、`!=`、`<`、`>`、`<=`、`>=` 返回 `Cond`（延迟物化），可交给 `if_/while_/braf/sel`
- 结构化控制流：`with k.if_(cond):`、`with k.else_():`、`with k.while_(cond):`；`k.brk()` / `k.continue_()`
- 原始控制流：`k.label(name)`、`k.bra(target, attr=0)`、`k.braf(target, cond)`
- FPU 辅助：`k.i2f(x)`、`k.f2i(x)`、`k.hrecip(x)`、`k.hfma(a,b,c)`、`k.hmax/hmin(a,b)`
- 访存/系统：`k.str(data, base, off=0)`、`k.ldr(base, off=0)`、`k.sync()`、`k.done()`、`k.nop()`
  （偏移字段 f4 是寄存器号：整数字面量会自动物化为常量 vreg）
- 特殊来源：`k.tid()`、`k.warp_id()`、`k.block_x()/block_y()`、`k.grid_x()/grid_y()`（MOV type 1..6）
- 数据：`k.data(name, values)` → `.half`，`k.space(name, n)` → `.space n`
- 位重解释：`k.as_f16(u16)` / `k.as_u16(f16)`（MOV d s，用作内存表 fp16 值进出）
- 输出：`k.emit(annotate=False) -> str`、`k.write_asm(path)`

### 组件（`render3d/py/components`，基于 pygen 生成器）

- `fb.clear(k, tid)`：16 线程协作清屏（每线程 2048 半字、步长 16 半字；`addr = 0x8000 + (tid>>8) + ((tid&255)<<1) + (block_x<<2) + (block_y<<3)`），结束 `SYNC`
- `fb.refresh(k)`：`STR 1 → 0x0000`（REFRESH）
- `raster.flat_triangle(k, v0, v1, v2, color)`：平直着色三角形（顶点 y 排序 → fp16 边斜率 → 行/span 循环写 RGB565），结束 `SYNC`；输入可为 int 字面量或 U16 VReg。**v0.5 起内置屏幕裁剪**：行钳到 `[0,127]`、span 与 `[0,255]` 相交才填充并钳 x，越界部分不写像素（不再环绕写坏地址）
- `raster.flat_triangle(k, v0, v1, v2, color, depth=None, zbuf="ZBUF")`：可选 `depth`（int 0..15 或 U16 vreg 常量）开启 Z 缓冲 4bit 深度测试——逐像素经 `zbuffer.write` 判「新深度 > 已存深度」才写颜色并更新 Z（Z 表须先 `zbuffer.alloc/clear`）
- `raster.gouraud_triangle(k, v0, v1, v2, colors, prefix="")`（v0.2）：Gouraud 着色三角形（对齐手写 `render3d/asm/kernels/tri.asm`）。`colors` 为三顶点 `(r,g,b)` fp16 数值；自动声明 `.DATA` 表 `VCOL/SCX/SYA/SYB/SYC/SIDX/SDY/SCL/SCE`；结束时 `SYNC`（REFRESH 由调用方发射）。**v0.5 起内置屏幕裁剪**（span 钳 x + 行有效守卫，越界行不写像素）
- `raster.textured_triangle(k, v0, v1, v2, uvs, texture, tex_w, tex_h, prefix="", depth=None, zbuf="ZBUF")`：纹理映射三角形——Gouraud 光栅化骨架上，把「插值颜色」换成「插值 (u,v) → 采样 RGB565 纹理」；u/v 钳到纹理范围；结束时 `SYNC`。可选 `depth`（int 0..15 或 U16 vreg 常量）开启 Z 缓冲 4bit 深度测试（同 flat_triangle）
- `fb.rearm(k)`（v0.2）：写 `0x0000 = 0`，重臂 REFRESH（每帧开头）
- `fb.refresh(k)`：`STR 1 → 0x0000`（REFRESH）
- `lut.sin_cos_tables(n=64)` / `lut.add_rotation_tables(k, n=64)`（v0.2）：fp16 `COSTAB`/`SINTAB` 自动生成，默认 64 项与 `spin.asm` 的表示逐位一致
- `frame.frame_tick(k, tid, name="FRAME")` / `frame.frame_read(k, name)` / `frame.global_tid(k, tid)`（v0.2）：帧计数器（仅全局 tid==0 的线程 +1，`SEL` 实现）；自链下一帧由 `Kernel(name, ..., next_kernel=name)` 生成 `next_kernel`
- `proj.ortho(k, x, y, ox=128, oy=64)`（v0.3）：正交投影 `sx = ox + f2i(x)`、`sy = oy − f2i(y)`，返回 (sx, sy)；x/y 为 F16 vreg 或 float
- `proj.persp(k, x, y, z, d, ox=128, oy=64)`：透视投影 `sx = ox + f2i(x·d/z)`、`sy = oy − f2i(y·d/z)`，返回 (sx, sy)；x/y/z 为 F16 vreg 或 float（z 为相机空间深度，需 > 0），d 为焦距。用 hrecip 求 1/z、hfma 做 x·d，再 f2i（RNE）取整
- `draw.line(k, x0, y0, x1, y1, color)`（v0.3）：Bresenham 画线（含两端点，SEL 数据选择、无控制发散），逐像素写 `0x8000|(x<<7)|y`；对齐手写 `_edge_draw_` 宏
- `solid`（v0.4）：八棱锥双轴旋转 + Gouraud 画家填充（对齐手写 `render3d/asm/kernels/spin.asm`）。`solid.emit_tables(k)` 声明 VT/FACETAB/VSCR/SCR/FRAME；`solid.project_all(k, frame)` 双轴旋转投影到 VSCR；`solid.painter_sort(k)` 按每面 z 之和排序远→近；`solid.painter_loop(k, frame, cull=False)` 画家逐面填充（含 ROW/PX 双层循环、SCR 暂存 cR、SCR[60] 面计数）。**v0.5 起 `cull=True` 开启背面剔除**：逐面用屏幕有符号面积判朝向，背面跳过填充与其 SYNC；凸体上剔除背面不改变可见画面但显著减少填充指令
- `zbuffer`：Z 缓冲（4bit 深度，16 级）。`zbuffer.alloc(k, name="ZBUF")` 声明 8192 半字 `.space`（256×128 像素，每半字打包 4 像素 × 4bit）；`zbuffer.clear(k)` 全区清 0（最远/未写）；`zbuffer.write(k, addr, depth, color)` 单像素深度测试写（addr 为帧缓冲地址，深度越大越近）。深度约定：0 = 最远/未写，15 = 最近

## 约束

- 物理寄存器池 `r0–r15`（16 个），与手写 `spin.asm` 的真实寄存器用法一致（PX 循环入口需 16 个同时活跃值）；活跃超过 16 个时进入 v0.7 spill（默认严格模式仍抛 `RegAllocError`；`Kernel.emit()` 默认允许溢出）
- 类型不自动转换：F16 与 U16 运算需显式 `i2f`/`f2i`
- 分支条件码只发射 `{0 EQ, 1 NE, 2 LT, 3 GT, 5 GE}`（与 `sim3d.py` 支持集一致）
- `VReg.__eq__` 返回 `Cond`，VReg 不可哈希/不可作 dict key（分配器内部只用整数 id）
- 生成文件头为 `// generated by pygen v0.7 — do not edit`

## 测试

`render3d/py/tests/`（stdlib `unittest`）：

| 文件 | 覆盖 |
|---|---|
| `test_builder.py` | 运算符/类型、条件规范化（GT/LE 交换操作数）、if/else/while 标签结构、异常、数据/配置文本 |
| `test_regalloc.py` | 不相交区间复用、重叠区区分、循环携带值、寄存器耗尽报错、池范围 |
| `test_emit.py` | 头部/.CONFIG/指令文本、annotate 注释、MOV 特殊寄存器与访存操作数 |
| `test_compile.py` | 示例生成的 `.asm` 经 `assembler/compiler/py/assembler.py` 编译成功且无告警 |
| `test_golden.py` | `sim3d.py` 解释器跑手写与生成两版 `.hex`，帧缓冲逐半字相等（tri_flat） |
| `test_gouraud.py` | Gouraud 组件 helper、参数校验；生成 `tri_gouraud` 内核 与手写 `tri.asm` 在 `sim3d.py` 上帧缓冲逐半字相等（8851 非零像素、2021 色） |
| `test_lut_frame.py` | LUT 与 `spin.asm` 的 COSTAB/SINTAB 逐位相等、`add_rotation_tables` 重复/非法表长报错；`frame_tick/frame_read/fb.rearm` 发射与编译（含自链 `next_kernel`） |
| `test_tetra.py` | `draw.line` 输入复制/非法类型/水平垂直线；生成 `tetra_gen` 内核 与手写 `tetra.asm` 在 `sim3d.py` 上帧缓冲逐半字相等（458 像素、6 色） |
| `test_spin.py` | 生成 `spin` 内核 与手写 `spin.asm` 在 `sim3d.py` 上帧缓冲逐半字相等（3916 个非零像素，0 差异） |
| `test_cull.py` | 背面剔除：culled 帧缓冲与手写 `spin.asm` 逐半字相等（凸体剔除背面不改画面），且指令数少于未剔除版 |
| `test_clip.py` | 屏幕裁剪：越界（X/Y）三角形帧缓冲为空、屏内三角形正常绘制（flat 与 gouraud） |

## 版本与后续

- v0.1：骨架 + 线性扫描 + `fb`/`raster` flat 三角 + tri_flat 对拍
- v0.2：`gouraud_triangle`（与手写 tri.asm 帧缓冲 0 差异）+ 旋转 LUT 自动生成（与 spin.asm 逐位一致）+ `frame_tick`/`fb.rearm` 帧循环部件 + 自链 `next_kernel`
- v0.3：`proj.ortho` 正交投影 + `draw.line` Bresenham 线框 + tetra 构建（与手写 tetra.asm 帧缓冲 0 差异）；`Kernel.hlt()` 支持线程 HLT
- v0.4：`solid` 八棱锥双轴旋转 + Gouraud 画家填充，`solid` 构建 与手写 `spin.asm` 帧缓冲逐半字相等（3916 非零像素，0 差异）；寄存器分配改为精确逐指令 CFG liveness + 区间扫描，物理池 r0–r15（16 个）
- v0.5：**背面剔除**（`solid.painter_loop(cull=True)`，凸体剔除背面画面 0 差异且省填充指令）+ **屏幕裁剪**（`raster.flat_triangle`/`gouraud_triangle` 越界不环绕写坏地址）；修复 builder 嵌套 `if_`（无 else）未闭合的既有 bug
- v0.6：**peephole 优化 pass**（`optimize.py`：自指 MOV 消除 / 复制传播 / 死代码消除；emit 层省略 `MOV rN rN`）
- v0.5.1：**透视投影**（`proj.persp`，hrecip 求 1/z）+ **纹理映射**（`raster.textured_triangle`，u/v 双线性插值 + 采样 RGB565 纹理）+ **Z 缓冲**（`zbuffer`，4bit 深度；`flat_triangle`/`textured_triangle` 可选 `depth` 参数）；纹理/扁平光栅化均带 depth 可走 Z 测试
- v0.7（本版）：**寄存器溢出**（活跃 > 16 时，按 Poletto-Sarkar 启发式溢出活跃区间最久者到 per-lane SPILL 区：def 后 STR / 每个使用点前 LDR 取回；lane 基址按全局线程 ID × 固定槽位步长计算；辅助 vreg 全部登记为保护集，避免溢出循环发散）+ 溢出物化约束（SPILL 区在 framebuffer 之外、帧缓冲逐半字不变）
