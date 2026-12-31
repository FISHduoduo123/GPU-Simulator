# render3d —— GPU 图形渲染管线（Spin / Cube）

> 本文描述本目录内**现役**渲染管线的架构与实现要点（截至 2026-12）。
> 看懂本文即可读懂 `asm/kernels/*.asm`。更早期的设计文档已删除，历史版本可在 git 历史中查看。
> 硬件侧（显存映射、REFRESH/CLEAR 语义、Win32 显示线程）见 `../docs/display_spec.md`；
> GPU 指令集/微架构见 `../docs/ARCHITECTURE.md` 与 `../docs/指令集表.md`。

## 1. 这是什么

在自研的 16 线程（4×4 grid × 2×2 warp）SIMT GPU 上跑的**纯软件 3D 渲染管线**，分两层：

**Python 侧通用管线**（`py/`，pygen 组件驱动）：用 Python 组件（投影 / 光栅化 / 纹理 / Z 缓冲 / 帧循环）
组装出内核，pygen 生成 `.asm`——生成的内核汇编就是 GPU 的实际管线内核。能力一览：

| 组件 | 能力 |
|---|---|
| `proj.ortho` / `proj.persp` | 正交 / 透视投影（`hrecip` 求 1/z） |
| `raster.flat_triangle` | 平直着色三角形，可选 `depth` 走 Z 缓冲 |
| `raster.gouraud_triangle` | Gouraud 着色三角形（暂不支持 depth：寄存器压力见 §9） |
| `raster.textured_triangle` | 纹理映射三角形，可选 `depth` 走 Z 缓冲 |
| `zbuffer` | 4bit 深度 Z 缓冲（alloc/clear/write，8192 半字装下 256×128 像素） |
| `draw.line` / `lut` / `frame` / `fb` / `solid` | Bresenham 线框 / 旋转 LUT / 帧循环 / 显存控制 / 八棱锥实体 |
| `pipeline.frame` | 阶段可选的整帧组装（clear/rearm/tick/project/sort/cull/raster/refresh 编译期开关） |

所有光栅化组件内置屏幕裁剪（v0.5）；`solid.painter_loop(cull=True)` 内置背面剔除。

**动态几何（`components/dynamic_geo.py`）**：与静态（VT/FACETAB 写死 .DATA）相对，几何数据放
「命令区」（内存 0x1000 起，CPU 每帧写入），内核从命令区装载几何 → 画家排序 → 逐面填充。
命令区布局（v2，**容量预留**，各表地址与烘焙几何 n/m 无关）：
CMD_HDR（magic=0x444F/version=2/n_verts/n_faces，16 半字 @0x1000）→
CMD_VTX（6 半字/顶点：sx, sy, z, color, u, v——CPU 已投影屏幕空间；u,v 为 fp16 纹理坐标；
容量 6*MAX_VERTS=384 半字 @0x1010，烘焙数据紧凑放前 6n、其后 0 填充）→
CMD_FACE（5 半字/面：i0,i1,i2,flags,tex_id——tex_id=0 走顶点色 Gouraud，>=1 采样 TEX_<tex_id>；
容量 5*MAX_FACES=200 半字 @0x1190，烘焙数据紧凑放前 5m、其后 0 填充）→ VSCR @0x1258 起。
MAX_VERTS=64 / MAX_FACES=40；运行时写满容量（0x1000..0x1257）不会覆盖 VSCR 及后续内核表。
编译期把当帧几何烤入 .hex（gpu run 单镜像即出真实画面），运行时 CPU 改写命令区可逐帧换几何；
包 manifest 的 `expected.cmd_region` 给出各表固定地址金标（含 TEX_1 @0x1679，位于 FRAME 之后）。
**纹理分支**：tex_id 指向 .DATA 里的 64×64 RGB565 表（TEX_1..TEX_N，连续声明），内核沿边插值
u,v → 行内插值 → 逐像素采样（solid.draw_face_tex）；无纹理面或 tex_id=0 仍走顶点色 Gouraud。
参考模型：`verify/verify_dyngeo.py` 的 _fill_tex（与内核同构）。

