# 架构待办总表（Open Items）—— GPU 模拟器

> 状态：随各 spec 与 `src/` 演进（2026-11-30 全面审计刷新）
> 用途：跨文档的架构未完成项总表。每项注明归属文档；**不猜测，待用户逐项确认**。
> 已定/已实现的项保留一行 struck 记录便于追溯；未完成项集中在各节表格。

---

## A. 指令 / 编码（全部已定 / 已实现）

| # | 事项 | 结论 | 归属 | 状态 |
|---|---|---|---|---|
| A1 | 指令宽度 / 译码 | 24bit：`op=I[23:20]` + f1..f5；代码已重排（`src/{thread_core,system,bru}.rs`） | `docs/指令集表.md` | ✅ 已实现 |
| A2 | 分支目标地址宽度 | 16bit（`f1..f4=I[19:4]`，f5 作 attr/cond/func）；CALL 带目标地址 | `docs/指令集表.md` | ✅ 已定 2026-11-25 |
| A3 | 指令单元内字节序 | 大端：低地址单元放 `I[23:8]`、高地址单元放 `I[7:0]`（高 8 位）；取指交换上下 16 位 | `docs/memory/memory_spec.md` §3.3/§3.5 | ✅ 已定/已实现 |
| A4 | PC 步长 / 地址口径 | PC 步长 **+2**；`pc[15:0]→g_raddr[15:0]`、`g_raddr[16]=0` | `docs/warp/pc_spec.md` | ✅ 已定 |

## B. 流控 / BRU

- B1–B7 均已确认并实现：收敛点不比较、弹栈用 `mask4` 恢复 `bru_en`、收敛/调用栈溢出信号暂留、RET 下溢忽略且 PC+2、CALL/RET 与 r15 独立且不影响使能/收敛、`bru_en[k]` 只控该核执行、同拍请求视为一个不仲裁、BRU 本周期组合输出。见 `docs/warp/bru_spec.md` §3。

| # | 事项 | 现状 | 归属 |
|---|---|---|---|
| B8 | **收敛点末块全使能**：BRA func=1 路径2 弹栈后若收敛栈已空（最后一块）→ `bru_en=4'b1111` 全使能 | ✅ 已实现 2026-12-01（`src/bru.rs` 弹栈后 `conv_stack` 空则 `out.en=[true;4]`，否则按该块 `mask4`） | `docs/warp/bru_spec.md` §3.2.1/§3.7 |

## C. 访存 / 内存（未完成）

| # | 事项 | 现状 | 归属 |
|---|---|---|---|
| C1 | 访存协议 | STR/LDR base+off 骨架已实现；**栈（PUSH/POP）已实现 2026-12-01**——每核维护 16bit 计数器，地址在核心算好（PUSH=r15+ctr、POP=r15+ctr-1；PUSH 下拍+1、POP 本拍组合-1 下拍提交），**PUSH/POP 已改为普通写/读请求**（无专用栈端口）；**读响应时序仍悬**（单拍/多拍/握手） | `docs/core/thread_core_spec.md` §3.4；`docs/memory/global_mem_controller_spec.md` §3.1 |
| C2 | 原子协议 | ATADD/ATSWAP/ATCAS 现为单周期 RMW 临时语义；ATCAS 专用 cmp/new 端口、P0/P1/P2 排队、同拍同地址原子仲裁未定 | `docs/memory/memory_spec.md`；`refs/GPU指令集.xlsx` P0/P1/P2 |
| C3 | 内存字节粒度 | 已按 16bit 单元 + 32bit 带字节使能（`BE_CORE=01`/`BE_FETCH=11`，`read32/write32/read32be`）；字节级 `Vec<u8>` 与非对齐行为未做 | `docs/memory/memory_spec.md` §3.2/§3.3 |

## D. Warp / 系统级

