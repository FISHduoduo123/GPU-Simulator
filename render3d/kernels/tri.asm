// render3d / kernels/tri.asm —— 最小 2D 三角 Gouraud 光栅化（v0红/v1绿/v2蓝）
// 插值：先边插值（左右端颜色沿边按 t=(row-yStart)*invDy 线性插值，fp16），
//       再行插值（每行内 t 从 0 累加 1/span，c = cL + (cR-cL)*t，RGB565 写 FB）。
// 顶点（屏幕坐标，整数）：v0(32,110) 红  v1(224,110) 绿  v2(128,16) 蓝
// 运行：gpu run tri.hex        （默认 100 万周期上限足够）
// 校验：cargo run --release --example fb_ascii -- render3d/tri.hex 500000
.DEFINE
.define F2I 8

VCOL:   .half 31.0, 0.0, 0.0
        .half 0.0, 63.0, 0.0
        .half 0.0, 0.0, 31.0
SCX:    .space 7
SYA:    .half 0
SYC:    .half 0
SYB:    .half 0
SIDX:   .space 3
SDY:    .space 3
SCL:    .space 6
SCE:    .half 0

.kernel tri :
.CONFIG
grid_x = 4
grid_y = 4
warp_thread_x = 2
warp_thread_y = 2

    LDI r0 0
    MOV r13 1
    LDI r14 255
    AND r1 r13 r14
    LDI r14 8
    SHR r2 r13 r14
    MOV r3 3
    MOV r4 4
    LDI r14 1
    SHL r1 r1 r14
    LDI r14 2
    SHL r3 r3 r14
    LDI r14 3
    SHL r4 r4 r14
    ADD r5 r2 r1
    ADD r5 r5 r3
    ADD r5 r5 r4
    LDI r6 0x8000
    ADD r6 r6 r5
    LDI r7 0
    LDI r8 2048
CLEAR_LOOP:
    STR r0 r6 r0
    LDI r15 16
    ADD r6 r6 r15
    LDI r15 1
    ADD r7 r7 r15
    SUB r9 r7 r8
    BRAF CLEAR_DONE 0
    BRA CLEAR_LOOP 0
CLEAR_DONE:
    SYNC

    LDI r1 32
    LDI r2 110
    LDI r3 224
    LDI r4 110
    LDI r5 128
    LDI r6 16
    LDI r11 0
    LDI r12 1
    LDI r13 2

    SUB r14 r2 r4
    BRAF FS01 3
    BRA FS01_D 0
FS01:
    MOV r15 r1
    MOV r1 r3
    MOV r3 r15
    MOV r15 r2
    MOV r2 r4
    MOV r4 r15
    MOV r15 r11
    MOV r11 r12
    MOV r12 r15
FS01_D:
    SUB r14 r4 r6
    BRAF FS12 3
    BRA FS12_D 0
FS12:
    MOV r15 r3
    MOV r3 r5
    MOV r5 r15
    MOV r15 r4
    MOV r4 r6
    MOV r6 r15
    MOV r15 r12
    MOV r12 r13
    MOV r13 r15
FS12_D:
    SUB r14 r2 r4
    BRAF FS01B 3
    BRA FS01B_D 0
FS01B:
    MOV r15 r1
    MOV r1 r3
    MOV r3 r15
    MOV r15 r2
    MOV r2 r4
    MOV r4 r15
    MOV r15 r11
    MOV r11 r12
    MOV r12 r15
FS01B_D:
    LDI r14 SYA
    STR r2 r14 r0
    LDI r14 SYC
    STR r6 r14 r0
    LDI r14 SYB
    STR r4 r14 r0
    LDI r15 3
    MUL r11 r11 r15
    MUL r12 r12 r15
    MUL r13 r13 r15
    LDI r14 SIDX
    LDI r15 0
    STR r11 r14 r15
    LDI r15 1
    STR r12 r14 r15
    LDI r15 2
    STR r13 r14 r15
    // dyAB
    SUB r14 r4 r2
    HCVT r14 r14 7
    HRECIP r14 r14 r0
    LDI r15 SDY
    STR r14 r15 r0
    SUB r15 r3 r1
    HCVT r15 r15 7
    HFMA r9 r15 r14 r0
    HCVT r10 r1 7
    LDI r14 SCX
    LDI r15 0
    STR r10 r14 r15
    LDI r15 3
    STR r9 r14 r15
    // dyBC
    SUB r14 r6 r4
    HCVT r14 r14 7
    HRECIP r14 r14 r0
    LDI r15 SDY
    LDI r13 2
    STR r14 r15 r13
    SUB r15 r5 r3
    HCVT r15 r15 7
    HFMA r14 r15 r14 r0
    HCVT r10 r3 7
    LDI r15 SCX
    LDI r13 4
    STR r14 r15 r13
    LDI r13 1
    STR r10 r15 r13
    // dyAC
    SUB r14 r6 r2
    HCVT r14 r14 7
    HRECIP r14 r14 r0        // invDyAC
    SUB r15 r5 r1            // dxAC = xC - xA（r1 还是 xA）
    HCVT r15 r15 7
    HFMA r9 r15 r14 r0       // stepAC
    HCVT r10 r1 7            // xfAC = fp16(xA)
    LDI r3 1
    LDI r15 SDY
    STR r14 r15 r3           // SDY[1]=invDyAC
    LDI r3 2
    LDI r15 SCX
    STR r10 r15 r3           // SCX[2]=xfAC
    LDI r3 5
    STR r9 r15 r3            // SCX[5]=stepAC
    MOV r8 r2
