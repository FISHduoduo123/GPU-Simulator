# GPU 模拟器 · 架构总览（新会话接手必读）

> 本文是**唯一入口**：读完本文（约 10 分钟），再按第 9 节的顺序深入各规格文档，即可掌握本项目的 GPU 架构、原理与当前实现状态。
> 本文只搭骨架、指路标，不重复规格细节——细节一律以各 `*_spec.md` 与 `docs/指令集表.md` 为准。
> 会话交接规则与硬性约束见 [`PROJECT_STATUS.md`](PROJECT_STATUS.md)（本文件管「懂架构」，它管「守规矩」）。

- 工作区：`D:\Codes\GPU` · 远程：`FISHduoduo123/GPU-Simulator`
- 语言/依赖：Rust，纯标准库，零第三方依赖
- 更新日期：2026-12-24

---

## 1. 一句话定位

用 **Rust** 从零搭建的 **GPU 行为级模拟器**：以「组合逻辑 + 上升沿提交」逐周期建模每一模块（寄存器组 / ALU / FPU / 译码 / 分支 / 内存 / 调度），可精确对齐单周期行为，用于架构探索、教学与汇编器交叉验证。

名片：**SIMT**、4 warp × 4 核（2×2）、**24bit 自定义指令集**、统一内存、block 行列调度。

## 2. 一张图看懂整体

```
                ┌───────────────────── GPU 顶层 ─────────────────────┐
                │                                                     │
 start ───────▶ │  全局调度器 Scheduler ──┐   (读 cfg 列表 / 派发)    │
 cfg_addr ────▶ │  cfg0..cfg5 寄存器      │                          │
 done ◀─────── │                          ▼                          │
                │  ┌─Warp0─┐ ┌─Warp1─┐ ┌─Warp2─┐ ┌─Warp3─┐             │
                │  │ 4 核   │ │      │ │      │ │      │             │
                │  │ + BRU  │ │      │ │      │ │      │             │
                │  │ + PC   │ │      │ │      │ │      │             │
                │  │ + WCU  │ │      │ │      │ │      │             │
                │  └───┬────┘ └──┬───┘ └──┬───┘ └──┬───┘             │
                │      └─────────┴────┬───┴────────┘                  │
                │        warp 内存接口（同址写优先级 0>1>2>3）           │
                │                        ▼                             │
                │       全局内存控制器（16 写 + 7 读端口）                │
                │                        │                             │
                │       统一内存（64K 半字 · 大端 · 0x0000–0xFFFF）     │
                │       └ 0x8000–0xFFFF = 显存（256×128 RGB565）       │
                └─────────────────────────────────────────────────────┘
```

组件一句话：

| 模块 | 一句话 | 规格 |
|---|---|---|
| 全局调度器 | 读内存中的 kernel 启动列表，按 FIFO 把 block 派发到 4 个 warp 槽位 | `gpu/scheduler_spec.md` |
| warp 槽位 ×4 | 每个 warp = 4 线程核 + BRU（分支收敛）+ PC + WCU（待机/工作状态机） | `warp/warp_spec.md` |
| 线程核 | 译码 + ALU/FPU + 寄存器组，SIMT 锁步执行 | `core/thread_core_spec.md` |
| 全局内存控制器 | 16 读写 + 7 读端口；同址写低端口优先、读广播 | `memory/global_mem_controller_spec.md` |
| 统一内存 | 64K×16bit 大端，指令区/数据区同源 | `memory/memory_spec.md` |
| 显示屏外设 | 显存映射 256×128 RGB565；`0x0000` 控制端口（REFRESH/CLEAR），写显存不直接上屏 | `display_spec.md` |

## 3. 核心概念速查

