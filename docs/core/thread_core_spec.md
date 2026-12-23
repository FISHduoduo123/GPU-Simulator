# 线程核心（ThreadCore）—— GPU 模拟器
> 一条线程的执行主体：指令译码控制 + RegFile + ALU + FPU + 标志/掩码寄存器。

- 模块：线程核心（4 个组成一个 warp）
- 状态：主要指令已实现（`src/thread_core.rs`）；访存/原子协议待展开；SYNC 仅译码不阻塞
- 更新日期：2026-12-01（合并 core_components）
- 依据：`docs/指令集表.md`、`docs/core/{regfile,alu,fpu}_spec.md`、`docs/warp/bru_spec.md`、`docs/memory/memory_spec.md`
- 关联：`docs/warp/warp_spec.md`（线程核心两个 md 已于 2026-12-01 合并为本文件）

## 1. 概述
核心内部包含 5 类状态/部件：
- **指令译码控制模块**：解析指令、调度执行、管理回写；内部持有寄存器组。
- **寄存器组 RegFile**：16×16bit，4 读 1 写（见 `docs/core/regfile_spec.md`）。
- **整数 ALU**：`op=0100`（见 `docs/core/alu_spec.md`）。
- **浮点 FPU**：`op=0101`（见 `docs/core/fpu_spec.md`）。
- **掩码寄存器**：**1bit**；写入来源 = `MOV type=0111` 时 `mask ← reg[0]`；当前值经掩码端口送 BRU。
- 整数标志寄存器（10bit）、浮点标志寄存器（6bit）为内部状态，合并成 16bit 计算标志端口输出。

### 1.1 内部组成总图
```
       24bit 指令端口（g_rdata[31:8]）
                  │
                  ▼
┌──────────────────────────────┐
│      指令译码控制模块          │  解析 op/func/字段，调度执行与回写
│   (Decode & Control)         │  内部持有：寄存器组、标志寄存器、掩码寄存器
└───────┬──────────┬───────────┘
        │读源      │回写(WB MUX)
        ▼          ▼
┌───────────┐  ┌────────────┐
│ 寄存器组   │  │  回写 MUX   │◀── ALU/FPU 结果、LDI imm、访存返回
│ RegFile   │  └─────┬──────┘
│ 4读1写    │◀───────┘ waddr/wdata/wen
└──┬──┬──┬─┘
   │  │  │  (读端口 A/B/C/D)
   ▼  ▼  ▼
┌────────┐ ┌────────┐
│  ALU   │ │  FPU   │  纯组合单周期（op=0100 / op=0101）
└───┬────┘ └───┬────┘
    │flags10   │fflags6
    ▼          ▼
  整数标志寄存器  浮点标志寄存器（合并为 16bit 标志端口）
  1bit 掩码寄存器 ──▶ 掩码端口（给 BRU；MOV type=0111 写入 mask←reg[0]）
```

### 1.2 组件清单
| 组件 | 要点 | 规格 | 源码 |
|---|---|---|---|
| 指令译码控制 | 解析 24bit 指令（op[23:20]+5×4bit）、调度 ALU/FPU/访存、管理回写与标志 | 本文档 §3 | `src/thread_core.rs` |
| 寄存器组 RegFile | 16×16bit，4 读 1 写；组合读 + 上升沿写；无旁路；异步复位全 0 | `docs/core/regfile_spec.md` | `src/regfile.rs` |
| 整数 ALU | 仅 op=0100；2 源 + 单独 dst；12 条；MUL 低16bit；移位取 b 低5bit；单周期 | `docs/core/alu_spec.md` | `src/alu.rs` |
| 浮点 FPU | 仅 op=0101；FP16（IEEE half，RNE）；3 源；8 条；HCVT 0111 整转浮点/1000 浮点转整 | `docs/core/fpu_spec.md` | `src/fpu.rs` |
| 整数标志寄存器 | 10bit（EQ…UGE），仅 ALU func=0001（SUB/CMP）更新；异步复位全 0 | `docs/core/alu_spec.md` §3.2 | `src/thread_core.rs` |
| 浮点标志寄存器 | 6bit（FEQ…FGE），仅 FPU func=0001（HSUB/CMP）更新；与整数标志合并为 16bit 端口 | `docs/core/fpu_spec.md` §3.3 | `src/thread_core.rs` |
| 掩码寄存器 | 1bit；MOV type=0111 时 `mask ← reg[0]`；经掩码端口输出给 BRU | 本文档 §1 | `src/thread_core.rs` |

