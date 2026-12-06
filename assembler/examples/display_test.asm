.kernel display_test :
.CONFIG
grid_x = 1
grid_y = 1
warp_thread_x = 1
warp_thread_y = 1
    MOV r0 1
    LDI r13 8
    SHR r1 r0 r13
    LDI r13 255
    AND r2 r0 r13
    LDI r13 2
    MUL r2 r2 r13
    ADD r2 r2 r1
    LDI r4 0xF800
    LDI r5 0x07E0
    LDI r6 0x001F
    LDI r7 0xFFE0
    MOV r14 r4
    LDI r10 1
    SUB r11 r2 r10
    SEL r14 r5 r14 0
    LDI r10 2
    SUB r11 r2 r10
    SEL r14 r6 r14 0
    LDI r10 3
    SUB r11 r2 r10
    SEL r14 r7 r14 0
    LDI r10 32
    MUL r2 r2 r10
    ADD r9 r2 r10
    LDI r12 0x8000
    LDI r13 7
    LDI r6 256
    LDI r3 0
Y_LOOP:
    LDI r1 0
X_LOOP:
    SHL r10 r1 r13
    OR  r10 r10 r2
    OR  r10 r10 r12
    STR r14 r10 r3
    LDI r10 1
    ADD r1 r1 r10
    SUB r11 r1 r6
    BRAF X_LOOP 6
    ADD r2 r2 r10
    SUB r11 r2 r9
    BRAF Y_LOOP 6
    DONE