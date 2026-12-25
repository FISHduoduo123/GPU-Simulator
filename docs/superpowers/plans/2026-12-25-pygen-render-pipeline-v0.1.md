# pygen v0.1（渲染管线 Python 汇编生成器）实现计划

> 设计依据：`docs/superpowers/specs/2026-12-24-pygen-render-pipeline-design.md`（已确认）。
> 执行方式：TDD、小步提交。执行环境：Python 3.14 + stdlib；`assembler/sim3d.py` 依赖 numpy（已验证可用）。

**Goal:** 让 Python 代码生成可编译、与手写 `render3d/kernels/tri_flat.asm` 功能等价的 `.asm`。

**Architecture:** 扁平指令 IR（VReg + Instr）→ CFG/活跃区间线性扫描 → 文本发射；组件层 `fb`/`raster` 只依赖 `Kernel` 公开 API。

**Tech Stack:** Python 标准库（`unittest`/`struct`/`dataclasses`）+ 现有 `assembler/py/assembler.py`、`assembler/sim3d.py`。

---

## 任务清单

### Task 1：包骨架 + 错误类型 + IR 数据

**Files:** Create `assembler/pygen/__init__.py`、`errors.py`、`ir.py`、`tests/__init__.py`

- 错误：`PygenError` / `BuildError` / `RegAllocError`
- IR：`VReg(id, vtype, name, _k)`（运算符分派到 Kernel）、`Instr(op, args, dst, srcs, comment)`、`DataItem(name, values, space)`、`KernelConfig`、`Symbol(name)`
- 验收：`python -c "import pygen"` 成功（`PYTHONPATH=assembler`）

### Task 2：Kernel 构建器（发射、类型、运算符、控制流）

**Files:** Create `assembler/pygen/builder.py`、`tests/test_builder.py`

- `Kernel(name, grid, warp, next_kernel=None)`；`_new_vreg`、`_new_label`、`_append`、`_flush_pending`
- 常量：`const(int)` → LDI（-0x8000..0xFFFF）；`fconst(float)` → `struct.pack('>e')` 位模式 LDI；`address(Symbol)` 
- 类型分派（`binop(op, a, b, dst=None)`）：U16 `+ - * & | ^ << >>`；F16 `+ - *`→`HADD/HSUB/HMUL`；混类型报 `BuildError`
- 原地更新：`VReg.__iadd__/__isub__/__iand__/...` → `k.binop(..., dst=self)`；`k.set(dst, src)` 生成 `MOV dst src`（分支合流/条件交换用）
- 条件：`Cond(a, b, code)`，code ∈ {0 EQ,1 NE,2 LT,5 GE}；规范化 `GT(a,b)→LT(b,a)`、`LE(a,b)→GE(b,a)`
- 结构化：`with k.if_(cond)` / `with k.else_()` / `with k.while_(cond)`，`k.brk()/k.continue_()`；`if_` 退出时挂起，遇到下一条非 `else_` 语句/`emit()` 才补 end 标签
- 原始：`k.label(name)` / `k.bra(target, attr=0)` / `k.braf(target, cond)`；未定义标签、重复标签、未闭合上下文 → `BuildError`
- 指令方法：`hfma/hmax/hmin/hrecip/f2i/i2f/sel/mov/str/ldr/sync/done/nop/tid/warp_id/block_x/block_y/grid_x/grid_y`、`data/space`、`emit(annotate=False)`、`write_asm(path)`
- 测试：运算符生成文本、类型错误、if/else/while 标签结构、未闭合/未定义标签报错、`+=` 原地更新

### Task 3：线性扫描寄存器分配

**Files:** Create `assembler/pygen/regalloc.py`、`tests/test_regalloc.py`

- `allocate(ir) -> dict[vid, phys]`，物理池 `r0–r14`（r15 保留）
- 基本块划分（标签/分支目标/终止指令后切块）；后继：BRA→目标块，BRAF→[目标块, 下一块]，DONE/HLTF→[]，其余 fallthrough
- 块级 live-in/out 不动点；活跃区间：先按指令索引取 min/max，再对每块 `live_in → start=min(start, block.start)`、`live_out → end=max(end, block.end)`
- 线性扫描：按 (start, id) 排序；active 中 `end <= cur.start` 的释放；`free.pop(0)`；无空闲抛 `RegAllocError`
- 测试：两值不相交复用同一寄存器、回边下区间扩张、超过 15 个同时活跃报错

