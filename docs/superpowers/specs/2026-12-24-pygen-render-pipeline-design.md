# pygen：渲染管线的 Python 汇编生成器设计（v0.1）

- 日期：2026-12-24
- 状态：设计已获用户确认（落盘待审）
- 位置：`assembler/pygen/`
- 相关文档：`assembler/README.md`（.asm 语法与汇编器契约）、`docs/指令集表.md`（24bit 指令编码权威）、`docs/warp/bru_spec.md`（条件码）、`docs/core/alu_spec.md`（标志语义）、`render3d/README.md`（渲染管线现状）

## 1. 背景与定位

`render3d/kernels/*.asm` 是手写的 GPU 汇编渲染内核（tri_flat / tri / tetra / spin / cube，最大 30KB）。手写汇编的开发效率瓶颈在于：16 个物理寄存器全靠人工分配与保持、重复的地址/循环/清屏样板、标签与分支手写、数据表人工展开。

`pygen` 是**汇编器之上的 Python 代码生成前端**，定位为「为基础渲染管线所需部件的封装」：

- Python 代码里以接近汇编的心智模型（顺序发射指令、显式控制流）编写内核；
- 输出 `.asm` 文本，24bit 编码、内存布局、`#include`/宏、SYNC 静态检查、`.hex` 生成全部交给现有汇编器（Rust 版与 Python 版等价），pygen 不复制任何编码逻辑；
- 不做通用编译器式的优化。

## 2. 决策记录（用户逐项确认）

| # | 问题 | 裁定 |
|---|---|---|
| D1 | Python 层的最终产物 | **生成 `.asm`，复用现有汇编器**（不直出 hex、不自带编码器） |
| D2 | 抽象层级 | **对搭建基础渲染管线所需部件的封装**，不是通用编译器 |
| D3 | 寄存器策略 | **虚拟寄存器 + 线性扫描分配** |
| D4 | 验收口径 | **功能等价**：用仓库已有的独立 Python ISA 解释器 `assembler/sim3d.py` 分别运行生成程序与手写 `.hex`，最终显存/帧缓冲逐半字相等；不要求逐周期/逐写事件一致，也不要求与手写源码逐字节一致 |
| D5 | 代码位置 | `assembler/pygen/`（汇编器生态内的生成器层） |
| D6 | v0.1 范围 | 骨架 + CLEAR/REFRESH + flat 三角光栅化 + `.DATA`/启动列表生成 + 对拍脚本；目标 = `tri_flat` 等价复刻（Gouraud/LUT/z 排序留 v0.2+） |
| D7 | 实现路线 | **扁平指令 IR + 立即生成（emit-as-you-go）**：Python 运算符/方法调用立即追加一条带虚拟寄存器的 IR 指令；控制流用结构化上下文管理器生成标签与分支；最后统一做线性扫描并把 vreg 换成物理寄存器 |

## 3. 目标与非目标（v0.1）

**目标**

- 纯标准库 Python（与 `assembler/py/assembler.py` 一致，无第三方依赖）；
- 虚拟寄存器、类型标签（U16 / F16）、运算符重载、结构化 `if_`/`while_` 与原始 `label`/`bra`/`braf` 并存；
- 线性扫描分配器把虚拟寄存器落到物理寄存器 `r0–r14`（`r15` 保留为栈基址，不分配）；
- 组件 `fb.clear`、`fb.refresh`、`raster.flat_triangle`，以及（可选的）像素地址/清屏所需的基础部件；
- `examples/tri_flat_gen.py` 生成的 `.asm` 能被 `assembler/py/assembler.py` 无错编译（无 stderr 告警）且与手写 `tri_flat.asm` 在 `sim3d.py` 上最终显存一致。

**非目标（v0.1 明确不做）**

- 表达式树 IR、常量折叠、CSE、窥孔优化；
- 寄存器溢出（spill）与重物化 —— 活跃 vreg 超过 15 个直接报错；
- Gouraud 着色、LUT 自动生成、z 排序/画家算法、自链帧循环（v0.2+）；
- 重写现有手写内核；改写汇编器或模拟器。

## 4. 架构与模块划分

