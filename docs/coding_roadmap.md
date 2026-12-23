# 编码就绪清单（Coding Roadmap）—— GPU 模拟器

> 本文件是「准备写代码」的导航与检查表：只描述**模块划分、状态、顺序、测试点、待确认项**，不复述设计结论。
> 一切端口/编码/语义以对应规格文档为准；指令集以 `docs/指令集表.md`（24bit 逐条确认版）为准。
> 硬性规则见 `PROJECT_STATUS.md` §1（2026-12-18 优化：开发任务即授权写代码；架构级决策先确认；`cargo check/build/test` 由 agent 自行执行，模拟器运行需用户同意）。

- 工作区：`D:\Codes\GPU`
- 更新日期：2026-12-09
- 架构总览：先读 `docs/ARCHITECTURE.md`（本文只列落码状态）

---

## 1. 模块 ↔ 规格 ↔ 源码 映射

| 模块 | 规格文档 | 源码 | 当前状态 |
|---|---|---|---|
| 寄存器组 RegFile | `docs/core/regfile_spec.md` | `src/regfile.rs` | 已实现 |
| 整数 ALU | `docs/core/alu_spec.md` | `src/alu.rs` | 已实现 |
| FP16 FPU | `docs/core/fpu_spec.md` | `src/fpu.rs` | 已实现 |
| 线程核心（译码控制 + 接口） | `docs/core/thread_core_spec.md` | `src/thread_core.rs` | 已实现主要指令；含组件总览/清单 |
| Warp 组成 | `docs/warp/warp_spec.md` | `src/system.rs` | 4 核+BRU+PC+内存，已装配 |
| PC | `docs/warp/pc_spec.md` | `src/system.rs` | 已实现（内联在 system） |
| 内存（接口+模块） | `docs/memory/memory_spec.md` | `src/memory.rs` | 已实现 16bit 单元 + 32bit 带字节使能（`read32/write32/read32be`）；字节级 `Vec<u8>` 未做 |
| BRU（端口+接口+逻辑） | `docs/warp/bru_spec.md` | `src/bru.rs` | 已实现（收敛点末块全使能已落码，见 open_items B8/C1/D1） |
| warp 级内存控制接口 | `docs/warp/warp_mem_if_spec.md` | `src/gpu.rs` | 已实现（同地址 STR 优先级 0>1>2>3，2026-12-01；多端口化见下） |
| 全局内存控制器 | `docs/memory/global_mem_controller_spec.md` | `src/memory.rs` + `src/gpu.rs` | 已实现（2026-12-03 端口定稿 16rw+7read；2026-12-04 多端口落码，同址写低端口优先、读广播） |
| Warp 控制单元 WCU | `docs/warp/wcu_spec.md` | `src/gpu.rs`（`Wcu`） | 已实现（2026-12-03：工作/待机状态机、task 上升沿、init 复位、4 坐标寄存器、mem_en） |
| 全局调度器 | `docs/gpu/scheduler_spec.md` | `src/gpu.rs`（`Scheduler`） | 已实现（2026-12-03：3 读口 6 寄存器、按行派发、kernel 链、done 寄存器） |
| 顶层 / CLI | — | `src/lib.rs`、`src/main.rs`、`Cargo.toml` | 已装配可运行（demo/run/step、hex 加载、s/m/q） |
| 显存显示屏 | `docs/display_spec.md` | `src/display.rs`（Win32 FFI 在 `main.rs`） | 已实现（2026-12，256×128 RGB565 窗口） |

## 2. 全局约定（写代码时必须一致）

- **位宽**：数据/寄存器 16bit；指令 **24bit**（高位对齐 `op[23:20]` + 5×4bit 字段）；PC/跳转地址 16bit；访存地址 17bit（数据）或 16bit（指令取指）；寄存器号 4bit。
- **时序模型**：组合逻辑 + 上升沿统一写回；软件模拟用「周期末 `tick`/`cycle` 提交 pending 写」等价实现。
- **复位**：异步复位，所有状态初值 0。
- **译码字段**：`op=I[23:20]`，`f_k = bits[20-4k : 17-4k]`，`k=1..5`（`f1=I[19:16]`…`f5=I[3:0]`），对应 xlsx 列 C..H。
- **无第三方依赖**：纯 Rust `std`。
- **指令事实来源**：`docs/指令集表.md`（24bit 逐条确认版）；原 `refs/GPU指令集.xlsx` 已移除，`tools/dump_xlsx.py` 已随 F5 删除（2026-12-06）。

## 3. 线程核心实现状态（对照 `docs/core/thread_core_spec.md` §3.3）

