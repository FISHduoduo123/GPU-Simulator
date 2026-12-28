// 复刻自遗失的 tri.asm（flat 绿色三角）—— 供 Ek 与 tri.hex 字节级比对
// v0(32,110) v1=(224,110) v2=(128,16)
.DEFINE
.define F2I 8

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
    LDI r7 0x07E0

    SUB r15 r2 r4
    BRAF FS01 3
    BRA FS01_D 0
FS01:
    MOV r12 r1
    MOV r1 r3
    MOV r3 r12
    MOV r12 r2
    MOV r2 r4
    MOV r4 r12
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
FS01B_D:
    SUB r15 r4 r2
    HCVT r15 r15 7
    HRECIP r15 r15 r0
    SUB r14 r3 r1
    HCVT r14 r14 7
    HCVT r11 r3 7
    SUB r12 r5 r3
    HCVT r12 r12 7
    HFMA r3 r14 r15 r0
    HCVT r9 r1 7
    SUB r15 r6 r2
    HCVT r15 r15 7
    HRECIP r15 r15 r0
    SUB r14 r5 r1
    HCVT r14 r14 7
    HCVT r10 r1 7
    HFMA r1 r14 r15 r0
    SUB r15 r6 r4
    HCVT r15 r15 7
    HRECIP r15 r15 r0
    HFMA r5 r12 r15 r0
    MOV r8 r2
ROW:
    SUB r15 r6 r8
    BRAF ROW_DONE 0
    SUB r15 r8 r4
    BRAF USE_AB 2
    HCVT r13 r11 8
    BRA XL_DONE 0
USE_AB:
    HCVT r13 r9 8
XL_DONE:
    HCVT r14 r10 8
    SUB r15 r13 r14
    BRAF ORDERED 2
    MOV r15 r13
    MOV r13 r14
    MOV r14 r15
ORDERED:
    LDI r15 7
    SHL r13 r13 r15
    SHL r14 r14 r15
    LDI r15 0x8000
    OR r13 r13 r15
    OR r13 r13 r8
    OR r14 r14 r15
    OR r14 r14 r8
PX:
    SUB r15 r14 r13
    BRAF PX_DONE 2
    STR r7 r13 r0
    LDI r15 128
    ADD r13 r13 r15
    BRA PX 0
PX_DONE:
    LDI r15 1
    HADD r9 r9 r3
    HADD r10 r10 r1
    HADD r11 r11 r5
    ADD r8 r8 r15
    BRA ROW 0
ROW_DONE:
    SYNC
    LDI r14 1
    STR r14 r0 r0
    DONE
