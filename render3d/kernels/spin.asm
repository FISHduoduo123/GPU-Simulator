// render3d / kernels/spin.asm — v2：旋转三棱锥（自链循环）
// 流程（每帧 = 一次 kernel 启动，next_kernel=spin 自链）：
//   全 16 线程协作清显存 0x8000–0xFFFF（tid 线性 id = by*8+bx*4+ty*2+tx，每线程 2048 半字）
//   → tid0：写 0x0000=0 重臂 REFRESH；查 _COSTAB/_SINTAB（θ = (frame&63)·2π/64）
//      绕 Y 轴旋转 4 顶点 x' = x·cosθ + z·sinθ（y 不变），正交投影 sx = OX + f2i(x')，sy = OY − y
//   → tid0：Bresenham 画 6 条边
//   → tid0：写 0x0000=1（REFRESH，整帧上屏），frame++（纯整数，原位 +1）
// 其余 15 线程在 SYNC 处等待，全员 DONE 后 GPU 自动链式启动下一帧。
// 约定：r0 = 0；LDR/STR 偏移只能是寄存器；BRAF 条件码 0=EQ / 1=NE / 2=LT / 3=GT
//       HCVT func = 8 为 f2i；HFMA = a*b+c；VT/_COSTAB/_SINTAB 为 .half 全局数据

.DEFINE
.define F2I 8           // HCVT 方向：fp16 -> int
.define OX  128         // 屏幕中心 x
.define OY  64          // 屏幕中心 y

// ===== 宏：旋转 + 投影一个顶点（tid0 用）=====
// 入参：xo/yo/zo = VT 中该顶点的半字偏移；so/so1 = VSCR 写入偏移
// 依赖（入参寄存器）：r3 = cosθ（fp16）、r4 = sinθ（fp16）、r11 = OX、r12 = OY、r0 = 0
.macro _rot_pt_(xo, yo, zo, so, so1)
    LDI r13 VT
    LDI r14 \(xo)
    LDR r5 r13 r14      // x (fp16)
    LDI r14 \(zo)
    LDR r6 r13 r14      // z (fp16)
    HFMA r7 r5 r3 r0    // x*cos + 0
    HFMA r7 r6 r4 r7    // z*sin + x*cos
    HCVT r8 r7 F2I      // x' → int（RNE）
    ADD r8 r8 r11       // sx = OX + x'
    LDI r14 \(yo)
    LDR r5 r13 r14      // y (fp16)，不旋转
    HCVT r10 r5 F2I     // y → int
    SUB r10 r12 r10     // sy = OY - y
    LDI r13 VSCR
    LDI r14 \(so)
    STR r8 r13 r14      // VSCR[so]  = sx
    LDI r14 \(so1)
    STR r10 r13 r14     // VSCR[so1] = sy

// ===== 宏：Bresenham 画一条边（与 tetra.asm 相同，标签按实例唯一化）=====
.macro _edge_draw_(o0, o1, o2, o3, color)
    LDI r15 VSCR
    LDI r14 \(o0)
    LDR r9  r15 r14      // x0
    LDI r14 \(o1)
    LDR r10 r15 r14      // y0
    LDI r14 \(o2)
    LDR r11 r15 r14      // x1
    LDI r14 \(o3)
    LDR r12 r15 r14      // y1
    SUB r13 r11 r9       // dx = x1 - x0
    LDI r14 0xFFFF       // -1
    LDI r15 1
    SEL r1 r14 r15 2     // sx = dx<0 ? -1 : 1   (cond 2 = LT)
    SUB r14 r0 r13       // -dx
    SUB r15 r13 r0       // dx
    SEL r2 r14 r15 2     // ax = |dx|
    SUB r13 r12 r10      // dy = y1 - y0
    LDI r14 0xFFFF
    LDI r15 1
    SEL r3 r14 r15 2     // sy = dy<0 ? -1 : 1
    SUB r14 r0 r13       // -dy
    SUB r15 r13 r0       // dy
    SEL r4 r14 r15 2     // ay = |dy|
    SUB r8 r2 r4         // err = ax - ay
