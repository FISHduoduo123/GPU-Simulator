# 架构待办总表（Open Items）—— GPU 模拟器

> 状态：随各 spec 与 `src/` 演进（2026-12-03 按已闭合 G 系反推刷新 D/H）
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
| C1 | 访存协议 | STR/LDR base+off 骨架已实现；**栈（PUSH/POP）已实现 2026-12-01**——每核维护 16bit 计数器，地址在核心算好（PUSH=r15+ctr、POP=r15+ctr-1；PUSH 下拍+1、POP 本拍组合-1 下拍提交），**PUSH/POP 已改为普通写/读请求**（无专用栈端口）；**读响应时序已定 2026-12-02：读/写/取指均在当前时钟周期内完成（组合、无握手、无额外延迟）** | `docs/core/thread_core_spec.md` §3.4；`docs/memory/global_mem_controller_spec.md` §3.1；`docs/memory/memory_spec.md` §1 |
| C2 | 原子协议 | ✅ **本期不实现（2026-12-03）**：ATADD/ATSWAP/ATCAS 不在本期范围；保留 STR/LDR 普通访存，P0/P1/P2 不排队；如后续实现需补 RMW 仲裁 | `docs/memory/memory_spec.md`；`docs/指令集表.md`（P0/P1/P2） |
| C3 | 内存字节粒度 / 对齐 | **本期不需对齐处理（2026-12-03）**：维持 16bit 单元 + 32bit 带字节使能（`BE_CORE=01`/`BE_FETCH=11`）；字节级 `Vec<u8>` 与非对齐行为**不做**（编译器保证对齐；调度器读 3 个连续 16bit 天然对齐） | `docs/memory/memory_spec.md` §3.2/§3.3 |

## D. Warp / 系统级

| # | 事项 | 现状 | 归属 |
|---|---|---|---|
| D1 | **warp 级内存控制接口** | ✅ **已定并已实现（2026-12-07 核对关闭）**：同拍同址 STR 按核 0>1>2>3 优先；同址读广播、读写同址读旧值（G10/G11）；每核每拍 ≤1 读 1 写、端口自带 valid/BE/地址/数据、组合同周期完成（G8）；16rw+7read 全局端口（H3/H4）；原子同址仲裁 = 本期不实现（C2/G12） | `docs/warp/warp_mem_if_spec.md`；`docs/memory/global_mem_controller_spec.md` |
| D2 | 内存上移 GPU 全局级（分支 design/memory-decouple） | ✅ **已实现（2026-12-04）**：`src/gpu.rs` 由 GPU 顶层全局持 Memory、各 warp 经全局仲裁访问；**2026-12-04 进一步多端口化：内存模块暴露 16rw+7read 端口（`read_ports`/`write_ports`），GPU 逐周期按端口驱动** | `docs/memory/global_mem_controller_spec.md`；`src/gpu.rs`；`src/memory.rs` |
| D3 | 停机（HLT/DONE）后 PC 行为；warp 内停机核仍执行后续指令（无闸门） | ✅ 已定并实现：单核路径 `src/system.rs` flush 收尾拍不再取指；warp 路径 2026-12-07 起由 WCU `core_off` 强制关核（按未使能处理） | `src/system.rs`、`src/gpu.rs` + `docs/warp/wcu_spec.md` §3.7 |
| D4 | SYNC 语义 | ✅ **已定并实现（2026-12-03）**：warp 内执行到 SYNC → 前进 PC、锁 PC、关所有核使能、发 `sync_req`；所有工作 warp 都到 → `sync_release` 解锁所有 warp 的 PC 与使能。见 `docs/warp/sync_spec.md`；`src/gpu.rs` 栅栏 |
| D5 | WCU 任务地址来源 / 坐标端口用途 | ✅ **已实现 2026-12-03（`src/gpu.rs` Wcu）**：`task` 上升沿→Work+`mem_en`+锁存 4 坐标寄存器（`set_coords` 写 4 核 ctx，作 MOV type 0011–0110 数据源）、`task_addr` 经 `w.pc=task_addr` 给 PC、`init` 1 拍脉冲触发 `bru.reset()+core.reset()` | `docs/warp/wcu_spec.md` §2/§3；`src/gpu.rs` |
| D6 | **全局调度器**：block 列表格式、输出端口、槽位释放 | ✅ **已实现 2026-12-03（`src/gpu.rs` Scheduler）**：`load_cfg`（3 读口→6 寄存器）、`dispatch/commit_dispatch`（按行 0 基坐标派发、光标推进）、槽位释放=WCU Standby；链式 `sched.start(next)` 复位配置与光标 | `docs/gpu/scheduler_spec.md`；`src/gpu.rs` |
| D7 | warp 外部输入端口 `block_x/block_y/grid_x/grid_y`(16bit) + MOV type 0011–0110 改接 | ✅ 已落码 2026-11-28（`GpuSystem::set_warp_inputs`） | `docs/warp/warp_spec.md` §2 |
| D8 | MOV type 0010（warp_id）来源 | ✅ 已落码：warp 级端口 `warp_id`(16) 2D 编号默认 0 | `docs/warp/warp_spec.md` §2 |
| D9 | SYNC 配对契约 | ✅ **已定 2026-12-24（用户拍板，方案 A 顺序配对）**：不校验 SYNC 地址/不加标签；同 kernel 内所有 warp 按相同程序序经过同一串 SYNC、SYNC 只能在全 warp 会聚点；违约（死锁/错配放行）= 未定义行为，模拟器不检测；kernel 间由调度器串行化无需配对。汇编器发散分支静态检查列为后续独立任务（`assembler/TODO.md`） | `docs/warp/sync_spec.md` §5；`docs/gpu/gpu_workflow.md` §6 |

