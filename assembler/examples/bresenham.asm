// Bresenham 直线（均匀控制流版）：1 warp × 4 核，画线框梯形
// 顶点：(32,16) → (224,16) → (160,112) → (96,112) → 闭合回 (32,16)
// 同一 PC 流：x/y 步进用 SEL 数据选择（无分支），每轮画一点后
// DONEF(到达终点) 判断是否结束，未到则无条件 BRA 回循环起始。
// 终点补画：循环是「先画、再步进、后判终点」，步进到终点即 DONEF 会漏掉终点那一拍，
// 故判定前再落一次当前点（折角像素因此补齐，非终点拍重复写同色无害）。
.DATA
    pts : .half 32, 16, 224, 16, 160, 112, 96, 112, 32, 16

.kernel line_tri :
.CONFIG
grid_x = 2
grid_y = 2
warp_thread_x = 2
warp_thread_y = 2
    MOV r13 1               // warp_thread_id  → 每核唯一 (x<<8)|y
    LDI r12 8
    SHR r2 r13 r12          // r2 = tid >> 8
    LDI r12 255
    AND r3 r13 r12          // r3 = tid & 255
    LDI r13 2
    MUL r3 r3 r13           // r3 *= 2
    ADD r1 r2 r3            // r1 = 核序号 0..3（边索引）

    // ---- 加载本核边端点 (x0,y0)→(x1,y1) ----
    LDI r12 2
    MUL r12 r1 r12          // r12 = 边索引*2
    LDI r14 pts
    ADD r12 r12 r14         // ptr = pts + 边*2
    LDI r0 0
    LDR r2 r12 r0           // x0
    LDI r0 1
    LDR r3 r12 r0           // y0
    LDI r0 2
    LDR r4 r12 r0           // x1
    LDI r0 3
    LDR r5 r12 r0           // y1
    LDI r0 0                // r0 复位为 0（后续以 r0 作为常数 0 使用）

    // ---- 颜色 -> r11（边0红 边1绿 边2蓝 边3红）；r11 在循环内不被覆盖 ----
    LDI r11 0xF800
    LDI r12 0x07E0
    LDI r13 1
    SUB r13 r1 r13          // 边-1
    SEL r11 r12 r11 0       // EQ → 绿
    LDI r13 2
    LDI r12 0x001F
    SUB r13 r1 r13          // 边-2
    SEL r11 r12 r11 0       // EQ → 蓝

    // ---- dx/dy/sx/sy/ax/ay ----
    SUB r12 r4 r2           // dx = x1-x0
    LDI r13 0xFFFF
    LDI r15 1
    SEL r6 r13 r15 2        // sx = dx<0? -1:1   (LT)
    SUB r15 r0 r12          // -dx
    SUB r13 r12 r0          // dx
    SEL r9 r15 r13 2        // ax = |dx|        (LT)
    SUB r12 r5 r3           // dy = y1-y0
    LDI r13 0xFFFF
    LDI r15 1
    SEL r7 r13 r15 2        // sy = dy<0? -1:1  (LT)
    SUB r15 r0 r12          // -dy
    SUB r13 r12 r0          // dy
    SEL r10 r15 r13 2       // ay = |dy|        (LT)

    // ---- err = ax - ay ----
    SUB r8 r9 r10

DRAW_LOOP:
    // ---- 画 (x,y) ----
    LDI r14 7
    SHL r12 r2 r14          // x<<7
    OR r13 r12 r3           // | y
    LDI r14 0x8000
    OR r12 r13 r14          // addr = 0x8000 | x<<7 | y
    LDI r0 0
    STR r11 r12 r0

    // ---- x 步进：t1 = 2*err + ay > 0 ? 则 err-=ay, x+=sx ----
    ADD r15 r8 r8           // e2 = 2*err
    ADD r13 r15 r10         // t1 = e2+ay
    SUB r14 r13 r0          // flags: GT = (t1>0)
    SEL r12 r10 r0 3        // sel_ay = GT? ay:0
    SEL r13 r6 r0 3         // sel_sx = GT? sx:0
    SUB r8 r8 r12           // err -= sel_ay
    ADD r2 r2 r13           // x  += sel_sx

    // ---- y 步进：t2 = e2 - ax < 0 ? 则 err+=ax, y+=sy ----
    SUB r14 r15 r9          // t2 = e2-ax // flags: LT = (e2<ax)
    SEL r12 r9 r0 2         // sel_ax = LT? ax:0
    SEL r13 r7 r0 2         // sel_sy = LT? sy:0
    ADD r8 r8 r12           // err += sel_ax
    ADD r3 r3 r13           // y  += sel_sy

    // ---- 到达终点？ ----
    // 循环是「先画本点、再步进、后判终点」，步进到终点后马上 DONEF 会漏画终点那一拍；
    // 这里在判定前再落一次当前点（非终点拍重复写同色，无害），保证折角像素补齐。
    LDI r14 7
    SHL r12 r2 r14          // x<<7
    OR r13 r12 r3           // | y
    LDI r14 0x8000
    OR r12 r13 r14          // addr = 0x8000 | x<<7 | y
    STR r11 r12 r0
    LDI r14 1
    SUB r12 r2 r4           // x-x1
    SEL r13 r14 r0 0        // xeq = EQ?1:0
    SUB r12 r3 r5           // y-y1
    SEL r15 r14 r0 0        // yeq = EQ?1:0
    AND r13 r13 r15         // done = xeq & yeq
    // 触发全屏刷新（控制端口 0x0000：bit0=REFRESH，0→1 上升沿）：
    // 每轮重臂 0 再写入 done；本核到终点时 0→1，触发 REFRESH。
    // 最后到终点的核触发后，整帧（含其他核已写完的像素）被拷贝进帧缓冲。
    STR r0 r0 r0            // [0x0000] = 0（重臂）
    STR r13 r0 r0           // [0x0000] = done
    SUB r12 r13 r0          // flags: NE = done!=0
    DONEF 1                 // 到达 → 本核 DONE
    BRA DRAW_LOOP 0         // 未到 → 回循环（无条件，全体同步）
