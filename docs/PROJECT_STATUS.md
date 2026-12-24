# PROJECT_STATUS —— GPU 模拟器（会话交接框架）

> **本文件只提供稳定的"框架 + 指针"。**
> 一切**具体设计**始终以对应文档为准（实时更新），本文件**不写死任何设计结论**，以免过期误导。
> 接手步骤：① 读 `docs/ARCHITECTURE.md`（架构总览 + 接手路线）② 读本文件（硬性规则与指针）③ 需要时按 §2 指针深入对应文档 ④ 指令集权威见 `docs/指令集表.md`（原 `refs/GPU指令集.xlsx` 已随 `f2a150a` 移除，不再保留）。

- 工作区：`D:\Codes\GPU`
- 项目：GPU 模拟器 —— 用 Rust 代码模拟 GPU 硬件行为并提供对应接口
- 更新日期：2026-12-24（E1–E3 项目级已定案；12-23 收尾：删除一次性调试示例，tools/sim3d.py 移入 assembler/）

---

## 1. 项目硬性规则（务必遵守，2026-12-18 经用户批准优化）
1. **写代码授权**：用户布置开发任务即授权 agent 写代码；仅**架构 / 接口 / 语义级**变更需先与用户确认；实现细节（可逆、局部）自主决定并随汇报说明。
2. **编译权限**：agent 可自行执行 `cargo check` / `cargo build` / `cargo clippy` 等常规验证；运行模拟器（`gpu run` / `gpu step`）须经用户同意。
3. **所有进度用中文汇报**。
4. **决策确认**：架构 / 规格 / 对外契约级决策先逐项与用户确认、不猜测；确认结果才落入对应规格文档；其余按文档既有约定执行，不确定时列出选项而非空转。
5. **提交推送**：用户说「提交」时，把**当前项目最新进度提交并推送**到 GitHub（仓库 `FISHduoduo123/GPU-Simulator`）；未获指令不擅自 commit/push。
6. **两层测试权限**：① `cargo check/build/test` 等由 agent 自行执行；② 模拟器整机运行（`gpu run` / `gpu step`、`--cfg-base` 冒烟）由用户执行，或经用户同意的 agent 执行。
7. **大任务分步执行**：大任务先拆成多个小块、逐步完成并汇报；**经用户确认的计划内**，连续小步可在一轮内推进，仅在决策点 / 阻塞 / 阶段完成时停下汇报。
8. **排查问题先问用户**：发现或怀疑问题根因时，把怀疑的每个地方整理成问题问用户（症状、复现条件、怀疑点），用户确认后再动手；不要凭猜测直接改。
9. **压缩工具先核对参数再调用**：调用压缩/解压缩工具（compress / decompress / search_context / acp_status）时严格按工具 schema 传参——先 acp_status 确认有效区间 / block ID，不凭记忆编造；连续失败 2 次就停下来向用户核对，不盲目重试进入死循环。
10. **文档同步**：代码改动落地后，同步更新受影响规格文档与 CHANGELOG，不留「代码与文档不一致」。
11. **交接纪律**：每次阶段性收尾更新本文件（日期 + 进度锚点），保持接手文档随时可用。

## 2. 设计文档指针（实时为准，勿在本文件固化内容）
| 文档 | 侧重点 |
|---|---|
| `docs/ARCHITECTURE.md` | **架构总览 + 新会话接手路线**（先读这份） |
| `docs/CHANGELOG.md` | 全部历史变更记录（2026-12-09 从本文件 §5 迁出） |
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
- 工程：`Cargo.toml`、`README.md`。
- 远程：`git remote` 指向 `ssh://git@ssh.github.com:443/FISHduoduo123/GPU-Simulator.git`（端口 443；`git push` 需 danger-full-access 权限，否则 msys sh 报 signal pipe 错）。

## 4. 交接待办（常见切入点，供新会话参考）
- 各规格文档当前的「**待确认项**」小节是接手必读的最新鲜状态。
- **E1–E3 与 SYNC 配对契约均已于 2026-12-24 用户拍板闭环**（E1 Rust 库 API + CLI / E2 Windows CLI + Win32 窗口 / E3 现有实测口径；SYNC = 顺序配对契约，见 `docs/warp/sync_spec.md` §5）；open_items 无未决项；后续任务 = 汇编器 SYNC 发散分支静态检查（已登记 `assembler/TODO.md` §B）。
- 2026-12-09 新增规则 7：大任务分步执行、每步结束回复等「继续」。

## 5. 变更记录

已迁移至 [`CHANGELOG.md`](CHANGELOG.md)（本文件不再维护变更历史；2026-12-09 之前的全部条目见该文件）。
