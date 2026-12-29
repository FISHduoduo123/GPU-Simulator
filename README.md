# GPU 模拟器 · GPU Simulator

用 **Rust（纯标准库、零第三方依赖）** 实现的 GPU **行为级模拟器**：逐周期建模 SIMT GPU 微架构，可运行、观察、验证。指令 24bit，权威字段见 [`docs/指令集表.md`](docs/指令集表.md)。

## 特性

- **行为级建模**：寄存器组、整数 ALU、FP16 浮点、译码线程核、BRU 分支收敛、PC、WCU、全局内存控制器——「组合逻辑 + 时钟上升沿提交」，可对齐单周期。
- **24bit 指令集**：寄存器/立即数/选择、整数、FP16 浮点、流控、访存、系统指令。
- **整机仿真**：全局调度器 + 4 个 warp 槽位（每 warp 4 核 + BRU + PC + WCU）+ 全局内存仲裁 + 跨 warp SYNC 栅栏。
- **可观性**：`--trace` 逐周期打印调度器 / 每 warp / 每核状态，适合教学、架构探索、指令集交叉验证。
- **渲染管线**：`render3d/` 用 Python 组件组装渲染内核 → 生成 `.asm` → 汇编成 `.hex` → 在 sim3d 与 Rust 真机上逐像素验证 → 打包成可分发管线包。

## 快速上手

### 直接使用预编译 exe

1. 下载 `gpu-v0.1.2-windows-x64.zip` 并解压，得到 `gpu.exe`。
2. 在 exe 所在目录打开终端（PowerShell 需加 `.\` 前缀）：

   ```powershell
   .\gpu.exe --help
   .\gpu.exe run D:\某路径\macro_out.hex
   ```

   > 双击 exe 会一闪而过——它是命令行程序，打印帮助后退出，属正常现象。

### 从源码编译

```bash
cargo build --release
.\target\x86_64-pc-windows-gnu\release\gpu.exe run <程序文件>
cargo run --release -- run <程序文件>    # 或直接这样跑
```

无 MSVC 时项目已内置 MinGW（`x86_64-pc-windows-gnu`）配置。

### 作为 Rust 库使用

`gpu_core` crate 的公开 API 即正式对外接口（`Gpu` / `Memory` / `Framebuffer` / `Scheduler` / `Wcu` / `Warp` / `GpuSystem` / `ThreadCore` / `RegFile` / `ALU` / `FPU` / `BRU` 及 `op` / `enc` / `enc_ldi`）：

```rust
use gpu_core::{Gpu, Memory};

let mem = Memory::new(0x10000);              // 64K 半字
// …载入程序镜像到 mem（Memory::write）
let mut gpu = Gpu::with_memory(mem, 0x0001); // 0x0001 = kernel 启动列表基址
let mut out = gpu.step(true);                // start 上升沿
while !gpu.done { out = gpu.step(false); }   // 逐周期推进
```

约定：Win32 窗口只属于 CLI（库不开窗）；不承诺 C ABI/FFI；0.x 期间破坏性变更记入 `docs/CHANGELOG.md`。

## 命令行

```bash
gpu run  <程序文件> [最大周期] [--cfg-base HEX] [--trace] [--fps N] [--max-cycles N] [--dump-fb 文件|-]
gpu step <程序文件> [周期数] [--cfg-base HEX]
```

- 程序文件：`.hex` 内存镜像（`地址: 字0 字1 …`）或汇编源文件（按首行是否含 `:` 判定）。
- 地址一律 16 进制；kernel 表基址缺省 `0x0001`（地址 0 保留给控制端口）。
- `run` 开 Win32 窗口（关窗即退出）；`step` 终端单步（`s` 下一周期 / `m` 打印内存 / `q` 退出）。
- `--dump-fb` 无头模式：不开窗，跑到 done / 首次 REFRESH / 最大周期，帧缓冲按显存地址序写成 `.hex`（`-` 表示 stdout）。
- 显存 `0x8000–0xFFFF` 映射 256×128 RGB565；写显存不上屏，写 `0x0000` 控制端口触发：bit0 REFRESH（上升沿）、bit1 CLEAR（上升沿）。
- 性能：用 `--release`（`[profile.release]` 已启用 LTO + `codegen-units=1`）；debug 慢一个数量级以上。

`--trace` 输出三张表的逐列含义见 [`docs/cli_output.md`](docs/cli_output.md)。

## 渲染管线（render3d）

- Python 组件（`render3d/py/components/`）组装内核 → `pygen` 生成 `.asm` → 汇编成 `.hex` → `sim3d`（Python ISA 解释器）逐像素对拍参考模型。
- 组件能力：正交/透视投影、平直/Gouraud/纹理三角形、4bit Z 缓冲、背面剔除、旋转 LUT、帧循环、显示控制。
- `pipeline.frame(k, tid, *, clear/rearm/tick/project/sort/cull/raster/refresh)`：编译期阶段开关，缺省 = 完整管线。
- 真机等价性：`verify_hw.py` 对拍 sim3d ↔ Rust（`gpu run --dump-fb`），默认八棱锥 0 差异。
- 管线包：`build_package.py` 产出 `dist/pipeline/<name>/{<name>.hex, manifest.json, SHA256SUMS}`。

```bash
python -m unittest discover -s render3d/py/tests -t .   # 94 个测试全绿
python render3d/py/verify/verify_hw.py                 # sim3d ↔ Rust 真机对拍
python render3d/py/package/build_package.py spin_octa  # 打包管线包
gpu run dist/pipeline/spin_octa/spin_octa.hex          # 真机加载运行
```

详见 [`render3d/README.md`](render3d/README.md) 与 [`docs/packaging.md`](docs/packaging.md)。

## 目录结构

```
GPU/
├── src/             # Rust 模拟器（lib + CLI）：regfile/alu/fpu/thread_core/bru/memory/system/gpu/display/main
├── assembler/       # 汇编编译器（Rust + Python 双实现，逐字节一致）+ pygen 生成器
├── render3d/        # 渲染管线：py/（components + sim3d + tests + verify + package）+ asm/（参考内核）
├── docs/            # 规格（core/warp/memory/gpu/）+ 指令集表 + 显示屏 + 管线包 + 架构总览
├── packaging/       # 发布打包脚本与说明
└── dist/            # 构建产物（不入库）
```

## 文档

[![GPU 架构总览（点击打开交互式版）](docs/diagrams/architecture_gpu.png)](docs/diagrams/architecture_gpu.html)

> 静态预览；点击打开交互式版本（缩放/平移/节点详情/8 步执行流演示）。

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — 架构总览 + 新会话接手路线（先读这份）
- [`docs/指令集表.md`](docs/指令集表.md) — 24bit 指令集权威字段表
- [`docs/cli_output.md`](docs/cli_output.md) — `--trace` 三表逐列含义
- [`docs/packaging.md`](docs/packaging.md) — 管线包格式与真机加载约定
- [`render3d/README.md`](render3d/README.md) — 渲染管线：组件、内核、验证、打包
- [`assembler/README.md`](assembler/README.md) — 汇编器用法
- [`docs/CHANGELOG.md`](docs/CHANGELOG.md) — 变更历史与裁决记录
- `docs/core/` `docs/warp/` `docs/memory/` `docs/gpu/` — 各模块规格
