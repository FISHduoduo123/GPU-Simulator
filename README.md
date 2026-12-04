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
- 多种运行模式：连续运行（`run`）、交互单步（`step`，含 `s/m/q`）、GPU 设备内览（`gpu`）。

## 快速上手

```bash
cargo build
cargo run --bin gpu -- run <程序文件> [最大周期]
cargo run --bin gpu -- step <程序文件> [周期数]
cargo run --bin gpu -- gpu <最大周期>
```

> 各行含义：编译 ／ 连续跑 ／ 交互单步 ／ GPU 设备模式（载入镜像→输入 kernel 表基址→回车开始，ASCII 表格打印调度器·每 warp·每核内部状态）。
> 命令请**逐条输入，不要带上行尾注释 `# …`**（cargo 会把 `#` 当参数报 `unexpected argument '#'`）。
> 本机未装 MSVC 时，项目已含 `.cargo/config.toml` 默认使用 MinGW(`x86_64-pc-windows-gnu`) 链接，直接 `cargo build` 即可。

## 命令行

- 地址输入一律按 **16 进制**（`0x` 前缀可有可无，如 `1000`=`0x1000`），空=0，越界 0..65535 拒绝。
- `step` 每周期提示：`s`/空行=下一周期，`m`=以 .hex 格式打印当前内存，`q`/EOF=退出；停机自动结束。
- 每周期打印：`pc/instr/en/jump`、BRU（state/收敛栈/调用栈）、每核 `En/stt/flags/mask/r0..r15`。
- `gpu`（设备模式）先载入程序镜像（.hex/汇编），再交互式输入 **kernel 表基址**（16 进制，空=0），回车即产生一次 `start` 上升沿开始执行；逐周期打印 **GPU 内部状态**：调度器（6 寄存器/光标）、每 warp（WCU 状态/`task_addr`/坐标/`mem_en`/PC/使能/freeze/sync）、BRU（收敛栈/调用栈）、每核（状态/掩码/标志/栈计数器/r0..r15）。
- 程序文件（首行含 `:` 判定为 .hex）：
  - **.hex 内存镜像** `ADDR: w0 w1 …`（半字地址）：载入统一内存，指令按大端 2 半字打包取指。
  - **汇编/24bit 十六进制**：每行一条指令，`#` 注释。

## 目录结构

```
GPU/
├── Cargo.toml / README.md
├── docs/指令集表.md            # 指令集权威（24bit 编码，逐条确认）
├── tools/dump_xlsx.py         # 重读指令集脚本（源 .xlsx 已移除，待清理）
├── assembler/                 # 汇编编译器（另一会话）
├── docs/                      # 规格 / 清单 / 待办
└── src/  lib.rs main.rs regfile.rs alu.rs fpu.rs thread_core.rs bru.rs memory.rs system.rs gpu.rs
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
| 全局调度器 | `docs/scheduler_spec.md` | `src/gpu.rs`（Scheduler） | **已实现**：3 读口→6 寄存器，block 按行派发到 4 槽位，kernel 链式推进 |
| GPU 顶层 | `docs/gpu_spec.md` | `src/gpu.rs`（Gpu/Wcu/Warp/Scheduler） | **已实现**：调度器 + 4 warp 槽位 + 全局内存仲裁 + SYNC 栅栏；`start` 上升沿 / `done` 寄存器 |
| SYNC（跨 warp 同步栅栏） | `docs/warp/sync_spec.md` | `src/gpu.rs` | 已实现（逻辑行为） |

## 文档

[![GPU 架构总览（点击打开交互式版）](docs/diagrams/architecture_gpu.png)](docs/diagrams/architecture_gpu.html)

> 上图是静态预览；**点击图片**打开交互式版本（滚轮缩放 / 拖拽平移 / 点击节点看详情 / 8 步执行流演示）。

- [`docs/指令集表.md`](docs/指令集表.md) — 24bit 指令集权威字段表（每条指令的编码与字段含义）
- [`docs/gpu_spec.md`](docs/gpu_spec.md) — GPU 顶层端口（`start`/`done`/`cfg_addr`）与内部装配
- [`docs/gpu_workflow.md`](docs/gpu_workflow.md) — **GPU 工作流（完整优化版）**：`start`→派发→执行→同步→完成 的整条流水
- 架构/执行流图（**单文件、已配色区分模块**）：[`docs/diagrams/architecture_gpu.mmd`](docs/diagrams/architecture_gpu.mmd)（①模块架构 ②周期级执行流）
- 交互式架构浏览（Archify 风格、自包含 HTML）：[`docs/diagrams/architecture_gpu.html`](docs/diagrams/architecture_gpu.html)（缩放/平移/点击节点看详情/8 步执行流演示，直接用浏览器打开）
- 顶层索引：`docs/PROJECT_STATUS.md`（交接框架 + 文档指针）、`docs/coding_roadmap.md`（编码就绪清单）、`docs/open_items.md`（架构待办总表 A–E）
- `docs/` 下另有各模块规格（core / warp / memory）与 Mermaid 架构图（`docs/diagrams/`）