| 概念 | 含义 |
|---|---|
| **block / grid** | 一个 block = 一个 warp = 4 线程核（固定）；`grid_x/grid_y` 是网格维度，`block_x/block_y` 是 0 基最大坐标（维数 = +1；`block_x=0,block_y=0` = 1 个 block），由汇编器算好 |
| **warp_id** | warp 槽位号（写死的 2D 编号，不进端口）；`warp_thread_id` = 核内 2D 编号（`(k>>1, k&1)`） |
| **SIMT 锁步** | 4 核同拍取同一条指令执行；分歧时 BRU 用**收敛栈 + 使能掩码**分路径执行 |
| **BRU** | 分支恢复单元：处理 BRA/BRAF/BRAP/REA/CALL/RET，维护收敛栈（路径1/2）与调用栈 |
| **WCU** | Warp 控制单元：`Standby`↔`Work` 状态机；收到调度器 `task` → 锁存坐标、`mem_en=1`、发 `init` 复位 BRU/核心、PC←任务入口 |
| **SYNC 栅栏** | 跨 warp 同步：warp 停机等齐 → 全体释放（`docs/warp/sync_spec.md`） |
| **cfg 列表** | 每个 kernel 在内存里占 6 个半字：`code_start / next / grid_x / grid_y / block_x / block_y`；`next=0` = 链尾 |
| **kernel 链** | 调度器读当前列表 → 派发 → 读 `next` 换下一个 kernel，直到 `next==0` |
| **cfg1==0** | 「最后一个 kernel」的哨兵，等价于正常 `done` |
| **.hex 镜像** | 程序入口镜像格式：每行 `地址: 字0 字1 …`（地址/字均为 16 进制半字） |

## 4. 一次完整运行是怎样的（start → done）

1. **start 上升沿** → GPU 复位 4 warp + 调度器，按 `cfg_addr` 记下 kernel 启动列表基址。
2. **读配置**（组合，1 拍）：从 `addr / addr+2 / addr+4` 三个 32bit 读出，拆成 6 个 16bit 寄存器 `cfg0..cfg5`（`code_start / next / grid_x / grid_y / block_x / block_y`）。
3. **派发**：每周期对每个 `WCU=Standby` 的槽位发任务包（`task` 1 拍脉冲 + `task_addr` + 坐标），`cnt_x/cnt_y` 0 基自增（`cnt_x > block_x` 换行）。
4. **WCU 收 task** → `Work`、锁存坐标、`mem_en=1`、置 `init`：本拍 PC←`task_addr`、BRU 清栈并 `bru_en=1111`，核心复位。
5. **执行**：4 核锁步取指/译码/执行；分歧走 BRU 收敛；访存走 warp 内存接口 → 全局内存控制器。
6. **SYNC**：遇 SYNC 的 warp 冻结等齐；全部工作 warp 到齐 → 一次性释放。
7. **收尾**：`cnt_y > block_y`（派发完）且全部 warp 待机 → `cfg1==0` 则 `done=1`（寄存器，下一上升沿生效）；否则按 `cfg1` 链式换下一个 kernel 继续。

完整逐拍细节见 [`gpu/gpu_workflow.md`](gpu/gpu_workflow.md)；时序语义见 [`gpu/gpu_spec.md`](gpu/gpu_spec.md)。

## 5. 内存模型

- **统一内存**：64K × 16bit 半字，地址 `0x0000–0xFFFF`；指令区/数据区同源（取指与数据共用同一内存）。
- **大端**：指令按 2 半字存放（低地址=高字节 `I[23:8]`）；取指 `fetch = read32be(pc, BE_FETCH) >> 8`。
- **字节使能**：核心 `BE_CORE=01`、取指 `BE_FETCH=11`；数据读写 `LDR/STR` 32bit。
- **PUSH/POP**：走普通读写请求（无专用端口）；地址 = `r15 + 16bit 栈计数器`（PUSH 下拍 +1，POP 本拍组合 −1、下拍提交）。
- **端口**：16 读写 + 7 读（`src/memory.rs` 的 `read_ports`/`write_ports`）；同址写按低端口优先、同址读广播、读写同拍读旧值；全部**当前周期组合完成**。
- **显存映射**：`0x8000–0xFFFF` = 256×128 RGB565（`addr = 0x8000 | (x<<7) | y`）；写显存不直接上屏——半字 `0x0000` 控制端口：bit0 REFRESH 上升沿→全屏刷新（内存→帧缓冲）、bit1 CLEAR 上升沿→黑屏（内存不动），`gpu run` 时 Win32 窗口按事件重绘（关窗即退出）。见 `display_spec.md`。

## 6. 指令集速览

24bit：`op = I[23:20]`，`f1..f5 = I[19:16] / [15:12] / [11:8] / [7:4] / [3:0]`。