**阶段可选性（`pipeline.frame`）**：组装一帧渲染管线时可按编译期开关选择阶段——
`pipeline.frame(k, tid, *, clear=True, rearm=True, tick=True, project=True, sort=True, cull=False, raster=True, refresh=True)`。
缺省值等于完整管线（清屏→重臂→帧计数→投影→排序→逐面填充→刷新），与显式组装逐字节一致。
`sort`/`raster` 依赖 `project`（违反抛 `BuildError`）；`clear=False` 做帧累积、`tick=False` 静态场景、`refresh=False` 离线渲染。

验证见 `py/tests/`（105 个测试全绿）与 `py/verify/`。

**手写参考内核**（`asm/kernels/`，golden 对拍基准）：

- **八棱锥**（`asm/kernels/spin.asm`，v6+）：双轴旋转 + Gouraud 填充，底面平绿
- **16 个小立方体**（`asm/kernels/cube.asm`）：4×4 网格、每格 1 个小方块（4 大区域，每区 4 个），
  各自单色、随帧旋转——同一管线的第二实例
- **16 个透视立方体**（`asm/kernels/cube_persp.asm`）：同一管线换**透视投影**（`proj.persp` 契约，
  d=128），4 排纵深（tz=288/224/160/96）远→近排列，近排屏幕更大、位置更低
- **较早的教学/验证内核**：`tetra.asm`（最小四面体）、`tri.asm`（单三角形 Gouraud）、`tri_flat.asm`（平直着色最小样例）

所有内核都跑在同一个显示管线上：**软件光栅化 → 0x8000..0xFFFF 显存 → REFRESH 信号 → Win32 GDI 窗口**。
没有硬件 3D 单元，一切（投影、排序、光栅、着色）都是普通整数/fp16 指令堆出来的。

目录结构：

```
render3d/
├── py/                    # Python 侧（pygen 组件驱动的通用管线）
│   ├── components/        # 管线部件：fb raster solid draw proj lut frame zbuffer pipeline dynamic_geo
│   ├── sim3d.py           # ISA 模拟器
│   ├── _workdir.py        # 测试用仓库内工作目录
│   ├── tests/             # 单元 + golden 测试（105 个）
│   └── verify/            # 参考模型验证脚本（verify_full / verify_cubes / verify_cube_persp / edge_check）
├── asm/
│   └── kernels/           # 手写参考内核（golden 对拍基准）
└── README.md
```

## 2. 构建与运行

汇编用 Rust 版（Python 版对宏标签有已知问题，勿用于这些内核）。先在 `assembler/` 目录汇编，再回到仓库根目录运行：

```bash
# 1) 汇编（在 assembler/ 目录下）
cd assembler
cargo run --release -- ../render3d/asm/kernels/spin.asm     ../render3d/asm/kernels/spin.hex      # 八棱锥
cargo run --release -- ../render3d/asm/kernels/cube.asm      ../render3d/asm/kernels/cube.hex      # 16 立方体
cargo run --release -- ../render3d/asm/kernels/cube_persp.asm ../render3d/asm/kernels/cube_persp.hex # 透视立方体
cargo run --release -- ../render3d/asm/kernels/tetra.asm     ../render3d/asm/kernels/tetra.hex     # 四面体（早期教学内核，tid0 分歧写法，未修）
cargo run --release -- ../render3d/asm/kernels/tri.asm       ../render3d/asm/kernels/tri.hex       # 单三角形 Gouraud
cargo run --release -- ../render3d/asm/kernels/tri_flat.asm  ../render3d/asm/kernels/tri_flat.hex  # 平直着色最小样例

# 2) 运行（回到仓库根目录；Win32 窗口模式，关窗即退出）
cargo run --release -- run render3d/asm/kernels/spin.hex
cargo run --release -- run render3d/asm/kernels/cube.hex
cargo run --release -- run render3d/asm/kernels/cube_persp.hex
cargo run --release -- run render3d/asm/kernels/tetra.hex
cargo run --release -- run render3d/asm/kernels/tri.hex
cargo run --release -- run render3d/asm/kernels/tri_flat.hex
```

