# PROJECT_STATUS —— GPU 模拟器（会话交接框架）

> **本文件只提供稳定的"框架 + 指针"。**
> 一切**具体设计**始终以对应文档为准（实时更新），本文件**不写死任何设计结论**，以免过期误导。
> 接手步骤：① 读本文件 ② 按 §2 各文档文件逐一读 ③ 指令集权威见 `docs/指令集表.md`（原 `refs/GPU指令集.xlsx` 已随 `f2a150a` 移除，不再保留）。

- 工作区：`D:\Codes\GPU`
- 项目：GPU 模拟器 —— 用 Rust 代码模拟 GPU 硬件行为并提供对应接口
- 更新日期：2026-12-09

---

## 1. 项目硬性规则（务必遵守）
1. 未得到用户明确说「写代码」前，**禁止输出任何实现代码**；只做规格确认、文档、命令建议。
2. 用户说「编译」时**只给命令建议**，由用户执行并反馈。
3. **所有进度用中文汇报**。
4. 设计决策一律**先逐项与用户确认、不猜测**；确认结果才落入对应规格文档。
5. 用户说「提交」时，把**当前项目最新进度提交并推送**到 GitHub（仓库 `FISHduoduo123/GPU-Simulator`）。
6. **测试/运行由用户亲自执行，agent 不自行测试**：`cargo test`、`cargo run`、模拟器各类运行（如 `--cfg-base` smoke test、`run`/`step`/`gpu gpu`）一律不由 agent 执行；agent 只交付改动与可执行命令建议，由用户运行并反馈结果（为此省下时间）。

## 2. 设计文档指针（实时为准，勿在本文件固化内容）
| 文档 | 侧重点 |
|---|---|
| `docs/core/regfile_spec.md` | 寄存器组 |
| `docs/core/alu_spec.md` | 整数 ALU |
| `docs/core/fpu_spec.md` | 浮点单元 |
| `docs/core/thread_core_spec.md` | 线程核心（译码+ALU+FPU、接口；**含内部组成总图/组件清单**，2026-12-01 已并入 core_components） |
| `docs/memory/memory_spec.md` | 内存（4 核一对一接口 + 共享取指通道 + 测试内存模块：64KB / 字节使能 / 大端 / 24bit 指令存放） |
| `docs/memory/global_mem_controller_spec.md` | **全局内存控制器**（GPU 顶层；端口/仲裁已定：16rw+7read 多端口、同址写按低端口优先、读广播；已落码 `src/memory.rs` + `src/gpu.rs` 驱动） |
| `docs/warp/bru_spec.md` | BRU（分支端口 + 外部接口 + 内部逻辑：BRA/BRAF 收敛栈/CALL·RET/BRAP·REA） |
| `docs/warp/pc_spec.md` | 程序计数器 PC（jump_req=1→跳转地址，否则+2，溢出置0） |
| `docs/warp/warp_spec.md` | Warp 组成：4 核心 + BRU + PC + 内存接口 构成一个 warp |
| `docs/warp/sync_spec.md` | **SYNC**（warp 间同步栅栏：warp 锁 PC+关使能+发 sync_req，全 warp 到齐后释放；逻辑行为描述，未落电路） |
| `docs/warp/warp_mem_if_spec.md` | **warp 级内存控制接口**（汇聚 4 核访存/栈/取指请求，warp 内仲裁后连全局内存控制器；同地址 STR 优先级 0>1>2>3 已定） |
| `docs/warp/wcu_spec.md` | **Warp 控制单元 WCU**（工作/待机状态机；`core_status`×4 + `task` 入；`state`/`wcu_jump_addr`/`wcu_jump_req`/`pc_mux_sel` 出；停后待机、收任务再工作） |
| `docs/gpu/gpu_spec.md` | **GPU 顶层**（端口 `start`/`done`/`cfg_addr`；内部=调度器 + 4 warp 槽位 + 全局内存控制器） |
| `docs/gpu/scheduler_spec.md` | **GPU 全局调度器**（block→4 个 warp 槽位，FIFO；**2026-12-02 输出已定**=4 个任务包端口固定对应 4 槽位，每端口 task/task_addr/grid/block 坐标，不含 warp_id；派发看槽位 WCU `state=待机`；**新增 3×32bit 读数据口 + 3×16bit 读地址口 + 16bit `cfg_base_addr`**；读配置项：`addr/addr+2/addr+4`→3 读口，32bit 按高16/低16 拆入 6 个寄存器（代码起始/下个 kernel 列表/grid_xy/block_xy）；block 配置列表格式已定（汇编器产出，cfg 顺序 2026-12-07 裁定以汇编器发射顺序为准）） |
| `docs/coding_roadmap.md` | 编码就绪清单（模块↔源码↔规格、顺序、测试点、待确认项汇总） |
| `docs/open_items.md` | **架构待办总表**（跨文档未完成项 A–E 分类汇总） |
| `docs/指令集表.md` | **指令集表**（24bit 编码权威字段表：位布局 op=I[23:20] + f1..f5、各指令字段语义、取指/PC 对齐；已由用户逐条确认） |
| `docs/gpu/gpu_workflow.md` | **GPU 工作流（完整优化版）**：`start`→派发→执行→同步→完成 整条设备级流水 + G 系规则速查 |
| `docs/diagrams/architecture_gpu.html` | **交互式架构图（自包含 HTML，Archify 风格）**：浏览器直接打开，缩放/平移/点击详情/执行流演示 |
| `docs/diagrams/architecture_gpu.png` | 架构图静态预览（无头 Edge 渲染，README 内嵌显示） |
> 每份文档自带「变更记录」，修订沿革以该文档为准。

## 3. 工程文件
- 源码：`src/lib.rs` `src/regfile.rs` `src/alu.rs` `src/fpu.rs` `src/thread_core.rs` `src/bru.rs` `src/memory.rs` `src/system.rs`（核心模块已实现；已按用户要求移除单元测试，本地 `cargo build` 通过；编译执行仍以用户口令为准则）。
- 指令集：`docs/指令集表.md`（24bit 编码，已逐条确认的权威表；原 `refs/GPU指令集.xlsx` 已于 2026-12-02 有意移除）。
- 重读脚本：`tools/dump_xlsx.py`（因源 `.xlsx` 缺失已失效；2026-12-06 已删除，待随 `tools/` 一并提交）。
- 工程：`Cargo.toml`、`README.md`。
- 远程：`git remote` 指向 `ssh://git@ssh.github.com:443/FISHduoduo123/GPU-Simulator.git`（端口 443；`git push` 需 danger-full-access 权限，否则 msys sh 报 signal pipe 错）。

## 4. 交接待办（常见切入点，供新会话参考）
- 各规格文档当前的「**待确认项**」小节是接手必读的最新鲜状态。
- 典型下一步：收敛/多目标规则、BRAF 等 BRU 细分、BRA func=1 用途、访存/栈协议、原子协议、或依用户「写代码」实现各模块。

## 5. 变更记录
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
