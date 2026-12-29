// render3d / kernels/cube_persp.asm — 16 个小立方体（4 排纵深），透视投影 + Gouraud 填充（画家算法）
// 与 cube.asm 的唯一区别：投影为透视投影（proj.persp 契约）——
//   sx = OX + f2i(hfma(X, d, 0)·hrecip(Z))，sy = OY − f2i(hfma(Y, d, 0)·hrecip(Z))，
//   d = 128（焦距，fp16），Z = z2 + tz（相机空间深度，恒 > 0）；平移在旋转后以 fp16 加入。
// 着色：每个面专属基色（FACETCOL），顶点亮度按世界 y 分两档（LUM），逐面写 VSCR 颜色槽走 Gouraud。
// 流程（每帧 = 一次 kernel 启动，next_kernel=cube_persp 自链）：
//   全 16 线程协作清显存 0x8000–0xFFFF
//   → FRAME++（仅全局 tid==0）
//   → 16 个立方体按 OFFTAB 顺序（远→近）串行处理：
//      投影 8 顶点（双轴旋转 + 世界平移 tx/ty/tz，再透视除法）→ sx = OX + f2i(X·d/Z)，sy = OY − f2i(Y·d/Z)
//      逐面确定基色（FACETCOL[f]）并写 VSCR 3 个顶点颜色槽（顶点亮度查 LUM）
//      12 个面按 z 之和降序排序（插入排序，lane 冗余）→ 逐面 Gouraud 填充
//   → 每面结束一次 SYNC（保证画家顺序远→近）
//   → 全部 16 个画完后一次性 REFRESH，DONE
// 无 lane 级分歧：所有 warp 对每个面冗余执行相同代码（写同址同值，无冲突）

.DEFINE
.define F2I 8           // HCVT 方向：fp16 -> int
.define OX  128         // 屏幕中心 x
.define OY  64          // 屏幕中心 y


// ===== 宏：双轴旋转 + 世界平移 + 透视投影一个顶点（各 warp 冗余调用）=====
// 入参：xo/yo/zo = VT 中该顶点的半字偏移；so/so1/so2 = VSCR 写入偏移
// 依赖（入参寄存器）：r1 = cosφ、r2 = sinφ（X 轴，半速）、r3 = cosθ、r4 = sinθ（Y 轴）、
//                   r11 = OX、r12 = OY、r0 = 0；SCR[95] = tx、SCR[96] = ty、SCR[97] = tz（均 fp16）
.macro _rot_persp_(xo, yo, zo, so, so1, so2)
    LDI r13 V0
    LDI r14 \(xo)
    LDR r5 r13 r14      // x (fp16)
    LDI r14 \(zo)
    LDR r6 r13 r14      // z (fp16)
    HFMA r7 r5 r3 r0    // x*cosθ
    HFMA r7 r6 r4 r7    // x1 = x*cosθ + z*sinθ
    HFMA r8 r6 r3 r0    // z*cosθ
    HFMA r9 r5 r4 r0    // x*sinθ
    HSUB r9 r8 r9       // z1 = z*cosθ − x*sinθ
    LDI r14 \(yo)
    LDR r10 r13 r14     // y (fp16)
    HFMA r6 r10 r2 r0   // y*sinφ
    HFMA r6 r9 r1 r6    // z2 = y*sinφ + z1*cosφ
    HFMA r10 r10 r1 r0  // y2 = y*cosφ
    HFMA r15 r9 r2 r0   // z1*sinφ
    HSUB r10 r10 r15    // y2 = y*cosφ − z1*sinφ
    // ---- 世界平移（fp16）：X = x1+tx，Y = y2+ty，Z = z2+tz ----
    LDI r15 SCR
    LDI r14 95
    LDR r14 r15 r14     // tx
    LDI r13 15360       // fp16 1.0
    HFMA r7 r7 r13 r14  // X = x1 + tx
    LDI r14 96
    LDR r14 r15 r14     // ty
    HFMA r10 r10 r13 r14 // Y = y2 + ty
    LDI r14 97
    LDR r14 r15 r14     // tz
    HADD r6 r6 r14      // Z = z2 + tz
    // ---- 透视投影：sx = OX + f2i(hfma(X,d,0)·hrecip(Z))，sy = OY − f2i(hfma(Y,d,0)·hrecip(Z)) ----
    HRECIP r14 r6 r0    // invZ = 1/Z
    LDI r13 22528       // fp16 128.0（焦距 d）
    HFMA r15 r7 r13 r0  // X*d
    HMUL r15 r15 r14    // (X*d)*invZ
    HCVT r15 r15 F2I    // → int（RNE）
    ADD r8 r11 r15      // sx = OX + xi
    HFMA r15 r10 r13 r0 // Y*d
    HMUL r15 r15 r14    // (Y*d)*invZ
    HCVT r15 r15 F2I    // → int（RNE）
    SUB r10 r12 r15     // sy = OY − yi
    HCVT r7 r6 F2I      // Z → int
    LDI r15 64
    ADD r7 r7 r15       // depth = Z_i + 64（偏置，画家算法整数比较）
    LDI r13 VSCR
    LDI r14 \(so)
    STR r8 r13 r14      // VSCR[so+0] = sx
    LDI r14 \(so1)
    STR r10 r13 r14     // VSCR[so+1] = sy
    LDI r14 \(so2)
    STR r7 r13 r14      // VSCR[so+2] = z（带 +64 偏置）