```
assembler/pygen/
├── __init__.py          # 公开 API：Kernel、F16/U16 值类型、异常
├── ir.py                # 纯数据：VReg、Instr、Label、DataItem、KernelIR
├── builder.py           # Kernel 构建器：vreg 创建、运算符重载、条件、结构化控制流、原始接口
├── regalloc.py          # CFG + 活跃区间 + 线性扫描分配
├── emit.py              # IR → .asm 文本（.DATA/.kernel/.CONFIG/指令/标签）
├── errors.py            # PygenError / RegAllocError 等
├── components/
│   ├── __init__.py
│   ├── fb.py            # CLEAR（16 线程协作清屏）、REFRESH（写 0x0000=1）
│   └── raster.py        # flat 三角光栅化（y 排序 → 边 step → span 循环 → 写显存）
├── examples/
│   └── tri_flat_gen.py  # v0.1 示例：用 pygen 生成 tri_flat 等价程序
└── tests/               # stdlib unittest
```

依赖方向：`components/*` → `builder`（公开 API）→ `ir`；`regalloc` 与 `emit` 只读 `KernelIR`。组件不访问 builder 私有字段。

数据流：

```
Python 描述（Kernel + 组件调用）
   → builder 逐条追加 Instr（操作数是 VReg）
   → KernelIR（含 Label / DataItem / Config）
   → regalloc（CFG → live-in/out → 活跃区间 → 物理寄存器映射）
   → emit（.asm 文本，vreg 替换为 rN）
   → assembler/py/assembler.py → .hex → sim3d.py → 帧缓冲对比
```

## 5. 编程模型

### 5.1 值类型与指令发射

- `VReg` 带类型标签：`U16`（整数/位模式）与 `F16`（IEEE half 位模式）。类型不匹配（如 F16 与 U16 直接相加）抛 `PygenError`，不做隐式转换；
- 运算符**立即**追加 IR 指令（不建表达式树）：U16 的 `+ - * & | ^ << >>` → `ADD SUB MUL AND OR XOR SHL SHR`；F16 的 `+ - *` → `HADD HSUB HMUL`；
- 与 Python `int`/`float` 字面量混用：自动为字面量创建一个常量 vreg（`LDI` 立即数），如 `v + 1` → `LDI t 1` + `ADD d v t`；F16 字面量仅允许可精确表示（或按汇编器规则 RNE 舍入）的 FP16 有限值；
- 显式方法覆盖不能用运算符表达的指令：`k.hfma(a,b,c)`、`k.hmax(a,b)`、`k.hmin(a,b)`、`k.hrecip(a)`、`k.f2i(x)`（HCVT func=8）、`k.i2f(x)`（HCVT func=7）、`k.sel(a,b,cond)`、`k.mov(x)`、`k.str(data, base, off=0)`、`k.ldr(base, off=0)`、`k.sync()`、`k.done()`、`k.nop()` 等；
- 特殊来源：`k.tid()` → `MOV d type=1`（warp_thread_id）；`k.warp_id()`/`k.block_x()`/`k.block_y()`/`k.grid_x()`/`k.grid_y()` 对应 MOV type 2..6；`k.const(v)`、`k.fconst(x)`；
- 所有指令对象保留 min 字段校验（立即数 16bit、偏移 4bit 等），越界在构建期报 `PygenError`。

### 5.2 条件与控制流

- 标志语义（`docs/core/alu_spec.md`）：**仅** `func=0001`（SUB/CMP 合一）更新标志。因此条件对象 `Cond` 在首次被消费时发射 `SUB t a b`（`t` 为一次性临时 vreg），分支/SEL 再带条件码；
- 条件码（`docs/warp/bru_spec.md`）：EQ=0、NE=1、LT=2、GT=3、LE=4、GE=5。pygen 对外提供 `a == b`、`a != b`、`a < b`、`a > b`、`a <= b`、`a >= b` 六种写法；内部只发射 sim3d 支持的 `{0,1,2,3,5}` 五种编码（`<=` 以 `b >= a`（GE）实现，避免依赖 cond=4 的解释器支持）；
- 结构化控制流：
  - `with k.if_(cond): ...`，可接 `with k.else_(): ...`；
  - `with k.while_(cond): ...`：循环头重新求值条件，不满足则退出（条件在循环体内被修改时语义正确）；
  - 退出上下文时自动落标签；`k.brk()` / `k.continue_()` 可选（v0.1 若实现成本高可只在 raw 层提供）；