## 2. 端口与接口
### 2.1 输入
| 端口 | 位宽 | 说明 |
|---|---|---|
| 指令端口 | **24bit** | 取自共享取指通道 `g_rdata[31:8]`（`instr = g_rdata >> 8`） |
| 使能端口 `en` | 1bit | `en=1` 执行；`en=0` 当 NOP |
| 初始端口 `core_init` | 1bit | 接 WCU `init` 的 1 拍脉冲（**2026-12-03 G9**）：收到后**下一周期上升沿清空核心内部状态**（寄存器组/掩码/系统状态/栈计数器/整数与浮点标志）；随 BRU 的 `br_init` 一起用于新任务启动 |
| 访存接口 | 见 §3.4 | 读/写请求与读返回 |

### 2.2 输出
| 端口 | 位宽 | 说明 |
|---|---|---|
| 计算标志端口 | 16bit | 低 10bit 整数标志 + 高 6bit 浮点标志 |
| 掩码端口 | 1bit | 掩码寄存器当前值，送 BRU |
| 系统状态端口 `status` | 2bit | 状态寄存器当前值：`00 正常 / 01 HLT / 11 DONE`（`10` 保留，正常不发生）；上升沿提交，本拍输出旧值 |
| 分支端口 | 7 信号 | 见 §2.3 |

### 2.3 分支端口（输出到 BRU）
= `docs/warp/bru_spec.md` §2.1 的 7 信号：`br_jump_addr`(16)/`br_op`(4)/`br_cond`(4)/`br_uncond_attr`(1)/`br_func`(1)/`br_flags`(16)/`br_mask`(1)。
- `br_flags` 即 §2.2 的计算标志端口。
- **无请求有效信号**：BRU 以 `br_op != 0000` 判断本拍是否有分支请求。
- 核心只产生分支信息，**是否跳转/如何收敛由 BRU 裁决**。

> 时钟 `clk`（上升沿写回）与复位（异步、全 0）为内部公共信号。

## 3. 功能与行为
### 3.1 指令编码（24bit，高位对齐）
`op = I[23:20]`，随后 5 个 4bit 字段：

| 位域 | bits | 含义（多数指令） |
|---|---|---|
| op | [23:20] | 操作码 |
| f1 | [19:16] | 目的寄存器 / 分支地址高 4 位 等 |
| f2 | [15:12] | 源 1 |
| f3 | [11:8] | 源 2 / 基址 |
| f4 | [7:4] | 源 3 / 偏移 / 分支地址扩展 |
| f5 | [3:0] | func / type / cond |

- 对应 xlsx 列 C..H（各 4bit）。各指令的字段语义见 `docs/指令集表.md`。
- 取指：32bit `g_rdata` 上 24 位 → 24bit 指令端口。

### 3.2 单周期流程
1. **取指**：`en=1` 读指令端口；`en=0` 视为 NOP。
2. **译码**：解析 op/func、目的/源寄存器、立即数、访存字段。
3. **读源**：组合读寄存器组，送 ALU/FPU。
4. **执行**：纯组合、单周期。
5. **访存**：`op=1010` 时经访存接口发请求（§3.4）。
6. **标志**：比较结果写计算标志端口。
7. **写回**：结果经 WB MUX → 寄存器组写端口，`clk` 上升沿统一提交。

### 3.3 指令执行状态
| op | 指令 | 状态 |
|---|---|---|
| 0000 | NOP | 已实现 |
| 0001 | MOV（type 0000 reg⇔reg；**0001 warp_thread_id**（2D 编号 x 高8/y 低8，核 k→(k>>1,k&1)，每核不同）；**0010 warp_id**（warp 端口，2D 编号同打包，4 核同值，默认 0）；0011–0110 ← **WCU 坐标输出端口** `wcu_block_x/wcu_block_y/wcu_grid_x/wcu_grid_y`（原样送出调度器给的坐标，见 `docs/warp/wcu_spec.md` §2.2）；0111 mask←reg[0]）。均 16bit 写入 rd=f1 | ✅ 已实现 2026-11-28（0011–0110 数据源口径 2026-12-01 更新为 WCU 输出） |
| 0010 | LDI（rx ← imm16） | 已实现 |
| 0011 | SEL（rx ← cond ? a : b） | 已实现 |
| 0100 | 整数 ALU（12 条） | 已实现 |
| 0101 | FP16 FPU（8 条） | 已实现 |
| 0110 | BRA（普通/收敛） | 译码并输出分支端口；裁决在 BRU |
| 0111 | BRAF（条件分支） | 同上 |
| 1000 | BRAP / REA | 同上 |
| 1001 | CALL / RET | 同上 |
| 1010 | 访存 STR/LDR/PUSH/POP/ATADD/ATSWAP/ATCAS | 单周期模型已实现；STR/LDR/PUSH/POP 已实现（base+off + 每核栈计数器）；原子本期不实现 |
| 1011 | SYNC | **已实现**：PC 进位到 SYNC 下一条并冻结、置 `sync_req`、en 关闭；全 Work 槽位到齐同拍解冻（gpu.rs） |
| 1100–1111 | HLT / HLTF / DONE / DONEF | 已实现 |