// ===== 宏：本面着色 —— FACETCOL[f] 基色 × LUM[顶点高档] → 写 VSCR 颜色槽 3 号位 =====
// 入参：f = 面序号（在 r9，不破坏）；r10 = 面基色（RGB565）
// LUM 下标 = (vidx>>1)&1：vidx bit1=1 ⇒ 上顶点（y=+11，亮）；否则底顶点（暗）
// 通道按 fp16 乘后 F2I（RNE）重新打包；r8 为打包结果的暂存；不触碰 r9/r10
.macro _FCOL_(o)
    LDI r11 FACETAB
    LDI r14 3
    MUL r15 r9 r14    // 3f
    ADD r11 r11 r15
    LDI r15 \(o)
    ADD r11 r11 r15
    LDR r13 r11 r0            // VT 绝对地址
    LDI r15 V0
    MOV r14 r13
    SUB r14 r14 r15           // voff = vt - V0（半字）
    LDI r12 3
    SHR r12 r14 r12           // voff>>3 = vidx>>1
    LDI r11 1
    AND r12 r12 r11           // 亮度档 0/1
    LDI r11 LUM
    ADD r11 r11 r12
    LDR r11 r11 r0            // factor (fp16)
    LDI r12 11
    SHR r15 r10 r12           // R
    LDI r12 31
    AND r15 r15 r12
    HCVT r15 r15 7            // I2F
    HFMA r15 r15 r11 r0       // R*factor
    HCVT r15 r15 8            // F2I（RNE）
    LDI r12 11
    SHL r15 r15 r12
    MOV r8 r15                // pack = R<<11
    LDI r12 5
    SHR r15 r10 r12           // G
    LDI r12 63
    AND r15 r15 r12
    HCVT r15 r15 7
    HFMA r15 r15 r11 r0
    HCVT r15 r15 8
    LDI r12 5
    SHL r15 r15 r12
    OR r8 r8 r15              // pack |= G<<5
    LDI r12 31
    AND r15 r10 r12           // B
    HCVT r15 r15 7
    HFMA r15 r15 r11 r0
    HCVT r15 r15 8
    OR r8 r8 r15              // pack |= B
    LDI r15 VSCR
    MOV r12 r14               // voff
    ADD r12 r12 r15
    LDI r15 3
    ADD r12 r12 r15
    STR r8 r12 r0             // VSCR[voff+3] = 本顶点颜色

.DATA
// 立方体单元顶点（fp16，y 向上；VT 与 spin 不同）：半边长 11；0:(-,-,-) 1:(+,-,-) 2:(+,+,-) 3:(-,+,-)
// 4:(-,-,+) 5:(+,-,+) 6:(+,+,+) 7:(-,+,+)
// 每顶点 4 个半字：x, y, z, color(RGB565)。顶点颜色：v0..v7 环 红/黄/绿/青/蓝/品红/灰/橙，v8 白。
V0: .half -11.0, -11.0, -11.0, 0
V1: .half 11.0, -11.0, -11.0, 0
V2: .half 11.0, 11.0, -11.0, 0
V3: .half -11.0, 11.0, -11.0, 0
V4: .half -11.0, -11.0, 11.0, 0
V5: .half 11.0, -11.0, 11.0, 0
V6: .half 11.0, 11.0, 11.0, 0
V7: .half -11.0, 11.0, 11.0, 0
// 16 个方块偏移（fp16 世界坐标，每 cube 3 半字：tx, ty, tz），4 排纵深，远→近排列
// 排深 tz = 288/224/160/96；ty = 24/8/-8/-24（透视下近排屏幕更大、位置更低）
OFFTAB: .half -40.0, 24.0, 288.0, -14.0, 24.0, 288.0, 14.0, 24.0, 288.0, 40.0, 24.0, 288.0
        .half -40.0, 8.0, 224.0, -14.0, 8.0, 224.0, 14.0, 8.0, 224.0, 40.0, 8.0, 224.0
        .half -40.0, -8.0, 160.0, -14.0, -8.0, 160.0, 14.0, -8.0, 160.0, 40.0, -8.0, 160.0
        .half -40.0, -24.0, 96.0, -14.0, -24.0, 96.0, 14.0, -24.0, 96.0, 40.0, -24.0, 96.0