## E. 项目级（2026-12-24 用户拍板，E1–E3 已闭环）

| # | 事项 | 结论（2026-12-24 用户确认） | 归属 |
|---|---|---|---|
| E1 | 对外「对应接口」具体形态 | ✅ **已定：Rust 库 API + CLI**——`gpu_core` crate 的公开 API（`src/lib.rs` 的 pub 导出：`Gpu`/`Memory`/`Framebuffer`/`Scheduler`/`Wcu`/`Warp`/`GpuSystem`/`ThreadCore` 等）为正式对外接口，`gpu` CLI（`run`/`step`）为官方前端；不承诺 C ABI / 其他语言 FFI | 本文；`README.md`；`src/lib.rs` |
| E2 | 运行方式 | ✅ **已定：Windows CLI + Win32 窗口（现状）**——`gpu run` 开窗显示、`gpu step` 终端单步，dist 的 Windows x64 预编译 exe 分发；无头/跨平台不是本期目标 | 本文；`README.md`；`packaging/README.md` |
| E3 | 验收标准 | ✅ **已定：现有实测口径**——`cargo check/build` 通过；汇编器产出 `.hex` → `gpu run` 跑到 `[done]` 摘要；`render3d` 的 `verify_full.py` / `verify_cubes.py` 逐像素差异=0；dist 重新打包与源码一致 | 本文；`docs/ARCHITECTURE.md` §8 |
| E4 | 汇编编译器（`assembler/`，另起会话开发） | 持续（自带 README） | `assembler/`（自带 README） |

## F. 文档 / 代码注释待整理（审计发现，非功能缺项）

| # | 事项 | 位置 |
|---|---|---|
| F1 | coding_roadmap 状态过时 | ✅ 已修 2026-11-30：§1 内存行/取指行更新，模块表补 WCU / scheduler / 全局内存 / warp 内存接口 |
| F2 | 指令集表取指注记过时 | ✅ 已修 2026-11-30：改为统一 `Memory` 装载/取指描述 |
| F3 | 源码注释过时 | ✅ 已修 2026-12-01（`src/thread_core.rs` 该处注释已更新） |
| F4 | ~~Mermaid 图未跟进~~ | ✅ **已关闭 2026-12-09**：用户裁定不要 Mermaid 图；已删除 `docs/diagrams/*.mmd`（architecture_modules / architecture_bru_flow / architecture_gpu）；README / gpu_workflow / PROJECT_STATUS / coding_roadmap 引用已同步；交互式 `architecture_gpu.html` / `architecture_gpu.png` 保留 |
| F5 | 指令集唯一事实来源 | ✅ **已确认有意移除 2026-12-02**：`refs/GPU指令集.xlsx` 随提交 `f2a150a` 移除，不再保留；指令集权威=**`docs/指令集表.md`**（24bit 逐条确认版）；`tools/dump_xlsx.py` 因源 `.xlsx` 缺失已失效，2026-12-06 已删除（工作区未提交） | `refs/`（缺失则删）、`tools/dump_xlsx.py` |

---

## G. 全流程 / 时序逻辑缺口（审计 2026-12-02）

> 逐项待用户确认；多数为「当前设计未定义、落到代码会出错」的地方。

