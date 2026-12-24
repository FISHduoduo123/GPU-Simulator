# 程序计数器（PC）—— GPU 模拟器
> 16bit PC：`jump_req=1` 时取跳转地址，否则 +2，溢出置 0。

- 模块：warp 级 / 程序计数器
- 状态：接口与行为已确认（`src/system.rs` 内联实现的取指/推进逻辑）
- 更新日期：2026-11-26
- 依据：用户规定（`jump_req=1` → 下周期 `PC=jump_addr`，否则 `PC+2`）+ 确认参数
- 关联：`docs/warp/bru_spec.md`、`docs/memory/memory_spec.md`

## 1. 概述
- 4 个线程核心共享 1 个 PC，天然锁步执行同一条指令。
- PC 同时作为共享取指通道的地址源。

## 2. 端口与接口
| 端口 | 方向 | 位宽 | 说明 |
|---|---|---|---|
| `jump_addr` | 输入 | 16bit | **跳转地址源经二选一 mux**：`pc_mux_sel=0` → BRU `bru_jump_addr`；`pc_mux_sel=1` → WCU `wcu_jump_addr`（见 `docs/warp/wcu_spec.md` §3.3） |
| `jump_req` | 输入 | 1bit | `1` = 下周期取跳转地址（由 BRU 或 WCU 置位） |
| `pc_mux_sel` | 输入 | 1bit | 跳转地址源选择（来自 WCU） |
| `pc` | 输出 | 16bit | 当前 PC；同时驱动取指地址 |

- 无独立使能/保持端口：每周期必定更新，仅由 `jump_req` 决定。
- 取指地址映射：`pc[15:0]` 直连 17bit 读地址端口的 `[15:0]`，`[16]` 接 0（见 `docs/memory/memory_spec.md`）。
- `jump_addr` 上游为 mux：正常由 BRU 提供；待机收任务那一刻由 WCU 提供（见 `docs/warp/wcu_spec.md`）。

## 3. 功能与行为
- **时钟**：与系统同拍（上升沿同步更新）；**异步复位到 0**。
- 每周期：
  - `jump_req=1` → `next_pc = jump_addr`；
  - 否则 `next_pc = pc + 2`；若 `pc+2` 超过 `0xFFFF`，**置 0**（不是自然回绕）。
- 步长恒为 **+2**（16bit 指令占 2 个地址空间）。

## 4. 已定
- 停机（halted/done）时 PC **保持原值**：WCU 转待机或 freeze 时 `gpu.rs` 不推进 PC（仅 `Work && !freeze && mem_en` 路径更新 PC）；下一 block 由 init 脉冲把 PC 置为 `task_addr`。
- 16bit PC 与「17bit 访存口径」：**不存在 17bit 口径**——内存为 16bit 半字寻址（`memory_spec.md`），PC 16bit，取指 `g_raddr[16]=0`（`docs/CHANGELOG.md`（2026-11-25 A4 条目）），全系统统一 16bit 半字口径。
- 项目级（已定 2026-12-24：E1 Rust 库 API（`gpu_core` pub API）+ `gpu` CLI、E2 Windows CLI + Win32 窗口、E3 现有实测口径）——2026-12-24 E1–E3 与 SYNC 契约均已定案，记录于各 spec 与 `docs/CHANGELOG.md`。

## 5. 变更记录
- 2026-11-24：创建；确认 16bit、异步复位 0、`jump_req` 语义、+2 步长、溢出置 0、无使能端口。
- 2026-11-25：明确取指地址映射 `pc[15:0]→g_raddr[15:0]`、`g_raddr[16]=0`；PC 步长仍 +2。
- 2026-11-26：统一文档格式。
- 2026-12-01：**跳转地址源改经二选一 mux**——新增输入 `pc_mux_sel`（来自 WCU）：`0`=BRU `bru_jump_addr` / `1`=WCU `wcu_jump_addr`（`docs/warp/wcu_spec.md` §3.3）。
- 2026-12-07：§4 悬置清空——停机 PC 保持（gpu.rs 推进条件）、口径统一 16bit 半字，均按已实现/已定结论落档。