| 类别 | 例子 |
|---|---|
| 整数 ALU / 立即数 | `ADD/SUB/...`、`LDI`、`SEL`、`CMP` |
| FP16 浮点 | `HADD/HSUB/HMUL/HRECIP/HFMA/HMAX/HMIN/HCVT` |
| 流控 | `BRA/BRAF/BRAP/REA`（分支与收敛）、`CALL/RET`（调用栈） |
| 访存 | `STR/LDR`（base+off）、`PUSH/POP`（栈） |
| 系统 | `MOV`、`SYNC`、`HLT/HLTF`、`DONE/DONEF` |

权威字段表 = [`指令集表.md`](指令集表.md)（已逐条确认）。

## 7. 源码地图（`src/` ↔ 模块 ↔ 规格）

| 源码 | 模块 | 规格 |
|---|---|---|
| `src/regfile.rs` | 寄存器组（16×16bit，4读1写） | `core/regfile_spec.md` |
| `src/alu.rs` | 整数 ALU | `core/alu_spec.md` |
| `src/fpu.rs` | FP16 FPU | `core/fpu_spec.md` |
| `src/thread_core.rs` | 线程核心（译码+接口） | `core/thread_core_spec.md` |
| `src/bru.rs` | BRU 分支收敛 | `warp/bru_spec.md` |
| `src/system.rs` | warp 装配（4×核+BRU+PC）+ 单 warp 运行器 | `warp/warp_spec.md`、`warp/pc_spec.md` |
| `src/gpu.rs` | GPU 顶层：`Scheduler` / `Wcu` / `Warp` / `Gpu` + SYNC 栅栏 | `gpu/gpu_spec.md`、`gpu/scheduler_spec.md`、`warp/wcu_spec.md` |
| `src/memory.rs` | 统一内存（16rw+7read 多端口） | `memory/memory_spec.md`、`memory/global_mem_controller_spec.md` |
| `src/display.rs` | 显存帧缓冲 + `0x0000` 控制端口边沿检测（纯 std，Win32 FFI 在 `main.rs`） | `display_spec.md` |
| `src/main.rs` | CLI（`run`/`step`、`--cfg-base`、`.hex` 加载、s/m/q 单步） | README |

## 8. 实现状态总览

- ✅ **已实现并落码**：寄存器/ALU/FPU/线程核、BRU、PC、WCU（待机/工作状态机）、全局调度器（6 寄存器 / 行列派发 / kernel 链）、全局内存控制器（16rw+7read）、warp 内存接口（同址写 0>1>2>3）、SYNC 栅栏、GPU 顶层装配、`.hex` 加载、CLI（run/step）、显存显示屏。
- 🚫 **本期不做**：原子指令（ATADD/ATSWAP/ATCAS）、内存对齐处理、BRU 收敛/调用栈溢出信号（暂留）。
- ✅ **项目级已定（2026-12-24，用户拍板）**：E1 对外接口 = Rust 库 API（`gpu_core` pub API）+ `gpu` CLI；E2 运行方式 = Windows CLI + Win32 窗口；E3 验收标准 = 现有实测口径（`open_items.md` E 类）。SYNC 配对契约同日定为**顺序配对**（`warp/sync_spec.md` §5）。至此架构悬置清零。

## 9. 新会话接手：阅读顺序

1. **本文**（10 分钟）→ 建立整体印象。
2. [`gpu/gpu_workflow.md`](gpu/gpu_workflow.md) —— 逐周期执行流（配 `diagrams/architecture_gpu.html` 交互图更直观）。
3. [`gpu/gpu_spec.md`](gpu/gpu_spec.md) → [`gpu/scheduler_spec.md`](gpu/scheduler_spec.md) —— 顶层端口与 cfg 列表格式。
4. 核与分支：[`core/thread_core_spec.md`](core/thread_core_spec.md) → [`warp/bru_spec.md`](warp/bru_spec.md) → [`warp/pc_spec.md`](warp/pc_spec.md)
5. warp 与访存：[`warp/warp_spec.md`](warp/warp_spec.md) → [`warp/warp_mem_if_spec.md`](warp/warp_mem_if_spec.md) → [`warp/wcu_spec.md`](warp/wcu_spec.md) → [`memory/memory_spec.md`](memory/memory_spec.md) → [`memory/global_mem_controller_spec.md`](memory/global_mem_controller_spec.md)
6. [`指令集表.md`](指令集表.md) —— 需要写/读指令时。
7. [`open_items.md`](open_items.md) —— 待办总表（E1–E3 与 SYNC 配对契约均已定 2026-12-24，无未决项）；[`coding_roadmap.md`](coding_roadmap.md) —— 落码状态。
8. 动手前必读 [`PROJECT_STATUS.md`](PROJECT_STATUS.md) **§1 硬性规则**。

