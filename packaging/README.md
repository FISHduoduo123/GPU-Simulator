# GPU 模拟器 · 预编译包（gpu-v0.1.1-windows-x64）

> 本文档是发布包内随附的说明。从源码重新生成发布包：
> `powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1`（自动取 `Cargo.toml` 版本号；可用 `-Version` 覆盖、`-SkipBuild` 跳过重新编译）。
> 脚本产物：`dist/gpu-v<版本>-windows-x64/{gpu.exe,README.md,LICENSE}` + 同名 `.zip`，并打印 SHA256。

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

### 通用规则

- 子命令：`run`（连续运行）与 `step`（交互单步），两者都跑**整个 GPU**（调度器 + 4 warp + 全局内存 + SYNC）。
- **地址一律 16 进制**：可带 `0x`/`0X` 前缀，也可省略（`1000` 即 `0x1000`）；范围 0..65535，越界拒绝。地址提示的空行一般表示 0，**唯一例外**：kernel 表基址的空行 = `0x0001`（地址 0 保留给控制端口；启动列表固定从 `0x0001` 起，含 `.DATA` 的镜像也恒成立，默认即可）。
- 程序文件类型按首行是否含 `:` 判定：**.hex 内存镜像**（每行 `地址: 字0 字1 …`，地址/字均为 16 进制半字），或**汇编/24bit 十六进制**（每行一条指令，`#` 注释、支持助记符，见 `--help`）。
- 退出码：`0` 正常结束（done / 单步主动退出）；`1` 参数错误或镜像载入失败。
- `gpu --help` 打印完整帮助。

### `gpu run` —— 连续运行

```bash
gpu run <程序文件> [最大周期] [--cfg-base HEX] [--trace] [--max-cycles N]
```

| 参数 | 说明 |
|---|---|
| `<程序文件>` | 必填。`.hex` 镜像或汇编源文件 |
| `[最大周期]` | 可选，缺省**不限**（直到 done / 关窗退出）；也可写 `--max-cycles N`（`0` = 无限）；到达上限即停止并打印一行状态摘要 |
| `--cfg-base HEX` | 可选（`--cfg-base 0x0001` 或 `--cfg-base=0x0001`）。直接指定 **kernel 表基址**并跳过询问；不给时：交互模式回车 = `0x0001`；非 TTY（管道/重定向）读一行有则用之、否则默认 `0x0001`。启动列表固定从 `0x0001` 起，默认即对所有镜像有效 |
| `--trace` | 可选。恢复**逐周期三表打印**；默认安静，run 结束时仅打印一行摘要（如 `[done] …` / `[达到最大周期 …]` / `[窗口已关闭] …`） |

行为要点：

- 启动顺序：先载入镜像 → 询问 kernel 表基址（回车 = `0x0001`，启动列表固定从该地址起；随即产生一次 start 上升沿开始执行）→ 建 GPU 并打印 `== GPU 设备：… kernel 表基址=0x… 最大 N 周期 ==` → 开 Win32 显示窗口。
- 仅 `run` 开窗（`step` 不开）；窗口与模拟并行推进，**关掉窗口即退出进程**；模拟先结束时窗口保留最后画面，终端按回车退出（关窗同样退出）。
- 显存映射：`0x8000–0xFFFF` 映射 256×128 RGB565 屏，写显存不直接上屏；半字写 `0x0000` 控制端口触发 REFRESH（bit0，全屏刷新）/ CLEAR（bit1，黑屏不动内存），bit0|bit1 = 先清后刷。窗口仅在 REFRESH/CLEAR/初始化三时机重绘。

### `gpu step` —— 交互单步

```bash
gpu step <程序文件> [周期数] [--cfg-base HEX]
```

- `[周期数]` 为单步上限，缺省**不限**。
- 每走一周期提示一次：`s` 或空行 = 下一周期；`m` = 以 `.hex` 镜像格式打印当前内存（不消耗周期）；`q` 或 EOF = 退出。
- HLT/DONE 后自动结束。适合配合逐周期三表观察。

### 常用示例

```powershell
# 跑一个镜像（启动列表固定从 0x0001 起，默认即可）
.\gpu.exe run render3d\tetra.hex

# 不交互：直接指定 kernel 表基址（默认 0x0001 恒有效）
.\gpu.exe run tetra.hex --cfg-base 0x0001

# 看逐周期细节（三表）
.\gpu.exe run tetra.hex --trace

# 单步调试，最多 100 周期
.\gpu.exe step tetra.hex 100
```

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
