# render3d —— 三棱锥线框（GPU 汇编内核 v1）

用本项目的 GPU 汇编内核在模拟器上渲染一个三棱锥线框（256×128 RGB565 屏，`0x8000` 段显存）。
设计详见 [DESIGN.md](DESIGN.md)。

> ⚠️ 按项目规矩，构建/运行由你自己在终端执行；下面是命令建议，agent 不代跑。

## 文件

- `kernels/tetra.asm` —— v1 内核源码（静态线框）
- `kernels/spin.asm` —— v2 内核源码（旋转三棱锥，自链循环帧）
- `DESIGN.md` —— v1 设计规格（决策记录）
- `DISPLAY_PORT.md` —— 0x0000 控制端口协议（REFRESH/CLEAR，2026-12-10 终稿）

## 1. 汇编

仓库根目录下执行（输出到 `render3d/tetra.hex`）：

```bat
assembler\target\x86_64-pc-windows-gnu\release\assembler.exe render3d\kernels\tetra.asm render3d\tetra.hex
```

或直接把 `tetra.asm` 拖到 `assembler\examples\compile.bat`（会把 `tetra.hex` 生成在
`kernels\` 旁边，注意这个脚本只负责汇编，路径与上面略有不同）。

汇编成功后，输出里的「=== 启动列表区 ===」表给出了 kernel 启动配置块地址——当前布局下**固定为 `0x0001` 起**（地址 0 保留，随后是全部 kernel 的启动列表，`.DATA` 顺延），下一步的 `--cfg-base` 用的就是这一列「起始」地址。

## 2. 运行（会弹出显示窗口）

```bat
cargo run --bin gpu -- run render3d\tetra.hex 100000 --cfg-base 0x0001
```

- `run`：整机运行（调度器 + 4 warp + 全局内存 + SYNC），`run` 模式会自动弹出显示窗口；
  关窗 = 退出进程。
- 最后一个参数是最大周期数（缺省 1000000），本内核几千周期内就 DONE。
- `--cfg-base HEX`：kernel 启动列表区的**半字地址**（hex）。**不要拍脑袋写 0x0000**——
  地址 0 为保留区，**启动列表固定从 `0x0001` 起**，随后才是 VT 顶点表（`.DATA`）；默认即可，省略参数时非交互环境也取 `0x0001`。
  写错（比如 0x0000）会让调度器把保留区当配置去读，界面全黑。旧版默认 `0x0000` 已变更为 `0x0001`。

## 3. 预期结果

黑底窗口中出现一个四面体线框：外轮廓大三角 + 内部顶点扇形连线：

- A(128, 12) → B(72, 100)、A→C(180, 108)、A→D(146, 76)：三条从顶点发出的边（红 / 绿 / 蓝）
- B(72, 100) → C(180, 108)：底边（黄；被 B→D 品红、D→C 青重复覆盖，最终显示 B–D 段品红、D–C 段青）
- D 的投影落在三角形 ABC 内部，所以画面里能看到内部顶点 D 连向三个外顶点

若画面不符，优先看：

1. `--cfg-base` 是否等于汇编器「=== 启动列表区 ===」表里的「起始」列（本布局固定为 0x0001；写 0x0000 = 黑屏）；
2. 端点坐标（顶点表 VT，见 `kernels/tetra.asm` 的 `.DATA` 段）与 `VSCR` 投影暂存（内核局部 `.space`）。

## 4. 排错入口

| 症状 | 排查 |
|---|---|
| 汇编报错 | 先看报错行号对应的 `.asm` 行；宏展开问题看「=== 宏列表 ===」一节 |
| 窗口全黑 | cfg-base 没对上（启动列表区地址不对）→ 线程没跑起来；检查 `--cfg-base` 取汇编输出的表格值 |
| 只有部分边 | 端点/边表问题，对照 VT 与 `_edge_draw_` 调用顺序 |
| 直接退出、窗口闪退 | 内核非法指令/死循环到 maxcycles；先用默认最大周期再看输出 |

## 5. 旋转三棱锥（v2，spin.asm）

自链循环帧内核：每帧 = 一次 kernel 启动（`next_kernel = spin`），16 线程协作清显存 → tid0 按 `frame & 63` 查 cos/sin LUT（θ = i·2π/64）绕 Y 轴旋转投影 → tid0 画 6 条边 → 帧末写 `0x0000 = 1`（REFRESH 上升沿，整屏上屏）。协议见 [DISPLAY_PORT.md](DISPLAY_PORT.md)。

```bat
assembler\target\x86_64-pc-windows-gnu\release\assembler.exe render3d\kernels\spin.asm render3d\spin.hex
cargo run --bin gpu -- run render3d\spin.hex 100000000 --cfg-base 0x0001
```

- `--cfg-base 0x0001`：启动列表固定从 `0x0001` 起（默认即可省略）；若未来再布局变动，以汇编输出「=== 启动列表区 ===」表「起始」列为准。
- 内核自链不断（不写终止条件），`最大周期` 就是"跑多少周期后停"；窗口关掉即退出，也可在窗口保留最后画面后按终端回车退出；想停就用较小周期数或直接关窗。
- 预期：黑底窗口中彩色线框（红/绿/蓝/黄/品红/青）绕竖轴连续旋转。
- 排错：全黑 → 多半是 window 侧 REFRESH 未实现/cfg-base 错；画面静止不转 → frame 没递增（看 FRAME 地址写）；画面撕裂/残影 → 对照 DISPLAY_PORT.md 的清屏 + 上升沿契约。
- 注意：`render3d/tetra.hex` 与 `render3d/spin.hex` 已于 2026-12-10 按「启动列表前移（0x0001 起）」**裁决 (b)** 重新汇编（tetra code_start=0x001B、spin code_start=0x009C，`.DATA` 顺延）。重新汇编后以汇编输出为准。

> 汇编器注意：`assembler/target/` 下的预编译 `assembler.exe` 可能落后于 `assembler/src/main.rs`（本次会话已用源码重编并重新生成 `spin.hex`）。若源码有更新，先 `cd assembler && cargo build --release` 再汇编。
