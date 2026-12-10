# GPU 全局调度器（Global Scheduler）—— GPU 模拟器

> 一句话作用：把内存中的 block 列表按 FIFO 依次发射到若干 warp 槽位上执行。

- 模块：GPU 全局调度器（位于 warp 之上，GPU 顶层）
- 状态：**已实现**（`src/gpu.rs` 调度器 + GPU 顶层链路，2026-12-07 与启动列表区联调通过）
- 更新日期：2026-12-07
- 依据：用户口头确认（2026-11-27）；kernel 启动列表区格式 = 汇编编译器产出（2026-12-02，已在 `assembler` 实现）
- 关联：`docs/warp/warp_spec.md`（warp = 4 核 + BRU + PC + 内存接口）、`docs/warp/wcu_spec.md`（warp 结束判断 / 槽位待机，已实现）

---

## 1 概述

全局调度器是 warp 之上的上层：管理多个 warp 槽位，每个槽位是一个现有 warp（4 核 + BRU + PC + 内存接口）的实例。grid/block 参数全部从内存中的 kernel 启动列表（§4）读取（`gpu.exe --cfg-base` 指向首个 kernel 的列表基址；所有镜像的启动列表固定从 `0x0001` 起（默认 1，地址 0 保留；含 `.DATA` 也恒成立——裁决 (b) 2026-12-10）），按 FIFO 把 block 发射到空闲槽位。

## 2 端口与接口

### 2.1 输入

| 端口 | 方向 | 说明 |
|---|---|---|
| `rd_data0/1/2` | 输入 | **3×32bit 内存数据输入端口（已实现）**：分别与 3 个地址输出端口一一配对，**单周期组合读**（地址同拍给、数据同拍回，无握手）；用途 = 读启动列表三字（`addr`/`addr+2`/`addr+4`，各 32bit）拆 6 个 16bit 寄存器（见 §3.1） |
| `cfg_base_addr` | 输入 | **16bit 地址输入端口（已实现）**：来自 GPU 顶层 `cfg_base`（`gpu.exe --cfg-base`；默认 1（地址 0 保留；含 `.DATA` 也恒成立——裁决 (b) 2026-12-10）），= 首个 kernel 启动列表基址；调度器据此读启动列表并沿 `cfg1` 链式推进 |
| 各 warp 槽位的结束状态 | 输入 | 来自各槽位 WCU 的 `state`（`1`=待机）；待机即槽位空闲可派发——这就是槽位释放判据（已实现） |

### 2.2 输出（已确认 2026-12-02）：4 个「分配任务包」端口

- **4 个分配任务包端口**（`task_pkg[3:0]`），**固定一一对应 4 个 warp 槽位**（端口 i → 槽位 i，i=0..3）。每个端口 = 一组信号：

| 信号 | 位宽 | 说明 |
|---|---|---|
| `task` | 1bit | 任务有效：**上升沿触发、1 拍脉冲**（本拍给该槽位派发，发完**下个周期置 0**，2026-12-03 G7） |
| `task_addr` | 16bit | 任务（block/kernel）入口地址 → WCU `task_addr` → 原样输出给 PC |
| `grid_x` / `grid_y` | 各 16bit | grid 坐标 → WCU |
| `block_x` / `block_y` | 各 16bit | block 坐标 → WCU |

- **不含 `warp_id`**：`warp_id` 为**每个 warp 写死的固定编号**（不走引脚 / 不走端口），由槽位本地常量提供，调度器不再下发（`docs/指令集表.md` MOV type 0010 来源照此）。
- 端口信号直接接对应 **WCU 的同名输入**（`docs/warp/wcu_spec.md` §2.1）；WCU 侧 `core_status` 由 4 核直接给出，不在任务包内。

- **3×16bit 内存地址输出端口（已实现）**：`rd_addr0/1/2`，各 16bit（与内存半字地址口径一致），分别与 §2.1 的 `rd_data0/1/2` 配对；**单周期组合读**、无握手；用途 = 读启动列表 `addr`/`addr+2`/`addr+4` 三字（gpu.rs 中经 `rd_4..6` 发出）。

## 3 功能与行为