- 原始接口：`k.label(name)`、`k.bra(name)`、`k.braf(name, cond)` 始终可用，组件内部与需要精确控制生成形态的场景使用；
- 未闭合的上下文在 `k.build()`/`write_asm()` 时报错；引用未定义标签报错。

### 5.3 数据与配置

- `Kernel(name, grid=(4,4), warp=(2,2), next_kernel=None)`：生成 `.kernel name :` 与 `.CONFIG`（`next_kernel` 仅当设置时输出）；
- `k.data(name, values)`：生成 `.DATA` 段中的 `name : .half v1, v2, ...`；`k.space(name, n)`：`name : .space n`；值为 int 或 float（FP16 位模式由汇编器处理，与手写 `.half` 行为一致）；
- 符号引用：`k.address("name")` 或把字符串传给 `k.ldi(v, "name")` 生成 `LDI v name`（由汇编器解析地址）。

### 5.4 API 示意（v0.1 示例的形态）

```python
from pygen import Kernel
from pygen.components import fb, raster

k = Kernel("tri_flat_gen", grid=(4, 4), warp=(2, 2))

tid = k.tid()
fb.clear(k, tid)                                                      # 协作清屏 + SYNC
raster.flat_triangle(k, (32, 110), (224, 110), (128, 16), color=0x07E0)
fb.refresh(k)                                                         # STR 1 -> 0x0000
k.done()

k.write_asm("tri_flat_gen.asm")     # 或 asm_text = k.emit()
```

注：以上为接口形态示意，最终签名以实现与 README 为准。

## 6. 寄存器分配（regalloc）

- 可分配物理寄存器池：`r0–r14`（15 个）；`r15` 固定保留（栈基址寄存器，汇编器对 LDR/POP 目的为 r15 会告警）。v0.1 不使用 PUSH/POP。
- 输入：`KernelIR` 的扁平指令序列 + 标签 + 分支目标。
- 步骤：
  1. 建立基本块与控制流图（标签为块入口；`BRA` 无条件；`BRAF` 双后继；`DONE`/`HLTF` 等为终止）；
  2. 逆向数据流迭代求 live-in/live-out（`live_out = ∪ live_in[succ]`，`live_in = use ∪ (live_out − def)`）；
  3. 为每个 vreg 计算活跃区间 `[start, end]`（首次定义/使用 → 最后一次使用，跨回边按线性序保守覆盖）；
  4. 按 start 排序做线性扫描：维护按 end 排序的 active 表；无空闲寄存器时取 end 最远的 active；若当前区间 end 更小则可回收其寄存器（v0.1 实现可直接采用“有可用即复用、无可用即报错”的简化判定，但须保证正确性）；
  5. 分配失败抛 `RegAllocError`，报出冲突的 vreg 名、所在 Python 位置与活跃区间；不做 spill；
- 输出确定性：相同 IR 必得相同映射（遍历顺序稳定，按 vreg 创建序破平局）；
- 可测：分配器是纯函数，单测覆盖活跃区间计算、复用、回边保守、耗尽报错。

## 7. 组件（v0.1）

### 7.1 `components/fb.py`

- `clear(k, tid)`：16 线程协作清屏 —— 由 tid 计算本线程在显存区（0x8000 起）的首地址偏移与步长 16，循环 2048 次每线程写 0（`STR 0, addr, 0`），循环后 `SYNC`。语义对齐手写 tri_flat 的 `CLEAR_LOOP … CLEAR_DONE: SYNC`；
- `refresh(k)`：`STR 1, base=0(常零), off=0` —— 写显存控制端口 `0x0000` bit0 触发上屏；
- 可选：`pixel_addr(x, y)` 供光栅器复用（`0x8000 | (x<<7) | y`）。

### 7.2 `components/raster.py`

