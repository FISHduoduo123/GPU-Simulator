# display_test 竖向插值渐变 — Implementation Plan

> **For agentic workers:** inline execution; checkboxes `[ ]` for steps.

**Goal:** `assembler/examples/display_test.asm` 从「4 条硬色带」改为全屏竖向插值渐变（红→绿→蓝→黄锚点，y/127 归一，seg=3y/127∈[0,3]），每行内核内 FP16 算一次颜色。

**Architecture:** 汇编器补 HCVTF(f2i, func=0x8) 助记符（spec 已有 func=1000 定义，缺编码器）；display_test.asm 每核 32 行，行内先整数算 i=floor(3y/127) 与 r=3y−127i，fp16 算 f=r/127，每通道 c=a+(b−a)·f，HCVTF 回整数，拼 RGB565；每像素复用行颜色。

**Tech Stack:** Rust 模拟器（assembler/、src/fpu.rs）、FP16、assembler 单测。

## 文件结构
- 修改 `assembler/src/main.rs`：新增 `HCVTF` 助记符（f2i，func=0x8），`HCVT` 保持 i2f（func=0x7）向后兼容；更新 `KNOWN_MNEMONICS` 与编码分发表；新增单测验证编码（含旧 HCVT 不变）。
- 修改 `assembler/examples/display_test.asm`：重写为渐变渐变内核。
- 不改 `src/fpu.rs`（f2i 已实现，func=0x8，HCVT_F2I 已导出）。

## 约定/常量
- 锚点（8bit→展开原生 5/6/5 位值）：红(31,0,0)、绿(0,63,0)、蓝(0,0,31)、黄(31,63,0)；AR=31,0,0,31,31；AG=0,63,0,63,63；AB=0,0,31,0,0（末项重复，i=3 时 b 有定义；seg≤3 且 f=0）
- fp16 位型：1/127 = 0x2008；0 = 0x0000；i2f/HCVT 用于整数→半字
- 地址：`addr = 0x8000 | (x<<7) | y`（256×128 RGB565 列优先，`FB_W=256`，与 display.rs 一致）
- 4 核各负责 32 行：.CONFIG warp_thread_x=2 warp_thread_y=2（与 bresenham 同构）；核 k → r1 = (tid>>8) + 2*(tid&255) → start = k*32，end = start+32

### Task 1: 汇编器补 HCVTF (f2i)
- [ ] Step 1: 写失败单测：`encode_instr("HCVTF r1 r2")` 期望 word 的 func=0x8（op=0x5, f3=0, f4=0, f5=0x8）；`HCVT` 仍 func=0x7
- [ ] Step 2: 运行 `cargo test -p assembler`（或对应 crate）确认失败
- [ ] Step 3: 加 `fp_cvt(op, line, func)` 参数化；新增 `"HCVTF" => fp_cvt(op, line, 0x8)`；`HCVT` 保持 0x7；KNOWN_MNEMONICS 加 `"HCVTF"`
- [ ] Step 4: 测试通过；`docs/指令集表.md` 加一行（可选，HCVT func=1000=f2i 已在表内）

### Task 2: 重写 display_test.asm
- [ ] Step 1: tid 解码 → k；start=k*32，end=start+32
- [ ] Step 2: 行预计算：`r3=127,r4=254,r5=381,r8=3,r7=0x2008,r14=1,r0=0,r6=256,r10=0x8000`
  - `MUL r9 r2 r8`（y*3）→ 三次 SUB/SEL 出 i（≥127/≥254/≥381），`MUL r11 r13 r3`，`SUB r9 r9 r11`（r=y*3−127i）
  - `HCVT r11 r9`（i2f）→ `HMUL r11 r11 r7`（f=r/127）
- [ ] Step 3: 三通道：LDR base 表（AR/AG/AB label + i/i+1）→ HSUB d → HFMA c = d*f+ca → `HCVTF` f2i → 写 r3/r4/r5
- [ ] Step 4: pack：`SHL r11 r3 11 | SHL r8 r4 5 | SHL r? r5` → OR → 存 r12 (pixel)；内层 x 0..255 `STR r12 r9 r0` 地址 `0x8000|(x<<7)|y`
- [ ] Step 5: 行循环 y++ 直到 end；DONE
- [ ] Step 6: 汇编器构建 + 编译：`cargo run --bin assembler -- assembler/examples/display_test.asm`（确认 .hex 生成，无 error）

### Task 3: 验证
- [ ] Step 1: `gpu.exe run` 打开窗口目检（用户可见）+ step 单步或截帧脚本确认 y=0 红、y=42/85 过渡、y=127 黄
- [ ] Step 2: 帧缓冲导出（或 PNG）检查 128 行渐变，相邻行过渡平滑无跳变
- [ ] Step 3: `cargo test` 全绿
- [ ] Step 4: 提交

## Self-Review
- Spec 覆盖：全屏竖向插值（Task2）✓；FP16 内核内运算 ✓；4 核各 32 行保留 ✓；打包 RGB565 ✓；汇编器 f2i ✓（Task1）
- 无占位符；所有寄存器/常量已钉死；地址公式与 display.rs 一致
