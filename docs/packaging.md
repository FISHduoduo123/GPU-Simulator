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

## 5.1 动态几何包（命令区）

`build_package.py --dynamic` 打包动态几何变体（`components/dynamic_geo.py`）：几何放「命令区」，
CPU 每帧可改写。命令区布局（小端半字）——**各表地址按容量预留固定，与烘焙几何 n/m 无关**：

| 地址 | 字段 |
|---|---|
| 0x0007 | FACE_ATTR：MAX_FACES 半字，每面 flags（bit0 = 双面；bit2 = color-key，精灵透出后面已画内容）；容量预留 |
| 0x1000 | CMD_HDR：magic=0x444F（"Do"）、version=2、n_verts、n_faces、reserved×12（共 16 半字） |
| 0x1010 | CMD_VTX：容量 6*MAX_VERTS=384 半字 @0x1010..0x118F；每个顶点 6 半字 sx,sy,z,color,u,v（sx,sy,z 屏幕空间 int16，CPU 侧已投影，color=RGB565，u/v=fp16 纹理坐标）；烘焙数据紧凑放前 6n 半字，其后 0 填充至容量 |
| 0x1190 | CMD_FACE：容量 5*MAX_FACES=200 半字 @0x1190..0x1257；每个面 5 半字 i0,i1,i2,flags,tex_id（顶点索引引用顶点表；flags bit0 = 双面；bit2 = color-key（精灵背景烘焙成 0x0000，采样值 == 0 的像素跳过写入）；tex_id=0 顶点色，>=1 采样 TEX_<tex_id> 64×64 RGB565）；烘焙数据紧凑放前 5m 半字，其后 0 填充至容量 |
| 0x1258 | VSCR（6*MAX_VERTS）→ FACETAB（3*MAX_FACES）→ FACE_TEX（MAX_FACES）→ SCR（512）→ FRAME（1），地址随容量固定 |

MAX_VERTS=64 / MAX_FACES=40（SCR 布局约束：SRC[16..15+40) < SCR[60]，面循环计数 k 占 SCR[60]）。容量预留的意义：
运行时 CPU 可把完整容量几何（64 顶点 / 40 面）一次性写入命令区（写入范围 0x1000..0x1257），绝不覆盖紧随其后的
内核数据表（VSCR 固定从 0x1258 起）。SCR 中面循环计数 k 占 SCR[60]。

内核纹理分支：tex_id>=1 时按沿边插值 UV（tR/tL 公式，Gouraud 同构）→ 行内插值 → 逐像素**取模平铺**
（`ui = f2i(hmax(u,0)) & 63`，u/v 允许 >63 自动回绕；墙/flat 按世界坐标传即平铺）→
`tex[vi*64+ui]` 采样 TEX_<tex_id>（连续声明的 .DATA 表；TEX_1..TEX_N @ 0x1679+i*4096，紧随 FRAME）。
tex_id=0 仍走顶点色 Gouraud；纹理表未声明时整个纹理分支不发射。flags bit2 = color-key 时，
采样值 == 0x0000 的像素**跳过写入**（精灵透出后面已画内容；flags=0 的面零开销——热循环不分支）。
manifest 的 expected 追加 n_verts/n_faces；`docs/packaging.md` 纹理测试
`test_dynamic_geo.py` 的 TestDynamicGeoTexture 以砖墙向量（TEX_1）验收。

内核读取：读命令头 → 拷贝顶点 → VSCR（6×n，sx,sy,z,color,u,v）→ 转写面表 → FACETAB（3×索引）
→ painter_sort（按面数 m）→ 逐面填充（全顶点色 Gouraud，无 f>=8 平绿分支）。编译期把当帧几何
烤入 .hex（gpu run 单镜像即出真实画面）；运行时 CPU 改写命令区可逐帧换几何。
manifest 的 `expected` 追加 `n_verts` / `n_faces`（命令区几何金标）和 `cmd_region`：
动态包内所有数据表的固定地址金标（CMD_HDR / CMD_VTX / CMD_FACE / VSCR / FACETAB / FACE_TEX /
FACE_ATTR / SCR / FRAME；声明纹理时含 TEX_1..TEX_N），形如 `{"CMD_HDR": "0x1000", ..., "TEX_1": "0x1679", "TEX_5": "0x5679"}`。
FACE_ATTR 位于 .DATA 最前（0x0007），TEX_1 位于 FRAME 之后（FRAME+1，即 0x1679），固件运行时上传纹理请按
`expected.cmd_region.TEX_1` 寻址，不要硬编码。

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
