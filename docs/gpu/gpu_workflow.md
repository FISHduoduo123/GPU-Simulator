# GPU 工作流（完整优化版）—— GPU 模拟器

> 一句话作用：把「`start` → 派发 → 执行 → 同步 → 完成」整条 GPU 设备级流水讲清楚，供实现与对图。
>
> 对应实现：`src/gpu.rs`（`Gpu / Wcu / Warp / Scheduler`）；图：`docs/diagrams/architecture_gpu.html`（交互式架构 + 周期级执行流）。
> 与本文件相互支撑的规格：`gpu_spec.md`、`scheduler_spec.md`、`../warp/wcu_spec.md`、`../warp/sync_spec.md`。

- 模块：GPU 顶层
- 状态：**工作流已定案（2026-12-03，含 G1..G13 全部决策）**；内部装配已按此实现
- 更新日期：2026-12-03
- 依据：用户确认（2026-11-27 ~ 2026-12-03）
- 关联：`docs/gpu/gpu_spec.md`、`docs/gpu/scheduler_spec.md`、`docs/warp/warp_spec.md`、`docs/warp/wcu_spec.md`、`docs/warp/sync_spec.md`、`docs/memory/global_mem_controller_spec.md`

---

## 1 组成

```
┌────────────────────────────── GPU 顶层 ──────────────────────────────┐
│                                                                     │
│   start·cfg_addr ──▶ 全局调度器 ── task 任务包×4 ──▶ [Warp0..3]      │
│   done ◀──（调度器完成判定）                                          │
│                                                                     │
│   [Warp{k}] = 线程核心×4 + BRU + PC + WCU + warp内存接口 + 栅栏位     │
│   Warp·Warp 之间： SYNC 跨 warp 栅栏                                  │
│                                                                     │
│   全部 warp 访存/取指 ──▶ 全局内存控制器 ──▶ 统一内存（16bit 单元）     │
└─────────────────────────────────────────────────────────────────────┘
```

- 常数：**4 个 warp 槽位**；1 block = 1 warp = **4 线程核心**（固定，编译器算好铺满，G13）。
- `warp_id`、`warp_thread_id` 均为**写死的二维编号**，不进端口（MOV type 0010/0001 读自本地常量）。

## 2 端口（顶层只暴露 3 个）

| 端口 | 方向 | 说明 |
|---|---|---|
| `start` | 入 1bit | 上升沿启动（非轮询高电平，G1） |
| `cfg_addr` | 入 16bit | 首个 kernel 启动列表区基址 → 调度器 `cfg_base_addr` |
| `done` | 出 1bit | 寄存器输出：完成条件下个上升沿置 1；收到 `start` 上升沿下个上升沿清 0（G1） |

## 3 状态机（周期级）

GPU 顶层（本实现）：`停(idle) → 运行(running)`，运行中由「调度器 + 4×WCU + 栅栏」分别推进；结束置 `done`，等下次 `start`。

每个 **warp**（WCU，`wcu_spec` §3）：
```
Standby（待机）--task 上升沿--> Work（工作）--4 核全 status≠00--> Standby
                                 └── 其中遇 SYNC → 冻结 → 栅栏释放 → 恢复 Work
```

## 4 逐周期动作（对齐 `src/gpu.rs::step`）

1. **start 上升沿** → 复位 4 warp + 调度器，调度器 `start(cfg_base)`（待读配置）。
2. **读配置**（单拍组合，调度器 `load_cfg`）：读 `base、base+2、base+4` 三个 32bit → 拆 6 寄存器 `cfg0..5`（code_start / next / grid_x / grid_y / block_x / block_y）。
3. **派发**（先判断→再派发→下沿更新计数，G4）：对每个 WCU `state=Standby` 槽位，发下一个 `(cnt_x,cnt_y)` block 的任务包（`task` 脉冲 + `task_addr=cfg0` + grid=cfg2/3、位置=cnt_x/cnt_y）；`cnt_x+1`，`cnt_x>block_x` 则换行 `cnt_y+1`、`cnt_x=0`。
4. **WCU 收 task 上升沿**：Standby→Work、锁存坐标寄存器、`mem_en=1`、发 `init` 1 拍、跳 PC=`task_addr`（G5/G7/G9）。
5. **init 1 拍**：复位 BRU（清收敛/调用栈、`en=1111`）与 4 核，PC 置入口。
6. **取指 + 执行**（SIMT 锁步）：`fetch = 大端 read32be(pc,BE_FETCH)>>8`；4 核 `cycle(en, instr)`。
7. **访存收集**：warp 内**同地址普通写只取最低索引核**（0>1>2>3），读不仲裁。
8. **全局内存**：**先读（旧值）后写**；同地址普通写按 **warp 优先级 0>1>2>3 只取一个**，异址都写；读按地址路由/同址广播（D1）。
9. **每 warp 收尾**：
   - 遇 **SYNC** → 冻结（锁 PC、关使能、`sync_req=1`）；
   - 否则：BRU 判决 → 跳转或 `pc+2`。
10. **SYNC 栅栏**：所有 `Work` warp 均 `sync_req` → 释放（解除锁 PC、`en=1111`、清 `sync_req`）。（仅工作槽位参与栅栏。）
11. **结束判定**（G1/G3）：全部派发完（`cnt_y>block_y`）∧ 全部 warp 待机 → `cfg1==0` ⇒ `done=1`；`cfg1≠0` ⇒ 不 done，读下一 kernel 列表（复位计数、续链）。

## 5 关键规则速查

| 规则 | 内容 | 出处 |
|---|---|---|
| block 编号 | `block_x/block_y` 为 **0 基最大坐标**，维数=+1（0,0=1 块） | G2 |
| 坐标下发 | 调度器坐标经任务包 → **WCU 坐标寄存器**（下沿锁存）作 MOV 0011–0110 源 | G5 |
| 链尾 | `next(cfg1)==0` = 哨兵 = 正常 done；非 0 续链（**非 0xFFFF**） | G3 |
| 派发节奏 | 先判→再派→下沿更新计数；`task` 为 1 拍脉冲 | G4/G7 |
| 初始化 | WCU `init` 1 拍 → BRU 清栈全使能 + 核心复位 | G9 |
| 内存时序 | 读写/取指均当前周期组合完成；同址读写读旧值 | G8/G10 |
| 读返回 | 按端口读地址路由、同址广播 | G10/G11 |
| 原子 / 对齐 | 本期不实现（编译不生成；控制器不做 RMW） | 2026-12-03 |

## 6 边界与不做

- 原子（ATADD/ATSWAP/ATCAS）不实现；字节粒度对齐由编译器保证。
- SYNC 的**配对契约**（2026-12-24 定，顺序配对）：同 kernel 内所有 warp 按相同程序序经过同一串 SYNC、只在会聚点；不校验地址；违约（死锁/错配放行）为未定义行为、模拟器不检测。详见 `docs/warp/sync_spec.md` §5；kernel 间由调度器串行化，无需配对。
- 槽位逐拍派发（同拍最多向就绪槽位各发一个）；不同时发多个。

## 7 变更记录

- 2026-12-03：创建。把 G1..G13 全流程决策整理为单一工作流文档；并配套两张图（架构 / 执行流）。
