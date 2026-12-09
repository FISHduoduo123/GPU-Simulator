# GPU 模拟器 · 预编译包（gpu-v0.1.0-windows-x64）

本压缩包为 **Windows x64 预编译版本**，仅含：

- `gpu.exe` —— 模拟器主程序
- `README.md` —— 本文件

无需安装 Rust 或任何运行时依赖，解压即用。源码、架构文档与开发说明见 GitHub 仓库：
https://github.com/FISHduoduo123/GPU-Simulator

## 快速上手

1. 解压本压缩包，得到 `gpu.exe` 与本 README。
2. 在解压目录打开 PowerShell / 终端。**PowerShell 默认不从「当前目录」找可执行文件，需加 `.\` 前缀**：

   ```powershell
   .\gpu.exe --help
   .\gpu.exe run D:\某路径\macro_out.hex
   ```

   双击 exe 会一闪而过——它是命令行程序，打印帮助后退出，属正常现象。
3. `run` 连续运行，`step` 逐周期单步，两者都跑完整个 GPU（调度器 + 4 warp + 全局内存 + SYNC）。

## 命令行

通用规则：
- 所有**地址一律 16 进制**（`0x`/`0X` 前缀可有可无，`1000` 即 `0x1000`），空=0，范围 0..65535，越界拒绝。
- 程序文件类型按首行是否含 `:` 判定：**.hex 内存镜像**（每行 `地址: 字0 字1 …`，地址/字均为 16 进制半字）或**汇编/24bit 十六进制**（每行一条指令，`#` 注释、支持助记符，见 `--help`）。

```bash
gpu run  <程序文件> [最大周期] [--cfg-base HEX]   # 整机连续运行（缺省 1000000 周期上限）
gpu step <程序文件> [周期数]   [--cfg-base HEX]   # 整机单步（缺省周期上限不限）
gpu --help                       # 帮助
```

- `run` / `step` 均运行**整个 GPU**（调度器 + 4 warp + 全局内存 + SYNC）。
- 启动时先载入镜像，再询问 **kernel 表基址**（16 进制，回车=0x0001=收到一次 start 上升沿即开始）。非交互环境（stdin 非 TTY / 管道 / 重定向）下不再阻塞：读一行有则用之，否则默认 1；也可用 `--cfg-base <HEX>` 直接指定并跳过询问。
- `step` 每周期提示：`s` 或空行=下一周期，`m`=以 .hex 格式打印当前内存，`q`/EOF=退出；HLT/DONE 后自动结束。

## 状态输出各表每列含义

每周期打印三张表：

**① 调度器表**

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

**② 每 warp 汇总表（4 行 = 4 个 warp）**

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

**③ 每核表（16 行 = 4 warp × 4 核）**

| 列 | 含义 |
|---|---|
| w / c | warp 号 / 核号 |
| stt | 核状态（`RUN`/`HLT`/`RSV`/`DONE`） |
| mask | 掩码寄存器（16 进制） |
| flags | 16bit 标志位 |
| ctr | 栈计数器（PUSH/POP 用，地址 = r15 + ctr） |
| r0..r15 | 通用寄存器 |

## 更多文档

指令集表、GPU 顶层规格、架构图（交互式 HTML）等完整文档见仓库 `docs/` 目录：

https://github.com/FISHduoduo123/GPU-Simulator/tree/main/docs
