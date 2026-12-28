# GPU 汇编编译器（assembler）

**v1.0.0（第一代）** — 独立 Rust 子项目（纯 std，无第三方依赖）。把 GPU 汇编源文件（`.asm`）编译为 24bit 指令流 + 整段半字内存镜像，输出简易文本十六进制文件（`.hex`），并在编译成功时向 stdout 打印四段 ASCII 报告。

本目录分两层：`compiler/`（Rust + Python 双实现汇编编译器）与 `pygen/`（渲染管线用的 Python 汇编**生成器**核心——把 IR 渲染成 `.asm` 文本，再交由本目录的编译器编码为 `.hex`）；基于二者构建的渲染管线在 `../render3d/`。

| 项 | 说明 |
|---|---|
| 交付形态 | 命令行 `assembler <输入.asm> <输出.hex>`；另有功能等价的 Python 版（§1.2） |
| 源码 | Rust：单文件 `compiler/src/main.rs`（含内联单元测试）；Python：单文件 `compiler/py/assembler.py`（纯标准库） |
| 状态 | Rust 单测全绿，clippy / fmt 干净；Python 版与 Rust 版对拍一致 |

## 1. 运行

### 1.1 Rust 版

```bash
cd assembler
cargo build --release
cargo run -- compiler/examples/bresenham.asm target/bresenham.hex       # 画线示例（Bresenham）
cargo run -- compiler/examples/display_test.asm target/display_test.hex # 四色条显示
```

**快速编译**：`compiler\examples\compile.bat` —— 把一个或多个 `.asm` 文件拖到图标上（或 `compiler\examples\compile.bat <a.asm> [b.asm ...]`），每个输入自动在同目录生成同名 `.hex`；脚本自动以项目根目录为工作目录，优先用已编译的 `target\x86_64-pc-windows-gnu\release\assembler.exe`（与仓库根 `.cargo/config.toml` 的目标一致），没有则先 `cargo build --release --target x86_64-pc-windows-gnu`。

- 错误与警告走 **stderr**（带 `文件:行号` 定位）；成功退出码 0。
- 编译**成功**时向 **stdout** 打印四段报告（§6）。
- `#include "..."` 相对**输入 .asm 所在目录**解析；找不到只告警、不报错。

### 1.2 Python 版

`compiler/py/assembler.py` 是 Rust 版的**功能等价移植**（纯标准库，无需 Rust 工具链）：

```bash
cd assembler
python compiler/py/assembler.py compiler/examples/bresenham.asm target/bresenham.hex       # 画线示例（Bresenham）
python compiler/py/assembler.py compiler/examples/display_test.asm target/display_test.hex # 四色条显示
```

- 输出 `.hex`、stdout 四段报告、stderr 告警/错误定位均与 Rust 版**逐字节一致**。
- 唯一系统层差异：`#include` 缺失告警括号内的 OS 错误文本（Rust 取 Windows 本地化文本、Python 取 C 英文），不影响行为。

## 2. 语法规则

### 2.1 词法

- **行注释**：`//` 到行尾（预处理剥除，保留空行占位以维持行号）。
- **空白**：空格 / 制表符分隔 token；多余空白折叠。
- **数字**：十进制、`0x` 十六进制、`0b` 二进制，可带前导 `-`；按目标位宽校验（LDI imm 16bit；H 字段 4bit；访存偏移 4bit；分支地址 16bit）。
- **小数（浮点立即数）**：可写 `1.5`、`-2.25` 这样的十进制小数。在 **LDI 立即数** 与 **`.half` 数据值** 中自动转换为 **IEEE 754 半精度（binary16）16bit 位模式**（round-to-nearest-even）；超出 FP16 可表示范围（约 ±65504）或得 NaN/Inf 时报错并带行号。表达式混有小数时整体按 f64 计算，最终再转 FP16，如 `(1.5 + 2) * 2`。其它只接受整数的位置（`.space` 数量、H 字段、访存偏移、`.CONFIG` 数值等）遇到小数会报「此处需要整数」。
- **表达式**：`+ - * /`、括号、一元负号、上述数字前缀。
- **标识符**：字母 / 数字 / 下划线，首字符须字母或下划线，无长度上限。

### 2.2 顶层结构

