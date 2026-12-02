# Warp 控制单元（WCU）—— GPU 模拟器

> 一句话作用：维护 warp 的 **工作/待机 状态机**；所有核心停机时进入待机，收到任务时进入工作并给出任务入口地址（经 PC 跳转 mux 取指）。

- 模块：Warp 控制单元（WCU）
- 状态：状态机与端口方向/编码**已确认（2026-12-01）**；部分端口待完善（见 §4）
- 更新日期：2026-12-01
- 依据：用户口头确认（2026-11-27 聚合；2026-12-01 状态机/端口）
- 关联：`docs/warp/warp_spec.md`、`docs/core/thread_core_spec.md` §3.6（核心 status）、`docs/warp/pc_spec.md` §2（PC 跳转 mux）、`docs/scheduler_spec.md`

---

## 1 概述

WCU 位于 warp 顶层，接收 4 个线程核心的系统状态，内部实现一个 **状态机（工作 ↔ 待机）**：

- **工作（working，本端口输出 `0`）**：核心正常取指执行。
- **待机（standby，本端口输出 `1`）**：所有核心均停机，等待下一个任务。

进入工作时，WCU 通过 PC 跳转 mux 把 **任务入口地址** 交给 PC，使 PC 跳到新任务起点取指。

## 2 端口与接口

### 2.1 输入（方向/位宽/语义已确认）

| 端口 | 方向 | 位宽 | 说明 |
|---|---|---|---|
| `core_status[3:0]` | 输入（每核心 1 路） | 各 2bit | 核心 `status`：00 正常 / 01 HLT / 11 DONE（10 保留） |
| `task` | 输入 | 1bit | 任务请求：**待机态读 1 → 进入工作** |
| `task_addr` | 输入 | 16bit | **地址读取端口**：读入来自**全局调度器**的 kernel（任务）地址；WCU 把它原样作为 `wcu_jump_addr` 输出给 PC（2026-12-01 已确认） |
| `grid_x` / `grid_y` / `block_x` / `block_y` | 输入（各 1 路） | 各 16bit | 四个坐标端口：读取 grid/block 的 x/y；来自 **warp 级端口集合**（= WCU 端口 ∪ warp 内存控制器端口；见 `docs/warp/warp_spec.md`） |
| 复位 / 时钟 | — | — | 异步复位 → 待机 |

### 2.2 输出（已确认方向/语义）

| 端口 | 方向 | 位宽 | 说明 |
|---|---|---|---|
| `state` | 输出 | 1bit | 当前状态：**0 = 工作 / 1 = 待机** |
| `wcu_jump_addr` | 输出 | 16bit | 任务入口地址（去 PC 跳转 mux 的一路输入） |
| `wcu_block_x` / `wcu_block_y` / `wcu_grid_x` / `wcu_grid_y` | 输出（各 1 路） | 各 16bit | 四个坐标输出端口：**把 §2.1 读入的 block/grid 坐标原样输出**，作为 4 核 **MOV type 0011–0110** 的数据源（`docs/指令集表.md` MOV type 子表） |
| `wcu_jump_req` | 输出 | 1bit | 进入工作时发出，请求 PC 跳到 `wcu_jump_addr` |
| `pc_mux_sel` | 输出 | 1bit | PC 跳转地址 mux 选择：`1=取 WCU 地址` / `0=取 BRU 地址` |
| `init` | 输出 | 1bit | **初始信号**（给 BRU 的 `br_init`）：进入工作时置 1，使 BRU **下周期**把 4 核使能全部置 1（2026-12-02） |
| `mem_en` | 输出 | 1bit | **内存接口使能**（给 warp 内存控制接口 `enable`）：工作且收到新 block → 置 1（下周期使能打开）；收到全部核心停机（进入待机）→ 置 0（下周期使能关闭）（2026-12-02） |

## 3 功能与行为

### 3.1 状态机（2026-12-01 已确认）

```
复位 ──▶ [待机]
  待机 + task=1: ──▶ [工作]（发 wcu_jump_req=1，pc_mux_sel=1，PC 取 wcu_jump_addr）
  工作 + 4 核全部停机: ──▶ [待机]
```