| # | 事项 | 缺口 |
|---|---|---|
| G1 | GPU 顶层状态机 / 再启动 | ✅ **已定 2026-12-03**：`start`=**上升沿触发**（非轮询电平）；`done`=**寄存器输出**——完成条件(`cnt_y>block_y` ∧ 全 warp 待机 ∧ `cfg1==0`)的下个上升沿置 1，收到 `start` 上升沿的下个上升沿清 0 |
| G2 | 配置对齐 / block 计数 | ✅ **已定（2026-12-03）**：`block_x/block_y` 为 0 基最大坐标（维数=+1，`0,0`=1 个 block）；**对齐处理不需要**（C3），编译器产出保证对齐即可 |
| G3 | 链尾哨兵冲突 | ✅ **已定 2026-12-03**：与 G1 一致——kernel 列表基址寄存器 `cfg1`(next) 为 **0** → 正常 done；非 0 → 不 done、按该地址读下一 kernel 配置继续链（哨兵=0，非 0xFFFF） |
| G4 | 计数 / 换行边界 | ✅ **已定 2026-12-03**：每周期**先判断 → 再派发 → 下周期上升沿更新计数**（`cnt_x`/`cnt_y`） |
| G5 | 命名歧义（block_x/block_y） | ✅ **已定 2026-12-03**：调度器内部 2×计数器 `cnt_x/cnt_y` 出 block 坐标、grid 直接取自 `cfg4/cfg5`；两值经任务包发给 warp，**WCU 新增 4 个坐标寄存器**（下个上升沿锁存）作 MOV type 0011–0110 共享数据源；cfg2/3=grid、cfg4/5=block 数量（0 基最大坐标，派发边界），任务包内 grid=cfg2/3、位置=cnt，语义已厘清（见 wcu_spec §3.6；cfg 顺序 2026-12-07 裁定以汇编器发射顺序为准） |
| G6 | block 线程数 | ✅ **已定 2026-12-03**：block 的线程数 (x,y) 与 warp 内线程数 (x,y) **完全匹配**（即 1 block = 1 warp = 4 线程，2×2 固定）；编译器用它计算 block_x/block_y 数量 |
| G7 | task 握手 | ✅ **已定 2026-12-03**：`task` **上升沿触发、1 拍脉冲**——调度器本拍置 1 派发、**下个周期置 0**；WCU 待机收到 `task` 上升沿进入工作（与 `start` 一致）；旧 task 不会被工作态再触发 |
| G8 | 取指流水 / mem_en / br_init 边界 | ✅ **读/写/取指均当前时钟周期完成**（2026-12-02 定，组合）→ mem_en 打开当拍即可读/写、同周期取指并用；~~仅剩相邻 block 切换拍在途读写是否丢弃~~ ✅ 已闭合（2026-12-07，派生自 G8/G9）：读/写/取指组合同拍完成，block 切换不存在跨拍在途读写 |
| G9 | **任务状态初始化** | ✅ **已定 2026-12-03**：WCU 收调度器 `task` 当拍组合发 `init=1`、下拍收回 0（1 拍脉冲）；同时给 BRU(`br_init`)与 4 核(`core_init`)——**下一周期上升沿** BRU 清空收敛栈+调用栈+状态并 `bru_en=1111`，核心清空内部状态（寄存器组/掩码/系统状态/栈计数器/标志） | ✅ **已实现 2026-12-03（`src/gpu.rs` init 路径）** |
| G10 | 读广播路由 / 同址读写 | ✅ **已定 2026-12-03**：读/写当前周期完成；同拍同址读写读**旧值**；读返回按**端口粒度地址路由**——每端口按自己读地址取回数据，地址相同的端口共享同一数据（广播） |
| G11 | 调度器 3 读口仲裁 | ✅ **已定 2026-12-03**：调度器读口与 warp 读口、warp 间读**同一读策略**——按端口读地址路由，地址相同可广播；调度器只读不写，不参与写仲裁 |
| G12 | 原子跨 warp | ✅ **本期不实现（2026-12-03）**：ATADD/ATSWAP/ATCAS 原子指令**先不考虑实现/不纳入本期范围**；全局内存控制器不处理原子仲裁，编译器本期也不应生成原子指令 |
| G13 | 未用槽位 / 非整行 | ✅ **已定 2026-12-03**：block 数量由**编译器按 warp 内部线程预先算好**（`block_x=grid_x/线程x − 1`、`block_y=grid_y/线程y − 1` 整数除（0 基最大坐标）），列表即恰好铺满 warp → **实际不会出现未定义/非整行/空槽位**；约定该场景不在契约内 |