```
#include "xxx.inc"        # 可选，内容并入 .DEFINE

.DEFINE                   # 可选段（分组标记）
.define _N_ 16
.macro _f_(x)
    PUSH \(x)

.DATA                     # 可选全局数据段
mat_A : .half 1, 2, 3, 4
mat_C : .space 4*2

.kernel mat_add :         # 一个或多个平铺 kernel 块
    LOOP:
    ADD r1 r1 r3
    BRA LOOP 0
    DONE
```

- 段声明关键字：`.DEFINE` / `.DATA` / `.kernel`（小写也认）；`.define` / `.macro` / `.half` / `.space` 前缀匹配。
- 没有 `.TEXT` 段；顶层 = 可选 `.DEFINE` + 可选 `.DATA` + 多个 `.kernel`。

**段顺序灵活**：三种段的相对先后可任意调换，不影响结果——

- `.DATA` 可写在 `.kernel` 之前/之后/多个 kernel 之间；多个 `.DATA` 段会按出现顺序合并，统一放在启动列表区之后的全局数据区（地址 0 保留，见 §3）。
- `.DEFINE`（`.define` / `.macro`）可写在任意位置（包括所有数据/kernel 之后），常量支持向后引用，故顺序无关。
- 顶层裸 `.half` / `.space`（无 `.DATA` 段）默认算全局数据。

**唯一限制：段之间是平铺、不可嵌套/中途打断。** 在一个 `.kernel` 内部插入 `.DATA` 会结束当前 kernel，其后的指令即「出现在 `.kernel` 之外」而报错。`.DATA` / `.DEFINE` / `.kernel` 必须一段一段地写。

### 2.3 数据段与标签（`.DATA` 及 kernel 内局部静态区）

- `名字 : .half v1, v2, …` —— 每值占 1 个半字，连续排布；值可用**逗号或空格**分隔，可为表达式。
- `名字 : .space N` —— 保留 N 个半字，初始化为 0。
- 可裸写 `.half …` / `.space N`（无标签）。`.half` 值范围 `-0x8000 ..= 0xFFFF`。
- **标签**：`名字:` 或 `名字 :`（冒号前后空格随意）。数据标签 → 数据起始半字地址；指令标签 → 该指令地址。
- `.kernel` 内出现的 `.half`/`.space` 落入该 kernel 的**局部静态区**（§3）；其标签为该 kernel 的**局部静态符号**，仅在同一 kernel 内可见可引用，不与全局符号表冲突。

### 2.4 `.define` 常量

```
.define 名字 表达式
```

- 名字须为合法标识符（否则报错 + 行号）。
- VALUE 为**表达式文本**，按完整 token 在指令操作数 / 表达式 / 宏实参处替换后统一求值；**允许向后引用**。
- 条件码 / 类型常量（`_EQ_ 0` … `_FGE_ 15`）可直接写在 H 字段位置，但 H 字段本质仍是整数。

### 2.5 `.macro` 宏

```
.macro 名字(p1, p2, ...)
    宏体行…（注释/空行不算结束）
    下一个 .define / .macro / 段声明才结束宏体
```

- **宏调用**：`名字(实参1, 实参2)` 或无参宏裸写 `名字` / `名字 ()`。宏名**区分大小写**，**不忽略首尾下划线**（`THREAD_start` ≠ `_THREAD_start_`）。
- 实参**逗号分隔**；`\(形参)` 做**原始文本替换**（可进表达式）。实参个数须与形参严格一致，否则报错 + 行号。
- 支持**嵌套调用**，深度上限 64，带环检测（`A→B→A` 报「宏循环调用」+ 行号）。
- **宏内标签**：指令标签按实例唯一化——每个宏维护独立计数器，外到内展开时每次实例化 +1，追加 `__<n>` 后缀并同步改写宏内引用；**落在 `.half`/`.space` 上的静态分配标签不唯一化、保留原名**，作为该 kernel 的局部静态符号。
- `.kernel` 内未命中任何指令/宏的大写标识符行 → 跳过并向 stderr 告警（不报错）。
- 未定义的标识符/常量/参数（如 `\(rs)` 而形参无 rs）→ 报错 + `文件:行号`。

### 2.6 `.CONFIG` 配置段（生成每 kernel 的启动列表区）