// 12 个面的基色（RGB565，顺序同 FACETAB：-Z×2、+Z×2、-X×2、+X×2、-Y×2、+Y×2），同一面的两个三角形共用基色
FACETCOL: .half 0x07FF, 0x07FF, 0xF800, 0xF800, 0x07E0, 0x07E0, 0xF81F, 0xF81F, 0x001F, 0x001F, 0xFFE0, 0xFFE0
// 顶点亮度档（fp16）：下标 = (vidx>>1)&1；0 = 底点暗 0.625，1 = 顶点亮 1.0（fp16 可精确表示）
LUM: .half 0.625, 1.0
FACETAB: .half V0, V2, V1, V0, V3, V2, V4, V5, V6, V4, V6, V7, V0, V3, V7, V0, V7, V4, V1, V2, V6, V1, V6, V5, V0, V1, V5, V0, V5, V4, V3, V2, V6, V3, V6, V7
// cos/sin LUT，θ = i * 2π/64，i = frame & 63（fp16，由 numpy float16 取整）
COSTAB: .half 1.0, 0.9951171875, 0.98095703125, 0.95703125, 0.923828125, 0.8818359375, 0.83154296875, 0.77294921875, 0.70703125, 0.63427734375, 0.5556640625, 0.471435546875, 0.382568359375, 0.290283203125, 0.195068359375, 0.0980224609375, 0.0, -0.0980224609375, -0.195068359375, -0.290283203125, -0.382568359375, -0.471435546875, -0.5556640625, -0.63427734375, -0.70703125, -0.77294921875, -0.83154296875, -0.8818359375, -0.923828125, -0.95703125, -0.98095703125, -0.9951171875, -1.0, -0.9951171875, -0.98095703125, -0.95703125, -0.923828125, -0.8818359375, -0.83154296875, -0.77294921875, -0.70703125, -0.63427734375, -0.5556640625, -0.471435546875, -0.382568359375, -0.290283203125, -0.195068359375, -0.0980224609375, -0.0, 0.0980224609375, 0.195068359375, 0.290283203125, 0.382568359375, 0.471435546875, 0.5556640625, 0.63427734375, 0.70703125, 0.77294921875, 0.83154296875, 0.8818359375, 0.923828125, 0.95703125, 0.98095703125, 0.9951171875

SINTAB: .half 0.0, 0.0980224609375, 0.195068359375, 0.290283203125, 0.382568359375, 0.471435546875, 0.5556640625, 0.63427734375, 0.70703125, 0.77294921875, 0.83154296875, 0.8818359375, 0.923828125, 0.95703125, 0.98095703125, 0.9951171875, 1.0, 0.9951171875, 0.98095703125, 0.95703125, 0.923828125, 0.8818359375, 0.83154296875, 0.77294921875, 0.70703125, 0.63427734375, 0.5556640625, 0.471435546875, 0.382568359375, 0.290283203125, 0.195068359375, 0.0980224609375, 0.0, -0.0980224609375, -0.195068359375, -0.290283203125, -0.382568359375, -0.471435546875, -0.5556640625, -0.63427734375, -0.70703125, -0.77294921875, -0.83154296875, -0.8818359375, -0.923828125, -0.95703125, -0.98095703125, -0.9951171875, -1.0, -0.9951171875, -0.98095703125, -0.95703125, -0.923828125, -0.8818359375, -0.83154296875, -0.77294921875, -0.70703125, -0.63427734375, -0.5556640625, -0.471435546875, -0.382568359375, -0.290283203125, -0.195068359375, -0.0980224609375

.kernel cube_persp :
.CONFIG
grid_x = 4
grid_y = 4
warp_thread_x = 2
warp_thread_y = 2
next_kernel = cube_persp

VSCR: .space 36            // 每顶点 4 半字：sx, sy, z, color；v_i at 4i
SCR: .space 512            // 扫描线暂存：0..127 xL | 128..255 cL | 256..383 xR | 384..511 cR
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
    SYNC                 // 全体 warp 清完显存后才开始画（防有人还清有人画）

    // ---- 重臂 REFRESH（bit0 写回 0；全部 lane 冗余写，等值无副作用）----
    STR r0 r0 r0         // 0x0000 = 0

    // ---- frame++（仅全局 tid==0 的线程加 1；其余 lane 加 0，无分歧）----
    // 注意：必须在投影宏之前用 r5(tid)，_rot_pt_ 会反复覆写 r5
    LDI r14 1
    SUB r15 r5 r0        // r15 = tid，flags: tid==0 → EQ
    SEL r14 r14 r0 0     // r14 = EQ ? 1 : 0
    LDI r13 FRAME
    LDR r9 r13 r0
    ADD r9 r9 r14
    STR r9 r13 r0

    LDI r15 SCR
    LDI r14 94
    STR r0 r15 r14               // cube index = 0
