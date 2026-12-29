# 管线包格式与真机加载约定

> 状态：2026-12-29 起，管线包 = 可分发的自包含 `.hex` 内存镜像 + `manifest.json` + `SHA256SUMS`。
> 打包脚本：`render3d/py/package/build_package.py`；真机加载用 `gpu run`。

## 1. 什么是管线包

把 pygen 渲染管线（`render3d/py/components/` + `pipeline.frame`）组装出来的内核，编译成**自包含的 `.hex` 内存镜像**——启动列表 + 数据区 + 指令区，`gpu run` 直接加载就能在真机模拟器上跑。包不依赖 Python、汇编器、模拟器源码，拿到 `.hex` 与 `manifest.json` 即可。

## 2. 目录结构

```
dist/pipeline/<name>/
├── <name>.hex       # 自包含内存镜像（启动列表 @0x0001 + 数据区 + 指令区）
├── manifest.json    # 包元数据与硬件契约（见 §3）
└── SHA256SUMS       # <name>.hex 的 SHA256（单行：<sha>  <name>.hex）
```

- `dist/` 不入库（`.gitignore`）；包为构建产物，由打包脚本生成。
- 打包**强制先过真机等价性对拍**（`verify_hw.py` 的 default 向量：sim3d ↔ Rust 0 差异），不通过则拒绝打包。

## 3. manifest.json 字段

| 字段 | 说明 |
|---|---|
| `name` | 包名（与文件名一致） |
| `version` | 包格式版本（当前 1） |
| `generated_by` | 生成器（pygen 版本 + 组件） |
| `isa` | 指令集契约：`gpu-24bit-v1`（24bit 编码，见 `docs/指令集表.md`） |
| `image.format` | `hex-memory-image`（`ADDR: w0 w1 …` 大端半字） |
| `image.cfg_base` | kernel 表基址 `0x0001`（启动列表固定从 0x0001 起，地址 0 保留给控制端口） |
| `image.launch_list` / `image.entry` | 启动列表与入口地址（`0x0001`） |
| `display.width/height` | 画面 256×128 |
| `display.format` | RGB565 |
| `display.addr` | 显存地址映射 `0x8000 \| (x<<7) \| y`（列优先） |
| `display.refresh` | `0x0000 bit0 rising edge`（REFRESH 上升沿上屏） |
| `expected.nonzero_pixels` | 金标：非零像素数（实测） |
| `expected.instructions` | 金标：单帧指令数（sim3d 实测） |
| `sha256` | `.hex` 的 SHA256 |

## 4. 真机加载与运行

```bash
# 直接跑（cfg-base 缺省 0x0001 即有效）
gpu run dist/pipeline/spin_octa/spin_octa.hex

# 无头导出帧缓冲（验证/自动化）
gpu run dist/pipeline/spin_octa/spin_octa.hex --dump-fb fb.hex

# 校验完整性
sha256sum dist/pipeline/spin_octa/spin_octa.hex   # 对照 SHA256SUMS
```

- 镜像自包含：加载后从 `0x0001` 启动列表取配置，`cfg-base` 恒为 `0x0001`（默认即可）。
- 画面只在 REFRESH 上升沿（写 `0x0000` bit0 0→1）上屏； CLEAR 为 bit1。
- 自链内核（`next_kernel=自己`）永不 DONE——`--dump-fb` 的停止条件是「首次 REFRESH」或 max-cycles，因此无头导出在首帧 REFRESH 后即停。

## 5. 硬件契约（钉死）

| 契约 | 值 | 权威文档 |
|---|---|---|
| 指令编码 | 24bit（op=I[23:20]，大端 2 半字镜像） | `docs/指令集表.md` |
| 镜像布局 | 保留区 0x0000（1 字）→ 启动列表 0x0001 起 → 全局数据区 → kernel 局部静态区 → 指令区 | `assembler/README.md` §2.2/§3 |
| cfg-base | 恒 `0x0001` | `assembler/README.md` §2.6 |
| 显存 | `0x8000–0xFFFF`，256×128 RGB565，`addr=0x8000\|(x<<7)\|y` | `docs/display_spec.md` |
| 控制端口 | `0x0000`：bit0=REFRESH（上升沿）、bit1=CLEAR（上升沿） | `docs/display_spec.md` §4 |
| FPU 舍入 | HFMA 等按 f32 中间量单次舍入（RNE） | `docs/core/fpu_spec.md` §3.2 |

## 6. 打包与验证流程

```bash
# 1) 生成（自动先对拍，再打包）
python render3d/py/package/build_package.py spin_octa

# 2) 真机验证（无头导出 + 人工/脚本比对）
gpu run dist/pipeline/spin_octa/spin_octa.hex --dump-fb fb.hex

# 3) 等价性对拍（sim3d ↔ Rust，0 差异）
python render3d/py/verify/verify_hw.py

# 4) CI 测试
python -m unittest discover -s render3d/py/tests -t .
```

打包产物 `dist/` 不入库；需要重打包时直接重跑脚本（幂等，`force` 覆盖已存在目录）。