```
.kernel mat_add :
.CONFIG
grid_x = 32
grid_y = 16
warp_thread_x = 8
warp_thread_y = 4
next_kernel = mat_scale        # 可选：下一个 kernel 名（链引用）
LDI r1 7
DONE
```

- `.CONFIG` 必须位于某 `.kernel` 内（否则报错）；每个 kernel 至多一个。
- **位置灵活**：在 kernel 内可放在开头、指令之间或局部数据声明之后，编译结果不变；**不能放到 `.DATA` 段或顶层**（会报「`.CONFIG` 必须位于 `.kernel` 内」），也不能被 kernel 内的 `.DATA` 打断（同段序限制）。无论写在哪，启动列表区都按 kernel 顺序依次排在地址 1 起。
- 键值 `key = value` 每行一条：`grid_x` / `grid_y` / `warp_thread_x` / `warp_thread_y` 为数值（可表达式），`next_kernel` 为**下一个 kernel 的名字**（编译器解析成入口地址）。`grid_x/grid_y` 或 `warp_thread_x/warp_thread_y` 缺省/为 0 时报错。
- **每个 kernel（无论有无 `.CONFIG`）都固定有一个 6 半字的「启动列表区」**；所有 kernel 的启动列表区依次排在地址 1 起（共 N×6 半字，`kernelK` 的启动列表在 `1 + 6K`），随后才是全局 `.DATA` 区——启动列表基址是常数，`--cfg-base 1` 恒成立。6 项：`code_start` / `next` / `grid_x` / `grid_y` / `block_x` / `block_y`。
- kernel 内部排列 = 局部静态区 → 指令区（启动列表区不再属于 kernel 内部）。
- 有 `.CONFIG`：grid/warp_thread 取配置值、`next` 取 `next_kernel` 解析出的地址；无 `.CONFIG`：grid/block 填 0。`next` 未填 / 无下一个 kernel 时记 **0**。
- **`block_x = grid_x ÷ warp_thread_x − 1`、`block_y = grid_y ÷ warp_thread_y − 1`（逐轴整数除法，不乘 warp；0 基最大坐标，与 G2 一致，如 32÷8=3）**；不能整除时向 stderr 告警并按整数除法截断；grid 小于 warp_thread 时报错。

### 2.7 指令书写规则

- **助记符大写**（`ADD`、`DONE`…）。寄存器 `r0–r15` 大小写皆可。
- **操作数空格分隔、不用逗号**：`ADD r1 r2 r3`。
- **H 字段**（type / cond / func）用**整数常量**写，不写 `EQ` 等符号名。
- 仅「H 可变」指令在**行尾显式写 H 整数**（如 `MOV r1 r2 2`、`BRA LOOP 0`、`HLTF 3`）；H 固定/未用的指令不写，编译器自动填 0。

### 2.8 指令操作数形式

| 指令 | 操作数 | 说明 |
|---|---|---|
| `NOP` `SYNC` `HLT` `DONE` `RET` | 0 | RET 编码 f5=1 |
| `MOV` | 2 或 3 | `MOV d s type`；或 `MOV d s`（s 为寄存器→寄存器⇔寄存器，type=0）；或 `MOV d type`（s 非寄存器→读特殊寄存器，src=0） |
| `LDI d imm16` | 2 | 立即数 16bit，占 f2..f5；可写小数（自动转 FP16 位模式） |
| `SEL d a b cond` | 4 | cond 为 4bit 整数 |
| `ADD SUB CMP MUL XOR XNOR AND NAND OR NOR NOT` | 3 | `d a b`，三者皆寄存器，func=H |
| `SHL SHR` | 3 | `d src 移位量寄存器`（移位量来自寄存器） |
| `HADD HMUL HRECIP HMAX HMIN` `HSUB` | 3 | `d a b` |
| `HFMA d a b c` | 4 | f4=c |
| `HCVT d s` | 2 | |
| `BRA target f5属性` | 2 | target=标签或 16bit 地址 |
| `BRAF target cond` | 2 | |
| `BRAP target` `REA target` `CALL target` | 1 | |
| `STR data base offset` `LDR d base offset` | 3 | offset 为 4bit 整数或寄存器 |
| `PUSH s` `POP d` | 1 | 栈基址 r15 |
| `ATADD ATSWAP` | 4 | `d value base offset` |
| `ATCAS d cmp base offset` | 4 | |
| `HLTF cond` `DONEF cond` | 1 | cond 4bit 整数 |

