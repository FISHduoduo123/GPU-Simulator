# CHANGELOG —— GPU 模拟器变更记录

> 本文从 `docs/PROJECT_STATUS.md` §5 完整迁出（2026-12-09）。此后新增变更只追加到本文；
> 2026-12-24 起 `PROJECT_STATUS.md` / `coding_roadmap.md` / `open_items.md` 已删除（内容并入本文与 `ARCHITECTURE.md`），本文件为唯一变更史。
> 条目按时间顺序排列（新条目追加在文末）。

## 变更记录

- 2026-11-24：创建本文件为**稳定交接框架**；具体设计一律指向 `docs/*.md`（实时更新），不在此固化。
- 2026-11-24：文档指针新增 `docs/coding_roadmap.md`（编码就绪清单）。
- 2026-11-24：新增硬性规则 5（用户说「提交」即提交并推送 GitHub）；§3 更新已实现源码清单（含 bru/memory/system）与远程说明。
- 2026-11-24：文档指针新增 `docs/warp/pc_spec.md`（程序计数器）；`docs/memory/memory_spec.md` 升级为 4 核向量化接口并新增共享取指副读通道。
- 2026-11-24：文档指针新增 `docs/memory/memory_spec.md`（测试阶段内存模块：64KB、16bit 字节地址、32bit 数据、4 读写接口 + 1 取指读接口、字节使能小端）。
- 2026-11-25：文档指针新增 `docs/warp/warp_spec.md`——确认 **一个 warp = 4 线程核心 + 1 BRU + 1 PC + 内存接口**；指令重基线为 24bit（核心指令端口 24bit，取 `g_rdata[31:8]`），详见 `docs/core/thread_core_spec.md` §3、`docs/memory/memory_spec.md` 修订 H、`docs/memory/memory_spec.md` 修订 D/E。
- 2026-12-01：**合并 `core_components.md` 进 `thread_core_spec.md`**（§1.1 总图 + §1.2 组件清单），`core_components.md` 删除；文档指针与引用已更新。
- 2026-11-25：docs 按层级重组为子目录 —— `docs/core/`（核心内部组件）、`docs/warp/`（BRU/PC/分支/warp）、`docs/memory/`（访存）、`docs/diagrams/`（Mermaid）；根层保留 `PROJECT_STATUS.md`、`coding_roadmap.md`；全部 md 内交叉引用已同步改写为新路径，README 目录树同步更新。
- 2026-11-25：新增 `docs/open_items.md`（架构待办总表：A 指令编码 / B 流控BRU / C 访存 / D warp系统级 / E 项目级，标注归属文档与建议确认顺序）。
- 2026-11-25：按用户要求把「端口/接口定义 md」与「功能逻辑 md」合并为每组件一个 md —— `docs/warp/bru_spec.md`（原 branch_interface_spec + bru_interface_spec + bru_logic_spec）、`docs/memory/memory_spec.md`（原 mem_interface_spec + memory_module_spec）；旧文件删除，全部交叉引用、README 目录树、src 注释同步更新；§2 指针表合并为各一行。
- 2026-11-26：核心新增 2bit 系统状态寄存器与状态输出端口（HLT=01 / DONE=11，上升沿提交；顶层停机多一拍收尾显示状态、不再取指），代码已实现（src/thread_core.rs / src/system.rs / src/main.rs），详见 `docs/core/thread_core_spec.md` §3.6。
- 2026-11-26：`.hex` 内存镜像加载已实现——统一内存（数据+指令同源取指），指令按大端 2 半字打包（`unit[a]=I[23:8]`、`unit[a+1]=低8位置高字节`），`fetch=unit[a]<<8|unit[a+1]>>8`；CLI 自动识别 .hex（第一行含 `:`），见 `docs/memory/memory_spec.md` §3.5 与 `README.md` 命令行。
- 2026-11-25：BRU 收敛/调用栈语义收尾——收敛点不做比较；收敛栈/调用栈**溢出信号暂留**；**CALL/RET 对使能/收敛状态无影响**（`docs/warp/bru_spec.md` §3.2.1/§3.4/§3.7，`docs/open_items.md` B1/B2 已标已定）。
- 2026-11-25：新增 `docs/compiler_handoff.md`（汇编编译器会话交接：编译器输入/输出契约、权威指令集、对接要点、编译器特异待确认项），用于在**同一工作区新开会话**开发 GPU 汇编编译器。
- 2026-11-25：新增 `docs/指令集表.md`（指令集表：24bit 编码权威字段表、位布局、各指令字段语义、取指/PC 对齐、代码改动清单；已由用户逐条确认）。
- 2026-11-25：**内存改为大端存储**（低地址=高有效字节）；指令布局=低地址单元放高 16 位 `I[23:8]`、高地址单元放低 8 位 `I[7:0]`；取指读端口交换上下 16 位重组后取高 24 位。详见 `docs/memory/memory_spec.md` §3.3/§3.5；open_items A3 标已定。
- 2026-11-25：PC 步长维持 **+2**（用户澄清「pc+1 不用管、不采信该错误信息」，本规格不变；见 `docs/warp/pc_spec.md` §5）。
- 2026-11-25：明确取指地址接线——**PC 地址输出 `[15:0]` 直连内存 17bit 读地址端口 `[15:0]`，最高位 `[16]` 接 0**；见 `docs/warp/pc_spec.md` §1/§3、`docs/memory/memory_spec.md` §2.2/§3.6（修订 J）。
- 2026-11-26：BRU 待确认项全部解决并落盘（同拍 4 核锁步=单一请求不做仲裁；`bru_en` 只控执行；弹栈用 `mask4` 恢复子集使能；CALL/RET 与 r15 独立；RET 下溢忽略 PC+2；BRU 组合输出、核心使能/PC 下周期锁存）——open_items B1–B7 标已定。
- 2026-11-26：确认 `run`/`step` 启动**交互式设置 PC**（hex/dec 自动识别、空=0、越界 0..65535 拒绝退出；demo 恒为 0）。
- 2026-11-26：用户 m02610「确认开始写代码」→ 实现更正：`src/bru.rs`（混合压栈 path 恒 1、路径2 弹栈用 mask4 恢复使能、RET 下溢忽略不跳）+ `src/main.rs`（交互式 PC、`parse_pc`）；`cargo test` 本地 **52/52 通过**（含新测试：ret 下溢、mask4 恢复、PC 解析）。
- 2026-11-26：汇编编译器交接已完成，`docs/compiler_handoff.md` 删除；README 顶部交接提示与目录树、PROJECT_STATUS §2 指针表同步移除（§5 历史记录保留）。
- 2026-11-26：按用户要求去除测试代码，`src/*.rs` 中全部 `#[cfg(test)]` 单元测试模块已删除（`cargo test` 现 0 测试）；保留 `cargo build` 编译与 CLI demo 手动验证；README/各组件 spec 状态行同步更新。
- 2026-11-27：内存字节使能按**常量接入**——核心 `be=01`、取指 `be=11`（`BE_CORE`/`BE_FETCH`）；`src/memory.rs` 增 `read32/write32`（小端数据路径）与 `read32be`（取指大端）；`src/system.rs` 数据/原子/取指均走 32bit 带 be 接口。`cargo build` 通过，demo 与 .hex 运行正常。
- 2026-11-27：修复 `StepOut.pc` 显示——此前每拍显示的是**更新后的下一拍 PC**（首拍显示 start+2），现改为显示**本拍实际取指/执行的 PC**（`pc_this` 在 PC 更新前捕获）。`src/system.rs` step()。
- 2026-11-27：`step` 单步新增 **`m` 指令**——以 `.hex` 镜像格式（`ADDR: w0 w1 …`，每行 8 半字）打印当前内存，不推进周期。`src/memory.rs` 新增 `Memory::dump_hex()`，`src/main.rs` `wait_next_step(&mem)` 支持 s/m/q。`cargo build` 通过并实测（STR 写入后 m 可见）。
- 2026-11-27：精简 README（113→69 行）：合并「介绍/快速上手/命令行」冗余描述，保留命令、CLI 行为、目录、组件状态、文档导航、项目约定、悬置项。
- 2026-11-27：新增 `docs/warp/wcu_spec.md`（Warp 控制单元）—— 输入 4×2bit 核心 status、纯组合、聚合=「全部核心进入结束状态（status≠00）」已确认；输出端口待细说。未写代码。
- 2026-11-27：新增 `docs/gpu/scheduler_spec.md`（GPU 全局调度器）—— block→4 个 warp 槽位、FIFO、输入=内存 block 列表+命令行 grid 参数、1 block=1 warp=4 核固定、上层关系，均已确认；block 列表格式/输出端口/槽位释放待细说。未写代码。
- 2026-11-27：warp 新增 4 个外部输入端口 `block_x/block_y/grid_x/grid_y`（**16bit**，4 核共享；原误称 32bit 已更正），MOV type 0011–0110 改从该端口取值（`docs/warp/warp_spec.md` §2、`docs/core/thread_core_spec.md`）；warp_id(type 0010) 暂写死待定。未写代码。
- 2026-11-27：新增 `docs/warp/wcu_spec.md`（Warp 控制单元）—— 输入 4×2bit 核心 status、纯组合、聚合=「全部核心进入结束状态（status≠00）」已确认；输出端口待用户细说。未写代码。
- 2026-11-27：`step` 改为**交互式单步**——每周期提示，输入 `s`（或空行）走下一周期，`q`/EOF 退出，停机自动结束；可选 `[周期数]` 为单步上限。`src/main.rs` `drive`/`wait_next_step`，`cargo build` 通过并实测。
- 2026-11-28：重写 `docs/open_items.md`—— A/B 全部已定、D2/D3 已实现，新增 D5（WCU 输出端口）、D6（调度器 block 列表/输出/槽位释放）、D7（warp 外部端口落码）、D8（warp_id 来源）、E4（汇编器交接）；建议确认顺序按阻塞关系重排。
- 2026-11-28：完善 MOV——type 0001=**warp_thread_id**（2D 编号 x 高8/y 低8，核 k→(k>>1,k&1)）、type 0010=**warp_id**（新增 warp 级输入端口，2D 编号同打包，4 核共享，默认 0）、0011–0110=block/grid 端口；均 16bit 写入 rd=f1。落盘 `docs/指令集表.md` MOV type 子表、`docs/warp/warp_spec.md` §2、`docs/core/thread_core_spec.md` §3.3/§4。未写代码。
- 2026-11-28：用户说「可以写代码了，把新增都实现」→ 已落码：`thread_core::warp_thread_id(k)`（2D 打包）、`GpuSystem` 新增 `warp_id/block_x/block_y/grid_x/grid_y` 字段 + `set_warp_inputs()` 写入 4 核 `ThreadContext`；MOV type 0001/0010/0011–0110 经 `ctx.by_mov_type` 生效。`cargo build` 通过；实测 core0..3 的 warp_thread_id = 0x0000/0x0001/0x0100/0x0101，warp_id/block_x 全核一致；demo 回归正常（9 周期停机）。
- 2026-11-28：README 改为面向用户的自述——删除「项目约定」「仍悬置的项目级定义」「口令」备注与开发向文档链接，仅保留介绍/快速上手/命令行/目录/组件状态/文档（指令集表与 docs 概览）。
- 2026-11-28：新建分支 `design/memory-decouple`——决定把**整个统一内存与 warp 的连接断开**（取指+访存），内存上移 GPU 全局级；新增 `docs/memory/global_mem_controller_spec.md`（全局内存控制器骨架：warp 级内存控制接口 ↔ 全局内存控制器，取指按原方式，调度器不管内存；端口/仲裁待细说）。未写代码。
- 2026-11-28：PUSH/POP 栈机制已定—— 核心新增栈请求输出端口（`stack_op`2bit[00无/01PUSH/10POP] + `stack_addr`17bit=r15 + `stack_wdata`16bit），接内存控制器；控制器内 16bit 计数器（初0、回绕），有效地址=r15+计数器；PUSH 下拍上升沿 counter+1，POP 本拍组合 counter-1、下拍上升沿更新。落盘 `docs/core/thread_core_spec.md` §3.4 与 `docs/memory/global_mem_controller_spec.md` §3.1。未写代码。
- 2026-11-30：新增 `docs/warp/warp_mem_if_spec.md`（warp 级内存控制接口）。已确认：仲裁在 warp 内完成后再统一发往全局内存控制器；**同拍同地址 STR 只选一个**（优先级 核0>1>2>3，即 (0,0)>(0,1)>(1,0)>(1,1)），其余静默丢弃无反馈；**LDR 同地址 4 核都读**。未写代码。
- 2026-11-30：全量 md 优化一轮—— 校验全部 `](docs/…)` 链接有效、无旧文件名残留引用（仅 §5 历史留档）；README 补充 WCU/warp内存接口/全局内存控制器/调度器状态行与顶层索引、修复 `warp_spec.md` 链接路径；open_items 修复 E4 归属（指向 `assembler/`）、C1 补栈机制、D7/D8 移出待办、建议顺序重排；更新日期刷新。
- 2026-11-30：BRU 收敛点（BRA func=1）确认—— **路径2 弹栈后若无栈块（弹的是最后一块）→ `bru_en` 置全使能 `4'b1111`**（所有核心恢复执行），不再受该块 `mask4` 限制；落盘 `docs/warp/bru_spec.md` §3.2.1/§3.7。未写代码。
- 2026-12-01：落码实现已定项 —— B8（`src/bru.rs` 弹空全使能）、C1 栈机制（**每核 16bit 栈计数器**，PUSH=r15+ctr 下拍+1、POP=r15+ctr-1 本拍组合-1 下拍提交）、D1 同拍同地址 STR 仲裁（核索引最小者写入、其余静默丢弃）。`cargo check` 通过；本会话环境缺 MSVC `link.exe`/SDK，改用 GNU 目标（MinGW）构建与运行验证。
- 2026-12-01：**按用户要求去掉内核 PUSH/POP 专用请求端口** —— 地址已在核心内算好，PUSH 直接发普通写、POP 直接发普通读（同一 `MemReq` 访存口，经 warp 内存接口）；`StackReq` 结构与 `CycleOut.stack` 已移除；每核 `stack_ctr` 保留。GNU 目标构建通过，demo 回归 + PUSH/POP LIFO 验证通过。
- 2026-11-30：全面审计 `src/` 对照各 spec 更新 `docs/open_items.md`—— 新增 B8（收敛点末块全使能待落码）、F 类整理项；同步修 coding_roadmap（内存/取指状态、补 WCU/scheduler/全局内存/warp 内存接口行）与 指令集表（移除过时 imem 桥接注记，改统一 Memory 描述）。F3（src 注释）/F4（Mermaid）待做。
- 2026-12-01：**WCU 升级为工作/待机状态机**，并给 PC 跳转地址加二选一 mux（`docs/warp/wcu_spec.md`、`docs/warp/pc_spec.md` §2）—— 复位=待机；待机+`task=1`→工作并 PC 跳 WCU 地址（`pc_mux_sel=1`）；所有核心 `status≠00`→待机；状态输出 `state`(0=工作/1=待机)；`task_addr` 来源待完善。未写代码。
- 2026-12-01（追加）：WCU 新增**地址读取端口 `task_addr`**（来自全局调度器的 kernel 地址，WCU 原样输出给 PC，16bit）与**四个坐标输入端口** `grid_x/grid_y/block_x/block_y`（各 16bit，来自 warp 级端口集合 = WCU 端口 ∪ warp 内存控制器端口，概念已确认）。落盘 `wcu_spec.md`/`warp_spec.md`；未写代码、未提交。
- 2026-12-01（追加）：WCU 新增**四个坐标输出端口** `wcu_block_x/wcu_block_y/wcu_grid_x/wcu_grid_y`（各 16bit，原样送出读入的坐标），作为 4 核 **MOV type 0011–0110** 的数据源；`wcu_spec.md` §2/§4/§5、`warp_spec.md`、`指令集表.md` MOV type 子表、`thread_core_spec.md` MOV 行/§5、`open_items.md` D5、`coding_roadmap.md`、`README.md` 已同步。
- 2026-12-02：**调度器输出定案**——4 个「分配任务包」端口固定对应 4 槽位，每端口 `task`(1)+`task_addr`(16)+`grid_x/grid_y/block_x/block_y`(各16)，**不含 warp_id**（各 warp 写死固定编号）；派发看槽位 WCU `state=待机`。未写代码。
- 2026-12-02（追加）：调度器新增 **3×32bit 读数据口 `rd_data0/1/2` + 3×16bit 读地址口 `rd_addr0/1/2`**（一一配对，单周期组合读，用途预留）。未写代码。
- 2026-12-02（追加）：**GPU 顶层端口定案**——`start`(输入 1bit)、`done`(输出 1bit，两根独立)、`cfg_addr`(输入 16bit = block 配置列表基地址，接入调度器新增的 `cfg_base_addr`)；新建 `docs/gpu/gpu_spec.md`。调度器新增 **16bit 地址输入 `cfg_base_addr`**。未写代码、未提交。
- 2026-12-02（追加）：**调度器 6 寄存器读配置项（§3.1）**——把 `addr/addr+2/addr+4` 送 3 读地址口、32bit 按「高16 在前、低16 在后」拆入 6 寄存器（代码起始/下个 kernel 列表/block_x/block_y/grid_x/grid_y）。**block 行列迭代（§3.2）**——`cnt_x`/`cnt_y` 初值 0、换行 `cnt_x > block_x`、完成 `cnt_y > block_y`、完成后看 `cfg1`（=0 置 `done=1`；≠0 读新配置列表继续）。**GPU 全流程（gpu_spec §3.1）**——idle 轮询 `start`、`start=1` 组合读配置→下沿存寄存器进工作；每周期查槽位待机→组合设端口→下沿锁存+更新计数器；**阶段 C = WCU 启动 + BRU 全使能（同一阶段）**——**WCU 启动（wcu_spec §3.4）** 本周期组合设 mux/PC 并置 `init=1`、下沿 PC 生效；**BRU 新增输入 `br_init`**（接 WCU `init`，`1` 时下周期 `bru_en` 全 1）。均未写代码、未提交。
- 2026-12-02（追加）：**warp 内存控制接口新增使能输入 `enable`**（`docs/warp/warp_mem_if_spec.md` §2.2，接 WCU 输出 `mem_en`）：`0` 关闭接口（不发起访存/取指/仲裁）、`1` 开启。**WCU 新增输出 `mem_en`**（§3.5）：收到全部核心停机→下周期置 0 关闭；收到新 block→下周期置 1 打开。未写代码、未提交。
- 2026-12-02（追加）：**内存端口数匹配**（global_mem_controller_spec §2）= **16 读写 + 7 读**（4 warp×「4 读写+1 读」＋调度器 3 读）；**warp 内只对「同拍同地址普通写」仲裁**（优先级高的读写端口有请求、其余丢弃），读不仲裁（warp_mem_if_spec §3.1）；**warp 间仲裁（global_mem_controller_spec §3.2）**——同地址普通写按 warp 优先级 0>1>2>3 只取一个 warp 写请求、同地址读按广播给相关 warp 对应端口。读写同拍共存与原子同地址仲裁待细说。未写代码、未提交。
- 2026-12-02（追加）：**GPU done 时机更正**（scheduler_spec §3.2 / gpu_spec §3.2）——调度器 `cnt_y > block_y`（全部 block 派发完）后**不能立即 done**，须**等所有 warp 槽位都执行完（进待机）**，再结合 `cfg1==0` 才置 `done=1`。未写代码、未提交。
- 2026-12-03：**G 系待办闭合**（G1 start 上升沿/done 寄存器、G2 block 0 基计数、G3 链尾哨兵=0、G4 先判后派、G5 WCU 坐标寄存器、G6 block=warp 线程匹配、G7 task 上升沿脉冲、G8 读/取指当前周期、G9+H2 task 复位 init 脉冲、G10 读返回端口路由、G11 调度器读同策略、G13 编译器铺满）；**原子 G12/C2 与对齐 C3/G2 本期不实现**；**SYNC 添加规格（D4/H7，`docs/warp/sync_spec.md`，逻辑行为不落电路）**。
- 2026-12-03（追加）：**GPU 顶层已实现**（`src/gpu.rs`：全局调度器 + 4 warp 槽位（4 核+BRU+PC+WCU）+ 全局内存仲裁 + SYNC 栅栏；`start` 上升沿 / `done` 寄存器；冒烟 6 周期跑通 PUSH/POP/DONE）。**新增 `docs/gpu/gpu_workflow.md`（工作流完整优化版）与详图** `docs/diagrams/architecture_gpu.mmd`。
- 2026-12-04：**内存真·多端口化**——`src/memory.rs` 增 `RwPort`/`RdPort` 与 `read_ports`/`write_ports`（16rw+7read，同址写按端口号低者优先、读同址广播）；`src/gpu.rs` 逐周期按端口驱动（取指 rd_0..3、数据 port_n=warp×4+core、调度器 rd_4..6），demo 行为不变。**架构/执行流图加配色**（`docs/diagrams/*.mmd`）。
- 2026-12-04：新增**交互式架构图** `docs/diagrams/architecture_gpu.html`（自包含 HTML，Archify 风格：缩放/平移/点击节点详情抽屉/8 步执行流高亮演示）；README 与本文件 §2 已登记。
- 2026-12-04：README 内嵌 **架构图静态预览** `docs/diagrams/architecture_gpu.png`（无头 Edge 渲染截屏），点击图片跳转交互式 HTML。
- 2026-12-03（追加）：**待落码待办闭环**——D4 SYNC、D5 WCU 坐标+init、D6 调度器链条、G1 start/done、G9+H2 任务复位均已实现（`src/gpu.rs`）；修复 SYNC 进入时 PC 前进；**CLI 新增 `gpu gpu` 子命令**逐周期打印调度器/每 warp(WCU·PC·BRU·每核)内部状态（`src/main.rs`）；README/open_items 同步。
- 2026-12-05：**修复 `run`/`step` 非交互环境卡死**——`prompt_kernel_base` 改为 TTY 才交互询问；非 TTY（管道/重定向/无控制台）读一行有则用之、否则默认 0，绝不阻塞；新增 `--cfg-base <HEX>`（或 `--cfg-base=<HEX>`）直接指定 kernel 表基址跳过询问；dist 重新打包（gpu-v0.1.0-windows-x64.exe/zip）；README 同步。- 2026-12-06：**接管整理**——`cargo check` 通过；PROJECT_STATUS §2 修正（全局内存控制器行更新为已实现落码、删除 §2 重复的 wcu_spec 行）；`tools/dump_xlsx.py` 删除（F5 收口，工作区未提交）；`coding_roadmap.md` 状态刷新至 2026-12-06（WCU/调度器/全局内存/warp 内存接口均已落码）。
- 2026-12-07：**block 字段 0 基化**——汇编器 `block_x/block_y` 改为 `grid/warp_thread − 1`（0 基最大坐标，G2），grid<warp_thread 时报错；调度器 cfg 顺序裁定以汇编器发射顺序为准（cfg2/3=grid、cfg4/5=block，派发边界=cfg4/5，`gpu.rs` 已修正）；旧 `.hex`（count 语义）off-by-one，需重新汇编；README/README.dist 的 block/grid cfg 标注纠正。
- 2026-12-07：**悬置项大清扫**——各 spec 悬置节按已定/已实现核对关闭（gpu/warp_mem_if/memory/global_mem_controller/thread_core/bru/pc/sync 全部清空，含 PC 停机保持、flags_valid 语义、16bit 半字寻址统一、SYNC 全局栅栏同拍释放、16rw+7read 仲裁口径等派生结论）；仅余 E1–E3 项目级（用户拍板）、F4 Mermaid、汇编器联调、BRU 溢出/原子=本期不实现；open_items D1/D2/H1/H5/H6 关闭。
- 2026-12-09：**F4 关闭**——用户裁定 Mermaid 架构图不再保留，删除 `docs/diagrams/*.mmd`（architecture_modules / architecture_bru_flow / architecture_gpu）；README / gpu_workflow / 本文件 / coding_roadmap / `src/system.rs` 注释引用已同步；交互式 `architecture_gpu.html` / `architecture_gpu.png` 保留。
- 2026-12-09：**docs 整理**——`gpu_spec.md` / `gpu_workflow.md` / `scheduler_spec.md` 移入 `docs/gpu/`，全仓交叉引用同步更新（README / 本文件 / coding_roadmap / open_items / display_spec / memory×2 / warp×2 / gpu 内部相对链接 / `src/gpu.rs`、`src/system.rs` 注释）；删除 `docs/superpowers/`（display 渐变任务已完成，plan/spec 归档文档移除，不再保留）；README 目录树移除已删除的 `tools/dump_xlsx.py`、修正 docs 子目录说明与重复标题。
- 2026-12-09：**新增硬性规则 6**（用户裁定）——测试/运行由用户亲自执行，agent 不自行测试（`cargo test` / `cargo run` / 模拟器各类运行）；agent 只交付改动与命令建议，由用户运行反馈结果。
- 2026-12-09：**新增硬性规则 7**（用户裁定）——大任务拆成多个小块分步执行，每完成一步就结束回复并汇报，等用户说「继续」再继续，避免上游连接断连。
- 2026-12-09：新增 `docs/ARCHITECTURE.md`（架构总览 + 新会话接手路线：总览图/核心概念/start→done 全流程/内存模型/源码↔规格映射/阅读顺序/硬性规则速览），README 与 PROJECT_STATUS 指针同步指向该入口。
- 2026-12-09：**PROJECT_STATUS 瘦身**——§5 变更记录（2026-11-24~12-09 全部条目）迁入本文；`open_items.md` 现仅 E 类 3 项（E1–E3）+ SYNC 配对契约悬置；PROJECT_STATUS §3 去掉已删除的 tools/dump_xlsx.py、§4 过时待办改为 E 类现状。
- 2026-12-09：**汇编器镜像布局改为地址 0 保留**（用户裁定：地址 0 留给其他设备的控制映射）——`assembler/` Rust 与 Python 双实现同步改为地址 0 填 0 占位、全局数据区/启动列表区/局部静态区/指令区整体从地址 1 起；`.hex` 从地址 0 输出占位 0；stdout 报告①新增「保留区（地址 0，其他设备控制映射）」首行；所有标签 / 启动列表基址 / `next` 链地址自然 +1；与之联动需以 `--cfg-base 1`（或 hex 中首个启动列表地址）启动模拟器。
- 2026-12-09：**显示屏控制端口 v2（spec 重写 + 实现落地，待用户实机验证）**——写 `0x8000–0xFFFF` 不再直接上屏；半字 `0x0000` 控制端口：bit0 REFRESH 上升沿→全屏刷新（内存→帧缓冲）、bit1 CLEAR 上升沿→帧缓冲黑屏（内存不动），两位置位先清后刷；上电黑屏；窗口仅初始化/REFRESH/CLEAR 三时机重绘。`display_spec.md` 全文重写；`src/display.rs`（`refresh_from_memory`/`clear_black`/`control_write` + 单测重写）、`src/gpu.rs`（`with_memory` 不再预同步；写提交点检测半字 0x0000，含 0xFFFF 高半字回绕）、`src/main.rs`（`pump_and_present` 仅 dirty 重绘）。注：汇编器侧已将地址 0 保留为其他设备控制映射（见上一条），与本控制端口地址一致。
- 2026-12-10：**kernel 表基址默认改为 1**——交互询问回车 / 非 TTY 无输入时默认 `0x0001`（不再是 `0x0000`）；显式输入 `0` 仍被接受（兼容旧镜像）；`--cfg-base` 必须显式给值；地址 0 保留给控制端口（屏幕等设备控制映射）。**注意：`0x0001` 仅对无 `.DATA` 镜像有效**——含数据的镜像启动列表不在 1（以汇编输出为准），依据 2026-12-10 裁决 (a)：布局不动，文档改为此表述。同步更新 src/main.rs 帮助文本/询问文案、README.md、packaging/README.md、render3d/README.md、docs/gpu/scheduler_spec.md。
- 2026-12-10：**`gpu run` 默认安静（--trace 恢复逐周期三表打印）**——此前 run 模式每周期调用 `print_gpu()` 全量打印整机三张表（~上百行/周期 + stdout 锁），往往是整体运行速度的最大瓶颈而非计算本身。现在 run 默认不再逐周期打印，结束时仅打印一行状态摘要（如 `[done] …` / `[达到最大周期 …]` / `[窗口已关闭] …`）；新增 `--trace` 开关恢复逐周期三表；step 模式行为不变（始终逐周期打印）。help/头注释/README.md/packaging/README.md 同步说明。注：窗口泵（`pump_and_present`）仍逐周期调用、仅未重绘时无额外开销；若仍嫌慢，后续可考虑降频轮询。
- 2026-12-10：**性能：release 构建优化 + 窗口泵降频**——`Cargo.toml` 新增 `[profile.release]`：`lto="fat"`、`codegen-units=1`、`opt-level=3`；`src/display.rs` 新增 `is_dirty()` 只读窥视；`src/main.rs` 中窗口消息泵由每周期改为每 256 周期一次（有脏帧时立即泵），未到点不调用 PeekMessageW；release 构建验证通过。用法见 README「极限性能」：`cargo run --release ...`（可再叠加 `RUSTFLAGS="-C target-cpu=native"`）。
- 2026-12-10：**README 命令行章节重写**——`gpu run`/`gpu step` 参数表、启动顺序与行为要点（Win32 窗口/关窗即退出/显存映射/控制端口）、step 交互命令、release 性能构建说明、常用示例；packaging/README.md 同步（示例用 `.\gpu.exe`）；README/packaging 中 `cargo run --bin gpu` 改为 `--release`。
- 2026-12-10：**run 结束行为：保留最后画面，终端回车退出**——此前模拟结束后窗口保持但需手动关窗；现在窗口保持显示最后帧，终端按回车即退出（关窗依然有效）。
- 2026-12-10：**cfg-base 裁决（a）：镜像布局不动**——编译器会话实测 spin.hex 启动列表在 0x008D、tetra.hex 在 0x000D（.DATA 从 0x0001 起布局），GPU 默认 `--cfg-base` 保持 1，但仅对无 .DATA 镜像有效；「启动一律 --cfg-base 1」说法作废：含 .DATA 的镜像必须显式 `--cfg-base`，地址以汇编器输出「启动列表区 起始列」为准。已同步：src/main.rs（help/询问文案/注释）、README.md、packaging/README.md、docs/gpu/scheduler_spec.md；render3d/ 下文件（DISPLAY_PORT.md 末句、README 的 0x000C 过期值）由 render3d 会话按本裁决更新。
- 2026-12-10：**cfg-base 裁决（b）：镜像布局第三改——启动列表区前移到镜像头**（用户裁定，取代上一条裁决（a））——所有 kernel 的 6 半字启动列表区依次排在地址 1 起（kernelK=`1+6K`），随后才是全局 `.DATA` 区，再为各 kernel 局部静态区→指令区；恒有 `--cfg-base 1`。Rust/Python 双实现同步（src/main.rs、assembler/py/assembler.py）；assembler/README.md、assembler/TODO.md 同步；`cargo check` ✅ / Python 双实现经验证（display_test/bresenham 启动列表 @[1..6]、.DATA @7；spin 启动列表 @1、code_start=0x009C、next=1；tetra code_start=0x001B、next=0；总字数不变）。**旧 `.hex` 全部失效，需重汇编**。注意：（a）条中「含 .DATA 的镜像启动列表不在 1，必须显式 --cfg-base」的表述随本条作废，更正方向相反——新布局下 cfg-base 恒为 1；但 README.md、packaging/README.md、render3d/README.md、render3d/DISPLAY_PORT.md、docs/gpu/scheduler_spec.md 中与（a）同步的措辞仍待对应会话按新布局更新。
- 2026-12-10：**cfg-base 裁决（b）文档收尾**——README.md、packaging/README.md、render3d/README.md、render3d/DISPLAY_PORT.md、docs/gpu/scheduler_spec.md（§1/§2.1/§4）、src/main.rs 中残留的（a）口径改为（b）（启动列表固定 0x0001，恒成立，不再区分有无 .DATA）；`cargo check` ✅。历史条目（裁决（a）、scheduler_spec 2026-12-02 紧贴 kernel 记载）保留作历史。
- 2026-12-11：**修复显示屏 REFRESH 拷图未转置**——显存地址是列优先 `addr=0x8000|(x<<7)|y`，而帧缓冲是行主序、位图按线性顺序铺；`Framebuffer::refresh_from_memory` 原先按内存线性顺序直拷，横线（x 变 y 定，地址步长 128）会在屏上摊成跨行斜虚线（表现为线「断断续续」）。改为逐点按 `x=(off>>7)&0xFF, y=off&0x7F` 转置到 `px[y*FB_W+x]`；`src/display.rs` 单测同步更新；`docs/display_spec.md` §4 bit0 文案补「按 §2 映射逐点转置」；`cargo check` ✅。
- 2026-12-11：**bresenham 示例补画终点像素**——循环是「先画本点、再步进、后判终点」，步进到终点立刻 DONEF 会漏画终点那一拍（四角缺 1 像素、折角开口）。在终点判定前再落一次当前点，折角补齐；非终点拍重复写同色无害。`assembler/examples/bresenham.asm` 同步注释。
- 2026-12-11：**新增硬性规则 8**（用户裁定）——排查问题时把怀疑的每个地方整理成问题问用户，用户确认后再动手；不凭猜测直接改。同步更新 docs/ARCHITECTURE.md §10 硬性规则速览。
- 2026-12-11：**新增硬性规则 9**（用户裁定）——调用压缩类工具（compress / decompress / search_context / acp_status）前先按工具 schema 核对参数（先 acp_status 确认有效区间 / block ID），连续失败 2 次即停下向用户核对，禁止盲目重试陷入死循环。同步更新 docs/ARCHITECTURE.md §10 硬性规则速览。
- 2026-12-15：gpu run 新增 --max-cycles N（0 = 无限）；[最大周期] 位置参数缺省改为**不限**（直到 done / 关窗退出），旧的缺省 1000000 不再默认限制；位置参数与 --max-cycles 同给则报错。README.md / packaging/README.md 同步。cargo check ✅。
- 2026-12-16：render3d 文档重写——README.md 改为现役渲染管线架构说明（spin/cube/Tri Gouraud 的投影/光栅化/画家算法/验证方法）；MODEL_FORMAT.md、RASTERIZER.md 加“已被取代、仅存档”横幅。
- 2026-12-18：**v0.1.1 发布**——自 v0.1.0 以来：`gpu run` 新增 `--max-cycles N`（0 = 无限）且缺省改为不限周期；显示屏 REFRESH 拷图按显存列优先映射转置行主序；bresenham 终点补画；render3d 新增 cube16 内核（16 立方体 4×4 网格旋转）、tri Gouraud 双阶段插值 + tri.asm BC 边寄存器 bug 修复、spin 逐行直接算去累加；render3d README 重写为现役渲染管线架构文档；新增硬性规则 8/9；dist 重新打包（gpu-v0.1.1-windows-x64.zip）。
- 2026-12-18：**硬性规则优化（用户批准）**——`PROJECT_STATUS.md` §1 重写：布置开发任务即授权写代码（仅架构/接口/语义级变更先确认）；agent 可自行 `cargo check/build/test` 等常规验证（模拟器整机运行仍需用户同意）；大任务经确认的计划内可连续推进；新增规则 10（改代码后同步受影响规格与 CHANGELOG）、11（阶段收尾更新 PROJECT_STATUS）；`ARCHITECTURE.md` §10、`coding_roadmap.md` 同步。
- 2026-12-23：**收尾清理**——删除一次性调试示例 `examples/fb_ascii.rs` / `spin_check.rs` / `spin_trace.rs`（渲染内核验证已由 `assembler/verify_*.py` + Python 参考模型接管）；`tools/sim3d.py` 移至 `assembler/sim3d.py`，`assembler/verify_full.py` / `verify_cubes.py` / `edge_check.py` 的模块加载路径同步；`render3d/kernels/tri.asm` 过时的 `fb_ascii` 校验注释改指 `gpu run` 路线；`assembler/README.md` 目录树补 `sim3d.py`；`cargo check` ✅。
- 2026-12-24：**E1–E3 项目级悬置闭环（用户拍板）**——E1 对外接口形态 = Rust 库 API（`gpu_core` crate 公开 API）+ `gpu` CLI 官方前端（不承诺 C ABI/FFI）；E2 运行方式 = Windows CLI + Win32 窗口（`gpu run` 开窗、`gpu step` 终端单步、dist 的 Windows x64 预编译 exe）；E3 验收标准 = 现有实测口径（`cargo check/build` 通过 + 汇编器 `.hex` → `gpu run` 跑到 `[done]` + render3d `verify_full.py`/`verify_cubes.py` 逐像素差异=0 + dist 重新打包一致）。`open_items.md` E 类、`ARCHITECTURE.md` / `PROJECT_STATUS.md` / `coding_roadmap.md` 及各 spec 项目级条目同步。
- 2026-12-24：**SYNC 配对契约闭环（用户拍板，方案 A 顺序配对）**——`docs/warp/sync_spec.md` 新增 §5：不校验 SYNC 地址/不加标签；同 kernel 内所有 warp 按相同程序序经过同一串 SYNC、SYNC 只能在全 warp 会聚点；违约（死锁/错配放行）= 未定义行为、模拟器不检测；kernel 间由调度器串行化无需配对（R1–R4）。`gpu_workflow.md` §6、`open_items.md` D9、ARCHITECTURE/PROJECT_STATUS 同步；汇编器「SYNC 出现在发散分支内」静态检查登记为后续独立任务（`assembler/TODO.md` §B）。
- 2026-12-24：**汇编器新增 SYNC 发散分支静态检查（Rust + Python 双实现）**——`sync_lint`（`assembler/src/main.rs` / `assembler/py/assembler.py`）：污染源为 `MOV type 0010/0011/0100`（warp_id / block_x / block_y），经算术/逻辑/SEL/SUB/CMP（更新整数标志）/HSUB（更新浮点标志）传播；`BRAF` 条件标志受污染即判定该分支可能发散，任何控制依赖它的块内的 `SYNC` 输出 stderr 警告（不报错、照常编码；定位到具体行号）。RUST 版 `cargo clippy` 无警告、`cargo test` 49 例全绿（含 5 个 lint 专项）；Rust/Python 对 7 个示例内核输出字节一致、均无 SYNC 警告；负例 `work/lint_test/{divergent,uniform,rejoined,loop}.asm` 验证告警/不告警路径。`assembler/README.md` §2.7/§8、`assembler/TODO.md` §B 同步。
- 2026-12-24：**仓库瘦身与健壮性增强（用户裁定）**——删除 `docs/PROJECT_STATUS.md` / `docs/coding_roadmap.md` / `docs/open_items.md`（内容已分别并入 `ARCHITECTURE.md` 与本文件）、`render3d/MODEL_FORMAT.md` / `render3d/RASTERIZER.md`（已过时的渲染设计档，用户裁定删除）；全仓引用同步；根目录新增 `LICENSE`（MIT，Copyright (c) 2026 Lumic）、`.gitattributes`（统一 LF、`.bat` 保留 CRLF、二进制/.hex 免转换）、`.editorconfig`；`Cargo.toml` 填入 `license = "MIT"`；硬性规则唯一出处改为 `ARCHITECTURE.md` §10。
- 2026-12-24：**仓库工程化升级**——根 Cargo.toml 建 `[workspace]`（`members = ["assembler"]`，`assembler/Cargo.lock` 并入根锁文件）；`.cargo/config.toml` 的 GNU 链接器由本机绝对路径改为 PATH 中的 `gcc`（可移植，CI 同用）；新增 GitHub Actions CI（`.github/workflows/ci.yml`：checkout → MSYS2 MINGW64（mingw-w64 gcc/rust/rustup）→ `cargo check --workspace --locked`、`cargo test --workspace --locked`、`cargo clippy --workspace`、`cargo build --release --workspace --locked`）；新增 `packaging/build_release.ps1`（Release 构建 + 版本从 Cargo.toml 读取 + 产出 `dist/gpu-v<ver>-windows-x64[.zip]` 含 gpu.exe/README.md/LICENSE 并打印 SHA256，已实测 0.0.0-test 包）；`assembler/examples/compile.bat` 适配 workspace 根目录 target；`src/lib.rs` 补 `too_many_arguments` allow（既有接口不动）；CI 中 clippy 只告警不卡死（现有 24 条既有告警待单独清理）。
- 2026-12-24：**clippy 清零并纳入 CI 强制项**——修复 `gpu_core` 26 条 clippy 告警（bru/system/gpu 循环改迭代器、FPU HMAX/HMIN NaN 分支合并、`matches!` 宏、Default impl for Wcu/Scheduler、unused parens/format!/repeat_n 等），本地 `cargo clippy --workspace` 零告警；CI 改为 `cargo clippy --workspace -- -D warnings`。`cargo test --workspace --locked` 全绿（assembler 49 / gpu_core 12）；`gpu.exe run render3d/tetra.hex` 冒烟通过。CI 首轮（Windows/GNU，含 check/test/clippy/build）已成功运行（run #1，sha ecf8300）。
- 2026-12-24：**CI 修复**——Clippy 步骤从 MSYS2（mingw-w64-rust，clippy 版本与本地不一致导致 `-D warnings` 误报）切换为 rustup 官方 stable + rust-mingw 组件；`.cargo/config.toml` 链接器改为 PATH 中的 `x86_64-w64-mingw32-gcc`（rustup rust-mingw 与 MSYS2 mingw64 均提供，去掉本机绝对路径依赖）；本地 `cargo build/test --workspace --locked` 全绿。
- 2026-12-24：**CI 修复**——Clippy 步骤从 MSYS2（mingw-w64-rust，clippy 版本与本地不一致导致 `-D warnings` 误报）切换为 rustup 官方 stable + rust-mingw 组件；`.cargo/config.toml` 链接器改为 PATH 中的 `x86_64-w64-mingw32-gcc`（rustup rust-mingw 与 MSYS2 mingw64 均提供，去掉本机绝对路径依赖）；并按 stable clippy(rustc 1.100.1) 修复 8 处新 lint（bru/gpu/system/memory/main 迭代器化改写）后 `-D warnings` 全绿；本地 `cargo build/test --workspace --locked`、`gpu.exe run` 冒烟（tri_flat.hex 71825 周期 done，与改动前一致）验证通过。
- 2026-12-24：**v0.1.2 发布**——版本号 0.1.1 → 0.1.2（Cargo.toml / Cargo.lock）；`packaging/build_release.ps1` 打包产出 `dist/gpu-v0.1.2-windows-x64.zip`（gpu.exe + README.md + LICENSE，SHA256 016941DFEC527E70EDAFA47B82B06AEDC07091D8DD2D5A5C1FC80ECA02CBD22E）；README / packaging/README 版本引用同步 0.1.2。自 v0.1.1 以来无模拟器行为变更（工程化/文档/汇编器静态检查为主，详见发布说明 `work/release_notes_v0.1.2.md`）。
- 2026-12-27：**pygen v0.5——背面剔除 + 屏幕裁剪**（针对渲染管线已知限制）。
  - 背面剔除（`solid.painter_loop(k, frame, cull=False)`，默认关）：逐面用屏幕有符号面积判朝向，背面跳过填充与其 SYNC；凸体上剔除背面不改变可见画面（全 0 差异）且显著减少填充指令。
  - 屏幕裁剪（`raster.flat_triangle` / `gouraud_triangle`）：行钳到 [0,127]、span 与 [0,255] 相交才填充并钳 x；越界三角形不再环绕写坏地址。
  - 修复 builder 嵌套 `if_`（无 else）未闭合的既有 bug（根因：`_IfCtx.__exit__` 只置 then_done 不弹栈，嵌套时外层 `frames[-1] is f` 不成立而跳过闭合；修法：`__exit__` 先 `_touch()` 关闭体内已完成的无 else if 帧，三个 context manager 统一，向后兼容）。
  - 新增 `test_cull.py`（culled==手写 0 差异 + 指令数下降）、`test_clip.py`（越界 X/Y 三角形帧缓冲为空、屏内三角形正常绘制）；全部 4 个示例对拍仍 0 差异。