- **已实现**：NOP、MOV（含 `type=0111` → `mask←reg[0]`）、LDI、SEL、整数 ALU、FP16 FPU、HLT/HLTF/DONE/DONEF；流控指令（BRA/BRAF/BRAP/REA/CALL/RET）译码并输出分支端口。
- **BRU 已实现**：BRA 双属性、BRAF 三状态收敛栈、CALL/RET 调用栈、BRAP/REA。
- **已实现**：访存（STR/LDR/PUSH/POP 普通读写请求，读/写当前周期组合完成）、SYNC（栅栏，2026-12-03）。
- **本期不实现**：原子（ATADD/ATSWAP/ATCAS，2026-12-03 定）。

## 4. 建议实现顺序（每步都需用户「写代码」口令）

1. ~~访存协议~~ —— 已落码并定稿（含栈机制、读响应时序 G8/G10）。
2. ~~原子协议~~ —— **本期不实现**（2026-12-03 用户确认）。
3. ~~共享取指通道~~ —— 已并入全局内存控制器取指端口（`src/gpu.rs` 驱动 rd_0..3）。
4. ~~顶层装配~~ —— 已落码（`src/gpu.rs`：调度器+4 warp+全局内存仲裁+SYNC；16rw+7read 多端口）。
5. ~~BRU 收尾~~ —— B8 弹空全使能已落码（2026-12-01）。

剩余工作见 §6。

## 5. 测试/验证要点（建议）

| 模块 | 关键用例 |
|---|---|
| RegFile | 4 端口同拍读；同拍写读同地址沿前读旧值；异步复位全 0 |
| ALU | 12 条 func；回绕；MUL 低 16bit；移位低 5bit 且 ≥16 归 0；仅 SUB/CMP 更新标志 |
| FPU | RNE；溢出/下溢/NaN/1÷0；HCVT 双向；仅 HSUB/CMP 更新浮点标志 |
| 线程核心 | 24bit 字段偏移；WB MUX；标志端口 16bit 打包；en=0 当 NOP；掩码写入 |
| BRU | BRA 普通/收敛；BRAF 三状态与压栈/使能；CALL 压 PC+2 且跳目标、RET 弹栈；BRAP 关核、REA 全使能；CALL/RET 不影响使能/收敛 |
| 系统 | 取指/NOP；LDI 广播 4 核；STR→LDR；BRA 跳转；停机 |

## 6. 待办（2026-12-07 复核后仅剩）

> 跨文档完整待办总表见 **`docs/open_items.md`**（A 指令编码 / B 流控BRU / C 访存 / D warp系统级 / E 项目级）。

- ~~H1 收尾~~ ✅ 2026-12-07 已定（派生自 G1/G3）：无独立 idle 态；start 上升沿进入工作、done 置位→停止步进；下一 start 上升沿清 done 重启；多 kernel 链在调度器内推进。
- ~~H5/H6 残留小项~~ ✅ 2026-12-07 已闭合：H5=`start(next)` 同拍复位 `cnt_x/cnt_y` + `cfg_loaded=false`，下一周期 load_cfg；链尾 cfg1==0→done（scheduler_spec §3.2）；H6=读/写/取指组合同拍完成（G8），block 切换不存在跨拍在途读写。
- ~~**F4**~~ ✅ **2026-12-09 关闭**：用户裁定不要 Mermaid 图，已删除 `docs/diagrams/*.mmd`（模块/BRU/GPU 顶层三张）；README/gpu_workflow/PROJECT_STATUS 引用已同步；交互式 HTML/PNG 保留。
- **项目级**：~~对外接口形态、运行方式、验收标准~~ ✅ 已定 2026-12-24（E1 Rust 库 API + CLI、E2 Windows CLI + Win32 窗口、E3 现有实测口径；见 open_items E 类）。
- **E4 汇编编译器**：`assembler/` 由独立会话维护，与本仓库联动验证（如 macro_out 镜像跑整机）。
- 完整待办与建议顺序见 `docs/open_items.md`。

## 7. 变更记录
- 2026-11-24：创建本文件。
- 2026-11-25：§6 增加指向 `docs/open_items.md` 的入口。
- 2026-12-09：§1 新增显存显示屏行；指针更新为 `docs/ARCHITECTURE.md` 总览；更新日期刷新。
- 2026-11-26：更新状态（24bit 重排、BRU、CLI 已实现）；同步各归属文档小节号；格式统一。
- 2026-12-06：状态全面刷新至当前落码进度（WCU/调度器/全局内存/warp 内存接口/访存/SYNC 均已实现；原子本期不实现）；§4 顺序表与 §6 待办重写。