- **调度对象（已确认）**：block → 多个 warp 槽位。
- **槽位数（已确认）**：先定 **4 个** warp 槽位。
- **规模（已确认）**：1 block = 1 warp = 4 核，固定。
- **输入来源（已确认）**：内存中的 block 列表（启动列表 §4，编译器产出）；grid/block 全部随启动列表读入，**不走命令行/启动参数**；block 总数由列表中的 block 坐标推导（`(block_x+1)×(block_y+1)`），派发完即链入下一 kernel 或 done。
- **策略（已确认）**：**FIFO 先就绪先发**。
- **关系（已确认）**：上层，调度器管多个 warp，每个 warp 就是现有 4 核结构实例。
- **发射时机（已确认 2026-12-02）**：调度器**读各槽位 WCU 的 `state`**——仅向 `state=1`（待机）的槽位派发任务包；多个空闲槽位时**按槽位序（或其他 FIFO 次序）**逐拍派发；**1 block = 1 任务包 = 1 warp**。
- **槽位释放（已定）**：warp 执行完最后一个 kernel 指令后 WCU 转为待机（`state=1`），调度器下一拍即可向该槽位派发下一个 block；多个空闲槽位按槽位序逐拍各派发一个；`cnt_x` 每派发 +1，跨 `block_x` 换行（`cnt_x>block_x` 时 `cnt_x←0, cnt_y+1`）

### 3.1 读 block 配置项 → 6 个内部寄存器（2026-12-02 已确认）

- 设内部地址 `addr`（半字地址）指向当前 block 配置项起点；调度器把 **`addr`、`addr+2`、`addr+4`** 分别送到三个内存地址输出端口 `rd_addr0/1/2`（单周期组合读）。
- 三个 32bit 读数据 `rd_data0/1/2` 各按 **高 16 位在前、低 16 位在后** 拆成两半，存入内部 **6 个 16bit 寄存器**：

| 内部寄存器 | 来源 | 含义 |
|---|---|---|
| `cfg0` | `rd_data0[31:16]` | **代码起始地址**（kernel entry） |
| `cfg1` | `rd_data0[15:0]` | **下一个 kernel 列表起始地址** |
| `cfg2` | `rd_data1[31:16]` | **grid_x** |
| `cfg3` | `rd_data1[15:0]` | **grid_y** |
| `cfg4` | `rd_data2[31:16]` | **block_x** |
| `cfg5` | `rd_data2[15:0]` | **block_y** |

- **组任务包**：`cfg0 → task_addr`、`cfg2/cfg3 → grid_x/grid_y`、`cfg4/cfg5 → block_x/block_y`；`cfg1` 用于链式推进到下一个配置项。派发边界（`cnt_x > block_x` / `cnt_y > block_y`）用 **cfg4/cfg5**。
- **坐标下发（2026-12-03 G5）**：调度器把 block/grid 寄存器值经任务包发给 warp 槽位 → WCU 输入端口 → 由 **WCU 内部坐标寄存器**下个上升沿锁存，作 MOV type 0011–0110 数据源（见 `docs/warp/wcu_spec.md` §3.6）。
- 注：对应「**每 kernel 启动列表区固定 6 半字**」格式——`addr` 字（高=code_start、低=next 启动列表基址）、`addr+2` 字（grid_x/grid_y）、`addr+4` 字（block_x/block_y）；该格式已由汇编编译器产出（见变更记录 2026-12-02）。调度器据此读并拆入 6 寄存器。

### 3.2 block 行列迭代与 kernel 完成（2026-12-02 用户描述，初步记录）

