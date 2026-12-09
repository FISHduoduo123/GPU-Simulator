// render3d / kernels/tetra.asm — v1：三棱锥（四面体）线框
// 流程：block(0,0) 的核 0 做 装配→正交投影→4 条边之外的 6 条边 Bresenham 画线；
//       其余 15 条线程（3 个 block × 4 核 + block(0,0) 其余 3 核）入口判 id 后 HLT。
// 宏：_vtx_proj_（装配+投影一个顶点）、_edge_draw_（Bresenham 画线，标签按实例唯一化）
// 约定：r0 = 0；VT=顶点表(.DATA，fp16，z 保留给 v2)；VSCR=投影后屏幕坐标(sx,sy 交错)
// 注意：本 ISA 的 LDR/STR 偏移只能是寄存器（r0-r15），裸整数会被当成寄存器索引，
//       所以每个带偏移的访存前先 LDI r14 <偏移>。

.DEFINE
.define F2I 8           // HCVT 方向：fp16 -> int
.define OX  128         // 屏幕中心 x
.define OY  64          // 屏幕中心 y

// ===== 宏：装配+投影（每个顶点调一次）=====
// 入参：xo/yo = VT 中该顶点 x/y 的半字偏移；vo/vo1 = VSCR 写入偏移
.macro _vtx_proj_(xo, yo, vo, vo1)
    LDI r14 \(xo)
    LDR r9  r13 r14      // x (fp16)
    LDI r14 \(yo)
    LDR r10 r13 r14      // y (fp16)
    HCVT r9  r9  F2I     // x -> int
    HCVT r10 r10 F2I     // y -> int
    ADD r9  r9  r11      // sx = x + OX
    SUB r10 r12 r10      // sy = OY - y
    LDI r14 \(vo)
    STR r9  r15 r14      // VSCR[vo]  = sx
    LDI r14 \(vo1)
    STR r10 r15 r14      // VSCR[vo1] = sy

// ===== 宏：Bresenham 画一条边 =====
// o0/o1 = 起点在 VSCR 的半字偏移；o2/o3 = 终点；color = RGB565 立即数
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
// 顶点（fp16，y 向上；z 保留不用，正交投影直接丢弃）：
// A(0,52,0)  B(-56,-36,40)  C(52,-44,28)  D(18,-12,-52)
VT : .half 0.0, 52.0, 0.0, -56.0, -36.0, 40.0, 52.0, -44.0, 28.0, 18.0, -12.0, -52.0

.kernel tetra :
.CONFIG
grid_x = 2
grid_y = 2
warp_thread_x = 2
warp_thread_y = 2

VSCR: .space 8             // sx/sy 交错：A(0,1) B(2,3) C(4,5) D(6,7)

    LDI r0 0
    // 只放行 block(0,0) 的核 0，其余 15 条线程 HLT
    MOV r13 1              // warp_thread_id
    MOV r12 3              // block_x_id
    OR  r13 r13 r12
    MOV r12 4              // block_y_id
    OR  r13 r13 r12
    SUB r12 r13 r0         // EQ ⇔ 全 0
    BRAF GO 0              // EQ → 继续；否则落入 HLT
    HLT
GO:
    LDI r13 VT
    LDI r15 VSCR
    LDI r11 OX
    LDI r12 OY
    _vtx_proj_(0, 1, 0, 1)   // A
    _vtx_proj_(3, 4, 2, 3)   // B
    _vtx_proj_(6, 7, 4, 5)   // C
    _vtx_proj_(9, 10, 6, 7)  // D

    _edge_draw_(0, 1, 2, 3, 0xF800)   // A→B 红
    _edge_draw_(0, 1, 4, 5, 0x07E0)   // A→C 绿
    _edge_draw_(0, 1, 6, 7, 0x001F)   // A→D 蓝
    _edge_draw_(2, 3, 4, 5, 0xFFE0)   // B→C 黄
    _edge_draw_(2, 3, 6, 7, 0xF81F)   // B→D 品红
    _edge_draw_(4, 5, 6, 7, 0x07FF)   // C→D 青

    DONE