- **初始/复位状态**：**待机**。
- **待机 → 工作**：`task=1` 时进入工作；同时 `wcu_jump_req=1`、`pc_mux_sel=1`，`wcu_jump_addr = task_addr`（读入的 kernel 地址），PC 下一拍取该地址（新任务入口）。
- **工作 → 待机**：4 个核心的状态端口**全部 `!= 00`**（任一核 HLT 或 DONE 即算停机）时进入待机。

### 3.2 状态输出

- `state`：0 = 工作，1 = 待机（纯组合反映当前状态）。

### 3.3 与 PC 的衔接（mux）

- PC 的 `jump_addr` 输入改为**二选一 mux**：`pc_mux_sel=0` → BRU `bru_jump_addr`；`pc_mux_sel=1` → WCU `wcu_jump_addr`。
- 正常执行期间 `pc_mux_sel=0`，PC 完全由 BRU 裁决；仅在「待机收到任务」那一刻切到 WCU 地址。

### 3.4 启动时序（2026-12-02 用户描述）

- WCU 收到调度器发来的启动（`task=1`）后：**开始初始化内部组件单元**。
- **本周期（组合）**：根据读来的端口设置 mux（`pc_mux_sel=1`）、设置 PC（取 `wcu_jump_addr`），并置 `init=1` 给 BRU。
- **下个周期上升沿**：PC 设置好（跳到新任务入口）；BRU 收到 `init` 后 `bru_en` 全置 1（4 核恢复执行）。

### 3.5 内存接口使能 `mem_en`（2026-12-02）

- 输出 **1bit `mem_en`** 接 warp 内存控制接口的 `enable`。
- 收到**全部核心停机**（4 核 status≠00，本次判定进入待机）→ 下周期 `mem_en` 置 **0（关闭）**。
- 收到**新 block**（待机 + task=1 → 工作，即阶段 C）→ 下周期 `mem_en` 置 **1（打开）**。

## 4 待确认 · 悬置

- **`task_addr` 已确认**：地址读取端口 = 读入**全局调度器**给的 kernel 地址，WCU 直接作为 `wcu_jump_addr` 输出给 PC（16bit）。
- 工作态下 `task`/`task_addr` 变化是否忽略。
- **四个坐标端口用途已确认（2026-12-01）**：输入 `grid_x/grid_y/block_x/block_y` 由 WCU **原样从四个输出端口** `wcu_grid_x/wcu_grid_y/wcu_block_x/wcu_block_y` 送出，作为 4 核 MOV type 0011–0110 的读取数据源（4 核共享同值）。
- WCU 是否还承担其他 warp 级控制（使能/计数等）。
- 与现有停机收尾拍流程的衔接。

## 5 变更记录

- 2026-11-27：创建。输入（4×2bit status）、组合时序、聚合=「全部核心进入结束状态」；输出端口待细说。
- 2026-12-01：**升级为状态机**——复位=待机；待机+task=1→工作（PC 跳 WCU 地址）；所有核心 `status≠00`→待机；新增 `task`(1bit 入)、`state`(1bit 出, 0=工作/1=待机)、`wcu_jump_addr`、`wcu_jump_req`、`pc_mux_sel`；PC 跳转地址加 mux（BRU / WCU 二选一）。`task_addr` 来源待完善。
- 2026-12-01（追加）：**地址读取端口 `task_addr` 已确认**——读入来自全局调度器的 kernel 地址，WCU 原样输出给 PC；新增 **4 个坐标输入端口** `grid_x/grid_y/block_x/block_y`（各 16bit），来自 **warp 级端口集合**（= WCU 端口 ∪ warp 内存控制器端口）。
- 2026-12-01（追加）：新增 **4 个坐标输出端口** `wcu_block_x/wcu_block_y/wcu_grid_x/wcu_grid_y`（各 16bit，原样送出输入端口的坐标），作为 4 核 **MOV type 0011–0110** 的数据源。
- 2026-12-02：新增**初始信号输出** `init`（1bit，接 BRU `br_init`）；新增 **§3.4 启动时序**——收到 task 后本周期组合设 mux/PC 并置 `init=1`，下周期上升沿 PC 生效、BRU 全使能。
- 2026-12-02（追加）：新增输出 **`mem_en`（1bit，接 warp 内存控制接口 `enable`）**——全部核心停机（进待机）→ 下周期置 0 关闭；收到新 block（进工作）→ 下周期置 1 打开；新增 §3.5。