- 2026-12-27：**pygen v0.6——生成代码优化 pass**（`assembler/pygen/optimize.py`，在 `seal()` 后、regalloc 前对扁平 IR 做语义保持变换）。
  - 自指 MOV 消除：`MOV d d` 直接丢弃。
  - 复制传播（copy propagation）：`MOV d s` 且 `d`/`s` 均为单写 vreg —— 把 `d` 的所有使用点替换为 `s` 并删除该 MOV；`s` 单写保证其值全程稳定，跨分支/循环替换安全。
  - 死代码消除：目标全死且无副作用的纯指令丢弃；绝不丢弃 LABEL/STR/LDR/BRA/BRAF/SYNC/DONE/HLT/NOP 与 **SUB**（SUB 是 ZF/NF 标志唯一来源，BRAF/SEL 依赖它）。
  - emit 层兜底：`MOV` 两操作数分配到同一物理寄存器（`MOV rN rN`）时省略发射（区间不重叠 ⇒ 语义零影响）。
  - 效果：`spin_gen` 1216 → 1145 条指令、MOV 117 → 46 条、自指 MOV 71 → 0；`tri_gouraud` 464 → 427、`tetra` 589 → 557、`tri_flat` 173 → 169。全部 golden 对拍帧缓冲仍逐半字 0 差异。
  - 新增 `tests/test_optimize.py`（自指 MOV、复制传播、死代码、swap 不得误消除、幂等）；受影响的既有单元测试改为显式消费结果以保持指令不被消除。共 56 测试全绿。
