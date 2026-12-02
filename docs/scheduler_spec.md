# GPU 全局调度器（Global Scheduler）—— GPU 模拟器

> 一句话作用：把内存中的 block 列表按 FIFO 依次发射到若干 warp 槽位上执行。

- 模块：GPU 全局调度器（位于 warp 之上，GPU 顶层）
- 状态：**设计中**（对象/输入/策略/关系/槽位数/规模已确认；kernel 启动列表区格式已由编译器定案，输出端口、槽位释放待用户细说）
- 更新日期：2026-12-02
- 依据：用户口头确认（2026-11-27）；kernel 启动列表区格式 = 汇编编译器产出（2026-12-02，已在 `assembler` 实现）
- 关联：`docs/warp/warp_spec.md`（warp = 4 核 + BRU + PC + 内存接口）、`docs/warp/wcu_spec.md`（warp 结束判断，预留）

---

## 1 概述

全局调度器是 warp 之上的上层：管理多个 warp 槽位，每个槽位是一个现有 warp（4 核 + BRU + PC + 内存接口）的实例。启动时从命令行/启动参数取得 grid 参数与 block 总数，从内存读取 block 列表，按 FIFO 把 block 发射到空闲槽位。

## 2 端口与接口

### 2.1 输入

| 端口 | 方向 | 说明 |
|---|---|---|
| `rd_data0/1/2` | 输入 | **3×32bit 内存数据输入端口（预留，2026-12-02）**：分别与下方 3 个地址输出端口一一配对，**单周期组合读**（地址同拍给、数据同拍回，无握手）；具体用途/记录格式后续补充 |
| `cfg_base_addr` | 输入 | **16bit 地址输入端口（2026-12-02 新增）**：来自 GPU 顶层 `cfg_addr`，= 内存中 block 配置列表的基地址（列表头 `N` 所在半字地址，见 §4）；调度器据此读配置列表 |
| block 列表（内存） | 输入 | 内存中的 block 列表（含程序入口等），**格式待细说** |
| grid 参数 / block 总数 | 输入（命令行/启动参数） | 不占内存 |
| 各 warp 槽位的结束状态 | 输入 | 来自各槽位 WCU（预留），用于槽位释放 |

### 2.2 输出（已确认 2026-12-02）：4 个「分配任务包」端口

- **4 个分配任务包端口**（`task_pkg[3:0]`），**固定一一对应 4 个 warp 槽位**（端口 i → 槽位 i，i=0..3）。每个端口 = 一组信号：

| 信号 | 位宽 | 说明 |
|---|---|---|
| `task` | 1bit | 任务有效：1 = 本拍给该槽位派发任务 |
| `task_addr` | 16bit | 任务（block/kernel）入口地址 → WCU `task_addr` → 原样输出给 PC |
| `grid_x` / `grid_y` | 各 16bit | grid 坐标 → WCU |
| `block_x` / `block_y` | 各 16bit | block 坐标 → WCU |

- **不含 `warp_id`**：`warp_id` 为**每个 warp 写死的固定编号**（不走引脚 / 不走端口），由槽位本地常量提供，调度器不再下发（`docs/指令集表.md` MOV type 0010 来源照此）。
- 端口信号直接接对应 **WCU 的同名输入**（`docs/warp/wcu_spec.md` §2.1）；WCU 侧 `core_status` 由 4 核直接给出，不在任务包内。

- **3×16bit 内存地址输出端口（预留，2026-12-02）**：`rd_addr0/1/2`，各 16bit（与测试内存地址口径一致），分别与 §2.1 的 `rd_data0/1/2` 配对；**单周期组合读**、无握手；具体读什么（block 记录字段/状态表等）**后续补充**。

## 3 功能与行为

- **调度对象（已确认）**：block → 多个 warp 槽位。
- **槽位数（已确认）**：先定 **4 个** warp 槽位。
- **规模（已确认）**：1 block = 1 warp = 4 核，固定。
- **输入来源（已确认）**：内存中的 block 列表（grid 参数 + 程序入口）；block 总数/grid 由命令行/启动参数传入。
- **策略（已确认）**：**FIFO 先就绪先发**。
- **关系（已确认）**：上层，调度器管多个 warp，每个 warp 就是现有 4 核结构实例。
- **发射时机（已确认 2026-12-02）**：调度器**读各槽位 WCU 的 `state`**——仅向 `state=1`（待机）的槽位派发任务包；多个空闲槽位时**按槽位序（或其他 FIFO 次序）**逐拍派发；**1 block = 1 任务包 = 1 warp**。
- **槽位释放（待细说）**：block 执行结束后槽位何时释放、如何发射下一个。