ROW:
    LDI r15 SCX
    LDI r14 0
    LDR r9 r15 r14
    LDI r14 1
    LDR r10 r15 r14
    LDI r14 2
    LDR r11 r15 r14
    LDI r14 SYC
    LDR r6 r14 r0
    LDI r14 SYB
    LDR r4 r14 r0
    SUB r15 r6 r8
    BRAF ROW_DONE 0
    SUB r15 r8 r4
    BRAF USE_AB 2
    HCVT r13 r10 8               // row>=yB：左边用 BC 边（SCX[1]），不是 xfAC
    BRA XL_DONE 0
USE_AB:
    HCVT r13 r9 8
XL_DONE:
    HCVT r14 r11 8
    SUB r15 r13 r14
    BRAF ORDERED 2
    MOV r15 r13
    MOV r13 r14
    MOV r14 r15
ORDERED:
    // ---- span 与地址 ----
    LDI r15 7
    SHL r13 r13 r15          // xiL<<7
    SHL r14 r14 r15          // xiR<<7
    SUB r12 r14 r13          // span<<7
    SHR r12 r12 r15          // span(int)
    SUB r15 r12 r0
    BRAF SPAN_ZERO 0
    HCVT r12 r12 7
    HRECIP r12 r12 r0        // invSpan
    BRA SPAN_OK 0
SPAN_ZERO:
    LDI r12 0
SPAN_OK:
    LDI r15 0x8000
    OR r13 r13 r15
    OR r13 r13 r8            // addrL -> r13
    OR r14 r14 r15
    OR r14 r14 r8            // addrR -> r14
    LDI r15 SCE

    STR r14 r15 r0           // 暂存 addrEnd
    MOV r6 r12               // invSpan -> r6
    LDI r12 0                // t = 0
    // ================= 端点颜色（fp16） =================
    // tA = fp16(row - yA)
    LDI r15 SYA
    LDR r10 r15 r0           // yA
    SUB r10 r8 r10           // row - yA
    HCVT r10 r10 7           // tA
    // tR = tA*invDyAC
    LDI r15 SDY
    LDI r9 1
    LDR r3 r15 r9            // invDyAC
    HFMA r9 r10 r3 r0        // tR -> r9
    // &cA, &cC
    LDI r15 SIDX
    LDR r10 r15 r0           // ciA*3
    LDI r2 2
    LDR r11 r15 r2           // ciC*3
    LDI r15 VCOL
    ADD r10 r15 r10          // &cA
    ADD r11 r15 r11          // &cC
    // cR.R
    LDR r1 r10 r0
    LDR r2 r11 r0
    HSUB r2 r2 r1
    HFMA r2 r2 r9 r1         // cR.R -> r2
    // cR.G
    LDI r15 1
    LDR r1 r10 r15
    LDR r3 r11 r15
    HSUB r3 r3 r1
    HFMA r5 r3 r9 r1         // cR.G -> r5
    // cR.B
    LDI r15 2
    LDR r1 r10 r15
    LDR r3 r11 r15
    HSUB r3 r3 r1
    HFMA r10 r3 r9 r1        // cR.B -> r10
    // 暂存 cR 到 SCL（腾出 r10/r11 给左端分支）
    LDI r15 SCL
    STR r2 r15 r0            // SCL[0] = cR.R
    LDI r1 1
    STR r5 r15 r1            // SCL[1] = cR.G
    LDI r1 2
    STR r10 r15 r1           // SCL[2] = cR.B
    // ---- 左端：row<yB ? AB : BC ----
    SUB r15 r8 r4            // row - yB
    BRAF LEFT_AB 2           // LT -> AB
    // ===== BC：cL = cB + (cC-cB)*tBC =====
    HCVT r10 r15 7           // tB -> r10
    LDI r15 SDY
    LDI r1 2
    LDR r3 r15 r1            // invDyBC
    HFMA r10 r10 r3 r0       // tBC -> r10
    LDI r15 SIDX
    LDI r1 1
    LDR r11 r15 r1           // ciB*3
    LDI r1 2
    LDR r7 r15 r1            // ciC*3
    LDI r15 VCOL
    ADD r11 r15 r11          // &cB
    ADD r7 r15 r7            // &cC
    LDR r1 r11 r0            // cB.R
    LDR r3 r7 r0             // cC.R
    HSUB r3 r3 r1            // dR
    HFMA r1 r3 r10 r1        // cL.R -> r1
    LDI r15 1
    LDR r3 r11 r15           // cB.G
    LDR r14 r7 r15           // cC.G
    HSUB r14 r14 r3          // dG
    HFMA r3 r14 r10 r3       // cL.G -> r3
    LDI r1 2
    LDR r14 r11 r1           // cB.B
    LDR r15 r7 r1            // cC.B
    HSUB r15 r15 r14         // dB
    HFMA r7 r15 r10 r7       // cL.B -> r7
    BRA COLOR_DONE 0