- `--cfg-base` 缺省 `0x0001` 即可，无需显式传入
- `[最大周期]` 缺省不限（直到 done / 关窗退出）；想限帧数可传位置参数（如 `cargo run --release -- run render3d/asm/kernels/spin.hex 400000`）或 `--max-cycles N`
- `.hex` 不入库（`.gitignore`），改了 `.asm` 必须重新汇编
- `--trace` 可逐周期打印整机三表；`cargo run --release -- step render3d/asm/kernels/spin.hex` 可单步调试

## 3. 机器与帧模型

| 概念 | 说明 |
|---|---|
| 线程数 | 16（grid 4×4，warp 内 2×2，tid = by*8 + bx*4 + ty*2 + tx，线性 0..15） |
| 显示 | 256×128，RGB565，`addr = 0x8000 \| (x<<7) \| y`，y<128 |
| 控制寄存器 | `0x0000`：bit0 = REFRESH（0→1 边沿 → 刷新上屏），bit1 = CLEAR（未用） |
| 启动列表 | `0x0001` 起 6 个半字：`code, next, grid_x, grid_y, block_x, block_y` |
| 自链 | 两个内核的 `next_kernel` 都指向自己 → 每帧自动重启，`FRAME` 计数驱动动画 |
| 帧 = 一次 kernel 启动 | 一帧 = 1 次启动，跑完 FRAME++ 再次 self-launch |

帧内顺序（spin / cube 相同）：

```
 CLEAR(16线程协作写 0x8000..0xFFFF，每线程 2048 个半字，步长 16)
 → 0x0000 = 0              ；重臂 REFRESH（0→1 边沿才生效）
 → FRAME++（仅 tid==0，SEL + 条件执行，其余 tid 加 0）
 → 投影（各 warp 冗余算出相同的 sx/sy，无分歧）
 → 面 z 和降序（插入排序，全部 lane 冗余）
 → 逐面画（边插值式两次 Gouraud + span + RGB565 打包）
 → 每面结束一次 SYNC（保证画家算法顺序远→近）
 → 全部画完后一次 0x0000 = 1（REFRESH）→ DONE
```

## 4. 投影（fp16，RNE）

- 旋转角由帧号给出，走 LUT（`COSTAB/SINTAB`，64 项 fp16，θ=i·2π/64）：
  - Y 轴：`θ = frame & 63`（每帧 1 步）
  - X 轴：`φ = (frame>>1) & 63`（每 2 帧 1 步）
- 每个顶点：`x' = x·cosθ + z·sinθ`，`y' = y·cosφ − z₁·sinφ`（z₁ = z·cosθ − x·sinθ），全部 fp16
- 投影为正交投影：`sx = 128 + f2i(x')`，`sy = 64 − f2i(y')`（屏幕 y 向下为正，`OY=64`，`OX=128`）
- `f2i` = `HCVT(F2I)`，round-to-nearest-even
- 每个顶点带一个 z：`z = f2i(z₂) + 64`（+64 偏置使其**非负**，供后面整数画家排序直接用 16 位有符号减法比较）

**立方体平移**：cube.asm 在 fp16 域把 `(tx, ty)` 加进旋转结果之后再 `f2i`，`OFFTAB` 里 16 个 `(tx,ty)`（fp16，世界坐标、屏幕 y 向上为正）。

**透视投影（cube_persp.asm）**：旋转后在 fp16 域加入世界坐标 `(tx, ty, tz)` 得 `X/Y/Z`，再按 `proj.persp`
契约投影：`invZ = HRECIP(Z)`、`sx = OX + f2i(HFMA(X,d,0)·invZ)`、`sy = OY − f2i(HFMA(Y,d,0)·invZ)`，焦距
`d = 128.0`（fp16 常量 22528）；画家排序深度仍为 `f2i(Z)+64`。`OFFTAB` 每 cube 3 半字 `(tx,ty,tz)`，4 排纵深
tz=288/224/160/96 远→近排列（近排屏幕更大、更靠下）。全 4096 旋转姿态实测 Z∈[80,304]、sx∈[44,212]、
sy∈[45,124]，恒正无越界环绕。