- **分支 / CALL 目标**：标签名或 16bit 数值表达式，编码进 f1..f4（`addr<<4`），f5 留属性/cond。
- **SYNC 配对契约静态检查**（2026-12-24，`lint_kernel`）：编译期检查 `SYNC` 是否被可能发散的分支控制（控制依赖于条件依赖 `warp_id`/`block_x`/`block_y` 的 BRAF 区域）。检测到则打 stderr 警告（不报错、照常编码）。污染源：`MOV type 0010/0011/0100`（warp 间可能不同）；`0001`（warp_thread_id，各 warp 一致）与 `0101/0110`（grid_x/grid_y，kernel 级常量）不污染；`LDR/POP/AT*` 载入值不污染（跨 warp 差异不可静态判定，见 `docs/warp/sync_spec.md` §5）。误报可能：if/else 两侧对称包含 SYNC 时。
- **r15 告警**：`r15` 为栈基址。读内存类指令（`LDR`/`POP`/`ATADD`/`ATSWAP`/`ATCAS`）目的寄存器为 `r15` 时打 stderr 警告（不报错，照常编码）。
- 完整助记符见 `KNOWN_MNEMONICS`（`compiler/src/main.rs` 内）。

## 3. 内存布局（半字寻址）

**一个地址 = 一个 16bit 半字。** 布局顺序：

```
地址 0 ── 保留（填 0，其他设备的控制映射）
地址 1 ── kernel0 启动列表区 ──┐ 所有 kernel 的启动列表依次排在镜像头（§2.6），共 N×6 半字
        ── kernel1 启动列表区 ─┤ （cfg-base 恒为 1）
        ── 全局数据区 (.DATA) ─┼ 每 .half 值 +1，.space N 占 N 半字
        ── kernel0 局部静态区 ─┼ 宏展开出的 .half/.space 落在此
        ── kernel0 指令区 ─────┤ 每条 24bit 指令占 2 半字地址（PC 步长 +2）
        ── kernel1 局部静态区 ─┤
        ── kernel1 指令区 ─────┘
```

- 指令 24bit `I` 跨两半字存放（大端）：低地址半字 = `I[23:8]`，高地址半字 = `I[7:0]`。
- 数据与指令同处一段连续半字内存，同字节序（大端）。

## 4. 指令编码（24bit）

`I = op<<20 | f1<<16 | f2<<12 | f3<<8 | f4<<4 | f5`，`op=I[23:20]`，`f_n=I[20-4n ..]`。

| op | 含义 |
|---|---|
| 0x0 | NOP |
| 0x1 | MOV |
| 0x2 | LDI（imm16 占 f2..f5） |
| 0x3 | SEL |
| 0x4 | 整数 ALU（H=func） |
| 0x5 | FP16（H=func） |
| 0x6 / 0x7 | BRA / BRAF |
| 0x8 | BRAP(f5=0) / REA(f5=1) |
| 0x9 | CALL(f5=0) / RET(f5=1) |
| 0xA | 访存/原子（H=子操作） |
| 0xB..0xF | SYNC / HLT / HLTF / DONE / DONEF |

整数 ALU func：ADD=0, SUB/CMP=1, MUL=2, XOR=4, XNOR=5, AND=6, NAND=7, OR=8, NOR=9, NOT=A, SHL=B, SHR=C。
FP16 func：HADD=0, HSUB/CMP=1, HMUL=2, HRECIP=3, HFMA=4, HMAX=5, HMIN=6, HCVT=7。
访存 H：STR=0, LDR=1, PUSH=2, POP=3, ATADD=4, ATSWAP=5, ATCAS=6。
条件码整数：EQ=0 … UGE=9，FEQ=10 … FGE=15（通常用 `.define` 常量写）。

## 5. 输出 `.hex` 格式

简易文本，**每行 8 个半字**：

```
0000: 0000 0001 0002 0003 0004 0001 0002 0003
0008: 0004 0000 0000 0000 0000 0000 0000 0000
```

> 首个半字（地址 0）固定为 `0000`——保留给其他设备的控制映射，不存放镜像内容。

