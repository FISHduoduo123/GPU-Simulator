# 渲染管线包（.hex 产物 + 真机等价性验证）设计

- 日期：2026-12-29
- 状态：设计已获用户确认（落盘待审）
- 位置：`src/main.rs`（加无头导出）、新增 `render3d/py/verify/` 对拍脚本、新增 `render3d/py/package/`（打包）
- 相关文档：[指令集表](../../指令集表.md)、[display_spec](../../display_spec.md)、[render3d README](../../../render3d/README.md)、[pygen 设计](2026-12-24-pygen-render-pipeline-design.md)

## 1. 背景与目标

pygen 渲染管线（`components/` + `pipeline.frame`）已能生成 `.asm`，经汇编器得到 `.hex` 内存镜像，并在 Python 模拟器 `sim3d` 上与参考模型逐像素 0 差异。**但生成内核尚未在真机模拟器（Rust `gpu run`）上验证过**——sim3d 是 ISA 级 Python 解释器，`gpu run` 是逐周期 Rust 整机（调度器 + 4 warp + 全局内存 + SYNC + 显示控制端口）。

目标分两阶段：

1. **阶段 1（地基）——真机等价性验证**：让 Rust 模拟器能无头跑完并导出帧缓冲，证明「pygen 生成 → 汇编 → Rust 真机」与「sim3d」逐半字一致。
2. **阶段 2（产物）——管线包**：把验证过的内核打包成自包含 `.hex` + `manifest.json` + 校验和，附加载/运行约定文档，供真机直接 `gpu run`。

## 2. 决策记录（用户确认）

| # | 问题 | 裁定 |
|---|---|---|
| D1 | 包的形态 | 可分发的 `.hex` 产物包（含 manifest），非可复用框架库 |
| D2 | 地基 | 先补真机等价性验证，再打包 |
| D3 | 无头导出方式 | `gpu run <prog> --dump-fb <输出文件>` 选项（不开窗、跑到 done、导出帧缓冲；输出文件写 `-` 表示 stdout）；非 Rust 测试 |
| D4 | 验证向量 | 默认 spin 管线（八棱锥）+ 若干 `pipeline.frame` 阶段开关组合（raster=False、cull=True 等代表组合） |
| D5 | manifest 格式 | JSON（机器可读），配 `.hex` 与 SHA256 |

## 3. 关键事实（实地核对）

- **显示映射**：显存 `0x8000–0xFFFF`，`addr = 0x8000 | (x<<7) | y`（x=addr[14:7]、y=addr[6:0]，列优先）。REFRESH（`0x0000` bit0 上升沿）做 `px[y*256+x] = mem[0x8000|(x<<7)|y]`（列优先→行主序转置）。
- **sim3d 对拍口径**：`collect_sim_fb` 收集 `M[0x8000:0x10000]` 为 `{addr: value}`。Rust 帧缓冲按同一 addr 序重建（`x=(addr-0x8000)>>7, y=(addr-0x8000)&0x7F, v=px[y*256+x]`）即与 sim3d 的 mem 逐半字可比（REFRESH 是双射）。
- **无头可行性**：`DisplayWindow::open()` 在窗口创建失败时返回 `None` 静默降级；`Gpu::with_memory(Memory, cfg_base)` + `step()` 是纯库 API（`lib.rs` 已 `pub use`），无平台依赖。
- **工具链**：`.cargo/config.toml` 固定 MinGW 目标 `x86_64-pc-windows-gnu`，`gpu.exe` 可 `cargo build --release` 产出；汇编器 Rust/Python 双实现已验证逐字节一致。
- **现有验证链**：手写内核（spin/cube/cube_persp）在 sim3d 与 Python 参考模型 0 差异；pygen 默认管线 == 手写 spin（test_spin 0 差异）。**缺的一环 = sim3d ↔ Rust 真机**。

## 4. 阶段 1：真机等价性验证

### 4.1 `gpu run --dump-fb`（src/main.rs，唯一 Rust 改动）

新增 `--dump-fb <输出文件>` 选项（与 `--cfg-base`/`--max-cycles`/`--trace` 同层解析；`--dump-fb -` 写 stdout）：

- 行为：不开显示窗（跳过 `win32_display::DisplayWindow::open()`，`display` 为 `None`），载入镜像 → `Gpu::with_memory` → `step(start=…)` 循环。
- **停止条件（三者先到先停）**：① `out.done` 为真；② 帧缓冲首次被 REFRESH（`is_dirty()` 为真，且进入循环前先 `take_dirty()` 取走 `Framebuffer::new()` 的初始 dirty）；③ 达到 `--max-cycles`。
- 之所以需要 ②：生成的 spin 内核 `next_kernel=spin`（自链动画），Rust 的 done 判定是 `cfg[1]==0`，自链内核永远不 done——不设 REFRESH 停止条件会死循环。默认 spin 向量在首帧末尾 REFRESH 后立即停，捕获的正是第一帧。
- 结束时把**帧缓冲**按显存 addr 序导出：对 `addr ∈ 0x8000..0xFFFF`，`x=(addr>>7)&0xFF, y=addr&0x7F`，取 `g.display.get(x, y)`，输出 `.hex` 镜像格式（`8000: v v …`，每行 8 半字，大写 4 位十六进制，与 `Memory::dump_hex` 同构）。
- 与 `run` 的其它行为（`--cfg-base` 缺省 1、`--max-cycles`、非 TTY 不阻塞）保持一致；`--dump-fb` 隐含无窗。
- `gpu.exe` 路径：`cargo build --release` 产物在 `target/x86_64-pc-windows-gnu/release/gpu.exe`（见 `.cargo/config.toml` 固定 MinGW 目标）。
- 不改动 `Gpu`/`Framebuffer`/`display.rs` 任何逻辑——只在 `main.rs` 的 `run_device` 里加分支与导出函数。