- 2026-12-28：**pygen v0.7——寄存器溢出**（活跃 > 16 时，按 Poletto-Sarkar 启发式溢出活跃区间最久者到 per-lane SPILL 区）。
  - regalloc.allocate: allow_spill=True 时标记溢出 vreg（不分配物理寄存器），返回 `(regmap, spill_info)`；受保护辅助 vreg（溢出物化引入）绝不再被溢出。新增 slot_offset 参数跨轮全局分配槽位。
  - spill.py（新）：溢出 vreg → def 后 STR + 每个使用点前 LDR 取回；lane 基址按全局线程 ID × 固定槽位步长计算（SPILL_SLOTS=32，帧缓冲之外）；lane 基址链构建一次后跨轮复用（幂等）；本轮新增辅助 vreg 全部登记进 _protected_vregs，防止后续轮次再溢出导致循环发散。
  - builder.emit: 溢出循环，slot_offset 跨轮递增避免槽位冲突，64 轮未收敛时抛 BuildError；Kernel 新增 _protected_vregs/_spill_lane_base 状态字段。
  - 新增 tests/test_spill.py（17 常量链式求和内核峰值 17 触发溢出，TBL[0]==136；生成 asm 含 SPILL .space + STR/LDR；峰值 ≤16 的内核不产生 SPILL）。
  - 版本 v0.7.0，头部更新为 v0.7；spin_gen.asm 仅更新头部（kernel 体不变，15/16 不溢出）。共 59 测试全绿。