CUBE_LOOP:
    // ---- 每个 warp 冗余算投影（16 个线程算出相同的 sx/sy，无分歧）----
    LDI r13 FRAME
    LDR r9 r13 r0        // frame（raw bits，整数语义）
    MOV r10 r9           // idx1 = frame（Y 轴：每帧转一步，原 >>1 提速一倍）
    LDI r14 63
    AND r10 r10 r14      // idx1 &= 63
    LDI r13 COSTAB
    LDR r3 r13 r10       // cosθ
    LDI r13 SINTAB
    LDR r4 r13 r10       // sinθ
    LDI r14 1
    SHR r10 r9 r14       // frame >> 1
    LDI r14 63
    AND r10 r10 r14      // idx2 = (frame>>1) & 63（X 轴，每 2 帧转一步，原 frame>>2 提速一倍）
    LDI r13 COSTAB
    LDR r1 r13 r10       // cosφ
    LDI r13 SINTAB
    LDR r2 r13 r10       // sinφ
    LDI r11 OX
    LDI r12 OY
    LDI r15 SCR
    LDI r14 94
    LDR r9 r15 r14               // i
    LDI r14 16
    SUB r15 r9 r14
    BRAF CUBES_DONE 0            // i == 16 → 结束
    LDI r14 3
    MUL r11 r9 r14               // i*3
    LDI r10 OFFTAB
    ADD r10 r10 r11
    LDR r11 r10 r0               // tx
    LDI r14 1
    LDR r12 r10 r14              // ty
    LDI r14 2
    LDR r13 r10 r14              // tz
    LDI r15 SCR
    LDI r14 95
    STR r11 r15 r14              // SCR[95] = tx
    LDI r14 96
    STR r12 r15 r14              // SCR[96] = ty
    LDI r14 97
    STR r13 r15 r14              // SCR[97] = tz
    LDI r11 OX
    LDI r12 OY
    // ---- 投影 8 个顶点（含平移，fp16 加在旋转结果上）----
    _rot_persp_(0, 1, 2, 0, 1, 2)       // v0
    _rot_persp_(4, 5, 6, 4, 5, 6)       // v1
    _rot_persp_(8, 9, 10, 8, 9, 10)     // v2
    _rot_persp_(12, 13, 14, 12, 13, 14) // v3
    _rot_persp_(16, 17, 18, 16, 17, 18) // v4
    _rot_persp_(20, 21, 22, 20, 21, 22) // v5
    _rot_persp_(24, 25, 26, 24, 25, 26) // v6
    _rot_persp_(28, 29, 30, 28, 29, 30) // v7
    // ================ 画家算法（本 cube 的 12 个面，z 从远到近）================
    // SCR 布局：0..11 = 每面 z 之和 SZ；16..27 = 面序 SRC（排序后）；60 = 面循环计数
    LDI r13 SCR
    LDI r14 60
    STR r0 r13 r14               // k = 0
    // ---- 1) 算每面 z 之和，初始化 SRC ----
    LDI r7 0                     // i
ZS_LOOP:
    LDI r13 SCR
    ADD r13 r13 r7
    STR r0 r13 r0                // SZ[i] = 0
    LDI r9 SCR
    LDI r12 16
    ADD r9 r9 r12
    ADD r9 r9 r7
    MOV r15 r7
    STR r15 r9 r0                // SRC[i] = i
    LDI r4 0                     // sum = 0
    LDI r11 FACETAB
    LDI r15 3
    MUL r9 r7 r15                // 3i
    ADD r11 r11 r9
    LDR r10 r11 r0               // f0（V0 绝对地址）
    LDI r14 1
    ADD r11 r11 r14
    LDR r12 r11 r0               // f1
    ADD r11 r11 r14
    LDR r9 r11 r0                // f2
    LDI r15 V0                   // VT 基址
    // z0 = VSCR[(f0 - V0) + 2]
    MOV r14 r10
    SUB r14 r14 r15
    LDI r11 VSCR
    ADD r11 r11 r14
    LDI r13 2
    ADD r11 r11 r13
    LDR r14 r11 r0               // z0
    ADD r4 r4 r14
    // z1
    MOV r14 r12
    SUB r14 r14 r15
    LDI r11 VSCR
    ADD r11 r11 r14
    LDI r13 2
    ADD r11 r11 r13
    LDR r14 r11 r0               // z1
    ADD r4 r4 r14
    // z2
    MOV r14 r9
    SUB r14 r14 r15
    LDI r11 VSCR
    ADD r11 r11 r14
    LDI r13 2
    ADD r11 r11 r13
    LDR r14 r11 r0               // z2
    ADD r4 r4 r14
    LDI r13 SCR
    ADD r13 r13 r7
    STR r4 r13 r0                // SZ[i] = sum
    LDI r15 1
    ADD r7 r7 r15
    LDI r15 12
    SUB r15 r7 r15               // i - 12
    BRAF ZS_LOOP 2               // LT → 继续
    // ---- 2) 插入排序：SZ[0..11] 降序，SRC 跟随 ----
    LDI r7 1                     // i = 1
SORT_OUTER:
    LDI r15 12
    SUB r15 r7 r15
    BRAF SORT_DONE 0             // i == 12 → 完成
    LDI r13 SCR
    ADD r13 r13 r7
    LDR r9 r13 r0                // keyV = SZ[i]
    LDI r13 SCR
    LDI r14 16
    ADD r13 r13 r14
    ADD r13 r13 r7
    LDR r10 r13 r0               // keyI = SRC[i]
    MOV r8 r7                    // j = i
SORT_INNER:
    LDI r15 1
    SUB r12 r8 r15               // j-1
    LDI r15 0
    SUB r15 r8 r15               // j == 0?
    BRAF SORT_INNER_DONE 0
    LDI r13 SCR
    ADD r13 r13 r12
    LDR r14 r13 r0               // SZ[j-1]
    SUB r14 r14 r9               // SZ[j-1] - keyV
    BRAF SORT_SHIFT 2            // LT → 后移
    BRA SORT_INNER_DONE 0
SORT_SHIFT:
    LDI r13 SCR
    ADD r13 r13 r12
    LDR r14 r13 r0               // SZ[j-1]
    LDI r13 SCR
    ADD r13 r13 r8
    STR r14 r13 r0               // SZ[j] = SZ[j-1]
    LDI r13 SCR
    LDI r15 16
    ADD r13 r13 r15
    ADD r13 r13 r12
    LDR r14 r13 r0
    LDI r13 SCR
    LDI r15 16
    ADD r13 r13 r15
    ADD r13 r13 r8
    STR r14 r13 r0               // SRC[j] = SRC[j-1]
    LDI r15 1
    SUB r8 r8 r15                // j--
    BRA SORT_INNER 0