### 4.2 对拍脚本 `render3d/py/verify/verify_hw.py`

- 对每个验证向量：
  1. 用 pygen 组装内核（`components` + `pipeline.frame`）→ `emit()` → 写 `.asm` → 汇编器（Rust 或 Python 均可，逐字节一致）→ `.hex`。
  2. **sim3d 侧**：`run_frame` 跑到 done，`collect_sim_fb` 得 `{addr: value}`。
  3. **Rust 侧**：`gpu run <hex> --dump-fb <out>`（用已编译的 `target/.../gpu.exe`，或 `cargo run --release -- run …`），解析导出的 `.hex` 得 `{addr: value}`。
  4. 逐半字比对，差异必须为 0。
- 验证向量（D4）：
  - `pipeline.frame` 默认（八棱锥，等价手写 spin）——主向量；
  - `pipeline.frame(raster=False)`（空白，校验 clear+refresh 路径）；
  - `pipeline.frame(cull=True)`（背面剔除，画面应与默认一致）；
  - `pipeline.frame(refresh=False)`（不上屏：无 REFRESH → 触发不了停止条件 ②，靠 `--max-cycles` 上限停；断言「Rust 帧缓冲全黑」，不与 sim3d 的 mem 比较）。
- 脚本输出每向量 `PASS/FAIL` 与差异计数；退出码反映结果。

### 4.3 测试 `render3d/py/tests/test_hw_equivalence.py`

- 复用 verify_hw 的对拍逻辑，断言默认 spin 向量 sim3d ↔ Rust 0 差异（至少 1 个向量进 CI；其余向量在 verify 脚本里跑全）。
- Rust 二进制缺失时 `skipTest`（不阻塞纯 Python 测试）。

## 5. 阶段 2：管线包

### 5.1 打包脚本 `render3d/py/package/build_package.py`

- 输入：内核构建函数（默认 = `pipeline.frame` 默认八棱锥；可传阶段开关组合）。
- 产物（写到 `dist/pipeline/<name>/`）：
  - `<name>.hex`——自包含内存镜像（启动列表 + 数据 + 指令）；
  - `manifest.json`——见 §5.2；
  - `SHA256SUMS`——`.hex` 的 sha256。
- 打包前**强制先跑阶段 1 对拍**（默认向量），不通过则拒绝打包。

### 5.2 manifest.json 字段

```json
{
  "name": "spin_octa",
  "version": 1,
  "generated_by": "pygen v0.7 + components/pipeline.frame",
  "isa": "gpu-24bit-v1",
  "image": {
    "format": "hex-memory-image",
    "cfg_base": "0x0001",
    "launch_list": "0x0001",
    "entry": "0x0001"
  },
  "display": {
    "width": 256, "height": 128, "format": "RGB565",
    "addr": "0x8000 | (x<<7) | y",
    "refresh": "0x0000 bit0 rising edge"
  },
  "expected": { "nonzero_pixels": 0, "instructions": 0 },
  "sha256": "…"
}
```

- `expected` 由对拍时实测填入（非零像素数、指令数），作为包的"金标"；上面 JSON 里的数字是格式示例，打包时写入实测值。
- `isa`/`image`/`display` 钉死硬件契约（指令集 24bit v1、镜像布局 cfg-base=1、显示协议 v2）。

### 5.3 文档

- 新增 `docs/packaging.md`：包格式、manifest 字段、真机加载/运行约定（`gpu run <pkg>/<name>.hex`，cfg-base 恒 1）、校验方法。
- `packaging/README.md` 增补「管线包」一节（指向 docs/packaging.md）。
- `render3d/README.md` 增补「管线包与真机运行」小节。

## 6. 测试与验收

- **阶段 1**：`verify_hw.py` 各向量 sim3d ↔ Rust 0 差异；`test_hw_equivalence.py` 进 CI（Rust 缺失则 skip）。
- **阶段 2**：`build_package.py` 产出 `.hex` + `manifest.json` + `SHA256SUMS`；`gpu run` 能加载 manifest 指定的 `.hex` 并 REFRESH 上屏；manifest 的 `expected` 与实测一致。
- 现有 87 测试保持全绿；新增 `test_hw_equivalence.py`（Rust 二进制缺失时 skip，仍计入 Ran 数），测试总数以实际为准并同步 `render3d/README.md` 与 `docs/CHANGELOG.md`。

## 7. 非目标

- 不做框架库/可复用组件导出（D1 已裁定为产物包）。
- 不做多内核/多阶段编排包（单内核单 `.hex` 起步）。
- 不改 `Gpu`/`Framebuffer`/`display.rs`/汇编器/pygen 核心逻辑（`--dump-fb` 只在 `main.rs` 加分支）。
- 不做真机固件烧录（本仓库的"真机"= Rust 模拟器；物理硬件不在范围）。
- 不做纹理/Z 缓冲管线的打包（那些组件尚未接入 `pipeline.frame`，属后续）。
