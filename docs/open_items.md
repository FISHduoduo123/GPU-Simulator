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
| C1 | 访存协议 | STR/LDR base+off 骨架已实现；**栈（PUSH/POP）已实现 2026-12-01**——每核维护 16bit 计数器，地址在核心算好（PUSH=r15+ctr、POP=r15+ctr-1；PUSH 下拍+1、POP 本拍组合-1 下拍提交），**PUSH/POP 已改为普通写/读请求**（无专用栈端口）；**读响应时序已定 2026-12-02：读/写/取指均在当前时钟周期内完成（组合、无握手、无额外延迟）** | `docs/core/thread_core_spec.md` §3.4；`docs/memory/global_mem_controller_spec.md` §3.1；`docs/memory/memory_spec.md` §1 |
| C2 | 原子协议 | ATADD/ATSWAP/ATCAS 现为单周期 RMW 临时语义；ATCAS 专用 cmp/new 端口、P0/P1/P2 排队、同拍同地址原子仲裁未定 | `docs/memory/memory_spec.md`；`docs/指令集表.md`（P0/P1/P2） |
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
| F5 | 指令集唯一事实来源 | ✅ **已确认有意移除 2026-12-02**：`refs/GPU指令集.xlsx` 随提交 `f2a150a` 移除，不再保留；指令集权威=**`docs/指令集表.md`**（24bit 逐条确认版）；`tools/dump_xlsx.py` 因源 `.xlsx` 缺失已失效，待清理 | `refs/`（缺失则删）、`tools/dump_xlsx.py` |

---

## G. 全流程 / 时序逻辑缺口（审计 2026-12-02）

> 逐项待用户确认；多数为「当前设计未定义、落到代码会出错」的地方。

| # | 事项 | 缺口 |
|---|---|---|
| G1 | GPU 顶层状态机 / 再启动 | `start` 是脉冲还是电平？done 后是否回 idle 可再次 start？done 保持几拍、由谁清？阶段 B 工作期间 start 仍=1 会否重复触发？（`docs/gpu_spec.md` 缺状态机） |
| G2 | 配置对齐 / 空 kernel | 阶段 A 3×32bit 读 6 半字 cfg0..5 ⇒ 要求 `cfg_addr` 4 字节对齐？非对齐/奇址行为未定义；`block_x` 或 `block_y`=0 的空 kernel 未定义 |
| G3 | 链尾哨兵冲突 | §3.2 用 `cfg1==0` 判 done；旧 §4 格式写「next 无则 0xFFFF」⇒ **哨兵值不一致，必须统一** |
| G4 | 计数 / 换行边界 | 先「判断」再派发还是先派发再 +1 判断？最后一行 cnt_y 越界那拍是否多派一个越界 block？初值/自增幅度需固定 |
| G5 | 命名歧义（block_x/block_y） | cfg2/3 是「数量」，任务包/MOV 的 block_x/block_y 是「坐标」⇒ 同一符号两义，需改名区分（如 block_count_x vs block_x 坐标） |
| G6 | block 线程数 | 1 block=1 warp=4 线程是否**固定**？block >4 线程如何扩展未定义 |
| G7 | task 握手 | 调度器置 `task` 是**脉冲还是电平**？否则 WCU 完成后可能再吃到旧 task 而重启；任务包字段是否需锁存一拍 |
| G8 | 取指流水 / mem_en / br_init 边界 | ✅ **读/写/取指均当前时钟周期完成**（2026-12-02 定，组合）→ mem_en 打开当拍即可读/写、同周期取指并用；**仅剩相邻 block 切换拍在途读写是否丢弃**待细说 |
| G9 | **任务状态初始化** | `br_init` 只置 `bru_en=全使能`，**未清 收敛栈/调用栈/Mask/status/stack_ctr/regfile/PC残留** ⇒ 跨 block 污染；需定义 core+BRU 复位信号范围 |
| G10 | 读广播路由 / 同址读写 | ✅ **已定 2026-12-03**：读/写当前周期完成；同拍同址读写读**旧值**；读返回按**端口粒度地址路由**——每端口按自己读地址取回数据，地址相同的端口共享同一数据（广播） |
| G11 | 调度器 3 读口仲裁 | 全局控制器 §3.2 只仲裁 warp 普通写；调度器配置文件读取与 warp 读写同拍并发如何仲裁，未定义 |
| G12 | 原子跨 warp | ATADD/ATSWAP/ATCAS 为 RMW 需独占，只对普通写仲裁、原子不在其中 ⇒ 跨 warp 同址原子丢序/丢失 |
| G13 | 未用槽位 / 非整行 | block 数<4 或 block_x 非 4 倍数时空闲槽位、不满一行怎么派发（task=0 空派发？），未定义 |

## H. 架构模块待补（审计 2026-12-02）

| # | 模块 / 文档 | 缺什么 |
|---|---|---|
| H1 | GPU 顶层状态机（`docs/gpu_spec.md`） | idle/working/done、start/done/复位、多 kernel 链（见 G1/G3） |
| H2 | 核心 / BRU 任务复位 | WCU 增输出 `core_init`（或扩 `br_init`）清 regfile / mask / status / stack_ctr / 收敛+调用栈；落 thread_core_spec / bru_spec（见 G9） |
| H3 | 全局内存控制器完整端口表 | 23 端口（16rw+7read=4warp×(4rw+1read)+3read）每端口信号（valid/addr/rw/be/wdata/rdata）+ 仲裁含调度器读与原子（见 G11/G12） |
| H4 | 内存芯片实际接口 | 控制器 23 端口 → 内存模块端口数/仲裁；`src/memory.rs` 目前仅单 `Memory` 需扩为多端口模型 |
| H5 | 调度器发射细节（scheduler_spec §2.2/§3.3） | task 握手、坐标→端口映射、空闲槽位（见 G5/G7/G13） |
| H6 | 取指时序（warp_mem_if / memory_spec） | mem_en→取指→指令到达拍数（见 G8） |
| H7 | C1 读响应时序 / C2 原子协议 / D4 SYNC | 既有 C 类，续补 |
| H8 | F4 Mermaid 同步；F5 指令集来源 | 图未跟进（F4）；F5 已确认有意移除（`.xlsx` 不再保留，指令集以 `docs/指令集表.md` 为准） |

## 建议确认顺序（仅建议，由用户定）

**已完成落码（2026-12-01）：** B8（`bru.rs` 末块全使能）、C1 栈机制（每核计数器；**PUSH/POP 已改为普通写/读，专用栈端口已移除**）、D1 同址 STR 仲裁（`system.rs`）。

**待用户细说（决定后再写）：**
1. **G 组流程/时序缺口（2026-12-02 审计新增，建议按 G9→G3→G1→G8→G7 优先确认）** —— 任务状态初始化、链尾哨兵、GPU 状态机、取指边界、task 握手
2. D5 WCU 输出端口 → D6 调度器 block 列表/输出/释放 → D2 全局内存控制器端口/仲裁（含 H3/H4/H5）
3. C1 读响应时序、C2 原子协议、D4 SYNC
4. E1–E3 项目级接口 / 运行方式 / 验收标准

**整理项（顺手可做）：** F4 Mermaid 图同步；F5 指令集来源确认（要不要恢复 `.xlsx`）。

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