- 2026-12-28：**pygen 工程化重组**——pygen 从一个自带前端的单包拆分为两层：`assembler/pygen/` 只留核心生成器（builder/emit/ir/regalloc/spill/optimize/errors/__init__），`render3d/` 接管渲染管线前端（components/示例/测试/sim3d/verify/内核），`assembler/compiler/` 收纳底层 .asm→.hex 汇编器（Rust + Python + 示例）。
  - components/examples/tests/sim3d/edge_check/verify_*/内核引用同步迁移；抽取 render3d/_verify_lib.py 共享 verify 链逻辑（verify_full/verify_cubes/edge_check 行为不变，硬编码 assembler/sim3d.py 绝对路径消除）；_verify_lib 不引入新依赖。
  - 验证：59 个 render3d/tests 全绿（golden 对拍 0 差异）、spin_gen 重新生成仅头部差异、cargo test 49 项全过、Python 汇编器冒烟通过。
- 2026-12-28：**render3d 透视投影部件 `proj.persp`**——通用渲染管线的几何能力增强。
  - `proj.persp(k, x, y, z, d, ox=128, oy=64)`：透视投影 `sx = ox + f2i(x·d/z)`、`sy = oy − f2i(y·d/z)`；用 `hrecip` 求 1/z、`hfma` 做 x·d、`f2i`（RNE）取整，与手写投影公式逐项对应。
  - 新增 `render3d/py/tests/test_proj_persp.py`（类型校验 + HRECIP/HFMA/HCVT 指令生成 + 数值正确性：z=1→sx=192、z=2→sx=160 收缩一半）；44 个非 tempfile 测试全绿。
  - pygen README 同步 `proj.persp` 条目。