- 调度器把 `block_x × block_y` 当作一个**二维 block 堆（grid）**，**按行（row-major）发放**给 warp。
- **坐标从 0 开始（2026-12-03 G2 确认）**：`block_x`/`block_y` 是 **0 基的最大坐标（编号）**，维数 = `block_x+1`（列）、`block_y+1`（行）；**`block_x=0, block_y=0` 即 1 个 block**。派发给 warp 的列/行坐标就是 0..`block_x`、0..`block_y`。（处理机制不变。）
- **每周期顺序（2026-12-03 G4 确认）**：**先判断 → 再派发 → 下周期上升沿更新状态（`cnt_x`/`cnt_y`）**。
- 调度器内部维护 **2 个 16bit 计数器**（列号 `cnt_x`、行号 `cnt_y`，均自增）。
- **派发**：先看目标槽位的 warp 是否**待机**（WCU `state=1`）；仅对待机 warp 派发。
  - **每次派发取当前 `(cnt_x, cnt_y)` 这个 block** 发给一个待机 warp，随后 `cnt_x` **+1** 再派下一个（**非固定 0/1/2/3 硬映射**；只是逐拍 +1 派发使连续派发的列号自然连续）。
  - 派发后判断是否换行。
  - **换行（已定）**：`cnt_x > block_x`（严格大于）→ `cnt_y` +1 换下一行，`cnt_x` **回到初始 0**，从新行首列继续往后。
- **kernel 完成判定（已定）**：`cnt_y > block_y`（严格大于；block_y 取配置寄存器 **cfg5**）→ 该 kernel 的 block 全部**派发完**。
- **kernel 完成后的处理（已定）**：`cnt_y > block_y`（下周期计数器 y 大于）后**不能立即 done**——须**等待所有 warp 槽位都转为待机（全部执行完）**之后，再判断链：
  - `cfg1 == 0` → 置 GPU 输出端口 `done`（寄存器）为 1（**下个周期上升沿生效**；收到 `start` 上升沿后**下个周期上升沿清 0**——2026-12-03 G1）；**即「kernel 列表基址寄存器为 0」= 链尾哨兵 = 正常 done，与 G1 判定一致（2026-12-03 G3 确认）**；
  - `cfg1 != 0` → **不 done**，以该地址为新 `addr`，重新读取启动配置列表（复位 `cnt_x`/`cnt_y`、重拆 6 寄存器），继续派发下一个 kernel。
- **kernel 切换节拍（已实现）**：`cnt_y` 越界且全部 warp 待机时，若 `cfg1≠0` → 以该地址为新 `addr` 重新加载（`start(next)`：`cnt_x/cnt_y` 清零、`cfg_loaded=false`、所有 warp `reset()`），下周期 `load_cfg` 读新列表并从头派发（链式）；`cfg1==0` → `done=1`。`done=1` 保持到下一次 `start` 上升沿清 0（G1）。`cnt_x/cnt_y` 初值=0；`block_x/block_y` 为 **0 基最大坐标**（维数+1，`block_x=0, block_y=0`=1 块）；`>` 判定按 0 基上限解释。

### 3.3 启动与逐周期派发时序（2026-12-02 用户描述）

- **启动（idle）**：调度器/GPU 待机，每周期轮询 `start`；`start=1` → **本周期（组合）读配置列表、配置 6 寄存器与 `addr`**；**下周期上升沿保存寄存器**并进入**工作**状态开始派发。
- **执行（每周期）**：检查每个 warp 槽位是否**待机**（WCU `state=1`）；待机 → **本周期（组合）设置该槽位端口**（`task`/`task_addr`/坐标）；**下周期上升沿端口锁存到该 warp + 更新调度器内部计数器**（`cnt_x`/`cnt_y`）。`task` 只维持 1 拍，**下周期置 0**（上升沿触发）。

## 4 内存中的 kernel 启动列表区（格式已定案，由汇编编译器产出）

汇编器给**每个 kernel** 在内存映像里放一个 6 半字的「启动列表区」。裁决 (b)（2026-12-10）后，**所有 kernel 的启动列表区依次排在地址 1 起**（kernelK 在 `1+6K`，共 N×6 半字），随后才是全局 `.DATA` 区，再为各 kernel 局部静态区 → 指令区；恒有 `--cfg-base 1`。调度器据此以 FIFO 顺序读取、按 `next` 链式调度各 kernel。

**内存布局（半字寻址，大端）**——每个 kernel 的启动列表区固定 6 个半字：

