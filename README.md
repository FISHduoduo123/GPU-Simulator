# GPU 模拟器 · GPU Simulator

用 **Rust（纯标准库、零第三方依赖）** 实现的 GPU **行为级（behavioral）模拟器**：以「软件模拟电路行为」的方式，自底而上搭建 SIMT GPU 微架构，逐周期运行、观察与验证。指令 24bit，权威依据见 [`docs/指令集表.md`](docs/指令集表.md)。

## 目标与定位

- **行为级建模**：寄存器组、整数 ALU、FP16 浮点单元、指令译码线程核、分支恢复单元（BRU）、程序计数器（PC）、warp 控制单元（WCU）与全局内存控制器，均以「组合逻辑 + 时钟上升沿提交」建模，可精确对齐到单周期。
- **完整指令体系**：自定义 **24-bit 指令集**，覆盖寄存器/立即数/选择、整数、FP16 浮点、流控（BRA/BRAF/BRAP/REA/CALL/RET）、访存（STR/LDR/PUSH/POP）与系统（SYNC/HLT/DONE 等）指令。
- **整机仿真**：GPU 顶层 = **全局块调度器** + 4 个 warp 槽位（每 warp 含 4 核 + BRU + PC + WCU）+ 全局内存仲裁 + 跨 warp 同步栅栏（SYNC）。
- **可观性**：命令行可逐周期打印调度器、每个 warp、每个线程核的内部状态，适合教学、架构探索与指令集/汇编器交叉验证。

## 特性一览

- 4-thread（2×2）SIMT warp：锁步取指、栈式分支收敛、独立调用栈。
- FP16（IEEE 754 half）浮点：HADD/HSUB/HMUL/HRECIP/HFMA/HMAX/HMIN/HCVT。
- 全局块调度：block 按行发派到多 warp 槽位；kernel 链表（`cfg1`）链式推进。
- 整机运行模式：`run`（连续）与 `step`（交互单步，`s/m/q`），均运行完整 GPU（调度器 + 4 warp + 全局内存 + SYNC）。
- 显存映射显示：`0x8000–0xFFFF` 映射 256×128 RGB565；写显存不直接上屏，半字 `0x0000` 控制端口触发刷新（bit0）/清屏（bit1），`gpu run` 时 Win32 窗口按事件重绘（关窗即退出）。

## 快速上手（两种方式）

### 方式一：直接使用预编译 exe（Release 附件）

1. 下载 `gpu-v0.1.2-windows-x64.zip` 并解压，得到 `gpu.exe`。
2. 在 exe 所在目录打开 PowerShell / 终端。**PowerShell 默认不从「当前目录」找可执行文件，需加 `.\` 前缀**：

   ```powershell
   .\gpu.exe --help
   .\gpu.exe run D:\某路径\macro_out.hex
   ```

   双击 exe 会一闪而过——它是命令行程序，打印帮助后退出，属正常现象。
3. `run` 连续运行，`step` 逐周期单步，两者都跑完整个 GPU（调度器 + 4 warp）。

### 方式二：从源码编译运行

```bash
cargo build --release                          # 无 MSVC 时项目已内置 MinGW(x86_64-pc-windows-gnu) 配置，直接 cargo build 即可
.\target\x86_64-pc-windows-gnu\release\gpu.exe run <程序文件>
cargo run --release --bin gpu -- run <程序文件>   # 或这样直接跑（release，快）
```

### 方式三：作为 Rust 库使用（`gpu_core` crate）

`src/lib.rs` 导出的公开 API 即**正式对外接口**（2026-12-24 E1 裁定）：`Gpu` / `Memory` / `Framebuffer` / `Scheduler` / `Wcu` / `Warp` / `GpuSystem` / `ThreadCore` / `RegFile` / `ALU` / `FPU` / `BRU` 及 `op` / `enc` / `enc_ldi` 常量与各模块 spec 结构体。典型用法：

```rust
use gpu_core::{Gpu, Memory};