### 3.1 读 block 配置项 → 6 个内部寄存器（2026-12-02 已确认）

- 设内部地址 `addr`（半字地址）指向当前 block 配置项起点；调度器把 **`addr`、`addr+2`、`addr+4`** 分别送到三个内存地址输出端口 `rd_addr0/1/2`（单周期组合读）。
- 三个 32bit 读数据 `rd_data0/1/2` 各按 **高 16 位在前、低 16 位在后** 拆成两半，存入内部 **6 个 16bit 寄存器**：

| 内部寄存器 | 来源 | 含义 |
|---|---|---|
| `cfg0` | `rd_data0[31:16]` | **代码起始地址**（kernel entry） |
| `cfg1` | `rd_data0[15:0]` | **下一个 kernel 列表起始地址** |
| `cfg2` | `rd_data1[31:16]` | **block_x** |
| `cfg3` | `rd_data1[15:0]` | **block_y** |
| `cfg4` | `rd_data2[31:16]` | **grid_x** |
| `cfg5` | `rd_data2[15:0]` | **grid_y** |

- **组任务包**：`cfg0 → task_addr`、`cfg2/cfg3 → block_x/block_y`、`cfg4/cfg5 → grid_x/grid_y`；`cfg1` 用于链式推进到下一个配置项。
- 注：对应「**每 kernel 启动列表区固定 6 半字**」格式——`addr` 字（高=code_start、低=next 启动列表基址）、`addr+2` 字（block_x/block_y）、`addr+4` 字（grid_x/grid_y）；该格式已由汇编编译器产出（见变更记录 2026-12-02）。调度器据此读并拆入 6 寄存器。

### 3.2 block 行列迭代与 kernel 完成（2026-12-02 用户描述，初步记录）

- 调度器把 `block_x × block_y` 当作一个**二维 block 堆（grid）**，**按行（row-major）发放**给 warp。
- 调度器内部维护 **2 个 16bit 计数器**（列号 `cnt_x`、行号 `cnt_y`，均自增）。
- **派发**：先看目标槽位的 warp 是否**待机**（WCU `state=1`）；仅对待机 warp 派发。
  - **每次派发取当前 `(cnt_x, cnt_y)` 这个 block** 发给一个待机 warp，随后 `cnt_x` **+1** 再派下一个（**非固定 0/1/2/3 硬映射**；只是逐拍 +1 派发使连续派发的列号自然连续）。
  - 派发后判断是否换行。
  - **换行（已定）**：`cnt_x > block_x`（严格大于）→ `cnt_y` +1 换下一行，`cnt_x` **回到初始 0**，从新行首列继续往后。
- **kernel 完成判定（已定）**：`cnt_y > block_y`（严格大于；block_y 取配置寄存器 cfg3）→ 该 kernel 的 block 全部发完 = kernel 完成。
- **kernel 完成后的链式处理（已定）**：判断 `cfg1`（下一个 kernel 列表起始地址）
  - `cfg1 == 0` → **置 GPU 输出端口 `done = 1`**（全部 kernel 完成）；
  - `cfg1 != 0` → 以该地址为新 `addr`，**重新读取一份启动配置列表**（复位 `cnt_x`/`cnt_y`、重拆 6 寄存器），继续派发下一个 kernel。
- **待细说**（不猜测）：`cnt_x`/`cnt_y` **初值 = 0（已定）**；`block_x/block_y` 是「个数」还是「最大合法编号」（`>` 隐含按上限解释）；读下一个 kernel 时 6 寄存器/计数器复位的具体节拍；`done=1` 的保持/脉宽。

## 4 内存中的 kernel 启动列表区（格式已定案，由汇编编译器产出）

汇编器给**每个 kernel** 在内存映像里放一个 6 半字的「启动列表区」，紧贴该 kernel 之前（kernel 内部排列 = 启动列表区 → 局部静态区(.space/.half) → 指令区）。调度器据此以 FIFO 顺序读取、按 `next` 链式调度各 kernel。

**内存布局（半字寻址，大端）**——每个 kernel 的启动列表区固定 6 个半字：