## H. 架构模块待补（审计 2026-12-02）

| # | 模块 / 文档 | 缺什么 |
|---|---|---|
| H1 | GPU 顶层状态机（`docs/gpu/gpu_spec.md`） | ✅ **已定（2026-12-07，派生自 G1/G3）**：GPU 顶层无独立 idle 态；start 上升沿进入工作、done 置位→停止步进；下一 start 上升沿清 done 重启；多 kernel 链在调度器内推进（`start(next)`），GPU 顶层只交付 start→done |
| H2 | 核心 / BRU 任务复位 | ✅ **已定 2026-12-03（并入 G9）**：WCU 增 `core_init`（随 `br_init`）清 regfile/mask/status/stack_ctr，BRU 清收敛+调用栈；落 thread_core_spec §2.1 / bru_spec §2.1 |
| H3 | 全局内存控制器完整端口表 | **已确认定稿**（2026-12-03）：16rw+7read 多端口蓝图落 `memory_spec.md` §2.5；剩仅：**物理多端口改造**（`src/memory.rs` 扩 16rw/7read）→ 归入 D2/H4，可选后续 | `docs/memory/memory_spec.md` §2.5 |
| H4 | 内存芯片实际接口 | ✅ **已实现 2026-12-04**：`src/memory.rs` 增 `RwPort`/`RdPort` + `read_ports`/`write_ports`（16rw+7read，同址写按端口号低者优先、读同址广播），`src/gpu.rs` 逐周期按端口驱动（取指 rd_0..3、数据 port_n=warp×4+core、调度器 rd_4..6） | `docs/memory/memory_spec.md` §2.5 |
| H5 | 调度器发射细节（scheduler_spec §2.2/§3.3） | ✅ **已实现**：`start(next)` 同拍复位 `cnt_x/cnt_y` + `cfg_loaded=false`，下一周期 `load_cfg` 读下一 kernel 启动列表；链尾 `cfg1==0`→ `done`（`src/gpu.rs` end-of-dispatch；scheduler_spec §3.2） |
| H6 | 取指时序（warp_mem_if / memory_spec） | ✅ **已定（2026-12-07，派生自 G8/G9）**：读/写/取指均当前时钟周期组合完成，无跨拍在途；block 切换不存在「在途读写被丢弃」问题（切换发生在拍间） |
| H7 | SYNC / 原子（收口） | **SYNC 已定（2026-12-03，见 `docs/warp/sync_spec.md`）**：逻辑行为=warp 锁 PC/关使能/发 sync_req，全 warp 到齐则释放；**原子（G12/C2）本期不实现**；C1 读响应已定 |
| H8 | F5 指令集来源（F4 已于 2026-12-09 关闭：Mermaid 图已删除） | F5 已确认有意移除（`.xlsx` 不再保留，指令集以 `docs/指令集表.md` 为准） |

## 建议确认顺序（仅建议，由用户定）

**已完成落码（2026-12-01）：** B8（`bru.rs` 末块全使能）、C1 栈机制（每核计数器；**PUSH/POP 已改为普通写/读，专用栈端口已移除**）、D1 同址 STR 仲裁（`system.rs`）。

**已完成落码（2026-12-03）：** GPU 顶层设备 `src/gpu.rs`（Wcu/Scheduler/Warp/Gpu）—— D4 SYNC、D5 WCU 坐标+init、D6 调度器链条、G1 start/done、G9+H2 任务复位全部实现；CLI 新增 `gpu gpu` 显示设备内部状态。

**待用户细说（决定后再写）：**
1. **H3 每端口信号组成 —— 已确认定稿（memory_spec §2.5）**；D2/H4 物理多端口 —— **已实现 2026-12-04（16rw+7read 端口化）**
2. ~~F4 Mermaid~~ **已关闭 2026-12-09**（用户裁定 Mermaid 图删除，见 F4）；F5 `dump_xlsx.py` 已于 2026-12-06 删除（见变更记录）
3. ~~E1–E3 项目级接口 / 运行方式 / 验收标准~~ ✅ 已定 2026-12-24（见 §E）

**已定（2026-12-03）：** SYNC（`docs/warp/sync_spec.md`，逻辑行为待模拟）。

**已暂缓（本期不实现）：** G12/C2 原子指令（ATADD/ATSWAP/ATCAS）；C3/G2 对齐处理。

## 变更记录

