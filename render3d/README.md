# render3d —— 八棱锥线框（GPU 汇编内核，当前渲染流）

用本项目的 GPU 汇编内核在模拟器上渲染一个**双轴旋转的八棱锥线框**（八边形底面 + 八条侧棱，共 16 条边）：256×128 RGB565 屏，黑底，底面边绿色、侧棱红色。Y 轴（竖直轴）每帧 5.625° 整速、X 轴（俯仰）半速（φ = (frame>>1)·2π/64），形成持续翻滚。
当前内核：`kernels/spin.asm`（v5，2026-12-11，八棱锥 + 双轴旋转 + warp 分组画线）。

> 本文描述的是**当前生效的实现**，不是历史设计。旧版「tid0 单核画图」方案在本机 SIMT 语义下会死锁导致黑屏，已弃用（见下文「为什么没有 lane 分歧」）。
> 屏幕控制端口协议见仓库根 `docs/display_spec.md`；整机规则见根 README / `docs/ARCHITECTURE.md`。

## 一、每帧流水线（一帧 = 一次 kernel 启动，`next_kernel = spin` 自链）

```
        ┌───────────────────── spin 一帧 ─────────────────────┐
清显存   │ 16 线程（4 warp × 4 lane）协作，每人写 2048 个半字     │
(0x8000 │ 步长 16，tid 线性 id = by*8 + bx*4 + ty*2 + tx          │
 –0xFFFF)│                                                        │
SYNC ①  │ 全体 warp 到齐才继续（SYNC 释放 = 全体 Work 槽位到齐）  │
重臂     │ 全体 lane 写 0x0000 = 0（把 REFRESH 的 bit0 拉回 0）     │
投影     │ 每个 warp 冗余各算一份：查 COSTAB/SINTAB（θ=(frame&63)·2π/64）│
        │  Y 轴：x1 = x·cosθ+z·sinθ，z1 = z·cosθ−x·sinθ（θ=frame·2π/64）│
        │  X 轴：y2 = y·cosφ−z1·sinφ       （φ=(frame>>1)·2π/64，半速） │
        │  sx = 128 + f2i(x1)，sy = 64 − f2i(y2)（F2I 取 int，RNE）  │
        │  9 顶点坐标存内核局部 .space VSCR（sx/sy 交错 18 半字）  │
frame++ │ 仅 tid==0 的线程 FRAME+1（SEL 选 1/0，无分歧）           │
画边     │ 按 warp 分工画 16 条边（warp 内 4 lane 全程同步冗余执行）│
        │  warp0: v0→v1 v1→v2 v2→v3 v3→v4（底边 绿 0x07E0）       │
        │  warp1: v4→v5 v5→v6 v6→v7 v7→v0（底边 绿 0x07E0）       │
        │  warp2: v0→v8 v1→v8 v2→v8 v3→v8（侧棱 红 0xF800）       │
        │  warp3: v4→v8 v5→v8 v6→v8 v7→v8（侧棱 红 0xF800）       │
        │  （Bresenham：SEL 驱动 err，无 BRAF 长循环歧义）         │
SYNC ②  │ 全体 warp 到齐（保证边画完后再上屏）                     │
REFRESH  │ 全体 lane 写 0x0000 = 1（0→1 边沿 → 刷新；等值寄存器写 │
        │ 多次无副作用）                                          │
DONE     │ 全部 warp → Standby → 调度器链式启动下一帧（cfg1=0x0001）│
        └───────────────────────────────────────────────────┘
```

关键点：**一帧 ≈ 16.4k 周期**；`FRAME` 每帧 +1 → θ 每帧 5.625°（64 帧一圈）。

## 二、为什么没有 lane 级分歧

本机 SIMT = **每 warp 一个 PC**。`BRAF` 混合分支会：跳到目标地址、只使能满足条件的 lane、
其余 lane 在到达下一个 SYNC 前一直关闭；且本机没有 lane 级 reconvergence 标记。

初版「tid0 画图、其余跳过」在此语义下画图块**永远不会被执行**（ lane0 被关闭旁路），
导致 FB 全 0 → 黑屏（2026-12-11 定位修复）。所以 v3 的原则是：

1. **warp 内 4 个 lane 永远执行相同指令**（冗余算相同结果，写同址同值，无害）；
2. 需要「不同的活」时，**按 warp 分工**（warp 各有独立 PC，互不干扰）；
3. 只读/写都放在全 lane 统一执行的路径上（如 FRAME++ 用 SEL 无分歧谓词，REFRESH 全员写 1）。