SORT_INNER_DONE:
    LDI r13 SCR
    ADD r13 r13 r8
    STR r9 r13 r0                // SZ[j] = keyV
    LDI r13 SCR
    LDI r15 16
    ADD r13 r13 r15
    ADD r13 r13 r8
    STR r10 r13 r0               // SRC[j] = keyI
    LDI r15 1
    ADD r7 r7 r15
    BRA SORT_OUTER 0
SORT_DONE:
    // ---- 3) 所有 warp 同步逐面填充（画家顺序远→近；每面结束 SYNC，保证顺序）----
FACE_LOOP:
    LDI r15 SCR
    LDI r14 60
    LDR r15 r15 r14              // k（面序号 0..13）
    LDI r14 12
    SUB r14 r15 r14              // k - 12
    BRAF FACE_DONE 3             // GT → 结束
    BRAF FACE_DONE 0             // EQ → 结束
    // f = SRC[k]
    LDI r11 SCR
    LDI r12 16
    ADD r11 r11 r12              // SCR+16
    ADD r11 r11 r15              // +k
    LDR r9 r11 r0                // f
    // 本面着色：FACETCOL[f] 基色 × LUM 顶点亮度 → VSCR 颜色槽（顶点色供 Gouraud 插值）
    LDI r11 FACETCOL
    LDR r10 r11 r9               // r10 = 面基色（RGB565）
    _FCOL_(0)
    _FCOL_(1)
    _FCOL_(2)
    // 三个顶点索引
    LDI r11 FACETAB
    LDI r15 3
    MUL r10 r9 r15
    ADD r11 r11 r10              // &FACETAB[3f]
    LDI r15 1
    MOV r10 r11
    LDR r10 r10 r0               // f0
    ADD r11 r11 r15              // &+1
    LDR r12 r11 r0               // f1
    ADD r11 r11 r15              // &+2
    LDR r13 r11 r0               // f2
    // 三个顶点坐标 → r1,r2,r3,r4,r5,r6（FACETAB 存的是 VT 绝对地址，先减 V0 得 VSCR 偏移）
    LDI r15 V0                   // VT 基址
    MOV r14 r10                  // f0 - V0
    SUB r14 r14 r15
    LDI r11 VSCR
    ADD r14 r14 r11
    LDR r1 r14 r0                // x0
    LDI r15 1
    LDR r2 r14 r15               // y0
    LDI r15 3
    LDR r9 r14 r15               // c0 packed RGB565
    LDI r15 V0
    MOV r14 r12                  // f1 - V0
    SUB r14 r14 r15
    LDI r11 VSCR
    ADD r14 r14 r11
    LDR r3 r14 r0                // x1
    LDI r15 1
    LDR r4 r14 r15               // y1
    LDI r15 3
    LDR r10 r14 r15              // c1 packed RGB565
    LDI r15 V0
    MOV r14 r13                  // f2 - V0
    SUB r14 r14 r15
    LDI r11 VSCR
    ADD r14 r14 r11
    LDR r5 r14 r0                // x2
    LDI r15 1
    LDR r6 r14 r15               // y2
    LDI r15 3
    LDR r13 r14 r15              // c2 packed RGB565
FACE_BODY:
    // ---- 顶点按 y 升序：A=(r1,r2) B=(r3,r4) C=(r5,r6) ----
    SUB r15 r2 r4
    BRAF FS01 3                  // y0>y1 → swap
    BRA FS01_D 0
FS01:
    MOV r12 r1
    MOV r1 r3
    MOV r3 r12
    MOV r12 r2
    MOV r2 r4
    MOV r4 r12
    MOV r12 r9
    MOV r9 r10
    MOV r10 r12
FS01_D:
    SUB r15 r4 r6
    BRAF FS12 3
    BRA FS12_D 0
FS12:
    MOV r12 r3
    MOV r3 r5
    MOV r5 r12
    MOV r12 r4
    MOV r4 r6
    MOV r6 r12
    MOV r12 r10
    MOV r10 r13
    MOV r13 r12
FS12_D:
    SUB r15 r2 r4
    BRAF FS01B 3
    BRA FS01B_D 0
FS01B:
    MOV r12 r1
    MOV r1 r3
    MOV r3 r12
    MOV r12 r2
    MOV r2 r4
    MOV r4 r12
    MOV r12 r9
    MOV r9 r10
    MOV r10 r12