| # | 事项 | 现状 | 归属 |
|---|---|---|---|
| D1 | **warp 级内存控制接口** | **同拍同地址 STR 仲裁已实现 2026-12-01**（`src/system.rs handle_mem`：仅核索引最小者写入、其余静默丢弃；LDR 都读）；规格 `docs/warp/warp_mem_if_spec.md`；与全局内存控制器的完整端口/每拍请求数/读返回路由/原子与栈同拍仲裁**待细说** | `docs/warp/warp_mem_if_spec.md`；`docs/memory/global_mem_controller_spec.md` |
| D2 | 内存上移 GPU 全局级（分支 design/memory-decouple） | 方向已确认（断开统一内存、加全局内存控制器）；**当前代码仍用 `system.rs` 内统一 Memory 直连**，未拆线；全局控制器端口/仲裁待细说 | `docs/memory/global_mem_controller_spec.md` |
| D3 | 停机（HLT/DONE）后 PC 行为 | ✅ 已定并实现：收尾拍 PC 保持、不再取指 | `src/system.rs` flush |
| D4 | SYNC 语义 | 当前为不阻塞桩（`src/thread_core.rs` op::SYNC 置空）；阻塞/栅栏语义待定 | `docs/core/thread_core_spec.md` §3.3 |
| D5 | WCU 任务地址来源 / 坐标端口用途 | **已定（2026-12-01）**：`task_addr`=地址读取端口，读入全局调度器给的 kernel 地址，WCU 原样输出给 PC（16bit）；四个坐标端口 `grid_x/grid_y/block_x/block_y`（16bit）从 warp 级端口集合读入、经 `wcu_block_x/wcu_block_y/wcu_grid_x/wcu_grid_y` 原样输出，作为 **MOV type 0011–0110 数据源**；**未落码**；无源码模块 | `docs/warp/wcu_spec.md` §2/§4 |
| D6 | **全局调度器**：block 列表内存格式、输出端口、槽位释放 | 已确认 block→4 槽位/FIFO/1 block=1 warp=4 核；上述三项待细说；无源码模块 | `docs/scheduler_spec.md` |
| D7 | warp 外部输入端口 `block_x/block_y/grid_x/grid_y`(16bit) + MOV type 0011–0110 改接 | ✅ 已落码 2026-11-28（`GpuSystem::set_warp_inputs`） | `docs/warp/warp_spec.md` §2 |
| D8 | MOV type 0010（warp_id）来源 | ✅ 已落码：warp 级端口 `warp_id`(16) 2D 编号默认 0 | `docs/warp/warp_spec.md` §2 |

## E. 项目级（七维度仍悬置）

| # | 事项 | 归属 |
|---|---|---|
| E1 | 对外「对应接口」具体形态 | 各 spec 的「待确认」 |
| E2 | 运行方式 | 同上 |
| E3 | 验收标准 | 同上 |
| E4 | 汇编编译器（`assembler/`，另起会话开发） | `assembler/`（自带 README） |

## F. 文档 / 代码注释待整理（审计发现，非功能缺项）

| # | 事项 | 位置 |
|---|---|---|
| F1 | coding_roadmap 状态过时 | ✅ 已修 2026-11-30：§1 内存行/取指行更新，模块表补 WCU / scheduler / 全局内存 / warp 内存接口 |
| F2 | 指令集表取指注记过时 | ✅ 已修 2026-11-30：改为统一 `Memory` 装载/取指描述 |
| F3 | 源码注释过时 | ✅ 已修 2026-12-01（`src/thread_core.rs` 该处注释已更新） |
| F4 | Mermaid 图未跟进 | `docs/diagrams/*.mmd` 未反映 scheduler / WCU / 全局内存控制器 / warp 内存接口 |

---

## 建议确认顺序（仅建议，由用户定）

**已完成落码（2026-12-01）：** B8（`bru.rs` 末块全使能）、C1 栈机制（每核计数器；**PUSH/POP 已改为普通写/读，专用栈端口已移除**）、D1 同址 STR 仲裁（`system.rs`）。

**待用户细说（决定后再写）：**
1. D5 WCU 输出端口 → D6 调度器 block 列表/输出/释放 → D2 全局内存控制器端口/仲裁
2. C1 读响应时序、C2 原子协议、D4 SYNC
3. E1–E3 项目级接口 / 运行方式 / 验收标准

**整理项（顺手可做）：** F4 Mermaid 图同步（F1–F3 已修）。

## 变更记录

- 2026-11-25：创建，汇总 A–E 五类待办。
- 2026-11-26：A1 已实现；B1–B7 全部落实；同步归属小节号。
- 2026-11-28：重写—— A 全已定、B 全已定、D2/D3 已实现，新增 D5/D6/D7/D8/E4；建议顺序重排。
- 2026-11-30：全面审计（对照 `src/` 实况）：新增 B8（收敛点末块全使能，规格已定待落码）、C1 补栈机制、D1 落码状态、D2 明确「代码仍未拆线」；新增 F 类（文档/注释/Mermaid 待整理）；D7/D8 标记已落码；建议顺序拆「待落码 / 待细说 / 整理项」三组。
- 2026-11-30：F1（coding_roadmap）、F2（指令集表）已修；F3（源码注释）/F4（Mermaid）仍待。
- 2026-12-01：B8、C1（**栈计数器更正为每核维护**、核心算地址）、D1（同址 STR 仲裁）已落码实现；F3 注释已修；F4 仍待。
- 2026-12-01：**C1 再更新**——去掉 PUSH/POP 专用请求端口，PUSH/POP 改为普通写/读请求（同一访存口）；已落码并验证 LIFO。