```
┌──────────────────────────────────────────────┐
│ [0]  code_start   本 kernel 代码起始半字地址     │
│ [1]  next         下一 kernel 启动列表基址，无则 0
│ [2]  grid_x       grid_x                        │
│ [3]  grid_y       grid_y                        │
│ [4]  block_x = grid_x / warp_thread_x − 1（0 基）   │
│ [5]  block_y = grid_y / warp_thread_y − 1（0 基）   │
└──────────────────────────────────────────────┘
```

- **每个 kernel 都占这 6 半字**（无论有无 `.CONFIG`）；无 `.CONFIG` 的 kernel 第 [2]–[5] 项填 0。
- 第 [0] `code_start` = 本 kernel 指令区起点；第 [1] `next` = **下一个 kernel 的启动列表区基址**（不是代码起始），调度器链式：读当前列表 → 执行 `code_start` → 读 `next` → 下一个 kernel 列表；**`0` 表示无下一个 kernel（链尾）**——无论该 kernel 有无 `.CONFIG`、是否填 `next_kernel`，未填则记 `0`。
- `block_x/block_y` 由编译器算好（`grid_x ÷ warp_thread_x − 1` 逐轴整数除法，**不乘 warp**；0 基最大坐标，维数 = block+1；`grid/warp_thread` 为 0 时编译器报错，不能整除时 stderr 告警按整数除法截断）。
- `grid_x/grid_y` / `warp_thread_x/warp_thread_y` 来自该 kernel 的 `.CONFIG` 段；没有 `.CONFIG` 则 grid/block 全 0。
- 调度器发射时读 [0] `code_start` → `task_addr`，并把 `grid_x/grid_y/block_x/block_y` 一起组进任务包（见 §2.2）。

## 5 已定 / 已实现

**无悬置项（2026-12-07 清空）**——原条目均已定案并落码（`src/gpu.rs`）：

- ~~3×32bit 读端口用途~~：已定（§3.1）——`addr/addr+2/addr+4` 送 3 读口、32bit 按高16/低16 拆入 6 寄存器（code_start/next/grid_xy/block_xy）；链式推进节拍已定（`start(next)` 同拍复位 `cnt`/换装列表，见 §3.2）。
- ~~启动列表区格式 / 读取消耗节拍~~：§4 定案，编译器产出；读取每周期组合读 3 字（§3.1），`start` 后下一拍生效。
- ~~槽位释放与再发射时序~~：已定（§3）——WCU `state=1` 即可再派发；多槽位同拍各派一个；`cnt` 派发后自增。
- ~~全部 block 发射完毕后的结束判定~~：已定（gpu_spec / gpu.rs）——`cnt_y` 越界 + 全部 warp 待机 + `cfg1==0` → `done=1`；否则链式换核。

## 变更记录