- `flat_triangle(k, v0, v1, v2, color)`：
  - 顶点按 y 升序重排（三段比较交换，对应手写 `FS01`/`FS12`/`FS01B`）；
  - 边插值 step：`HCVT` 转 FP16 → `HRECIP` → `HFMA`/`HMUL`（fp16 域）；
  - 行循环（`ROW`）：按 `row` 与中位 y 的关系选左边界，右边界恒为 AC 边；`HCVT` 取整；左右交换保证 `xiL <= xiR`；span 循环（`PX`）写 `color`；行/像素循环用结构化 `while_` 或原始 `label`/`bra`（以更接近手写热路径为准）；
  - 颜色为 RGB565 半字，点写 `0x8000 | x<<7 | y`；
  - 结束时 `SYNC`（若与帧/面同步契约相关）；
- 输入可为 `VReg` 或 Python 字面量（字面量在组件内转常量 vreg）。

## 8. 发射格式（emit）

- 文本头：`// generated by pygen — do not edit`（含生成器版本/日期可选）；
- `.DEFINE` 仅当需要常量时输出；`.DATA` 段在各 kernel 之前/之后由汇编器统一排布（pygen 按 `.DATA` → `.kernel` 顺序输出）；
- 每个 kernel：`.kernel <name> :`、`.CONFIG` 块（`grid_x/grid_y/warp_thread_x/warp_thread_y`，按需 `next_kernel`）、局部标签、指令（每行 `MNEMONIC operands…`）；
- 标签独占一行 `NAME:`；指令文本严格遵循 `assembler/README.md` §2.7/§2.8（空格分隔、H 字段整数常量、助记符大写）；
- 可选注释模式（如 `emit(annotate=True)`）：行尾 `// v3=r4` 便于对照 IR；默认关闭以免干扰与手写 golden 的目视比对。

## 9. 错误处理

- 统一基类 `PygenError`；子类 `RegAllocError`、`BuildError`（标签未定义/上下文未闭合/类型不匹配/立即数越界等）；
- 错误信息带 Python 侧构造位置（`file:lineno`，借助 `inspect`/调用栈可选）与相关 vreg/标签名；
- 不吞掉汇编器错误：示例/测试流程中汇编器 stderr 原样可见。

## 10. 测试与验收

全部为 stdlib `unittest`（`python -m unittest discover -s assembler/pygen/tests`），无第三方依赖：

1. **regalloc 单测**：小函数活跃区间、复用、回边、耗尽抛 `RegAllocError`；
2. **builder/emit 单测**：运算符、条件、`if_`/`else_`/`while_` 的生成文本断言（关键行）；未闭合上下文报错；未定义标签报错；
3. **编译层集成**：生成 `tri_flat_gen.asm` → 用 `assembler/py/assembler.py` 编译（作为模块调用或子进程），断言退出码 0 且 stderr 无告警（SYNC lint 通过）；
4. **golden 对拍**：`assembler/py/assembler.py` 编译手写 `render3d/kernels/tri_flat.asm` 与生成的 `tri_flat_gen.asm` 各得 `.hex`；分别用 `assembler/sim3d.py` 的加载+执行函数跑到 `DONE`，比较最终显存（至少 0x8000–0xFFFF 帧缓冲区）逐半字相等；
   - 注意 `sim3d.py` 目前是模块级全局状态脚本（`M/R/PC/ZF/NF`），测试需在每次运行前重置其全局状态，或封装成独立函数调用；
5. 运行验证脚本只是在 Python 解释器里跑 ISA 解释，不需要启动 Rust 模拟器或窗口。

## 11. 里程碑

- **v0.1（本设计范围）**：上述骨架 + 组件 + 示例 + 单测/对拍全绿；
- **v0.2**：Gouraud 着色（颜色插值）、LUT 自动生成（SINTAB/COSTAB 64 项）、帧循环自链（`next_kernel` 自引用 + FRAME++）；
- **v0.3**：z 排序/画家算法部件（插入排序）、复刻 tetra → spin；
- 之后：按需扩展组件库（矩阵、纹理/程序化着色等）。

## 12. 开放问题（v0.1 实现时决定，不阻塞本设计）

- 结构化 `while_` 生成 `BRAF` 退出式 vs 手写 `do-while` 的精确形态：优先保证语义正确，性能路径必要时用原始 `label/bra`；
- 是否在 `ir.py` 额外记录 Python 源码位置用于错误信息（可选增强）；
- 是否把 `components` 拆成更细粒度的可组合原语（如单独暴露 `y_sort`、`edge_step`）：v0.1 先整函数，v0.2 按复用需要拆分。
