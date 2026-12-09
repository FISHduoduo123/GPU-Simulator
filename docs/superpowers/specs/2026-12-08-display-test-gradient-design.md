# display_test：全屏竖向插值渐变（替换 彩条）

日期：2026-12-08 · 状态：已批准（设计）

## 目标
把 `assembler/examples/display_test.asm` 的四个硬色带（红/绿/蓝/黄，各占 32 行）
替换为**全屏竖向渐变**：顶部纯红 → 底部纯黄，经过绿、蓝两个锚点，中间所有行按竖直方向逐行线性插值，无硬边。

## 已确认的决策
- 方案 A（整体渐变）：t = y/127，128 行连续过渡；y=127 为纯黄，不回绕。
- 逐行插值，不是逐像素：同一行 256 像素同色。
- 内核内用 FP16 指令做插值（HADD/HSUB/HMUL/HFMA/HCVT），不算编译期 LUT。
- 锚点（RGB565 展开值，8bit）：红 (248,0,0)、绿 (0,252,0)、蓝 (0,0,248)、黄 (248,252,0)；
  段锚点 t = 0, 1/3, 2/3, 1 → y≈0, 42.3, 84.7, 127（seg = 3y/127 ∈ [0,3]）。
- 直接覆盖 `display_test.asm`；保留 4 核各负责 32 行（核 k → 行 32k..32k+31）、tid 解码与 STR 填充结构不变。

## 算法（每行 1 次计算）
1. `seg = FP16(y) * (3/127)`（inv127 = 0x34B4 附近 fp16，编译期写死）
2. `i = HCVT(seg)`（f2i，RNE；127 为质数，seg 不会落在 x.5 处，无平局问题）
3. `f = seg − HCVT(i)`（i→f16 再相减）
4. 每通道 `a = LDR ARi+i`、`b = LDR ARi+i+1`（i∈[0,3]，表存 5 项、末项重复，i=3 时 b 有定义；seg≤3 且 f=0）
   `c = a + (b−a)·f` → HFMA(b−a, f, a)
5. `ri = HCVT(c)`（f2i），按 r5=c>>3 / g6=c>>2 / b5=c>>3 打包 `(r5<<11)|(g6<<5)|b5`，STR 填本行。

## 前置依赖：汇编器缺 f2i
`assembler/src/main.rs` 的 `fp_cvt` 把 HCVT 恒定编码为 func=0x7（i2f），ISA 表（docs/指令集表.md）规定 func=0x1000 为 f2i。
需给汇编器补 **f2i 形态**（建议新助记符 `HCVTF`，与 BRA/BRAF 的拆分风格一致），不动现有 `HCVT`=i2f 行为。

## .DATA 表（3×5 个半字）
- AR：248, 0, 0, 248, 248
- AG：0, 252, 0, 252, 252
- AB：0, 0, 248, 0, 0

## 不做
- 不改帧缓冲/显示外设/窗口；不做水平方向渐变；不提交构建产物（.hex 为 gitignore）。

## 验证
1. `cd assembler && cargo build --release`（+ 汇编器自检无误）
2. `cargo test`（若有汇编器单测，新增 f2i 编码用例）
3. `target\...\gpu.exe run assembler\examples\display_test.hex --cfg-base <编译产物给出的基址>`
4. step + `m` dump 帧缓冲，脚本校验：行 0=红、行 ~42=绿、~85=蓝、127=黄；行间 RGB565 偏差 ≤1 LSB；无越界写；DONE@正常周期数
5. `git add` 汇编器 + display_test.asm + 本文档，提交（用户确认后）