FS01B_D:
    // ---- 排序后：保存 yA/yC，解包三色 RGB565 → fp16 存 SCR（CCOL@80..88） ----
    // SCR 布局：60=k，64-66 xfAB/xfBC/xfAC，67-69 stepAB/stepBC/stepAC，
    //             70-72 invDyAB/AC/BC，73 adrEnd，74-76(空)，76-78 cR 暂存，
    //             80-88 CCOL(sorted A.R..C.B)，90/91 = yA/yC，
    //             94 = 当前 cube 序号，95/96/97 = 平移 tx/ty/tz（fp16）
    LDI r15 SCR
    LDI r14 90
    STR r2 r15 r14               // SCR[90] = yA
    LDI r14 91
    STR r6 r15 r14               // SCR[91] = yC
    // --- cA(r9) → CCOL[80..82] ---
    LDI r14 11
    SHR r2 r9 r14
    LDI r14 31
    AND r2 r2 r14
    HCVT r2 r2 7
    LDI r14 80
    STR r2 r15 r14               // CCOL[0] A.R
    LDI r14 5
    SHR r2 r9 r14
    LDI r14 63
    AND r2 r2 r14
    HCVT r2 r2 7
    LDI r14 81
    STR r2 r15 r14               // CCOL[1] A.G
    LDI r14 31
    AND r2 r9 r14
    HCVT r2 r2 7
    LDI r14 82
    STR r2 r15 r14               // CCOL[2] A.B
    // --- cB(r10) → CCOL[83..85] ---
    LDI r14 11
    SHR r2 r10 r14
    LDI r14 31
    AND r2 r2 r14
    HCVT r2 r2 7
    LDI r14 83
    STR r2 r15 r14               // CCOL[3] B.R
    LDI r14 5
    SHR r2 r10 r14
    LDI r14 63
    AND r2 r2 r14
    HCVT r2 r2 7
    LDI r14 84
    STR r2 r15 r14               // CCOL[4] B.G
    LDI r14 31
    AND r2 r10 r14
    HCVT r2 r2 7
    LDI r14 85
    STR r2 r15 r14               // CCOL[5] B.B
    // --- cC(r13) → CCOL[86..88] ---
    LDI r14 11
    SHR r2 r13 r14
    LDI r14 31
    AND r2 r2 r14
    HCVT r2 r2 7
    LDI r14 86
    STR r2 r15 r14               // CCOL[6] C.R
    LDI r14 5
    SHR r2 r13 r14
    LDI r14 63
    AND r2 r2 r14
    HCVT r2 r2 7
    LDI r14 87
    STR r2 r15 r14               // CCOL[7] C.G
    LDI r14 31
    AND r2 r13 r14
    HCVT r2 r2 7
    LDI r14 88
    STR r2 r15 r14               // CCOL[8] C.B
UNPACK_DONE:
    // ---- 从 SCR 重载 yA/yC（r2 在解包中已覆盖） ----
    LDI r15 SCR
    LDI r14 90
    LDR r2 r15 r14               // r2 = yA
    LDI r14 91
    LDR r6 r15 r14               // r6 = yC
    // ---- 边参数（xf seed / invDy / step），存 SCR 供 ROW 使用 ----
    LDI r13 SCR                  // r13 = SCR 基址
    SUB r14 r4 r2                // dyAB = yB - yA
    HCVT r14 r14 7
    HRECIP r14 r14 r0            // invDyAB -> r14
    LDI r15 70
    STR r14 r13 r15              // INVDYAB
    SUB r15 r3 r1                // dxAB
    HCVT r15 r15 7
    HFMA r15 r15 r14 r0          // stepAB -> r15
    LDI r14 67
    STR r15 r13 r14              // STEPAB
    HCVT r15 r1 7                // I2F(xA)
    LDI r14 64
    STR r15 r13 r14              // XFAB
    SUB r14 r6 r2                // dyAC = yC - yA
    HCVT r14 r14 7
    HRECIP r14 r14 r0            // invDyAC -> r14
    LDI r15 71
    STR r14 r13 r15              // INVDYAC
    SUB r15 r5 r1                // dxAC
    HCVT r15 r15 7
    HFMA r15 r15 r14 r0          // stepAC -> r15
    LDI r14 69
    STR r15 r13 r14              // STEPAC
    HCVT r15 r1 7                // xfAC = I2F(xA)
    LDI r14 66
    STR r15 r13 r14              // XFAC
    SUB r14 r6 r4                // dyBC = yC - yB（=0 时 HRECIP→Inf，行循环到 yB 即停）
    HCVT r14 r14 7
    HRECIP r14 r14 r0            // invDyBC
    LDI r15 72
    STR r14 r13 r15              // INVDYBC
    SUB r15 r5 r3                // dxBC
    HCVT r15 r15 7
    HFMA r15 r15 r14 r0          // stepBC -> r15
    LDI r14 68
    STR r15 r13 r14              // STEPBC
    // XFBC 存 I2F(xB) 基值；行内按 tB*stepBC + xB 直接计算，不再累计
    HCVT r15 r3 7                // I2F(xB) -> r15
    LDI r14 65
    STR r15 r13 r14              // XBCBASE
        LDI r15 SCR
    LDI r14 90
    LDR r8 r15 r14               // row = yA（从 SCR[90] 重载，r2 已被解包覆盖）
    // ---- 每行：加载 xf，计算端点色/行内色，写 FB ----