- 2026-12-28：**render3d 纹理映射部件 `raster.textured_triangle`**——Doom 式渲染管线的核心能力。
  - `raster.textured_triangle(k, v0, v1, v2, uvs, texture, tex_w, tex_h, prefix="")`：在 Gouraud 光栅化骨架上，把「插值颜色」换成「插值 (u,v) → 采样 RGB565 纹理」；u/v 沿边/行内双线性插值，钳到 [0,tex_w-1]/[0,tex_h-1]，`vi*tex_w+ui` 采样。
  - 新增 `render3d/py/tests/test_textured_triangle.py`（1×1 单色全填充 + 2×2 棋盘格四色全采样）；新增示例 `render3d/examples/tex_tri_gen.py`（2×2 棋盘格三角形，9338 像素、4 色）。
  - 46 个非 tempfile 测试全绿；端到端生成→汇编→sim3d 跑通。
- 2026-12-28：**render3d Z 缓冲部件（4bit 深度）**——解决相交多边形画家算法画错。
  - 新增 `zbuffer` 组件：`alloc`（8192 半字 .space，256×128 像素 × 4bit 打包）、`clear`（全 0 = 最远）、`write`（单像素深度测试：新深度 > 已存深度才写颜色并更新 Z；同半字 4 槽位互不破坏）。
  - `raster.flat_triangle` 新增可选 `depth` 参数：给出时逐像素走 Z 缓冲（`depth=None` 保持直写行为，golden 不受影响）。
  - 新增 `test_zbuffer.py`（5 测试：写语义/打包、范围校验、远先近后/近先远后/同深度）；新增示例 `zbuf_gen.py`（近红先画、远绿后画 → 绿被拒绝，9338 像素全红）。
  - 51 个非 tempfile 测试全绿。已知无害告警：zbuf 示例触发 spill 重载落在 r15（汇编器提示栈基址覆盖），内核无 PUSH/POP 不受影响；不能保留 r15（spin 黄金内核需全部 16 个物理寄存器）。