> “已实现”指 `src/thread_core.rs` 有对应处理；流控最终由 BRU 决定跳转。

### 3.4 访存接口
- **输出**：`mem_req_valid`（有请求）、`mem_req_cmd`（读/写/原子）、`mem_req_addr`、`mem_req_wdata`（及原子所需的第二数据）。
- **输入**：`mem_rd_valid` / `mem_rd_data`（读返回）。
- 覆盖 STR/LDR/PUSH/POP/ATADD/ATSWAP/ATCAS；详细端口与协议见 `docs/memory/memory_spec.md`。
- **PUSH/POP 已去掉专用栈请求端口（2026-12-01）**，改为**普通读/写请求**：PUSH = 写请求（`is_write`、`mem_req_addr` = `r15 + stack_ctr`、`wdata` = f2 待压值）；POP = 读请求（`is_read`、`mem_req_addr` = `r15 + (stack_ctr - 1)`、读返回写 f1 目的寄存器）。地址在核心内算好，经普通访存口给 warp 内存接口。
- **每核内部维护 16bit 栈计数器 `stack_ctr`**：初值 0、回绕；**不在内存控制器里**（用户 2026-12-01 更正）。
  - PUSH：本拍用 `r15 + stack_ctr` 普通写；**下拍上升沿 `stack_ctr += 1`**。
  - POP：**本拍组合**用 `r15 + (stack_ctr - 1)` 普通读；**下拍上升沿 `stack_ctr -= 1`**。

### 3.5 计算标志端口（16bit）
- `flags[9:0]` = 10bit 整数标志；`flags[15:10]` = 6bit 浮点标志。
- 整数比较（ALU func=0001）写整数段；浮点比较（FPU func=0001）写浮点段。
- 非比较指令：对应标志位保持；`flags_valid=0`（仅比较指令当拍为 1，见 §4）。

### 3.6 系统状态寄存器（2bit）
- 内部状态寄存器 `status`：`00 正常` / `01 HLT` / `11 DONE`；`10` 保留、正常情况下不发生。
- **时序**：执行 `HLT`/`DONE`（或 `HLTF`/`DONEF` 且条件满足）当拍只写入待提交值，**下个上升沿**才与其它寄存器一起提交；本拍输出的 `status` 仍是旧值，下一拍才见新值（无旁路）。
- `halted = status[0]`、`done = status[1]`；对外同时给出 2bit 状态端口与派生的 halted/done 布尔。
- 顶层停机时额外走一拍“收尾拍”以显示已锁存的状态，该拍不再取指，避免执行 HLT/DONE 之后的下一条指令。
- **warp 顶层（2026-12-07）**：warp 内停机核由 WCU 置 `core_off` 强制关核——该核后续指令按未使能处理（NOP），不再取数/执行，直至下个 block 派发并复位。见 `docs/warp/wcu_spec.md` §3.7。

## 4. 已定 / 已实现
- 访存协议：**已实现**——base+off，PUSH/POP 用每核 16bit 计数器（`memory_spec.md` 栈协议）；读响应当前周期返回（G8）；原子协议本期不实现（C2/G12）。
- SYNC 的阻塞/栅栏语义：**已实现**——执行 SYNC 的 warp 进入 freeze（PC 进位到 SYNC 下一条并冻结）、置 `sync_req`、en 关闭；**所有 Work 槽位到齐后同一拍**解冻（`src/gpu.rs` 第 8 步），从 SYNC 下一条继续取指。
- 标志端口 valid 位的精确语义：**已定**——`flags_valid=1` 仅当本拍执行了比较类指令（int 标志由 SUB/CMP、float 由 HSUB/HCMP 刷新），否则 0；且不参与 BRU 决策（BRAF 直接读标志寄存器电平），当前无其他消费者。
- MOV type=0010（warp_id）来源：**每个 warp 写死的固定编号**（2D 编号，x 高8/y 低8，4 核共享；**2026-12-02 起由槽位本地常量提供、不走端口、不再由调度器下发**；替代此前「写死→调度器分配」）。
- 项目级（已定 2026-12-24：E1 Rust 库 API（`gpu_core` pub API）+ `gpu` CLI、E2 Windows CLI + Win32 窗口、E3 现有实测口径）——见 `docs/open_items.md` E 类。