```
┌──────────────────────────────────────────────┐
│ [0]  code_start   本 kernel 代码起始半字地址     │
│ [1]  next         下一 kernel 启动列表基址，无则 0
│ [2]  grid_x       grid_x                        │
│ [3]  grid_y       grid_y                        │
│ [4]  block_x = grid_x / warp_thread_x（整数除） │
│ [5]  block_y = grid_y / warp_thread_y（整数除） │
└──────────────────────────────────────────────┘
```

- **每个 kernel 都占这 6 半字**（无论有无 `.CONFIG`）；无 `.CONFIG` 的 kernel 第 [2]–[5] 项填 0。
- 第 [0] `code_start` = 本 kernel 指令区起点；第 [1] `next` = **下一个 kernel 的启动列表区基址**（不是代码起始），调度器链式：读当前列表 → 执行 `code_start` → 读 `next` → 下一个 kernel 列表；**`0` 表示无下一个 kernel（链尾）**——无论该 kernel 有无 `.CONFIG`、是否填 `next_kernel`，未填则记 `0`。
- `block_x/block_y` 由编译器算好（`grid_x ÷ warp_thread_x` 逐轴整数除法，**不乘 warp**；`grid/warp_thread` 为 0 时编译器报错，不能整除时 stderr 告警按整数除法截断）。
- `grid_x/grid_y` / `warp_thread_x/warp_thread_y` 来自该 kernel 的 `.CONFIG` 段；没有 `.CONFIG` 则 grid/block 全 0。
- 调度器发射时读 [0] `code_start` → `task_addr`，并把 `grid_x/grid_y/block_x/block_y` 一起组进任务包（见 §2.2）。

## 5 待确认·悬置

- ~~**3×32bit 读端口用途**~~：已定（§3.1）——`addr/addr+2/addr+4` 送 3 读口、32bit 按高16/低16 拆入 6 寄存器（code_start/next/block_xy/grid_xy）；`cfg1` 链式推进的**节拍细节**待细说。
- 启动列表区格式已定案（见 §4）；调度器侧读取/消耗的**节拍细节**（每次读哪几个半字、指针推进）待细说。
- 槽位释放与再发射的时序（同拍 / 下一拍）、同拍可向几个空闲槽位派发。
- 全部 block 发射完毕后的结束判定（与 WCU/顶层停机衔接）。

## 变更记录

- 2026-11-27：创建。对象=block→warp 槽位、槽位=4、1 block=1 warp=4 核、输入=内存 block 列表 + 命令行 grid、策略=FIFO、关系=上层多 warp 实例，均已确认；格式/输出/释放待细说。
- 2026-12-02：**输出端口定案**——4 个「分配任务包」端口固定对应 4 槽位，每端口 = `task`(1) + `task_addr`(16) + `grid_x/grid_y/block_x/block_y`(各16)；**不含 warp_id**（各 warp 写死固定编号）；派发时机=读槽位 WCU `state`、`state=1`(待机) 才发，FIFO 按序派发。**block 配置列表内存格式定案**（见 §4）：由汇编器 `.CONFIG` 编译产出，紧接指令区，每配置项 8 半字（entry/grid_x/grid_y/block_x/block_y/warp_thread_x/warp_thread_y/next），`block_x=grid_x/warp_thread_x` 逐轴整数除，`next` 无则 0xFFFF；已在 `assembler` 实现。
- 2026-12-02（追加）：按用户要求新增 **3×32bit 内存数据输入端口 `rd_data0/1/2` + 3×16bit 内存地址输出端口 `rd_addr0/1/2`**（一一配对，单周期组合读、无握手；16bit 地址与测试内存口径一致）；用途先**预留**、后续补充。未写代码。
- 2026-12-02（追加）：新增 **16bit 地址输入端口 `cfg_base_addr`**（来自 GPU 顶层 `cfg_addr`）= 某 kernel 启动列表区基址（§4）；调度器据此读启动列表。未写代码。
- 2026-12-02（追加）：**启动列表区格式改为「每 kernel 固定 6 半字」**（按用户 m02985/m03040）——code_start/next(启动列表基址)/grid_x/grid_y/block_x/block_y，紧贴该 kernel 之前；取代旧「统一配置列表头 N + 每项 8 半字」方案；已在 `assembler` 实现并测试通过。