- 2026-11-27：创建。对象=block→warp 槽位、槽位=4、1 block=1 warp=4 核、输入=内存 block 列表 + 命令行 grid、策略=FIFO、关系=上层多 warp 实例，均已确认；格式/输出/释放待细说。
- 2026-12-02：**输出端口定案**——4 个「分配任务包」端口固定对应 4 槽位，每端口 = `task`(1) + `task_addr`(16) + `grid_x/grid_y/block_x/block_y`(各16)；**不含 warp_id**（各 warp 写死固定编号）；派发时机=读槽位 WCU `state`、`state=1`(待机) 才发，FIFO 按序派发。**block 配置列表内存格式定案**（见 §4）：由汇编器 `.CONFIG` 编译产出，紧接指令区，每配置项 8 半字（entry/grid_x/grid_y/block_x/block_y/warp_thread_x/warp_thread_y/next），`block_x=grid_x/warp_thread_x` 逐轴整数除，`next` 无则 0xFFFF；已在 `assembler` 实现。
- 2026-12-02（追加）：按用户要求新增 **3×32bit 内存数据输入端口 `rd_data0/1/2` + 3×16bit 内存地址输出端口 `rd_addr0/1/2`**（一一配对，单周期组合读、无握手；16bit 地址与测试内存口径一致）；用途先**预留**、后续补充。未写代码。
- 2026-12-02（追加）：新增 **16bit 地址输入端口 `cfg_base_addr`**（来自 GPU 顶层 `cfg_addr`）= 某 kernel 启动列表区基址（§4）；调度器据此读启动列表。未写代码。
- 2026-12-02（追加）：**启动列表区格式改为「每 kernel 固定 6 半字」**（按用户 m02985/m03040）——code_start/next(启动列表基址)/grid_x/grid_y/block_x/block_y，紧贴该 kernel 之前；取代旧「统一配置列表头 N + 每项 8 半字」方案；已在 `assembler` 实现并测试通过。
- 2026-12-03（G3）：**链尾判定与 G1 一致**（在 §3.1/§3.2/§4 明确）：kernel 列表基址寄存器 `cfg1`（即 next）为 **0** → 正常 done；非 0 → 不 done、按该地址读下一 kernel 配置继续链（哨兵=0，非 0xFFFF）。
- 2026-12-03（G4）：调度器每周期**先判断 → 再派发 → 下周期上升沿更新计数**（`cnt_x`/`cnt_y`）。
- 2026-12-03（G5）：调度器 block/grid 寄存器值经任务包发给 warp 槽位，由 **WCU 坐标寄存器**（下个上升沿锁存）作 MOV type 0011–0110 数据源；（详见 `docs/warp/wcu_spec.md` §3.6）。
- 2026-12-03（G13）：block 数量由编译器按 warp 线程数预先算好（`block_x=grid_x/线程x`、`block_y=grid_y/线程y` 整数除），列表恰好铺满 warp；**非整行/空槽位不在契约内**、实际不出现。
- 2026-12-02（追加）：**启动与派发时序（§3.3）**——idle 轮询 `start`，`start=1` 本周期组合读配置/配寄存器、下周期沿保存寄存器进工作；每周期查槽位 WCU `state`、待机则本周期组合设端口、下周期沿端口锁存+更新 `cnt_x/cnt_y`。
- 2026-12-03（G7）：`task` 上升沿触发、1 拍脉冲（调度器置 1 下周期置 0），与 `start` 口径一致。
- 2026-12-03（G2）：**`block_x/block_y` 为 0 基最大坐标**——维数=+1（`0,0`=1 个 block）；派发坐标 0..block_x、0..block_y；机制不变（判断空闲→派发→cnt_x 到 block_x+1 换行 y+1→cnt_y 到 block_y+1 全派发完→等 warp 结束→done 或续链）。
- 2026-12-07（用户裁定）：**cfg 字段顺序以汇编器发射顺序为准**——`cfg2/3 = grid_x/grid_y`、`cfg4/5 = block_x/block_y`；原 §3.1 表 cfg 顺序与实现不符，已改；`gpu.rs` 原误用 `cfg[2]/cfg[3]` 作派发边界、`cfg[4]/cfg[5]` 透传为 grid，已修正为派发边界=`cfg[4]/cfg[5]`、任务包 grid=`cfg[2]/cfg[3]`。
- 2026-12-07（0 基裁定）：编译器产物 `block_x/block_y` 改为 **0 基最大坐标**（`grid/warp_thread − 1`，如 32÷8=3 → 派发坐标 0..3）；旧产物（count 语义）off-by-one，所有 `.hex` 需重新汇编。
- 2026-12-07（文档清理）：删除过时「预留/未实现」表述（`rd_addr/rd_data` 标注为已实现并说明用途；`cfg_base_addr` 去「新增」标记；删「block 列表（内存）」输入行（内存内容不是端口，经 3 组读端口读入）、删「命令行传 grid/block 总数」输入行——grid/block 全部来自启动列表；WCU「预留」→已实现）；补录 §3.2 链式换核节拍/`done` 保持与 §3 槽位释放已定案；修正 §3.2 `block_y` 取 cfg5（原误写 cfg3）；§5 悬置清空；状态更新为**已实现**。
- 2026-12-10（裁决 (b)）：**启动列表区前移到镜像头**——地址 1 起依次排列各 kernel 的 6 半字启动列表（kernelK=`1+6K`），随后才是全局 `.DATA` 区；`--cfg-base 1` 恒成立（含 `.DATA`）。取代 2026-12-10 裁决 (a) 中「含 .DATA 的镜像启动列表不在 1，必须显式 --cfg-base」的说法；上文 §1/§2.1/§4 已同步。
