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
| `start` | 输入 | 1bit | **启动信号**：置 1 启动 GPU（送调度器开始派发） |
| `done` | 输出 | 1bit | **完成信号**：全部 block 执行完毕、无待发任务时置 1 |
| `cfg_addr` | 输入 | 16bit | **block 配置列表基地址**（内存中配置列表头 `N` 所在半字地址，格式见 [`docs/scheduler_spec.md`](scheduler_spec.md) §4）；接入调度器新增的地址输入端口 `cfg_base_addr` |

- `start` 与 `done` 为**两根独立端口**（start 入、done 出），非双向复用（2026-12-02 确认）。

## 3 功能与行为

- 复位/上电：GPU 空闲，`done=0`。
- `start=1`：调度器启动，从 `cfg_addr` 指向的 block 配置列表开始按 FIFO 发射 block。
- 全部 block 发射并执行结束：`done=1`。
- `start`/`done` 的精确时序（同拍/下拍、是否需保持、`done` 是否脉冲）待细说。

## 4 待确认 · 悬置

- `start` / `done` 的时序语义（电平/脉冲、保持、与复位关系）。
- 内部装配连线：调度器 ↔ 4 warp 槽位 ↔ 全局内存控制器 ↔ 内存。
- 全局内存控制器端口与多 warp 仲裁（见 [`docs/memory/global_mem_controller_spec.md`](memory/global_mem_controller_spec.md)）。
- 项目级：接口形态、运行方式、验收标准（[`docs/open_items.md`](open_items.md) E1–E3）。

## 5 变更记录

- 2026-12-02：创建。顶层端口确认——`start`(输入 1bit)、`done`(输出 1bit，两根独立)、`cfg_addr`(输入 16bit = block 配置列表基地址，接入调度器新增的 `cfg_base_addr` 地址输入端口)。