let mem = Memory::new(0x10000);            // 半字数量 = 64K
// …载入程序镜像到 mem（Memory::write）
let mut gpu = Gpu::with_memory(mem, 0x0001); // 0x0001 = kernel 启动列表基址
let mut out = gpu.step(true);              // start 上升沿
while !gpu.done { out = gpu.step(false); } // 逐周期推进
// out: cycle / running / done / warps（每 warp 的 pc、WCU 状态、使能、栅栏）/ 调度器光标
```

约定：① `run` 的 Win32 窗口只属于 CLI，库本身不开窗；② 不承诺 C ABI / 跨语言 FFI；③ 0.x 期间小版本可微调，破坏性变更会记入 `docs/CHANGELOG.md`；④ 验收口径：`cargo check/build` 通过 + `gpu run` 跑到 `[done]` + render3d `py/verify/verify_full.py`/`verify_cubes.py` 逐像素差异=0。

## 命令行

### 通用规则

- 子命令：`run`（连续运行）与 `step`（交互单步），两者都跑**整个 GPU**（调度器 + 4 warp + 全局内存 + SYNC）。
- **地址一律 16 进制**：可带 `0x`/`0X` 前缀，也可省略（`1000` 即 `0x1000`）；范围 0..65535，越界拒绝。地址提示的空行一般表示 0，**唯一例外**：kernel 表基址的空行 = `0x0001`（地址 0 保留给控制端口；启动列表固定从 `0x0001` 起，含 `.DATA` 的镜像也恒成立，默认即可）。
- 程序文件类型按首行是否含 `:` 判定：**.hex 内存镜像**（每行 `地址: 字0 字1 …`，地址/字均为 16 进制半字），或**汇编/24bit 十六进制**（每行一条指令，`#` 注释、支持助记符，见 `--help`）。
- 退出码：`0` 正常结束（done / 单步主动退出）；`1` 参数错误或镜像载入失败。
- `gpu --help` 打印完整帮助。

### `gpu run` —— 连续运行

```bash
gpu run <程序文件> [最大周期] [--cfg-base HEX] [--trace] [--max-cycles N]
```

| 参数 | 说明 |
|---|---|
| `<程序文件>` | 必填。`.hex` 镜像或汇编源文件 |
| `[最大周期]` | 可选，缺省**不限**（直到 done / 关窗退出）；也可写 `--max-cycles N`（`0` = 无限）；到达上限即停止并打印一行状态摘要 |
| `--cfg-base HEX` | 可选（`--cfg-base 0x0001` 或 `--cfg-base=0x0001`）。直接指定 **kernel 表基址**并跳过询问；不给时：交互模式回车 = `0x0001`；非 TTY（管道/重定向）读一行有则用之、否则默认 `0x0001`。启动列表固定从 `0x0001` 起，默认即对所有镜像有效 |
| `--trace` | 可选。恢复**逐周期三表打印**；默认安静，run 结束时仅打印一行摘要（如 `[done] …` / `[达到最大周期 …]` / `[窗口已关闭] …`） |

行为要点：

- 启动顺序：先载入镜像 → 询问 kernel 表基址（回车 = `0x0001`，启动列表固定从该地址起；随即产生一次 start 上升沿开始执行）→ 建 GPU 并打印 `== GPU 设备：… kernel 表基址=0x… 最大 N 周期 ==` → 开 Win32 显示窗口。
- 仅 `run` 开窗（`step` 不开）；窗口与模拟并行推进，**关掉窗口即退出进程**；模拟先结束时窗口保留最后画面，终端按回车退出（关窗同样退出）。
- 显存映射：`0x8000–0xFFFF` 映射 256×128 RGB565 屏，写显存不直接上屏；半字写 `0x0000` 控制端口触发 REFRESH（bit0，全屏刷新）/ CLEAR（bit1，黑屏不动内存），bit0|bit1 = 先清后刷。窗口仅在 REFRESH/CLEAR/初始化三时机重绘。

### `gpu step` —— 交互单步

```bash
gpu step <程序文件> [周期数] [--cfg-base HEX]
```

- `[周期数]` 为单步上限，缺省**不限**。
- 每走一周期提示一次：`s` 或空行 = 下一周期；`m` = 以 `.hex` 镜像格式打印当前内存（不消耗周期）；`q` 或 EOF = 退出。
- HLT/DONE 后自动结束。适合配合逐周期三表观察。