## 三、内存布局（运行时）

| 地址 | 内容 |
|---|---|
| `0x0000` | 屏幕控制端口：bit0 REFRESH（0→1 上升沿 → 整屏重绘）、bit1 CLEAR（置黑）；本内核只用 bit0 |
| `0x0001` 起 | 启动列表区：每条 6 半字 = `code, next, grid_x, grid_y, block_x, block_y`；`spin` 自链（`next = 0x0001`） |
| `.DATA` 区 | `VT`（9 顶点 fp16：底面正八边形 y=-40、R=44 + 顶点 (0,48,0)）、`COSTAB/SINTAB`（θ = i·2π/64，i∈[0,63]） |
| 内核局部区 | `VSCR`（投影结果 8 半字）、`FRAME`（帧计数，原始整数语义） |
| `0x8000–0xFFFF` | 显存 = 256×128 RGB565，`addr = 0x8000 \| (x<<7) \| y`，y<128 |

`.CONFIG` 声明 grid 4×4 / warp 2×2，但**实际派发范围由 `cfg4/cfg5`（=block 上限 1,1）决定**，
恒为 2×2 = 4 个 block = 4 个 warp = 16 线程（kernel 的 tid 公式按此设计）。

## 四、文件

- `kernels/spin.asm` —— 当前内核（v5，八棱锥 + 双轴旋转）
- `kernels/tetra.asm` —— v1 静态线框内核，**仍是 tid0 分歧写法，存在同款分歧问题（未修）**
- `spin.hex` / `tetra.hex` —— 汇编产物（`.gitignore` 不入库；hex 会随源码改动需重新汇编）

## 五、构建 / 运行

```bash
# 1) 汇编（用 Rust 版；py 版对宏标签有已知问题，勿用）
cd assembler
cargo run --release -- ..\render3d\kernels\spin.asm ..\render3d\spin.hex

# 2) 运行（窗口模式；关窗即退出）
cargo run --release -- run render3d\spin.hex
# 默认最大周期 1,000,000（≈60 帧，跑完停在最后一帧）；
# 想看别的姿态可换更大/更小的值：cargo run --release -- run render3d\spin.hex 400000
```

- `--cfg-base` 默认即 `0x0001`（启动列表固定从地址 1 起），通常不用传。
- 注意：`run` 模式没有帧率锁定，全速跑完即停；想"持续动画"需要额外加呈现节流（窗口侧改 ~16ms sleep，未做）。
- `tetra.asm` 同理用 `--cfg-base 1`。

## 六、验收与排错

诊断示例（不弹窗）：

```bash
cargo run --release --example spin_check -- render3d/spin.hex   # 显存非零半字数 / 行预览
cargo run --release --example spin_trace -- render3d/spin.hex 60000   # 前 warp0 的 PC/寄存器轨迹
```

预期：`mem_nz` 在 100~500 量级波动（清屏→画线循环），PC 会离开清屏循环进入画图段并完成多帧。
若仍全黑：先确认汇编/hex 是改后重汇编的，再看 `--cfg-base` 是否为 0x0001，再查 `docs/display_spec.md`。

| 症状 | 排查 |
|---|---|
| 黑屏 | 先怀疑 hex 没重汇编 / cfg-base 错；再按 spin_trace 看 PC 是否困在清屏循环 |
| 有像素但不转 | FRAME 未递增（早期 v3 踩过：FRAME++ 误用了被宏覆写的 r5 作为 tid，θ 恒定 → 静态） |
| 窗口不动但很快结束 | 默认 1e6 周期上限；加大周期数或看"二、"里的帧率说明 |
| 边缺失/颜色错 | 查对应 warp 的内核分支（warp0..3 分配的边见上表）与 `VSCR` |

## 七、已知限制

- 无帧率锁定（CPU 全速，最终停在最后一帧）。
- 共享顶点像素由 2 个 warp 先后写，颜色由写入顺序决定（纯视觉，无害）。
- tid0/VSCR/FRAME/REFRESH 均整 lane 冗余——正确但不省功耗；要更省可让 4 warp 各算 1 个顶点 + 1 道 SYNC，目前不值得。
- `tetra.asm` 未移植到 v3 写法。