## 10. 硬性规则速览（详见 PROJECT_STATUS §1，2026-12-18 优化）

1. 用户布置开发任务即授权写代码；架构/接口/语义级变更先确认。
2. `cargo check/build/clippy` 等常规验证 agent 自行执行；模拟器（`gpu run`/`step`）须经用户同意。
3. 进度一律用中文汇报。
4. 架构/规格/对外契约级决策先逐项确认、不猜测。
5. 用户说「提交」→ 才 `git commit` + push（仓库 `FISHduoduo123/GPU-Simulator`，443 端口 ssh）。
6. 两层测试权限：`cargo check/build/test` agent 自跑；模拟器整机运行由用户或经用户同意的 agent 跑。
7. 大任务分步执行；经用户确认的计划内可连续推进，决策点/阻塞/阶段完成时停下汇报。
8. **排查问题先问用户**：把怀疑的地方整理成问题问用户，确认后再动手。
9. **压缩工具先核对参数**：按 schema 传参，连续失败 2 次停下问用户，不盲目重试。
10. 改代码后同步受影响文档与 CHANGELOG。
11. 阶段性收尾更新 PROJECT_STATUS（日期 + 进度锚点）。

## 11. 文档地图（每个文件干什么）

| 文件 | 用途 |
|---|---|
| `ARCHITECTURE.md`（本文） | 架构总览 + 接手路线 |
| `PROJECT_STATUS.md` | 硬性规则 + 文档指针 + 工程信息（瘦身后不含变更史） |
| `CHANGELOG.md` | 全部历史变更记录（从 PROJECT_STATUS §5 迁出） |
| `coding_roadmap.md` | 模块↔源码↔规格映射、落码状态、测试点 |
| `open_items.md` | 架构待办总表（A–H 分类；E1–E3、SYNC 配对契约均已闭环，无未决项） |
| `gpu/gpu_spec.md` / `gpu/gpu_workflow.md` | GPU 顶层端口与逐周期工作流 |
| `gpu/scheduler_spec.md` | 全局调度器：cfg 列表格式、派发、链式推进 |
| `core/*_spec.md` | `regfile` / `alu` / `fpu` / `thread_core` |
| `warp/*_spec.md` | `warp_spec` / `bru_spec` / `pc_spec` / `wcu_spec` / `warp_mem_if_spec` / `sync_spec` |
| `memory/*_spec.md` | 统一内存 + 全局内存控制器（16rw+7read） |
| `指令集表.md` | 24bit 编码权威（已逐条确认） |
| `display_spec.md` | 显存显示屏（0x8000–0xFFFF，RGB565）+ `0x0000` 控制端口（刷新/清屏） |
| `diagrams/architecture_gpu.html` | 交互式架构图（浏览器打开，含 8 步执行流演示）；`…png` 为静态预览 |

## 12. 环境与坑

- 构建：本机无 MSVC，用 **MinGW `x86_64-pc-windows-gnu`**（`cargo build` 即可；`dist/` 有预编译 exe）。
- `assembler/` 由**另一会话**维护（汇编器 + 示例 `.hex`），不要擅自改动。
- `render3d/` 是未跟踪的本地目录（非本项目交付物），勿提交。
- `gpu run/step` 需要 `.hex` 镜像；kernel 启动列表由汇编器产出（6 半字/kernel）；`--cfg-base` 可跳过 `cfg_addr` 询问。
- SYNC 契约：同一 kernel 内所有 warp 必须到达同一个 SYNC，否则栅栏永远等不齐。
- 汇编器产物 `.hex` 与调度器 cfg 顺序以 2026-12-07 裁定为准（`cfg2/3=grid`、`cfg4/5=block`，0 基）。
