# Pipeline Studio —— 可视化渲染管线工作台

在浏览器里拖拽把渲染 pass 排成一条管线，点「运行管线」，立即看到**每个 pass 结束时的帧缓冲画面、实际执行的指令条数、以及生成的汇编**。这是这台模拟 GPU 的「玻璃盒」管线调试台：每个节点背后都是 pygen 真实生成的内核。

设计文档：[`docs/superpowers/specs/2026-12-26-visual-pipeline-studio-design.md`](../../docs/superpowers/specs/2026-12-26-visual-pipeline-studio-design.md)
实现计划：[`docs/superpowers/plans/2026-12-26-visual-pipeline-studio-v0.1.md`](../../docs/superpowers/plans/2026-12-26-visual-pipeline-studio-v0.1.md)

## 快速开始

```bash
# 在仓库根目录
python -m tools.pipeline_studio.server --port 0
# 输出形如：Pipeline Studio: http://127.0.0.1:54321/
```

用浏览器打开打印的地址即可（加 `--open` 自动打开）。服务只监听 `127.0.0.1`，无任何第三方依赖（Python 标准库 + sim3d 已有的 numpy）。

## 界面

- **左栏**：节点调色板。拖到画布，或点「添加」加入链尾。
- **中间**：画布。节点按顺序连成一条链（箭头方向即执行顺序）。可以拖动节点改变位置、用 `↑`/`↓` 按钮或拖放调整顺序、选中后按 `Delete` 删除。
- **右栏**：属性检查器。选中节点后显示该阶段帧缓冲大图、指令数与参数编辑。
- **底部**：阶段胶片栏，横向浏览每个阶段的画面。

顶部按钮：运行管线（`Ctrl+Enter`）、加载示例、导入/导出 JSON、清空画布。管线与节点位置自动保存在浏览器 `localStorage`，刷新页面不丢。

## 节点（v0.1）

| 节点 | 参数 | 说明 |
|---|---|---|
| 清屏 Clear | — | 16 线程协作把整张帧缓冲写 0（`fb.clear`） |
| 平直三角形 Flat Triangle | 三个顶点 `(x, y)`、RGB565 颜色 | `raster.flat_triangle`，顶点 y 排序 + fp16 边插值逐行填充 |
| 上屏 Refresh | — | 写控制端口 `0x0000 = 1`，**只能放在链尾** |

约束：管线是**首尾相接的线性链**，所有节点共用同一张 `0x8000–0xFFFF` 帧缓冲；参数在运行前校验，越界会定位到具体节点与字段。

## 统计口径

每个阶段显示的数字是 **sim3d 顺序解释器执行的指令条数，不是硬件周期**。界面上所有出现指令数的位置都标注了这一点。真实周期数需要接 Rust 周期精确模拟器，不在 v0.1 范围内。

## 产物

每次运行的结果按管线内容哈希缓存在 `work/pipeline/<runId>/`（已在 `.gitignore` 的 `work/` 中）：

- `pipeline.json` — 规范化后的管线
- `pipeline.asm` — 生成的多内核汇编（可在界面下载）
- `pipeline.hex` — 汇编产物（可在界面下载）
- `stage_<i>.png` — 每阶段帧缓冲快照
- `result.json` — 完整运行结果（缓存命中时直接复用）

相同内容（忽略节点 id 与画布位置）的管线不会重复执行。

## HTTP 接口

| 方法 路径 | 说明 |
|---|---|
| `GET /` | 单页应用 |
| `GET /api/palette` | 节点类型列表（含参数与缺省值） |
| `GET /api/example` | 内置示例管线 |
| `POST /api/run` | 运行管线，请求体为管线 JSON，返回逐阶段结果 |
| `GET /api/runs/<runId>/…` | 下载 `stage_<i>.png` / `pipeline.asm` / `pipeline.hex` / `pipeline.json` |

## 测试

```bash
python -m unittest discover -s tools/pipeline_studio/tests -t .
```

21 个测试覆盖：缓存哈希、节点校验与代码生成、多内核汇编与启动列表布局、逐阶段快照（与手写 `tri_flat` 逐半字 0 差异）、PNG 编码、HTTP 接口与路径防穿越。

## 已知限制（v0.1 有意不做）

- 仅线性链：无分支、无扇出、无多渲染目标；
- 节点即整段内核：无逐像素材质节点图、无自定义着色器语言；
- 指令数为顺序解释器口径，非硬件周期；
- 修改参数后需手动重新运行，无实时动画预览。
