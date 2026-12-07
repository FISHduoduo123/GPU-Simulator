# GPU 顶层 —— GPU 模拟器

> 一句话作用：装配 4 个 warp 槽位 + 全局调度器 + 全局内存控制器，对外提供「启动 / 完成 / 配置地址」三个端口。

- 模块：GPU 顶层
- 状态：**顶层端口已确认（2026-12-02）**；内部装配连线与全局内存控制器端口待细说
- 更新日期：2026-12-02
- 依据：用户确认（2026-12-02）
- 关联：[`docs/scheduler_spec.md`](scheduler_spec.md)、[`docs/warp/warp_spec.md`](warp/warp_spec.md)、[`docs/memory/global_mem_controller_spec.md`](memory/global_mem_controller_spec.md)

---

## 1 概述

GPU = **全局调度器** + **4 个 warp 槽位**（每槽位一个 warp：4 核 + BRU + PC + WCU + warp 级内存控制接口）+ **全局内存控制器**。

- 启动流程：外部 `start=1` → 调度器按 `cfg_addr` 读 block 配置列表 → 按 FIFO 向 4 个 warp 槽位派发任务包 → 全部 block 跑完 → GPU `done=1`。
- 顶层只对外暴露 3 个简单端口，其余为内部连线（见各子规格）。

## 2 端口与接口

| 端口 | 方向 | 位宽 | 说明 |
|---|---|---|---|
| `start` | 输入 | 1bit | **启动信号**：**上升沿触发**启动 GPU（送调度器开始派发；此前「每周期轮询高电平」已更正） |
| `done` | 输出 | 1bit | **完成信号**：由内部**寄存器**输出——全部 block 派发完(`cnt_y>block_y`)且所有 warp 都完事后，**下个周期上升沿**置 1；收到 `start` 上升沿后，**下个周期上升沿**清 0 |
| `cfg_addr` | 输入 | 16bit | **block 配置列表基地址**（内存中配置列表头 `N` 所在半字地址，格式见 [`docs/scheduler_spec.md`](scheduler_spec.md) §4）；接入调度器新增的地址输入端口 `cfg_base_addr` |

- `start` 与 `done` 为**两根独立端口**（start 入、done 出），非双向复用（2026-12-02 确认）。

## 3 功能与行为

### 3.1 GPU 全流程时序（2026-12-02 用户描述）

**阶段 A —— 待机/启动（idle）**
- GPU 停在待机，**检测 `start` 的上升沿**（非每周期轮询高电平，2026-12-03 更正）。
- `start` 上升沿：**本周期（组合）** 读入 block 配置列表，配置调度器内部 6 寄存器（`cfg0..cfg5`）并确定 `addr`；
- **下个周期上升沿**：保存寄存器，并进入**工作**状态，开始派发 block。

**阶段 B —— 工作（逐周期派发）**
- 每周期检查每个 warp 槽位是否**待机**（WCU `state=1`）；
- 待机 → **本周期（组合）** 设置该槽位相关端口（`task` / `task_addr` / 坐标）；
- **下个周期上升沿**：端口锁存到对应 warp + **更新调度器内部计数器**（`cnt_x`/`cnt_y`）。

**阶段 C —— WCU 启动 / BRU 全使能（同一阶段）**
- warp 控制器（WCU）收到调度器发来的启动（`task`）→ 开始**初始化内部组件单元**；
- **本周期**根据读来的端口设置 **mux**（`pc_mux_sel=1`）并**设置 PC**（取 `wcu_jump_addr`），同时置 **`init=1`** 给 BRU；
- **下个周期上升沿**：PC 设置好（跳到新任务入口），BRU 收到 `init` 后把 4 核使能全部置 1（`bru_en=4'b1111`）。

### 3.2 总览

- 复位/上电：GPU 空闲，`done` 寄存器 = 0。
- `start` 上升沿：调度器启动，从 `cfg_addr` 指向的 block 配置列表开始按 FIFO 发射 block。
- **完成（2026-12-03 更正）**：调度器 `cnt_y > block_y`（全部 block 派发完）后，**仍须等待所有 warp 槽位都执行完（进入待机）**，结合 `cfg1==0`，在**下个周期上升沿**把 `done` 寄存器置 **1**。
- **清零**：收到 `start` 上升沿后，**下个周期上升沿**把 `done` 置 **0**（`done` 是寄存器输出，保持到下次 start）。

## 4 待确认 · 悬置

- ~~`start`/`done` 的时序语义~~ ✅ 2026-12-03 已定：`start` 上升沿触发；`done` 为寄存器输出（完成条件成立的下个上升沿置 1，收到 start 上升沿的下个上升沿清 0）。
- 内部装配连线：调度器 ↔ 4 warp 槽位 ↔ 全局内存控制器 ↔ 内存。
- 全局内存控制器端口与多 warp 仲裁（见 [`docs/memory/global_mem_controller_spec.md`](memory/global_mem_controller_spec.md)）。
- 各阶段对齐：调度器「工作」计数/派发、WCU 初始化、BRU `br_init` 全使能 的**逐拍衔接细节**（阶段 A–D 的精确一拍一等）。
- 项目级：接口形态、运行方式、验收标准（[`docs/open_items.md`](open_items.md) E1–E3）。

## 5 变更记录

- 2026-12-02：创建。顶层端口确认——`start`(输入 1bit)、`done`(输出 1bit，两根独立)、`cfg_addr`(输入 16bit = block 配置列表基地址，接入调度器新增的 `cfg_base_addr` 地址输入端口)。
- 2026-12-02（追加）：新增 **§3.1 GPU 全流程时序**（阶段 A idle 轮询 `start`→组合读配置→下沿存寄存器进工作；阶段 B 每周期查槽位待机→组合设端口→下沿锁存+更新计数器；**阶段 C = WCU 启动 + BRU 全使能（同一阶段）**：本周期组合设 mux/PC 并置 `init=1`，下沿 PC 生效、BRU `br_init=1`→下周期 `bru_en` 全 1）。
- 2026-12-03（G1）：**`start` 改为上升沿触发**（非每周期轮询）；**`done` 改为寄存器输出**——完成条件(`cnt_y>block_y` ∧ 全 warp 待机 ∧ `cfg1==0`)的下个上升沿置 1，收到 `start` 上升沿的下个上升沿清 0。
- 2026-12-07：**WCU 新增 `core_off[3:0]` 输出**——逐核读取 `core_status`，停机核锁存强制关核，新 block 派发清零；GPU 顶层对该核按未使能处理（NOP / BRU 不参与）。用于消除「停机后核心仍跟着 fetch/执行」的行为；见 `docs/warp/wcu_spec.md` §3.7。