## 5. 光栅化（每面）

顶点按 y 升序重排为 A(yA)/B(yB)/C(yC)（yA ≤ yB ≤ yC）：

1. **边参数**（fp16）：`invDy = HRECIP(yB−yA)` 等；`step = (x1−x0) × invDy`（直接乘，不再累计）
2. **两条边**：左边 = AB（row < yB）或 BC（row ≥ yB）；右边恒为 AC
3. **每行**：`xfL = xA + (row−yA)·stepAB`（或 `xB + (row−yB)·stepBC`）、`xfR = xA + (row−yA)·stepAC`——每行直接算，不跨行累计（fp16 加法误差不累积）
4. `f2i` 得整数端点；`xiL > xiR` 时交换（并连带交换左右端点色，保证换风向时颜色仍贴屏幕左右）
5. `span = xiR − xiL`，span == 0 的行跳过；`invSpan = 1/span`
6. **Gouraud**：端点色沿边 fp16 插值得本行左右色 cL/cR；行内 `c = cL + (cR − cL)·t`，t 从 0 按 `invSpan` 每像素累加
7. 打包 RGB565（每通道 HCVT 取整），`ST` 到 `0x8000|(x<<7)|y`

**面排序（画家算法）**：每面 `z = Σ zᵢ`（int16 加法回绕），14 或 12 面做插入排序（lane 冗余），从远到近逐面画。不做面内剔除，凸体/不相交体即正确。

## 6. 两个内核的差异

| | spin.asm | cube.asm |
|---|---|---|
| 顶点数 | 9（V0..V8：环 8 + 锥顶） | 8/cube × 16，共享 VTAB |
| 面数 | 14（8 侧面 Gouraud，6 底面平绿 0x07e0） | 12/cube × 16 |
| 颜色 | 顶点色（RGB565 → fp16 三通道） | 每面 `FACETCOL[f]` 基色（-Z 青 / +Z 红 / -X 绿 / +X 品红 / -Y 深蓝 / +Y 黄）× 顶点亮度 `LUM`（上顶点 1.0 / 下顶点 0.625），逐面写 VSCR 3 槽后 Gouraud 插值 → 平滑明暗渐变 |
| 平移 | 无（原点旋转） | `OFFTAB` 16 个 `(tx,ty)`，fp16 预加再投影 |
| 排序 | 全 14 面一把排 | 每 cube 内 12 面各自排序（cube 间不相交，无需全局排序） |
| 帧更新 | cube：`frame` / `frame>>1` | spin：同 cube |

spin 的旋转角速度相对 v6 翻倍（θ: `frame>>1`，φ: `frame>>2`）。

## 7. 显存/局部存储布局

- **`.DATA`（全局）**：VTAB/VT（顶点）、FACETAB（面索引绝对地址，`LDR` 直接读得到顶点地址，无需基址运算）、FACETCOL/LUM（cube 面基色表、顶点亮度档）、COSTAB/SINTAB、（cube）OFFTAB（OFFTAB 按面序）
- **`.kernel` 局部静态区**：`VSCR`（每顶点 `sx,sy,z,color` 共 4×n 半字，本帧重写）、`SCR`（512 半字工作区：`0..11/12`=SZ、`16..27`=SRC、`60`=面循环 k、`64..72`=xf/step/invDy、`73`=addrEnd、`76..78`=cR 暂存、`80..88`=CCOL、`90/91`=yA/yC、`92`=换边标志；cube 另用 `94`=cube 序号、`95/96`=tx/ty），`FRAME`（帧计数，原始整数语义）

## 8. 验证方法

模拟器是 ISA 级逐位符号执行器（fp16 走 numpy 语义），不跑真机也能逐像素对比：