ROW:
    LDI r15 SCR
    LDI r14 91
    LDR r14 r15 r14              // yC -> r14
    SUB r15 r14 r8               // yC - row
    BRAF ROW_DONE 0              // EQ → 结束
    // tA = fp16(row - yA)；两端 x 由公式直接算，不做逐行累加 *
    LDI r15 SCR
    LDI r14 90
    LDR r2 r15 r14               // yA
    SUB r2 r8 r2                 // row - yA
    HCVT r2 r2 7                 // tA (fp16)
    // xfR = I2F(xA) + tA * stepAC
    LDI r15 SCR
    LDI r14 69
    LDR r14 r15 r14              // stepAC
    LDI r12 66
    LDR r15 r15 r12              // I2F(xA) 基值
    HFMA r10 r2 r14 r15          // xfR -> r10
    // 左边：row < yB → AB（用 tA*stepAB），否则 BC（用 tB*stepBC）
    SUB r13 r8 r4                // row - yB
    BRAF LEFT_AB 2               // LT → AB
    // ===== BC =====
    HCVT r13 r13 7               // tB = fp16(row - yB)
    LDI r15 SCR
    LDI r14 68
    LDR r14 r15 r14              // stepBC
    LDI r12 65
    LDR r15 r15 r12              // I2F(xB) 基值
    HFMA r9 r13 r14 r15          // xfL = tB*stepBC + I2F(xB)
    BRA LEFT_DONE 0
LEFT_AB:
    // ===== AB =====
    LDI r15 SCR
    LDI r14 67
    LDR r14 r15 r14              // stepAB
    LDI r12 64
    LDR r15 r15 r12              // I2F(xA) 基值
    HFMA r9 r2 r14 r15           // xfL = tA*stepAB + I2F(xA)
LEFT_DONE:
    HCVT r13 r9 8                // xiL = int(xfL)
    HCVT r14 r10 8               // xiR = int(xfR)
    LDI r15 SCR
    LDI r2 92
    LDI r10 0
    STR r10 r15 r2               // SCR[92]=0（默认不换边）
    SUB r15 r13 r14              // delta = xiL - xiR
    BRAF DO_SWAP 3               // GT（xiL>xiR）→ 换边
    BRA ORDERED 0                // 否则（xiL≤xiR，含 delta==0）→ 不换
DO_SWAP:
    MOV r15 r13
    MOV r13 r14
    MOV r14 r15
    LDI r15 SCR
    LDI r10 1
    STR r10 r15 r2               // SCR[92]=1（换边）
ORDERED:
    LDI r15 7
    SHL r13 r13 r15              // xiL<<7
    SHL r14 r14 r15              // xiR<<7
    SUB r12 r14 r13              // span<<7
    SHR r12 r12 r15              // span(int)
    SUB r15 r12 r0
    BRAF SPAN_ZERO 0
    HCVT r12 r12 7
    HRECIP r12 r12 r0            // invSpan -> r12
    BRA SPAN_OK 0
SPAN_ZERO:
    LDI r12 0
SPAN_OK:
    LDI r15 0x8000
    OR r13 r13 r15               // addrL
    OR r13 r13 r8
    OR r14 r14 r15               // addrR
    OR r14 r14 r8
    LDI r15 SCR
    LDI r2 73
    STR r14 r15 r2               // SCR[73] = addrEnd
    MOV r6 r12                   // invSpan -> r6
    LDI r12 0                    // t = 0
    // ---- 右端色 cR = cA + (cC-cA)*tR ；tR = (row-yA)*invDyAC ----
    LDI r15 SCR
    LDI r14 90
    LDR r2 r15 r14               // yA
    SUB r2 r8 r2                 // row - yA
    HCVT r2 r2 7                 // tA(fp16)
    LDI r14 71
    LDR r14 r15 r14              // invDyAC -> r14
    HFMA r9 r2 r14 r0            // tR -> r9
    LDI r15 SCR
    LDI r14 80
    ADD r15 r15 r14              // r15 = CCOL_A
    LDI r14 0
    LDR r1 r15 r14               // cA.R
    LDI r14 6
    LDR r2 r15 r14               // cC.R
    HSUB r2 r2 r1
    HFMA r3 r2 r9 r1             // cR.R -> r3
    LDI r14 1
    LDR r1 r15 r14               // cA.G
    LDI r14 7
    LDR r5 r15 r14               // cC.G
    HSUB r5 r5 r1
    HFMA r7 r5 r9 r1             // cR.G -> r7
    LDI r14 2
    LDR r1 r15 r14               // cA.B
    LDI r14 8
    LDR r10 r15 r14              // cC.B
    HSUB r10 r10 r1
    HFMA r2 r10 r9 r1            // cR.B -> r2
    LDI r15 SCR
    LDI r14 76
    STR r3 r15 r14               // SCR[76]=cR.R
    LDI r14 77
    STR r7 r15 r14               // SCR[77]=cR.G
    LDI r14 78
    STR r2 r15 r14               // SCR[78]=cR.B
    // ---- 左端色：row<yB ? AB(cA..cB) : BC(cB..cC) ----
    SUB r15 r8 r4                // row - yB
    BRAF LT16 2                  // LT → AB
    // ===== BC =====
    LDI r15 SCR
    LDI r14 72
    LDR r1 r15 r14               // invDyBC -> r1
    SUB r2 r8 r4                 // row - yB
    HCVT r2 r2 7
    HFMA r10 r2 r1 r0            // tL(BC) -> r10
    LDI r15 SCR
    LDI r14 83
    ADD r15 r15 r14              // r15 = CCOL_B
    LDI r14 0
    LDR r1 r15 r14               // cB.R
    LDI r14 3
    LDR r2 r15 r14               // cC.R
    HSUB r2 r2 r1
    HFMA r1 r2 r10 r1            // cL.R -> r1
    LDI r14 1
    LDR r2 r15 r14               // cB.G
    LDI r14 4
    LDR r3 r15 r14               // cC.G
    HSUB r3 r3 r2
    HFMA r3 r3 r10 r2            // cL.G -> r3
    LDI r14 2
    LDR r2 r15 r14               // cB.B
    LDI r14 5
    LDR r5 r15 r14               // cC.B
    HSUB r5 r5 r2
    HFMA r7 r5 r10 r2            // cL.B -> r7
    BRA COLOR_DONE 0