### Task 4：emit（IR → .asm）

**Files:** Create `assembler/pygen/emit.py`

- 头注释 → `.DATA`（如有）→ `.kernel <name> :` → `.CONFIG` → 标签/指令
- `fmt`：VReg→`r{phys}`、int→十进制、float→FP16 位模式整数（数据段）、Symbol/str→名字
- 指令格式与 `assembler/README.md` §2.7 一致（空格分隔、大写助记符、H 整数）
- 测试：`test_emit.py` 简单 kernel 文本断言

### Task 5：组件 `fb.clear` / `fb.refresh`

**Files:** Create `assembler/pygen/components/__init__.py`、`fb.py`、`tests/test_fb.py`

- `clear(k, tid)`：`off = (tid>>8) + ((tid&255)<<1) + (block_x<<2) + (block_y<<3)`；`addr = 0x8000 + off`；`while cnt != 2048: STR 0, addr, 0; addr += 16; cnt += 1`；`SYNC`
- `refresh(k)`：`STR 1, 0, 0`
- 测试：编译生成文本包含 `CLEAR` 循环必要指令；`assembler.py` 可编译

### Task 6：组件 `raster.flat_triangle`

**Files:** Create `assembler/pygen/components/raster.py`、`tests/test_raster_asm.py`

- 输入：顶点坐标（int 或 U16 VReg）与颜色（int 或 U16 VReg）；内部复制到可变 vreg
- y 升序三连条件交换（`with k.if_(ya > yb)` + `k.set` 交换）
- fp16 边斜率：`i2f → hrecip → hmul` 得 `step_ab/step_ac/step_bc`；`x0f=i2f(x0)`、`x1f=i2f(x1)`；可变 `left_ab=x0f`、`right_ac=x0f`、`left_bc=x1f`
- 行循环 `while row != y2:`：`if row < y1: xl=f2i(left_ab) else: xl=f2i(left_bc)`（xl 先建可变 vreg 再 `k.set`）；`xr=f2i(right_ac)`；`if xl>=xr` 交换；`addr_l/addr_r = 0x8000|(x<<7)|row`；`while addr_r >= addr_l: STR color, addr_l, 0; addr_l += 128`；`left_ab+=step_ab; right_ac+=step_ac; left_bc+=step_bc; row+=1`
- 末尾 `SYNC`

### Task 7：示例 + 编译集成测试

**Files:** Create `assembler/pygen/examples/tri_flat_gen.py`、`tests/test_compile.py`

- `build()` 组装 kernel：`tid = k.tid(); fb.clear(k, tid); raster.flat_triangle(k,(32,110),(224,110),(128,16),0x07E0); fb.refresh(k); k.done()`
- `python assembler/pygen/examples/tri_flat_gen.py out.asm`
- 测试：subprocess 调 `assembler/py/assembler.py` 编译生成 asm → 退出码 0、stderr 无告警

### Task 8：golden 对拍（sim3d 解释器）

**Files:** Create `assembler/pygen/tests/test_golden.py`

- 测试内封装 `sim3d` 运行：重置 `R/PC/ZF/NF`，`load_hex`，`PC=M[1]`，循环 `step()` 直到 False 或 300 万条，返回 `M` 副本
- 分别编译手写 `render3d/kernels/tri_flat.asm` 与生成的 `tri_flat_gen.asm` → `.hex` → `sim3d` → 断言 `M[0x8000:0x10000]` 逐半字相等、且等于手写结果（非空）
- 运行：`python -m unittest discover -s assembler/pygen/tests -t assembler/pygen`（或 `-t assembler`）

### Task 9：README + 提交

**Files:** Create `assembler/pygen/README.md`

- 用法、组件清单、约束（循环状态用 `+=`/`k.set` 原地更新；类型规则；r15 保留；不做溢出）
- `git add assembler/pygen docs/superpowers/plans && git commit -m "feat(pygen): v0.1 render-pipeline Python asm generator"`

## 风险与注意

- `VReg.__eq__` 返回 `Cond`，不能用 VReg 作 dict key/set 成员（regalloc 一律用 `vid` 整数）。
- `sim3d` 的 `MOV type!=0` 一律返回 0、单线程执行：golden 对比的是同一解释器下的等价行为。
- 分支条件只用 `{0,1,2,3,5}` 编码（由 Cond 规范化保证）。
- 生成的内核必须通过 `assembler.py` 的 SYNC lint（无 stderr 告警）。