- 2026-12-28：**纹理三角形接入 Z 缓冲**——`textured_triangle` 新增 `depth` 参数（int 0..15 或 U16 vreg 常量），逐像素经 `zbuffer.write` 深度测试；`depth=None` 保持直写。
  - 新增 `test_zbuffer_integration.py`（3 测试：纹理近先远后被拒、纹理 depth=None 直写回归、Gouraud 显式拒绝 depth）。
  - Gouraud 暂不支持 depth：像素循环峰值活跃 12 寄存器 + Z 测试临时量超 16 个物理寄存器，pygen spill 对循环携带值不收敛（已知局限，已回退该参数，不留崩溃 API）。
  - 54 个非 tempfile 测试全绿。
- 2026-12-29：**移除 render3d/examples 示例程序**——只保留核心管线（components/sim3d/tests/verify + asm 参考内核）。
  - 删除 6 个示例（spin_gen/tetra_gen/tri_flat_gen/tri_gouraud_gen/tex_tri_gen/zbuf_gen）。
  - 5 个依赖示例的测试（test_compile/test_golden/test_gouraud/test_spin/test_tetra）构建函数内联进测试文件，golden 对拍覆盖不变。
  - assembler/pygen/README.md 快速上手与版本对照表同步（命令改为直接跑测试；示例段改为 API 用法说明）。
  - 73 个测试错误数不变（7 个既有 tempfile 沙箱问题），54 个非 tempfile 全绿。
