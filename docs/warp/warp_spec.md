# Warp（线程束）—— GPU 模拟器
> 一个 warp = 4 个线程核心 + 1 个 BRU + 1 个 PC + 内存接口。

- 模块：warp 级组成
- 状态：组成已确认；内部协议见各子规格
- 更新日期：2026-11-26
- 依据：用户确认“四个核心 + BRU + PC + 内存接口构成一个 warp”
- 关联：`docs/core/thread_core_spec.md`、`docs/warp/{bru,pc}_spec.md`、`docs/memory/memory_spec.md`

## 1. 概述
| 组成单元 | 数量 | 规格文档 |
|---|---|---|
| 线程核心 ThreadCore | 4 | `docs/core/thread_core_spec.md` |
| 分支/收敛单元 BRU | 1 | `docs/warp/bru_spec.md` |
| 程序计数器 PC | 1 | `docs/warp/pc_spec.md` |
| 内存接口 | 1 组 | `docs/memory/memory_spec.md` |

- 4 核共用一个 PC，同拍执行同一地址（SIMT 锁步）。
- “wrap”即 warp。

## 2. 端口与接口（内部连接拓扑）
- **warp 外部输入端口（新增，2026-11-27/28）**：`block_x`(16)、`block_y`(16)、`grid_x`(16)、`grid_y`(16) —— **4 核共享同一组值**（用户先说 32bit，后更正为 **16bit**）。另增 **`warp_id`(16)**—— warp 二维编号（x 高 8 位、y 低 8 位，与 thread id 同样打包），4 核共享；**2026-12-02 改为每个 warp 写死的固定编号**（不走引脚/端口，由槽位本地常量提供，不再由调度器下发）。以上供 MOV type 0010/0011/0100/0101/0110 读取（见 `docs/core/thread_core_spec.md`、`docs/指令集表.md` MOV type 子表）。
- **warp 级端口集合（概念已确认 2026-12-01）**：warp 级对外端口 = **WCU 端口 ∪ warp 内存控制器端口**的合集；上述 `block_x/block_y/grid_x/grid_y` 先接入 WCU，由 WCU 从**四个坐标输出端口** `wcu_block_x/wcu_block_y/wcu_grid_x/wcu_grid_y` 原样送出，作为 4 核 MOV type 0011–0110 的数据源（`docs/warp/wcu_spec.md` §2）。
- **取指通道**：`PC.pc`(16) → `addr_in` → `g_raddr`(17) → 内存取指 → `g_rdata`(32) → 取高 24 位广播到 4 核指令端口。
- **分支通道**：4 核各送 7 信号/组（`br_jump_addr/br_op/br_cond/br_uncond_attr/br_func/br_flags/br_mask`）→ BRU；BRU 输出 `bru_jump_addr`(16) + `bru_jump_req`(1) → PC **跳转 mux 一路**，以及 `bru_en`(4) → 4 核使能端口。
- **WCU（Warp 控制单元）**：接收 4 核 `status`(4×2bit)；维护 工作↔待机 状态机；输出 `state`(1bit, 0=工作/1=待机)、输入 `task`(1bit，待机读1→工作)、输出 `wcu_jump_addr`(16)+`wcu_jump_req`(1)→PC 跳转 mux 另一路、`pc_mux_sel`(1，mux 选择信号)。见 `docs/warp/wcu_spec.md`。
- **访存通道**：4 组读写端口（⇔ 4 核）+ 1 个共享取指读接口（⇔ 取指通道）。
- **标志**：各核 16bit 计算标志端口 → BRU 的 `br_flags`。

## 3. 功能与行为
- 4 核锁步：同一 PC 取同一条指令，由各自 `en` 决定是否执行。
- BRU 汇总分支请求、判定条件、给出新 PC 与 4 核使能（详见 `docs/warp/bru_spec.md`）。

## 4. 待确认 / 悬置
- **warp 与外部接口（2026-11-28 分支 design/memory-decouple 设计中）**：把**整个统一内存与 warp 的连接断开**（取指 + 访存），内存上移到 **GPU 全局级**（见 [`docs/memory/global_mem_controller_spec.md`](docs/memory/global_mem_controller_spec.md)）；warp 通过**warp 级内存控制接口**连接**全局内存控制器**（见 [`docs/warp/warp_mem_if_spec.md`](docs/warp/warp_mem_if_spec.md)），取指按原方式（PC 在 warp 内）。端口待细说。
- warp 内访存冲突仲裁（同拍同地址）：规则已在 [`docs/warp/warp_mem_if_spec.md`](docs/warp/warp_mem_if_spec.md) §3.1 落定（STR 同地址只选优先级最高核 0>1>2>3，其余静默丢弃；LDR 同地址 4 核都读），实现待写代码。
- 项目级：接口形态/运行方式/验收标准（`docs/open_items.md` E1–E3）。

## 5. 变更记录
- 2026-11-25：创建；确认 warp 组成。
- 2026-11-26：统一文档格式。
- 2026-11-27：新增 4 个 warp 外部输入端口 `block_x/block_y/grid_x/grid_y`（16bit，4 核共享；原误称 32bit 已更正），供 MOV type 0011–0110 读取。
- 2026-11-28：新增 `warp_id`(16) 外部输入端口——warp 二维编号（x 高8/y 低8，同 thread id 打包），4 核共享，默认 0，供 MOV type 0010 读取。**已落码**（`GpuSystem::set_warp_inputs`，cargo build 通过并实测）。
- 2026-11-30：新增 [`docs/warp/warp_mem_if_spec.md`](docs/warp/warp_mem_if_spec.md)（warp 级内存控制接口）—— 同拍同地址 STR 仲裁规则已定（优先级 0>1>2>3，只写一个、其余静默丢弃；LDR 同地址都读）。未写代码。
- 2026-12-01：**新增 WCU**（见 `docs/warp/wcu_spec.md`）—— 工作/待机状态机 + `state`/`task`/`wcu_jump_addr`/`wcu_jump_req`/`pc_mux_sel`；**PC 跳转地址改二选一 mux**：`pc_mux_sel=0` 取 BRU、`=1` 取 WCU（见 `docs/warp/pc_spec.md` §2）。未写代码。
- 2026-12-01（追加）：WCU 新增**地址读取端口 `task_addr`**（来自全局调度器的 kernel 地址，原样输出给 PC）与 **4 个坐标端口** `grid_x/grid_y/block_x/block_y`（16bit）；**warp 级端口集合 = WCU 端口 ∪ warp 内存控制器端口**。
- 2026-12-01（追加）：坐标经 WCU **四个坐标输出端口** `wcu_block_x/wcu_block_y/wcu_grid_x/wcu_grid_y` 原样送出，作为 4 核 **MOV type 0011–0110** 的数据源。未写代码。
- 2026-12-02（追加）：`warp_id` 改为**每个 warp 写死的固定编号**（不再由调度器下发、不走端口）。
