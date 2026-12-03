# GPU 模拟器

用 **Rust（纯标准库、零依赖）** 以「代码模拟电路行为」的方式搭建 GPU 基础线程核心，并组装成一个 **Warp**（4 核 + BRU + PC + 内存）运行观察。指令 24bit，权威依据见 [`docs/指令集表.md`](docs/指令集表.md)（原 `refs/GPU指令集.xlsx` 已移除）。

已实现：寄存器组、整数 ALU、FP16 FPU、线程核心、BRU、内存、顶层装配与命令行模拟器。

## 快速上手

```bash
cargo build                                        # 编译
cargo run --bin gpu -- demo                        # 内置示例（PC=0）
cargo run --bin gpu -- run <程序文件> [最大周期]    # 连续跑
cargo run --bin gpu -- step <程序文件> [周期数]    # 交互单步
cargo run --bin gpu -- gpu <最大周期>                # GPU 设备：2-kernel 链表，打印调度器/每 warp/每核内部状态
```

## 命令行

- 启动时**交互式设置 PC**（`0x…`=十六进制，否则十进制，空=0，越界 0..65535 拒绝）。
- `step` 每周期提示：`s`/空行=下一周期，`m`=以 .hex 格式打印当前内存，`q`/EOF=退出；停机自动结束。
- 每周期打印：`pc/instr/en/jump`、BRU（state/收敛栈/调用栈）、每核 `En/stt/flags/mask/r0..r15`。
- `gpu`（设备模式）逐周期打印 **GPU 内部状态**：调度器（6 寄存器/光标）、每 warp（WCU 状态/`task_addr`/坐标/`mem_en`/PC/使能/freeze/sync）、BRU（收敛栈/调用栈）、每核（状态/掩码/标志/栈计数器/r0..r15）。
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
└── src/  lib.rs main.rs regfile.rs alu.rs fpu.rs thread_core.rs bru.rs memory.rs system.rs
```

## 组件与状态

| 模块 | 规格 | 源码 | 状态 |
|---|---|---|---|
| 寄存器组 | `docs/core/regfile_spec.md` | `src/regfile.rs` | 已实现 |
| 整数 ALU | `docs/core/alu_spec.md` | `src/alu.rs` | 已实现 |
| FP16 FPU | `docs/core/fpu_spec.md` | `src/fpu.rs` | 已实现 |
| 线程核心 | `docs/core/thread_core_spec.md` | `src/thread_core.rs` | 已实现；访存/原子/SYNC 待展开 |
| BRU | `docs/warp/bru_spec.md` | `src/bru.rs` | 已实现；收敛栈细节待完善 |
| 内存 | `docs/memory/memory_spec.md` | `src/memory.rs` | 已实现；协议待展开 |
| PC / Warp | `docs/warp/pc_spec.md` / `docs/warp/warp_spec.md` | — | 已确认 |
| WCU（warp 控制单元） | `docs/warp/wcu_spec.md` | — | 工作/待机状态机；`task_addr`=调度器 kernel 地址；4 坐标输出作 MOV type 0011–0110 数据源；PC 跳转 mux 已定 |
| Warp 内存接口 | `docs/warp/warp_mem_if_spec.md` | — | 设计中；同地址 STR 优先级 0>1>2>3 已定 |
| 全局内存控制器 | `docs/memory/global_mem_controller_spec.md` | — | 设计中（分支 design/memory-decouple） |
| 全局调度器 | `docs/scheduler_spec.md` | — | 设计中；4 任务包端口 + 3 读口 + `cfg_base_addr` 已定；block 配置列表格式已定（汇编器产出） |
| GPU 顶层 | `docs/gpu_spec.md` | `src/gpu.rs`（Gpu/Wcu/Warp/Scheduler） | **已实现**：调度器 + 4 warp 槽位 + 全局内存仲裁 + SYNC 栅栏；`start` 上升沿 / `done` 寄存器 |
| SYNC（跨 warp 同步栅栏） | `docs/warp/sync_spec.md` | `src/gpu.rs` | 已实现（逻辑行为） |

## 文档

- [`docs/指令集表.md`](docs/指令集表.md) — 24bit 指令集权威字段表（每条指令的编码与字段含义）
- [`docs/gpu_spec.md`](docs/gpu_spec.md) — GPU 顶层端口（`start`/`done`/`cfg_addr`）与内部装配
- [`docs/gpu_workflow.md`](docs/gpu_workflow.md) — **GPU 工作流（完整优化版）**：`start`→派发→执行→同步→完成 的整条流水
- 架构/执行流图：[`docs/diagrams/architecture_gpu.mmd`](docs/diagrams/architecture_gpu.mmd)、[`docs/diagrams/execution_flow_gpu.mmd`](docs/diagrams/execution_flow_gpu.mmd)
- 顶层索引：`docs/PROJECT_STATUS.md`（交接框架 + 文档指针）、`docs/coding_roadmap.md`（编码就绪清单）、`docs/open_items.md`（架构待办总表 A–E）
- `docs/` 下另有各模块规格（core / warp / memory）与 Mermaid 架构图（`docs/diagrams/`）