LEFT_AB:
    // ===== AB：cL = cA + (cB-cA)*tAB =====
    LDI r15 SYA
    LDR r14 r15 r0           // yA
    SUB r15 r8 r14           // row - yA
    HCVT r15 r15 7           // tA
    LDI r14 SDY
    LDR r3 r14 r0            // invDyAB
    HFMA r15 r15 r3 r0       // tAB -> r15
    LDI r14 SIDX
    LDR r10 r14 r0           // ciA*3
    LDI r1 1
    LDR r11 r14 r1           // ciB*3
    LDI r14 VCOL
    ADD r10 r14 r10          // &cA
    ADD r11 r14 r11          // &cB
    LDR r1 r10 r0            // cA.R
    LDR r3 r11 r0            // cB.R
    HSUB r3 r3 r1            // dR
    HFMA r1 r3 r15 r1        // cL.R -> r1
    LDI r14 1
    LDR r3 r10 r14           // cA.G
    LDR r7 r11 r14           // cB.G
    HSUB r7 r7 r3            // dG
    HFMA r3 r7 r15 r3        // cL.G -> r3
    LDI r14 2
    LDR r7 r10 r14           // cA.B
    LDR r10 r11 r14          // cB.B
    HSUB r10 r10 r7          // dB
    HFMA r7 r10 r15 r7       // cL.B -> r7
COLOR_DONE:
    // cL=(r1,r3,r7)，cR 从 SCL 取回
    LDI r15 SCL
    LDR r10 r15 r0           // cR.R
    HSUB r10 r10 r1          // dcR
    MOV r5 r10
    LDI r2 1
    LDR r10 r15 r2           // cR.G
    HSUB r10 r10 r3          // dcG
    MOV r9 r10
    LDI r2 2
    LDR r10 r15 r2           // cR.B
    HSUB r10 r10 r7          // dcB
    MOV r11 r10
    // 恢复 addrEnd
    LDI r15 SCE
    LDR r14 r15 r0
PX:
    SUB r15 r14 r13
    BRAF PX_DONE 2
    // R
    HFMA r15 r5 r12 r1
    HCVT r15 r15 8
    LDI r10 11
    SHL r15 r15 r10
    // G
    HFMA r10 r9 r12 r3
    HCVT r10 r10 8
    LDI r2 5
    SHL r10 r10 r2
    OR r15 r15 r10
    // B
    HFMA r10 r11 r12 r7
    HCVT r10 r10 8
    OR r15 r15 r10
    STR r15 r13 r0
    LDI r2 128
    ADD r13 r13 r2
    HADD r12 r12 r6
    BRA PX 0
PX_DONE:
    LDI r15 SCX
    LDI r14 0
    LDR r9 r15 r14
    LDI r14 3
    LDR r1 r15 r14
    HADD r9 r9 r1
    LDI r14 0
    STR r9 r15 r14
    LDI r14 1
    LDR r10 r15 r14
    LDI r14 4
    LDR r1 r15 r14
    HADD r10 r10 r1
    LDI r14 1
    STR r10 r15 r14
    LDI r14 2
    LDR r11 r15 r14
    LDI r14 5
    LDR r1 r15 r14
    HADD r11 r11 r1
    LDI r14 2
    STR r11 r15 r14
    LDI r15 1
    ADD r8 r8 r15
    BRA ROW 0
ROW_DONE:
    SYNC
    LDI r14 1
    STR r14 r0 r0
    DONE