- 2026-12-29：**测试全部转绿**——修复 7 个因沙箱禁止写系统临时目录（tempfile.TemporaryDirectory → PermissionError）而失败的测试。
  - 新增 `render3d/py/_workdir.py`（仓库内 `work/unit/<tag>` 上下文管理器，替代 `tempfile.TemporaryDirectory`）。
  - test_compile/test_golden/test_gouraud/test_lut_frame/test_spill/test_spin/test_tetra 改用 `workdir`。
  - 73 个测试全部通过（0 错误 0 失败）。
- 2026-12-29：**verify_cubes 假差异修复 + 首个端到端透视投影内核 cube_persp**。
  - verify_cubes 根因：内核在渲染前执行 `FRAME++`，实际渲染帧 = frame0+1，而参考模型按 frame0 投影 → 差 1 步旋转的 1056 像素假差异；`render_ref(frame0)` 改为 `(frame0+1)&0xFFFF` 后 0 差异（cube.hex 重汇编逐字节一致，非过期问题）。
  - 新增 `render3d/asm/kernels/cube_persp.asm`：以 cube.asm 为基，投影宏换 `proj.persp` 契约透视除法（`HRECIP(Z)` + `HFMA(X,d,0)·invZ`，d=128），`OFFTAB` 每 cube 3 半字 `(tx,ty,tz)`、4 排纵深 tz=288/224/160/96 远→近排序（近排屏幕更大、更靠下）。
  - 新增 `render3d/py/verify/verify_cube_persp.py`（fp16 参考模型；每次运行现场汇编并从汇编器标签表解析 FRAME 地址，无硬编码地址/过期 .hex 问题）与 `render3d/py/tests/test_cube_persp.py`（frame0=0/7 逐像素 0 差异）。
  - 10 个角度帧全部 0 差异；测试套件 75 个全绿。
- 2026-12-29：**收尾清理（待解决清单 E 项）**——删除孤儿 `render3d/asm/generated/spin_gen.asm`（生成器示例已删、无引用；`generated/` 目录随之移除）；删除过期打包产物 `dist/pipeline_studio{,.zip}`（引用已删除的旧内核路径，源 `tools/pipeline_studio/` 不存在、无法再生）；r15 栈基址警告已在 `assembler/README.md` 有正式条目（LDR→r15 告警不报错，PUSH/POP 前勿用 r15 读内存）。
- 2026-12-29：**渲染管线阶段可选性**——新增 `render3d/py/components/pipeline.py`：`pipeline.frame(k, tid, *, clear/rearm/tick/project/sort/cull/raster/refresh)` 编译期阶段开关，缺省等于完整管线（与显式组装逐字节一致）；从 `solid.painter_loop` 提取 `solid.paint_faces`（行为不变重构）。新增 `test_pipeline.py`（缺省一致性 / 各开关行为 / 依赖校验 / 指令数单调，12 例）。测试 87 个全绿。
- 2026-12-29：**渲染管线包 + 真机等价性验证**——
  - `gpu run` 新增 `--dump-fb <文件|->`：无头模式（不开窗），运行到 done / 首次 REFRESH / max-cycles，把帧缓冲按显存地址序写成 .hex 镜像（状态行走 stderr，stdout 留给 `-`）。
  - 修复 sim3d 与参考模型 `fma` 助手的 HFMA 双次舍入（`f16(f16(a*b)+c)` → `f16(f32(a)*f32(b)+f32(c))`），与 Rust `fpu.rs` 的 f32 中间量单次舍入逐位对齐（规范 `docs/core/fpu_spec.md` §3.2）；此前差异会让 25 个像素色道偏 ±1 LSB。
  - 新增 `render3d/py/verify/verify_hw.py`（sim3d ↔ Rust 真机逐半字对拍，4 向量：default / cull=True / raster=False / refresh=False，全 0 差异）与 `render3d/py/tests/test_hw_equivalence.py`（Rust 缺失则 skip）。
  - 新增 `render3d/py/package/build_package.py`：组装 → 强制对拍 → 打包 `dist/pipeline/<name>/{<name>.hex, manifest.json, SHA256SUMS}`（manifest 钉死 ISA/镜像布局/显示协议契约 + 实测金标 nonzero_pixels/instructions）。
  - 新增 `render3d/py/tests/test_package.py`（5 例：产物齐全 / manifest 字段 / SHA256 校验 / 真机可加载）。
  - 新增 `docs/packaging.md`（包格式与真机加载约定）；render3d/README 增补「真机等价性验证与管线包」。测试 94 个全绿。