### 性能（重要）

debug 构建慢一个数量级以上。发布级速度：

```bash
cargo run --release -- run <程序文件>
# 再激进一档（本机专用指令集）：
RUSTFLAGS="-C target-cpu=native" cargo run --release -- run <程序文件>
```

`Cargo.toml` 的 `[profile.release]` 已启用 fat LTO + `codegen-units=1` + `opt-level=3`。

### 常用示例

```bash
# 最常用：release 跑一个镜像（启动列表固定从 0x0001 起，默认即可）
cargo run --release -- run render3d/asm/kernels/tetra.hex

# 不交互：直接指定 kernel 表基址（默认 0x0001 恒有效）
cargo run --release -- run tetra.hex --cfg-base 0x0001

# 看逐周期细节（三表）
cargo run --release -- run tetra.hex --trace

# 单步调试，最多 100 周期
cargo run --bin gpu -- step tetra.hex 100
```

## 状态输出各表每列含义

每周期打印三张表：

**① 调度器表**

| 列 | 含义 |
|---|---|
| cycle | 周期数 |
| running | 调度器是否在运行 |
| done | 整机完成（所有 kernel 派完且所有 warp 停机 且下一个 kernel 基址为 0） |
| cfg.code | 当前 kernel 代码起始地址（配置项 cfg0） |
| cfg.next | 下一个 kernel 列表基址（cfg1；`0x0000` = 结束） |
| block | 当前 kernel 的 block 维度，`block_x×block_y` 为 **0 基最大坐标**（cfg4/cfg5；维数 = block+1，如 2×3 表示 2×3 个 block） |
| grid | 网格维度 `grid_x×grid_y`（cfg2×cfg3） |
| 光标 | 下一个待派 block 坐标 `(nxt_x,nxt_y)`，0 基 |
| 载入 | 当前 kernel 配置是否已载入（cfg_loaded） |
| 派完 | 当前 kernel 的 block 是否全部派完（all_dispatched） |

**② 每 warp 汇总表（4 行 = 4 个 warp）**

| 列 | 含义 |
|---|---|
| warp | warp 槽位号 0–3 |
| WCU | warp 控制单元状态：`Standby`=待机等派发 / `Work`=执行中 |
| task_addr | 本 warp 当前 kernel 代码起始地址（WCU 中的任务指针） |
| coord | 当前 block 坐标 `(block_x,block_y)(grid_x,grid_y)` |
| mem_en | 该 warp 访存接口是否开启 |
| pc | 该 warp 的 PC（半字地址） |
| en | 4 核使能 `ON`/`--` |
| freeze | 因 SYNC 冻结（等待栅栏释放） |
| sync | 已发出 SYNC 请求（等待其他 warp 到齐） |
| BRU | 分支单元状态（`普通(n)` / `收敛·路径1(n)` / `收敛·路径2(n)`） |
| conv | 收敛栈（`p1 m<4bit掩码> @<地址>`，多项逗号分隔，`-` = 空） |
| call | 调用栈（返回地址，`-` = 空） |

**③ 每核表（16 行 = 4 warp × 4 核）**

| 列 | 含义 |
|---|---|
| w / c | warp 号 / 核号 |
| stt | 核状态（`RUN`/`HLT`/`RSV`/`DONE`） |
| mask | 掩码寄存器（16 进制） |
| flags | 16bit 标志位 |
| ctr | 栈计数器（PUSH/POP 用，地址 = r15 + ctr） |
| r0..r15 | 通用寄存器 |

## 目录结构

```
GPU/
├── Cargo.toml / README.md
├── docs/指令集表.md            # 指令集权威（24bit 编码，逐条确认）
├── assembler/                 # 汇编编译器（另一会话）
├── render3d/                  # 渲染管线：py/（pygen 组件 + sim3d + tests + verify）+ asm/（参考内核）
├── docs/                      # 规格（core/warp/memory/gpu/ 子目录）/ 清单 / 待办
└── src/  lib.rs main.rs regfile.rs alu.rs fpu.rs thread_core.rs bru.rs memory.rs system.rs gpu.rs display.rs
```