```bash
python assembler/compiler/py/assembler.py render3d/asm/kernels/cube.asm render3d/asm/kernels/cube.hex
cd render3d/py/verify
python verify_full.py 0 1 2 ...     # spin：sim vs Python 参考模型，逐像素对比，差异=0
python verify_cubes.py 0 1 2 9 63   # cube：同上
python verify_cube_persp.py 0 7 ... # cube_persp：同上（现场汇编并自动解析 FRAME 地址，无硬编码）
# 注：verify_cubes.py 内 FRAME 的绝对地址写死（当前 0x031D）；改动 cube.asm 代码使 FRAME 偏移后需用汇编器输出的
# 符号表更新该常量，否则会往错误地址写初值、得到看似不一致的帧
# verify_cube_persp.py 每次运行现场汇编 cube_persp.asm 并从汇编器标签表解析 FRAME 地址，不存在过期 .hex/地址漂移问题
```

输出如 `frame0=0 帧号=1 指令=853821 参考像素=8096 模拟器非零=8096 差异=0`，结尾 `PASS`。
`frame0=N` 表示写入 FRAME 的初值（实际帧号 = N+1）。9 个角度帧全部 0 差异（2026-12）。

Rust 版汇编器与 Python 版逐字节一致（见 `assembler/README.md`）；`.hex` 不入库（`.gitignore`）。

**单元 + golden 测试**（仓库根目录运行，105 个全绿）：

```bash
python -m unittest discover -s render3d/py/tests -t .
```

## 8.1 真机等价性验证与管线包

Python 生成的内核除了 sim3d 逐像素对拍，还能在 Rust 真机上验证并打包：

- **`gpu run <prog> --dump-fb <输出文件>`**（无头模式）：不开窗，运行到 done / 首次 REFRESH /
  最大周期，把帧缓冲按显存地址序写成 `.hex` 镜像（`-` 表示 stdout）。
  真机帧缓冲与 sim3d 的 `M[0x8000:0x10000]` 逐半字可比。
- **`render3d/py/verify/verify_hw.py`**：自动对拍（默认八棱锥 + raster=False / cull=True /
  refresh=False），sim3d ↔ Rust 0 差异；**阶段 1 地基：新增 `--dump-fb` 前 sim3d 的 HFMA 舍入
  需与 Rust（f32 单次舍入）对齐**——已按规范 `fpu_spec.md` §3.2 修正（fma 助手与 sim3d 的
  HFMA 均用 f32 中间量单次舍入）。
- **`render3d/py/package/build_package.py`**：组装 → 对拍 → 打包产物
  `dist/pipeline/<name>/{<name>.hex, manifest.json, SHA256SUMS}`。打包前强制先过对拍。
- **`render3d/py/tests/test_hw_equivalence.py` / `test_package.py`**：进 CI 的等价性与产物完整性。

完整包格式规范见 `../docs/packaging.md`。

## 9. 已知限制

- **Gouraud 不支持 Z 缓冲**：像素循环峰值活跃 12 个寄存器 + Z 测试临时量超过 16 个物理寄存器，
  pygen spill 对循环携带值不收敛（已知局限）——`gouraud_triangle` 显式拒绝 `depth` 参数
- **Z 缓冲为 4bit（16 级深度）**：数值越大越近；深度精度有限，深度差超过 16 级的相交多边形仍可能错画
- **手写参考内核未升级**：`asm/kernels/*.asm` 仍是画家算法版本（含 cube_persp 透视版；裁剪/剔除/Z 缓冲只在 pygen 组件侧实现）
- **fp16 精度**：行内插值用 HFMA 链，极端长边会有 1–2 ulp 偏差；`f2i` 取 RNE
- **性能**：模拟器每帧约 0.85–1.2M 条指令，跑慢；真机上才是实时的
- 只写了所需指令子集的汇编器（见 `assembler/README.md`）

## 10. 相关文档

- 硬件显示规格（REFRESH/CLEAR 语义、Win32 blit）：`../docs/display_spec.md`
- GPU 微架构 / 指令集：`../docs/ARCHITECTURE.md`、`../docs/指令集表.md`
- 汇编器用法：`../assembler/README.md`
- pygen 生成器与管线组件 API：`../assembler/pygen/README.md`