- 2026-12-29：**根 README 重构**——217 行精简为面向用户的自述（特性/快速上手/命令行/渲染管线/目录/文档）；移除 `--trace` 三表逐列含义到新文档 `docs/cli_output.md`（README 内链接指向它），避免 README 过度技术化。
- 2026-12-29：**动态几何渲染内核变体（路径 A）**——
  - 新增 `render3d/py/components/dynamic_geo.py`：几何从命令区（0x1000 起，CPU 每帧写入）读取，
    命令区布局 CMD_HDR（magic=0x444F/version/n/n，16 半字）→ CMD_VTX（4 半字/顶点，CPU 已投影
    屏幕空间）→ CMD_FACE（4 半字/面 i0/i1/i2/flags）。内核 `load_geometry` 读命令头 → 拷贝顶点
    → VSCR → 转写面表 → FACETAB → painter_sort(face_count=m) → paint_faces(all_vertex_color=True)。
  - solid.py 参数化：`painter_sort`/`paint_faces` 加 `face_count`（vreg/int，动态面数）与
    `all_vertex_color`（顶点色/平绿）开关，向后兼容（缺省不变）。
  - 新增 `render3d/py/verify/verify_dyngeo.py`（Python fp16 参考模型：命令区几何 → 画家算法 +
    顶点色 Gouraud）与 `render3d/py/tests/test_dynamic_geo.py`（4 验收 + 3 打包，7 例）。
  - `build_package.py` 新增 `--dynamic`：烤入八棱锥当帧几何（9 顶点/14 面），manifest 追加
    n_verts/n_faces 金标；对拍 sim3d/Rust/参考模型三方 0 差异。
  - 验收：① .hex 汇编成功（cfg_base=0x0001，CMD_HDR@0x1000、CMD_VTX@0x1010、CMD_FACE@0x1010+4n）；
    ② gpu run --dump-fb 帧缓冲非空（3916 像素）；③ sim3d/Rust/参考模型三方 0 差异，manifest 记录
    nonzero=3916/instr=332288/n=9/m=14；④ 同几何 3 次运行一致 + 不同姿态（frame 0/1/2）逐帧 0 差异。
  - 测试 101 个全绿。
- 2026-12-30：**动态几何纹理采样（高优先级）**——
  - 命令区 v2：每个顶点多 2 半字 u,v（fp16 纹理坐标），每个面多 1 半字 tex_id（纹理页索引，0 = 无纹理
    走顶点色）；CMD_HDR.version 升到 2 以区分。pack_cmd_payload/write_cmd_region 对应加宽；
    VSCR 布局扩展为 6 半字/顶点（sx,sy,z,color,u,v）。
  - solid.py 新增 draw_face_tex（纹理分支）：tex_id != 0 走沿边 UV 插值 + 行内插值 + 逐像素采样
    TEX_<tex_id>（64×64，TEX_1..TEX_N 连续声明，内核按 tex_id 算基址）；纹理表未声明时整个纹理
    分支不发射（旧测试不受影响）。
  - 采样 clamp [0,63]、tex_base = TEX_1 + (tex_id-1)*4096；tex_id > 声明数与 vertex-color 回退。
  - 新增 brick-wall 验收向量（TEX_1 + 4 顶点 2 三角形矩形）+ 参考模型 _fill_tex；verify_dyngeo
    扩 v2 格式（verts 6 元组 / faces 5 元组）；test_dynamic_geo 新增 4 条纹理测试。
  - build_package.py --dynamic 支持 textures/tex_geo 参数（manifest expected 追加 n_verts/n_faces）。
  - 测试 105 个全绿（101 + 4 纹理验收）。
- 2026-12-31：**gpu_core 批量步进 API（性能路径）**——新增 `Gpu::step_until(max_cycles: u64) -> GpuOut`：内部由 `step()` 拆分出 `tick()`（不逐拍构造 GpuOut），批量推进到 **done / 帧缓冲首次 REFRESH（dirty）/ 上限** 三者最先发生；`0` = 不限（与 `--max-cycles 0` 一致）；调用前需 `display.take_dirty()`（与 `--dump-fb` 一致）；首拍自动置 start 上升沿（未启动生效，已启动/已完成无副作用）。CLI `run` 默认安静模式改走批量（无头直通；窗口模式 256 拍一批以保持消息泵节奏），`--trace` / `step` 交互仍逐拍。验证：`cargo test --workspace --release` 全绿（gpu_core 16 例，含 5 个 step_until 专项；assembler 49 例）；`spin.hex`/`cube.hex` 的 `--dump-fb` 输出与改动前逐字节一致。**实测说明**：墙钟提升很小（6.29M 周期 1.44s→1.45s、cube 首帧 315ms→309ms），瓶颈在每拍仿真本身（约 230ns/拍）而非外部循环/GpuOut 装配；如需数量级提速需后续做 tick 热点剖析（候选：cfg 已载入后跳过 load_cfg、端口数组复用、CycleOut 拷贝消除）。
- 2026-12-31：**动态几何命令区容量预留 + manifest cmd_region 金标 + 40 面 SCR SZ 移位修复**——`dynamic_geo.emit_tables` 由「按烘焙 n/m 紧凑排布」改为**按容量预留**：CMD_HDR @0x1000（16 半字）、CMD_VTX 固定 6*MAX_VERTS(64)=384 半字 @0x1010（烘焙数据放前 6n、其后 0 填充）、CMD_FACE 固定 5*MAX_FACES(40)=200 半字 @0x1190（前 5m + 0 填充）、VSCR 固定起于 0x1258（新常量 CMD_FACE_OFF/CMD_END_OFF/VSCR_ADDR_OFF）。内核 `load_geometry` 改用 `k.address("CMD_FACE")`读面表（不再依赖紧凑偏移 6*n）；`write_cmd_region` 固定写 CMD_FACE_OFF；运行时写满容量0x1000..0x1257 不再覆盖 VSCR/FACETAB/FACE_TEX/SCR/FRAME。`verify_dyngeo.build_and_assemble` 新增`return_symbols=True` 与 `parse_asm_symbols()`；`build_package.py --dynamic` 的 manifest `expected` 追加`cmd_region` 地址金标：CMD_HDR 0x1000 / CMD_VTX 0x1010 / CMD_FACE 0x1190 / VSCR 0x1258 / FACETAB 0x13D8 / FACE_TEX 0x1450 / SCR 0x1478 / FRAME 0x1678 / TEX_1 0x1679（纹理像素表在 FRAME 之后，固件上传纹理应按 `expected.cmd_region.TEX_1` 寻址，勿硬编码 0x1453——后者在旧紧凑布局下才成立）。另有 `solid.painter_sort` SZ 移至 SCR[SZ_BASE=112..]（原 SCR[0..39] 与 SRC[16..55] 在 40 面时重叠、帧缓冲全黑）。验证：Python 108 例全绿；40 面满容量包（14 有效面 + 26 填充面）sim3d↔Rust↔Python 三方 0 差异（非零像素 3916），叠加砖墙纹理（TEX_1）三方 0 差异（非零像素 12384）。文档同步：`docs/packaging.md` §5.1、`render3d/README.md` §2。
- 2027-01-02：**动态几何 UV 取模平铺 + color-key 透明（面级 flags 位 opt-in）+ pkg_dyn_tex5**——
  - ① 采样器取模：draw_face_tex 的 ui/vi 由钳位改为 f2i(hmax(u,0)) & 63，u/v 允许 >63 自动回绕
    （墙面/flat 按世界坐标传即平铺；u/v∈[0,63] 与钳位逐像素等价，旧 goldens 不变）。
  - ② color-key：命令区面 flags bit2 = color-key（精灵透出后面已画内容），key 固定 0x0000；
    FACE_ATTR 表新增（0x0007，容量预留，CMD_HDR 仍落 0x1000）；load_geometry 转存 flags；
    paint_faces 按 bit2 分流到 color_key=True/False 两变体，wall（flags=0）热循环零额外开销。
  - verify_dyngeo _fill_tex 同步改取模 + color-key 跳色（参考模型与内核同构）。
  - build_package cmd_region 追加 FACE_ATTR；测试 +3（wrap 平铺 / color-key 墙+精灵四方 /
    color-key 关闭对照），111/111 全绿。
  - 产物：pkg_dyn_tex4（金标 nonzero=12384，instr=360781；tex4 .hex 已落 dist）与新包
    pkg_dyn_tex5（tex5 同金标，TEX_1..5 @ 0x1679..0x5679，镜像止 0x76C6 < 0x8000）。