LT16:
    // ===== AB =====
    LDI r15 SCR
    LDI r14 90
    LDR r1 r15 r14               // yA
    SUB r1 r8 r1                 // row - yA
    HCVT r1 r1 7
    LDI r15 SCR
    LDI r14 70
    LDR r14 r15 r14              // invDyAB -> r14
    HFMA r10 r1 r14 r0           // tL(AB) -> r10
    LDI r15 SCR
    LDI r14 80
    ADD r15 r15 r14              // r15 = CCOL_A
    LDI r14 0
    LDR r1 r15 r14               // cA.R
    LDI r14 3
    LDR r11 r15 r14              // cB.R
    HSUB r11 r11 r1
    HFMA r1 r11 r10 r1           // cL.R -> r1
    LDI r14 1
    LDR r2 r15 r14               // cA.G
    LDI r14 4
    LDR r3 r15 r14               // cB.G
    HSUB r3 r3 r2
    HFMA r3 r3 r10 r2            // cL.G -> r3
    LDI r14 2
    LDR r2 r15 r14               // cA.B
    LDI r14 5
    LDR r7 r15 r14               // cB.B
    HSUB r7 r7 r2
    HFMA r7 r7 r10 r2            // cL.B -> r7
COLOR_DONE:
    // 若本行左右换边：交换 cL(r1/r3/r7) 与 cR(SCR[76..78])，使 t=0 对应屏幕左端
    LDI r15 SCR
    LDI r14 92
    LDR r10 r15 r14
    SUB r10 r10 r0               // ZF = (flag==0)（LDR 不置标志，必须显式比较）
    BRAF NO_SWAP 0               // flag==0 → 不换
    LDI r14 76
    LDR r10 r15 r14              // cR.R
    LDI r14 77
    LDR r2 r15 r14               // cR.G
    LDI r14 78
    LDR r5 r15 r14               // cR.B
    LDI r14 76
    STR r1 r15 r14               // SCR[76] = 旧 cL.R
    LDI r14 77
    STR r3 r15 r14
    LDI r14 78
    STR r7 r15 r14
    MOV r1 r10                   // cL.R <- 旧 cR.R
    MOV r3 r2                    // cL.G <- 旧 cR.G
    MOV r7 r5                    // cL.B <- 旧 cR.B
NO_SWAP:
    // 恢复 addrEnd -> r14
    LDI r15 SCR
    LDI r14 73
    LDR r14 r15 r14              // r14 = addrEnd
    // ---- dc = cR - cL -> r5,r9,r11 ----
    LDI r15 SCR
    LDI r10 76
    LDR r5 r15 r10               // cR.R
    HSUB r5 r5 r1                // dcR
    LDI r10 77
    LDR r2 r15 r10               // cR.G
    HSUB r2 r2 r3                // dcG
    MOV r9 r2
    LDI r10 78
    LDR r2 r15 r10               // cR.B
    HSUB r2 r2 r7                // dcB
    MOV r11 r2
PX:
    SUB r15 r14 r13
    BRAF PX_DONE 2               // 越过右端 → 本行结束
    HFMA r15 r5 r12 r1           // R: cL.R + dcR*t
    HCVT r15 r15 8
    LDI r10 11
    SHL r15 r15 r10
    HFMA r10 r9 r12 r3           // G: cL.G + dcG*t
    HCVT r10 r10 8
    LDI r2 5
    SHL r10 r10 r2
    OR r15 r15 r10
    HFMA r10 r11 r12 r7          // B: cL.B + dcB*t
    HCVT r10 r10 8
    OR r15 r15 r10
    STR r15 r13 r0               // 写像素
    LDI r2 128
    ADD r13 r13 r2               // addr += 128
    HADD r12 r12 r6              // t += invSpan
    BRA PX 0
PX_DONE:
    LDI r15 1
    ADD r8 r8 r15                // row++
    BRA ROW 0
ROW_DONE:
    // ---- 本面画完，SYNC 保证所有 warp 画完本面后再进入下一面（画家顺序）----
    SYNC
    LDI r13 SCR
    LDI r14 60
    LDR r15 r13 r14              // k
    LDI r13 1
    ADD r15 r15 r13
    LDI r13 SCR
    LDI r14 60
    STR r15 r13 r14              // SCR[60] = k+1
    BRA FACE_LOOP 0
FACE_DONE:
    // ---- 下一个立方体 ----
    LDI r15 SCR
    LDI r14 94
    LDR r9 r15 r14
    LDI r11 1
    ADD r9 r9 r11
    STR r9 r15 r14
    BRA CUBE_LOOP 0
CUBES_DONE:
    // ---- 全部 16 个立方体画完再 REFRESH ----
    SYNC                 // SYNC②
    LDI r14 1
    STR r14 r0 r0        // 0x0000 = 1（0→1 边沿 → REFRESH；全 lane 冗余写，边沿只触发一次）
    DONE