## 5. 变更记录
- 2026-11-23：确认内部结构、四类接口、24bit 编码、`en` 语义、单周期组合执行 + 上升沿写回、16bit 合并标志端口、访存骨架。
- 2026-11-24：新增 1bit 掩码寄存器与掩码端口；写入来源 = MOV type=0111。
- 2026-11-25：指令端口 32bit → 24bit（`g_rdata[31:8]`）。
- 2026-11-26：统一文档格式；状态更新为“主要指令已实现”；补全指令执行状态表。
- 2026-11-26：新增 2bit 系统状态寄存器与状态输出端口（HLT=01 / DONE=11，上升沿提交），新增 §3.6。
- 2026-11-28：PUSH/POP 改走专用栈请求输出端口（`stack_op`2/`stack_addr`17=r15/`stack_wdata`16），不再用普通访存口直发 r15 地址；有效地址与计数器由内存控制器完成（见 `docs/memory/global_mem_controller_spec.md` §3.1）。待落码。
- 2026-12-01：**栈计数器更正为每核维护**（16bit、初 0、回绕）：PUSH 用 `r15+ctr`、下拍 `ctr+1`；POP 用 `r15+(ctr-1)`、下拍 `ctr-1`。已落码 `src/thread_core.rs`。
- 2026-12-01：**去掉 PUSH/POP 专用栈请求端口**——地址在核心内算好后，PUSH 直接发**普通写**、POP 直接发**普通读**（同一 `MemReq` 访存口），不再有 `stack_op/stack_addr/stack_wdata/stack_dst`。已落码并验证（LIFO 正常）。
- 2026-12-03（G9）：新增 **`core_init` 输入端口**（接 WCU `init` 1 拍脉冲，随 `br_init`）——收到后下一周期上升沿**清空核心内部状态**（寄存器组/掩码/系统状态/栈计数器/标志）；见 §2.1。待落码。
- 2026-11-27：MOV type 0011/0100/0101/0110 的取值来源改为 **warp 外部输入端口** `block_x/block_y/grid_x/grid_y`（16bit，4 核共享同值；原误称 32bit 已更正为 16bit），见 `docs/warp/warp_spec.md` §2；warp_id(type 0010) 暂写死待定。待落码。
- 2026-11-28：MOV type 0001=**warp_thread_id**（2D 编号，x 高 8 位、y 低 8 位；4 线程 warp 核 k→x=k>>1、y=k&1，值 `(x<<8)|y`）；type 0010=**warp_id**（warp 级输入端口，2D 编号同打包，4 核共享，默认 0）。均 16bit 写入 rd=f1。详见 `docs/指令集表.md` MOV type 子表。**已落码实现**（`warp_thread_id()` + `GpuSystem::set_warp_inputs`，cargo build 通过并实测）。
- 2026-12-01：**与 `docs/core/core_components.md` 合并**——内部组成总图（§1.1）与组件清单（§1.2）并入本文档；`core_components.md` 删除；关联引用更新为本文档。
- 2026-12-01：MOV type 0011–0110 的数据源口径更新为 **WCU 四个坐标输出端口**（`wcu_block_x/wcu_block_y/wcu_grid_x/wcu_grid_y`），见 `docs/warp/wcu_spec.md` §2.2 与 `docs/指令集表.md` MOV type 子表。
- 2026-12-02：MOV type 0010 `warp_id` 改为**每个 warp 写死的固定编号**（槽位本地常量，不走端口）。
- 2026-12-07：warp 内停机核由 WCU `core_off` 强制关核（按未使能处理），弥补「停机后核心仍跟着 fetch/执行」的行为；见 `docs/warp/wcu_spec.md` §3.7。
- 2026-12-07：§4 悬置清空——访存/SYNC/标志 valid 均按已实现落码核对关闭（随后剩余「MOV 0010 / E1–E3」两项中，MOV 项已定、E1–E3 为项目级悬置）。