DRAW_LOOP:
    LDI r14 7
    SHL r15 r9 r14       // x << 7
    OR  r15 r15 r10      // | y
    LDI r14 0x8000
    OR  r15 r15 r14      // addr = 0x8000 | (x<<7) | y
    LDI r14 \(color)
    STR r14 r15 r0       // 写像素
    ADD r14 r8 r8        // e2 = 2*err
    ADD r15 r14 r4       // t1 = e2 + ay
    SUB r15 r15 r0       // flags: GT ⇔ t1 > 0
    SEL r5 r4 r0 3       // sel_ay = GT ? ay : 0
    SEL r6 r1 r0 3       // sel_sx = GT ? sx : 0
    SUB r8 r8 r5         // err -= sel_ay
    ADD r9 r9 r6         // x   += sel_sx
    SUB r15 r14 r2       // t2 = e2 - ax      → flags: LT ⇔ t2 < 0
    SEL r5 r2 r0 2       // sel_ax = LT ? ax : 0
    SEL r6 r3 r0 2       // sel_sy = LT ? sy : 0
    ADD r8 r8 r5         // err += sel_ax
    ADD r10 r10 r6       // y   += sel_sy
    LDI r7 1
    SUB r5 r9 r11        // x - x1
    SEL r5 r7 r0 0       // xeq = EQ?1:0      (cond 0 = EQ)
    SUB r6 r10 r12       // y - y1
    SEL r6 r7 r0 0       // yeq = EQ?1:0
    AND r5 r5 r6         // done = xeq & yeq
    SUB r15 r5 r0        // flags: NE ⇔ done≠0
    BRAF EDGE_DONE 1     // 到终点 → 跳出本边
    BRA DRAW_LOOP 0      // 继续
EDGE_DONE:

.DATA
// 顶点（fp16，y 向上；VT 与 tetra 相同）：
// A(0,52,0)  B(-56,-36,40)  C(52,-44,28)  D(18,-12,-52)
VT : .half 0.0, 52.0, 0.0, -56.0, -36.0, 40.0, 52.0, -44.0, 28.0, 18.0, -12.0, -52.0
// cos/sin LUT，θ = i * 2π/64，i = frame & 63（fp16，由 numpy float16 取整）
COSTAB: .half 1.0, 0.9951171875, 0.98095703125, 0.95703125, 0.923828125, 0.8818359375, 0.83154296875, 0.77294921875, 0.70703125, 0.63427734375, 0.5556640625, 0.471435546875, 0.382568359375, 0.290283203125, 0.195068359375, 0.0980224609375, 0.0, -0.0980224609375, -0.195068359375, -0.290283203125, -0.382568359375, -0.471435546875, -0.5556640625, -0.63427734375, -0.70703125, -0.77294921875, -0.83154296875, -0.8818359375, -0.923828125, -0.95703125, -0.98095703125, -0.9951171875, -1.0, -0.9951171875, -0.98095703125, -0.95703125, -0.923828125, -0.8818359375, -0.83154296875, -0.77294921875, -0.70703125, -0.63427734375, -0.5556640625, -0.471435546875, -0.382568359375, -0.290283203125, -0.195068359375, -0.0980224609375, -0.0, 0.0980224609375, 0.195068359375, 0.290283203125, 0.382568359375, 0.471435546875, 0.5556640625, 0.63427734375, 0.70703125, 0.77294921875, 0.83154296875, 0.8818359375, 0.923828125, 0.95703125, 0.98095703125, 0.9951171875

SINTAB: .half 0.0, 0.0980224609375, 0.195068359375, 0.290283203125, 0.382568359375, 0.471435546875, 0.5556640625, 0.63427734375, 0.70703125, 0.77294921875, 0.83154296875, 0.8818359375, 0.923828125, 0.95703125, 0.98095703125, 0.9951171875, 1.0, 0.9951171875, 0.98095703125, 0.95703125, 0.923828125, 0.8818359375, 0.83154296875, 0.77294921875, 0.70703125, 0.63427734375, 0.5556640625, 0.471435546875, 0.382568359375, 0.290283203125, 0.195068359375, 0.0980224609375, 0.0, -0.0980224609375, -0.195068359375, -0.290283203125, -0.382568359375, -0.471435546875, -0.5556640625, -0.63427734375, -0.70703125, -0.77294921875, -0.83154296875, -0.8818359375, -0.923828125, -0.95703125, -0.98095703125, -0.9951171875, -1.0, -0.9951171875, -0.98095703125, -0.95703125, -0.923828125, -0.8818359375, -0.83154296875, -0.77294921875, -0.70703125, -0.63427734375, -0.5556640625, -0.471435546875, -0.382568359375, -0.290283203125, -0.195068359375, -0.0980224609375

