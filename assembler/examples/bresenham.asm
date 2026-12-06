// Bresenham 直线（加减版）：1 warp x 4 核，画线框三角形
// 静态数据段：4 个点坐标（p0, p1, p2, p3=p0），边 e_i = p_i -> p_{i+1}
.DATA
    pts : .half 32, 16, 224, 16, 128, 112, 32, 16

.kernel line_tri :
.CONFIG
grid_x = 1
grid_y = 1
warp_thread_x = 1
warp_thread_y = 1
    MOV r13 1
    LDI r12 8
    SHR r2 r13 r12
    LDI r12 255
    AND r3 r13 r12
    LDI r13 2
    MUL r3 r3 r13
    ADD r1 r2 r3
    LDI r12 3
    SUB r13 r1 r12
    BRAF END 0
    LDI r13 2
    MUL r13 r1 r13
    LDI r12 pts
    ADD r12 r12 r13
    LDI r0 0
    LDR r2 r12 r0
    LDI r13 1
    LDR r3 r12 r13
    LDI r13 2
    LDR r4 r12 r13
    LDI r13 3
    LDR r5 r12 r13
    LDI r14 0xF800
    LDI r12 0x07E0
    LDI r9 1
    SUB r9 r1 r9
    SEL r14 r12 r14 0
    LDI r12 0x001F
    LDI r9 2
    SUB r9 r1 r9
    SEL r14 r12 r14 0
    SUB r6 r4 r2
    LDI r13 0xFFFF
    LDI r12 1
    SEL r10 r13 r12 2
    SUB r9 r0 r6
    SUB r12 r6 r0
    SEL r6 r9 r6 2
    SUB r7 r5 r3
    LDI r13 0xFFFF
    LDI r12 1
    SEL r11 r13 r12 2
    SUB r9 r0 r7
    SUB r12 r7 r0
    SEL r7 r9 r7 2
    SUB r7 r0 r7
    ADD r8 r6 r7
LINE_LOOP:
    LDI r13 7
    SHL r9 r2 r13
    OR r9 r9 r3
    LDI r12 0x8000
    OR r9 r9 r12
    STR r14 r9 r0
    SUB r12 r2 r4
    BRAF NEXT 1
    SUB r12 r3 r5
    BRAF NEXT 1
    BRA END 0
NEXT:
    ADD r9 r8 r8
    SUB r12 r9 r7
    BRAF YSTEP 2
    ADD r8 r8 r7
    ADD r2 r2 r10
YSTEP:
    SUB r12 r9 r6
    BRAF LINE_LOOP 3
    ADD r8 r8 r6
    ADD r3 r3 r11
    BRAF LINE_LOOP 0
END:
    DONE