## 组件与状态

| 模块 | 规格 | 源码 | 状态 |
|---|---|---|---|
| 寄存器组 | `docs/core/regfile_spec.md` | `src/regfile.rs` | 已实现 |
| 整数 ALU | `docs/core/alu_spec.md` | `src/alu.rs` | 已实现 |
| FP16 FPU | `docs/core/fpu_spec.md` | `src/fpu.rs` | 已实现 |
| 线程核心 | `docs/core/thread_core_spec.md` | `src/thread_core.rs` | 已实现；访存/原子待展开（SYNC 见 GPU 顶层） |
| BRU | `docs/warp/bru_spec.md` | `src/bru.rs` | 已实现；收敛栈细节待完善 |
| 内存 | `docs/memory/memory_spec.md` | `src/memory.rs` | 已实现（**多端口：16 读写 + 7 读**（`read_ports`/`write_ports`）；单背板 16bit 单元） |
| PC / Warp | `docs/warp/pc_spec.md` / `docs/warp/warp_spec.md` | — | 已确认 |
| WCU（warp 控制单元） | `docs/warp/wcu_spec.md` | `src/gpu.rs`（Wcu） | **已实现**：工作/待机状态机，`task` 脉冲→Work+`mem_en`+坐标寄存器，`init` 复位 BRU/核心 |
| Warp 内存接口 | `docs/warp/warp_mem_if_spec.md` | `src/gpu.rs` | 已实现（warp 内同址写仲裁 0>1>2>3；读广播） |
| 全局内存控制器 | `docs/memory/global_mem_controller_spec.md` | `src/gpu.rs` | **已实现**：先读后写、同址写按 warp 优先级、读按端口路由/同址广播（G10/G11） |
| 全局调度器 | `docs/gpu/scheduler_spec.md` | `src/gpu.rs`（Scheduler） | **已实现**：3 读口→6 寄存器，block 按行派发到 4 槽位，kernel 链式推进 |
| GPU 顶层 | `docs/gpu/gpu_spec.md` | `src/gpu.rs`（Gpu/Wcu/Warp/Scheduler） | **已实现**：调度器 + 4 warp 槽位 + 全局内存仲裁 + SYNC 栅栏；`start` 上升沿 / `done` 寄存器 |
| SYNC（跨 warp 同步栅栏） | `docs/warp/sync_spec.md` | `src/gpu.rs` | 已实现（逻辑行为） |
| 显存显示屏 | `docs/display_spec.md` | `src/display.rs`（Win32 FFI 在 `main.rs`） | 已实现（0x8000–0xFFFF → 256×128 RGB565；`0x0000` 控制端口触发刷新/清屏） |

## 文档

[![GPU 架构总览（点击打开交互式版）](docs/diagrams/architecture_gpu.png)](docs/diagrams/architecture_gpu.html)

> 上图是静态预览；**点击图片**打开交互式版本（滚轮缩放 / 拖拽平移 / 点击节点看详情 / 8 步执行流演示）。

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — **架构总览 + 新会话接手路线**（先读这份）
- [`docs/指令集表.md`](docs/指令集表.md) — 24bit 指令集权威字段表（每条指令的编码与字段含义）
- [`docs/gpu/gpu_spec.md`](docs/gpu/gpu_spec.md) — GPU 顶层端口（`start`/`done`/`cfg_addr`）与内部装配
- [`docs/gpu/gpu_workflow.md`](docs/gpu/gpu_workflow.md) — **GPU 工作流（完整优化版）**：`start`→派发→执行→同步→完成 的整条流水
- 架构浏览（交互式、Archify 风格、自包含 HTML）：[`docs/diagrams/architecture_gpu.html`](docs/diagrams/architecture_gpu.html)（缩放/平移/点击节点看详情/8 步执行流演示，直接用浏览器打开）
- 变更历史 / 裁决记录：[`docs/CHANGELOG.md`](docs/CHANGELOG.md)
- `docs/` 下另有各模块规格（core / gpu / memory / warp）与显存显示屏规格