.kernel spin :
.CONFIG
grid_x = 2
grid_y = 2
warp_thread_x = 2
warp_thread_y = 2
next_kernel = spin

VSCR: .space 8             // sx/sy 交错：A(0,1) B(2,3) C(4,5) D(6,7)
FRAME: .half 0             // 帧计数器（raw bits，整数语义，仅整数指令访问）

    LDI r0 0
    // ---- 阶段 0：16 线程协作清显存 0x8000..0xFFFF（每线程 2048 半字，步长 16）----
    MOV r13 1            // warp_thread_id，x 高 8 位 / y 低 8 位
    LDI r14 0xFF
    AND r1 r13 r14       // ty = packed & 0xFF
    LDI r14 8
    SHR r2 r13 r14       // tx = packed >> 8
    MOV r3 3             // block_x_id
    MOV r4 4             // block_y_id
    LDI r14 1
    SHL r1 r1 r14        // ty*2
    LDI r14 2
    SHL r3 r3 r14        // bx*4
    LDI r14 3
    SHL r4 r4 r14        // by*8
    ADD r5 r2 r1         // tx + ty*2
    ADD r5 r5 r3         // + bx*4
    ADD r5 r5 r4         // + by*8  → 线性 id 0..15

    LDI r6 0x8000
    ADD r6 r6 r5         // 起始地址 = 0x8000 + tid
    LDI r7 0             // i
    LDI r8 2048          // 每线程迭代次数
CLEAR_LOOP:
    STR r0 r6 r0
    LDI r15 16
    ADD r6 r6 r15
    LDI r15 1
    ADD r7 r7 r15
    SUB r9 r7 r8
    BRAF CLEAR_DONE 0    // i == 2048 → 结束
    BRA CLEAR_LOOP 0
CLEAR_DONE:
    SYNC                 // 全部 16 线程清显存完毕后再进入 tid0 分支（防 tid0 先画完别人还没清完）

    // ---- tid0 判断（其余 15 线程直接跳到 SYNC）----
    SUB r13 r5 r0
    BRAF NOT_TID0 1      // ≠0 → 跳过
    // ---- 以下仅 tid0 执行 ----
    // 1) 重臂 REFRESH（bit0 写回 0，帧末写 1 才构成上升沿）
    STR r0 r0 r0         // 0x0000 = 0
    // 2) idx = frame & 63，查 LUT
    LDI r13 FRAME
    LDR r9 r13 r0        // frame（raw bits，整数语义）
    LDI r14 63
    AND r10 r9 r14       // idx
    LDI r13 COSTAB
    LDR r3 r13 r10       // cos θ
    LDI r13 SINTAB
    LDR r4 r13 r10       // sin θ
    LDI r11 OX
    LDI r12 OY
    // 3) 旋转 + 投影 → VSCR
    _rot_pt_(0, 1, 2, 0, 1)     // A
    _rot_pt_(3, 4, 5, 2, 3)     // B
    _rot_pt_(6, 7, 8, 4, 5)     // C
    _rot_pt_(9, 10, 11, 6, 7)   // D
    // 4) frame++
    LDI r13 FRAME
    LDR r9 r13 r0
    LDI r14 1
    ADD r9 r9 r14
    STR r9 r13 r0
    // 5) 画 6 条边
    _edge_draw_(0, 1, 2, 3, 0xF800)   // A→B 红
    _edge_draw_(0, 1, 4, 5, 0x07E0)   // A→C 绿
    _edge_draw_(0, 1, 6, 7, 0x001F)   // A→D 蓝
    _edge_draw_(2, 3, 4, 5, 0xFFE0)   // B→C 黄
    _edge_draw_(2, 3, 6, 7, 0xF81F)   // B→D 品红
    _edge_draw_(4, 5, 6, 7, 0x07FF)   // C→D 青
    // 6) REFRESH：0x0000 = 1
    LDI r14 1
    STR r14 r0 r0
NOT_TID0:
    SYNC
    DONE