- 2026-11-25：创建，汇总 A–E 五类待办。
- 2026-11-26：A1 已实现；B1–B7 全部落实；同步归属小节号。
- 2026-11-28：重写—— A 全已定、B 全已定、D2/D3 已实现，新增 D5/D6/D7/D8/E4；建议顺序重排。
- 2026-11-30：全面审计（对照 `src/` 实况）：新增 B8（收敛点末块全使能，规格已定待落码）、C1 补栈机制、D1 落码状态、D2 明确「代码仍未拆线」；新增 F 类（文档/注释/Mermaid 待整理）；D7/D8 标记已落码；建议顺序拆「待落码 / 待细说 / 整理项」三组。
- 2026-11-30：F1（coding_roadmap）、F2（指令集表）已修；F3（源码注释）/F4（Mermaid）仍待。
- 2026-12-01：B8、C1（**栈计数器更正为每核维护**、核心算地址）、D1（同址 STR 仲裁）已落码实现；F3 注释已修；F4 仍待。
- 2026-12-01：**C1 再更新**——去掉 PUSH/POP 专用请求端口，PUSH/POP 改为普通写/读请求（同一访存口）；已落码并验证 LIFO。
- 2026-12-02：全流程审计——新增 **G 组**（流程/时序逻辑缺口 13 项）、**H 组**（架构模块待补 8 项）与 **F5**（`refs/GPU指令集.xlsx` 被 f2a150a 移除）；建议顺序更新为优先确认 G 组。
- 2026-12-02：**F5 已确认是有意移除**——`.xlsx` 不再保留，指令集权威=`docs/指令集表.md`；`tools/dump_xlsx.py` 因源缺失失效待清理。
- 2026-12-02：**C1/G8 读响应时序已定**——内存读写与取指均在当前时钟周期内完成（组合、无握手）；G10 收窄为「读返回路由 + 同址读写优先序」。
- 2026-12-03：**G10 同拍同地址读写已定**——读 **旧值**（读在前、写在后，当前周期完成）；**读返回按端口粒度地址路由**（同址端口广播同一数据）——G10 全部解决。
- 2026-12-03：**G11 已定**——调度器读、warp 读、warp 间读同一读策略（按端口读地址路由、同址广播）；调度器只读不写不参与写仲裁。
- 2026-12-03：**G1 已定**——`start` 上升沿触发（更正非轮询高电平）；`done` 寄存器输出（完成条件成立的下个上升沿置 1、收到 `start` 上升沿的下个上升沿清 0）。
- 2026-12-03：**G3 已定**——链尾判定与 G1 一致：`cfg1`(next/列表基址)=**0** → 正常 done，非 0 → 读下一 kernel 配置继续链（哨兵=0）。
- 2026-12-03：**G4 已定**——调度器每周期**先判断 → 再派发 → 下周期上升沿更新计数**。
- 2026-12-03：**G5 已定**——调度器 block/grid 寄存器经任务包发给 warp，**WCU 新增 4 个坐标寄存器**（下个上升沿锁存）作 MOV type 0011–0110 共享数据源；cfg2/3=数量、包内=坐标，语义厘清（wcu_spec §3.6）。
- 2026-12-03：**G13 已定**——block 数量由编译器按 warp 线程数预先算好（恰好铺满），实际不出现未定义非整行/空槽位；该场景不在契约内。
- 2026-12-03：**G6 已定**——block 线程数 (x,y) 与 warp 内线程数 (x,y) **匹配**（1 block=1 warp=4 线程），编译器据以计算 block_x/block_y 数量。
- 2026-12-03：**G9 + H2 已定**——`init` 1 拍脉冲；BRU/核心下一周期上升沿清空各自状态。待落码。
- 2026-12-03：**G7 已定**——`task` 上升沿触发、1 拍脉冲；与 `start` 口径一致。
- 2026-12-03：**G2 计数语义已定**——`block_x/block_y` 为 0 基最大坐标（维数=+1，`0,0`=1 block）；仅剩 `cfg_addr` 对齐由编译器保证。
- 2026-12-03：**按已闭合 G 系反推刷新 D/H**——D1 读路由/读旧值已定、D5/D6 规格基本全定待落码、H1 start/done 已定、H3 端口数已定、H5 发射细节已解、H6 取指当前周期已定；未决收敛为 **G12(原子跨 warp)→H3/H7(C2)、D2/H4(全局控制器拆线)、D4(SYNC)、F4(Mermaid)、E1-3**。
- 2026-12-03：**G12/C2 原子指令本期不实现**——ATADD/ATSWAP/ATCAS 弃置不在本期范围（编译器不应生成、控制器不处理 RMW）；从建议顺序移除。
- 2026-12-03：**C3/G2 对齐处理不需要**——维持 16bit 单元 + 32bit 带 be；字节级/非对齐不做，编译器保证对齐（调度器读 3 连续 16bit 天然对齐）。
- 2026-12-03：**D4/H7 新增 SYNC 规格**（`docs/warp/sync_spec.md`）——SYNC 为 warp 间栅栏：warp 内锁 PC+关使能+发 `sync_req`，所有 warp 到齐则 `sync_release` 解锁；**按用户要求只描述逻辑行为（代码模拟）不落具体电路**。
- 2026-12-03：**G7 已定**——`task` 为上升沿触发、1 拍脉冲（调度器置 1 后下周期置 0）；WCU 待机收到上升沿进入工作，工作态不理会旧 task。
- 2026-12-03：**G2 计数语义已定**——`block_x/block_y` 为 0 基最大坐标（维数=+1，`0,0`=1 个 block），处理机制不变；仅剩 `cfg_addr` 对齐/奇址行为（编译器保证对齐即无碍）。
- 2026-12-07：**block 字段 0 基化**——汇编器 `block_x/block_y` 改为 `grid/warp_thread − 1`（G2 0 基最大坐标），旧 `.hex` off-by-one 需重新汇编；派发边界沿用 `cfg4/cfg5`（`gpu.rs` 已修正字段顺序）。
- 2026-12-03（收口）：**GPU 顶层设备落码** `src/gpu.rs`（`Wcu`/`Scheduler`/`Warp`/`Gpu`）—— D1 warp 内存仲裁、D3 停机、D4 SYNC、D5 WCU 坐标/init、D6 调度器链条、G1 start/done、G9+H2 任务复位全部实现；CLI 新增 `gpu gpu` 子命令逐周期打印调度器/WCU/BRU/每核内部状态；D2/H4 物理多端口内存为可选后续。
- 2026-12-07：悬置大清扫——D1/D2/H1/H5/H6 按已定/已实现核对关闭（随 spec 各章节清理同步）；模块级悬置除 BRU 溢出信号、原子仲裁外均已清空；项目级 E1–E3、F4（Mermaid）仍开放。
- 2026-12-09：**F4 关闭**——用户裁定 Mermaid 架构图不再保留；删除 `docs/diagrams/architecture_modules.mmd`、`architecture_bru_flow.mmd`、`architecture_gpu.mmd`；README、`gpu_workflow.md`、`PROJECT_STATUS.md`、`coding_roadmap.md`、`src/system.rs` 注释中的引用同步清理；交互式 `architecture_gpu.html` / 静态 `architecture_gpu.png` 保留。至此仅剩 E1–E3 项目级悬置。
- 2026-12-09：**docs 整理**——gpu_spec/gpu_workflow/scheduler_spec 迁入 `docs/gpu/`，全仓引用同步；删除 `docs/superpowers/`（display 渐变已完成任务的 plan/spec 归档）；README 目录树同步。
- 2026-12-24：**E1–E3 项目级悬置闭环（用户拍板）**——E1 对外接口形态 = Rust 库 API（`gpu_core` crate 公开 API）+ `gpu` CLI 官方前端（不承诺 C ABI/FFI）；E2 运行方式 = Windows CLI + Win32 窗口（`gpu run` 开窗、`gpu step` 终端单步、dist 的 Windows x64 预编译 exe）；E3 验收标准 = 现有实测口径（`cargo check/build` 通过 + 汇编器 `.hex` → `gpu run` 跑到 `[done]` + render3d `verify_full.py`/`verify_cubes.py` 逐像素差异=0 + dist 重新打包一致）。ARCHITECTURE / PROJECT_STATUS / coding_roadmap 与各 spec 的项目级条目同步。
- 2026-12-24：**SYNC 配对契约闭环（用户拍板，方案 A 顺序配对）**——新增 `docs/warp/sync_spec.md` §5（R1 程序序一致 / R2 会聚点 / R3 释放判定不校验地址 / R4 kernel 间无需配对；违约死锁/错配放行为未定义行为、模拟器不检测）；`gpu_workflow.md` §6、本表 D9、ARCHITECTURE/PROJECT_STATUS 同步；汇编器 SYNC 发散分支静态检查已实现（2026-12-24，`lint_kernel`：污染源=MOV type 0010/0011/0100，控制依赖判定，告警不报错，Rust/Python 双实现）。至此 open_items 无未决项。