- 地址列为**半字地址**（十六进制 4 位），每行 8 项，下一行地址 **+8**。
- 每项为该半字的 16bit 值（4 位十六进制，大端直读）。
- 内容为整段连续内存：**地址 0 固定为 0（保留，其他设备的控制映射）** → 地址 1 起按序：各 kernel 启动列表区（N×6 半字）→ 全局数据区 → 各 kernel 局部静态区 → 各 kernel 指令区。启动列表基址恒为 1，模拟器 `--cfg-base 1` 恒成立。

## 6. stdout 四段报告（仅编译成功时）

ASCII 表格，列宽按终端显示宽度计算（CJK 计 2 列），边框严格对齐：

- **① 内存结构**：各区域 名 / 起始 / 结束 / 大小(半字) + 总计（首行为「保留区（地址 0，其他设备控制映射）」）。
- **② 启动列表区**：各 kernel 的 入口地址 / next / grid_x / grid_y / block_x / block_y / 是否有 .CONFIG。
- **③ 宏列表**：宏定义（名 / 参数 / `文件:行号`）+ 宏调用展开点（调用位置 → 展开自 / 行流段，含嵌套）。
- **④ 标签列表**：`标签 → 半字地址(十六进制)`，按地址升序。

## 7. 目录结构

```
assembler/
├── Cargo.toml / Cargo.lock
├── .gitignore
├── README.md / TODO.md
├── compiler/            # 编译器（Rust + Python 同一文件夹）
│   ├── src/main.rs     # Rust 全部源码（单文件 + 内联测试）
│   ├── py/assembler.py # Python 版（纯标准库，与 Rust 版对拍一致）
│   └── examples/       # bresenham.asm（画线）/ display_test.asm（RGB 四色条）/ gpu_core.inc（.define 宏头）/ compile.bat（拖拽编译脚本，§1.1）
└── pygen/              # 核心生成器（builder/emit/ir/regalloc/optimize/spill/errors/__init__；渲染前端组件已移至 ../render3d/py/components/）
```

> 渲染管线（投影/光栅化/纹理/Z 缓冲等 Python 组件、sim3d 模拟器、测试、verify 脚本）在仓库根的
> `../render3d/`（见其 README）。本目录只含**汇编编译器**（Rust + Python）与 **pygen 核心生成器**。

## 8. 版本历史

- **2026-12-24**：新增 **SYNC 配对契约静态检查**（`sync_lint`）：编译期检查 `SYNC` 是否被可能发散的分支控制（控制依赖于条件依赖 `warp_id`/`block_x`/`block_y` 的 BRAF 区域），命中则 stderr 警告（不报错）；Rust 与 Python 双实现同步，warn-only。见 §2.7 与 `docs/warp/sync_spec.md` §5。
- **2026-12-10**：镜像布局再调整：**所有 kernel 的启动列表区依次前移至地址 1 起**（共 N×6 半字，`kernelK` 在 `1 + 6K`），全局 `.DATA` 区顺延其后；启动列表基址成为常数，GPU 模拟器 `--cfg-base 1` 恒成立，不再随 `.DATA` 长度漂移。Rust 与 Python 双实现同步。注意：有 `.DATA` 的镜像中 `.DATA` 符号地址相对旧布局后移，须重新汇编使用，旧 `.hex` 不可复用；模拟器 `--cfg-base` 对新布局恒为 1。
- **2026-12-09**：镜像布局改为**地址 0 保留（填 0，其他设备的控制映射）**，全局数据区 / 启动列表区 / 局部静态区 / 指令区整体从地址 1 起；`.hex` 从地址 0 输出占位 0；stdout 报告①新增「保留区（地址 0，其他设备控制映射）」首行；所有标签 / 启动列表基址 / `next` 链地址自然 +1；与之联动需以 `--cfg-base 1`（或 hex 中首个启动列表地址）启动模拟器。Rust 与 Python 双实现同步。（后续 2026-12-10 再调整：启动列表区前移到镜像头，cfg-base 恒为 1。）
- **v1.0.0（第一代）**：首个正式版本。支持 `.asm → .hex` 编译、宏系统（`.DEFINE`/`.define`/`.macro`）、每 kernel 6 半字启动列表区（`.CONFIG`）、stdout 四段报告，提供 Rust 与 Python 双实现。