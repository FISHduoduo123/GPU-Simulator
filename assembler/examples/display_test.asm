// display_test：全屏竖向插值渐变（红 → 绿 → 蓝 → 黄 锚点，y/127 归一）
// 4 核各负责 32 行（核 k → 行 k*32 .. k*32+31）；每行内核内 FP16 算一次颜色，该行 256 像素复用。
// 锚点（RGB565 原生位深）：红(31,0,0) 绿(0,63,0) 蓝(0,0,31) 黄(31,63,0)；段 i = floor(3y/127)，f = r/127。
.define I2F 7            // HCVT：整 → 浮
.define F2I 8            // HCVT：浮 → 整（RNE）
.define K_1_127 0x2008   // fp16(1/127)

// 注意：LUTs 存 fp16 浮点数（.half 小数自动转 fp16 位模式）
.DATA
    AR : .half 31.0, 0.0, 0.0, 31.0, 31.0
    AG : .half 0.0, 63.0, 0.0, 63.0, 63.0
    AB : .half 0.0, 0.0, 31.0, 0.0, 0.0

.kernel display_test :
.CONFIG
grid_x = 2
grid_y = 2
warp_thread_x = 2
warp_thread_y = 2
    // ---- 线程号 → 行起始（核 k → 行 k*32 .. k*32+31）----
    MOV r13 1                // warp_thread_id：&255=y, >>8=x
    LDI r12 8
    SHR r1 r13 r12           // r1 = tid >> 8
    LDI r12 255
    AND r2 r13 r12           // r2 = tid & 255
    LDI r0 2
    MUL r2 r2 r0             // r2 = 2*(tid&255)
    ADD r1 r1 r2             // r1 = k (0..3)
    LDI r8 32
    MUL r2 r1 r8             // r2 = start = k*32
    ADD r15 r2 r8            // r15 = end = start + 32
    // ---- 常数 ----
    LDI r14 1
    LDI r3 127
    LDI r4 254
    LDI r5 381
    LDI r7 K_1_127           // fp16(1/127)
    LDI r6 256
    LDI r10 0x8000
    LDI r0 0

Y_LOOP:
    // 常数内层阶段被覆盖过（r3 移位、r4/r5 通道），每行重载
    LDI r3 127
    LDI r4 254
    LDI r5 381
    // i = (y*3>=127) + (y*3>=254) + (y*3>=381)；r = y*3 - i*127；f = r/127
    LDI r8 3                 // r8 = 3（每行重建，供 MUL r9 r2 r8）
    MUL r9 r2 r8             // r9 = y*3
    SUB r11 r9 r3
    SEL r13 r14 r0 5         // s1 (y*3>=127)
    SUB r11 r9 r4
    SEL r1 r14 r0 5          // s2 (y*3>=254)
    SUB r11 r9 r5
    SEL r12 r14 r0 5         // s3 (y*3>=381)
    ADD r13 r13 r1
    ADD r13 r13 r12          // i = 0..3
    MUL r11 r13 r3           // i*127
    SUB r9 r9 r11            // r = y*3 - i*127
    HCVT r11 r9 I2F          // fp16(r)
    HMUL r11 r11 r7          // f = r/127

    // 通道 R → r3
    LDI r9 AR
    LDR r12 r9 r13           // ca = AR[i]
    ADD r1 r13 r14
    LDR r8 r9 r1             // cb = AR[i+1]
    HSUB r8 r8 r12           // d = cb - ca
    HFMA r8 r8 r11 r12       // c = d*f + ca
    HCVT r3 r8 F2I           // R

    // 通道 G → r4
    LDI r9 AG
    LDR r12 r9 r13
    ADD r1 r13 r14
    LDR r8 r9 r1
    HSUB r8 r8 r12
    HFMA r8 r8 r11 r12
    HCVT r4 r8 F2I           // G

    // 通道 B → r5
    LDI r9 AB
    LDR r12 r9 r13
    ADD r1 r13 r14
    LDR r8 r9 r1
    HSUB r8 r8 r12
    HFMA r8 r8 r11 r12
    HCVT r5 r8 F2I           // B

    // 打包 pixel = (R<<11)|(G<<5)|B
    LDI r11 11
    SHL r9 r3 r11            // r9 = R<<11
    LDI r11 5
    SHL r12 r4 r11           // r12 = G<<5
    OR r9 r9 r12
    OR r9 r9 r5              // r9 = (R<<11)|(G<<5)|B
    MOV r12 r9               // r12 = pixel

    // 内层 x：0..255，STR [0x8000 | (x<<7) | y]
    LDI r3 7                 // 移位量（R 已用完）
    LDI r1 0
X_LOOP:
    SHL r9 r1 r3
    OR r9 r9 r2
    OR r9 r9 r10
    STR r12 r9 r0
    ADD r1 r1 r14
    SUB r8 r1 r6
    BRAF X_LOOP 6
    ADD r2 r2 r14            // y++
    SUB r8 r2 r15
    BRAF Y_LOOP 6
    // 触发一次全屏刷新（控制端口 0x0000：bit0=REFRESH，0→1 上升沿）
    STR r0 r0 r0               // [0x0000] = 0（重臂）
    LDI r3 1
    STR r3 r0 r0               // [0x0000] = 1 → REFRESH
    DONE