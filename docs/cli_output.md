# `gpu run --trace` 三表逐列含义

`--trace` 逐周期打印三张表：调度器表、每 warp 汇总表、每核表。

## ① 调度器表

| 列 | 含义 |
|---|---|
| cycle | 周期数 |
| running | 调度器是否在运行 |
| done | 整机完成（所有 kernel 派完且所有 warp 停机 且下一个 kernel 基址为 0） |
| cfg.code | 当前 kernel 代码起始地址（配置项 cfg0） |
| cfg.next | 下一个 kernel 列表基址（cfg1；`0x0000` = 结束） |
| block | 当前 kernel 的 block 维度，`block_x×block_y` 为 **0 基最大坐标**（cfg4/cfg5；维数 = block+1，如 2×3 表示 2×3 个 block） |
| grid | 网格维度 `grid_x×grid_y`（cfg2×cfg3） |
| 光标 | 下一个待派 block 坐标 `(nxt_x,nxt_y)`，0 基 |
| 载入 | 当前 kernel 配置是否已载入（cfg_loaded） |
| 派完 | 当前 kernel 的 block 是否全部派完（all_dispatched） |

## ② 每 warp 汇总表（4 行 = 4 个 warp）

| 列 | 含义 |
|---|---|
| warp | warp 槽位号 0–3 |
| WCU | warp 控制单元状态：`Standby`=待机等派发 / `Work`=执行中 |
| task_addr | 本 warp 当前 kernel 代码起始地址（WCU 中的任务指针） |
| coord | 当前 block 坐标 `(block_x,block_y)(grid_x,grid_y)` |
| mem_en | 该 warp 访存接口是否开启 |
| pc | 该 warp 的 PC（半字地址） |
| en | 4 核使能 `ON`/`--` |
| freeze | 因 SYNC 冻结（等待栅栏释放） |
| sync | 已发出 SYNC 请求（等待其他 warp 到齐） |
| BRU | 分支单元状态（`普通(n)` / `收敛·路径1(n)` / `收敛·路径2(n)`） |
| conv | 收敛栈（`p1 m<4bit掩码> @<地址>`，多项逗号分隔，`-` = 空） |
| call | 调用栈（返回地址，`-` = 空） |

## ③ 每核表（16 行 = 4 warp × 4 核）

| 列 | 含义 |
|---|---|
| w / c | warp 号 / 核号 |
| stt | 核状态（`RUN`/`HLT`/`RSV`/`DONE`） |
| mask | 掩码寄存器（16 进制） |
| flags | 16bit 标志位 |
| ctr | 栈计数器（PUSH/POP 用，地址 = r15 + ctr） |
| r0..r15 | 通用寄存器 |
