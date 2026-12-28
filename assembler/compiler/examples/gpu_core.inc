//sys ---- 816GPU
    .define _gpu_thread_num_            16
    .define _wrap_thread_x_line_        2
    .define _wrap_thread_y_line_        2
    .define _wrap_x_line_               2
    .define _wrap_y_line_               2

//mov-type 
    .define _get_wrap_thread_id_        1
    .define _get_wrap_id_               2
    .define _get_block_x_id_            3
    .define _get_block_y_id_            4
    .define _get_grid_x_line_           5
    .define _get_grid_y_line_           6

//cond
    .define _EQ_                        0
    .define _NE_                        1
    .define _LT_                        2
    .define _GT_                        3
    .define _LE_                        4
    .define _GE_                        5
    .define _ULT_                       6
    .define _UGT_                       7
    .define _ULE_                       8
    .define _UGE_                       9
    .define _FEQ_                       10
    .define _FNE_                       11
    .define _FLT_                       12
    .define _FGT_                       13
    .define _FLE_                       14
    .define _FGE_                       15

// 寄存器约定：
//   r0-r9   主工作区（可供宏参数）
//   r10-r13 宏临时寄存器（调用后内容不保证保留）
//   r14     备用
//   r15     栈基址（PUSH/POP 使用，宏内不得破坏）

////======================= 可用工具 =======================////
    //启动内核
    // _THREAD_start_

    //通用寄存器初始化
    // data : 初始数据 
    // _REGFILE_init_ (data)

    //压栈 
    // rs : 源寄存器
    // _mem_push_ (rs)

    //出栈
    // rs : 目的寄存器
    // _mem_pop_ (rd)

    //传入参数
    // index : 参数列表索引
    // rs r0-r9
    // _mem_macro_write_ (index, rs)

    //读取参数
    // index : 参数列表索引
    // rd r0-r9 
    // _mem_macro_read_ (index, rd)

    //取字节 
    // rd_h r0-r9 : 高字节 
    // rd_l r0-r9 : 低字节
    // rs r0-r9 : 源寄存器
    // _Get_byte_ (rd_h,rd_l,rs)

    //计算线程网格坐标
    // rx r0-r9 : grid_thread_x_id
    // ry r0-r9 : grid_thread_y_id
    // _CALC_grid_thread_id_ (rx,ry)

    //计算线程物理坐标
    // rx r0-r9 : gpu_thread_x_id
    // ry r0-r9 : gpu_thread_y_id
    // _CALC_gpu_thread_id_ (rx,ry)

    //元素地址计算 
    // rd r0-r9 
    // r_basic r0-r9 
    // _CALC_addr_ (rd,r_basic)

////======================= kernel局部内存工具 =======================////
    //====================== 16bit ======================//
    //初始栈
    //num : 栈深度
    .macro _init_mem_stack_ (num):
        param : .space (\(num)) * _gpu_thread_num_
        
        _init_mem_stack_INIT_:
        MOV r0 _get_wrap_thread_id_
        MOV r1 _get_wrap_id_

        // 拆分 thread_id / warp_id：(x<<8)|y，x 为高字节、y 为低字节。
        // 高字节用 SHR 8 直接得到（移位量取低 5bit，必须写 8，不能写 256）；
        // 低字节用 AND 0xFF 掩码（必须写 255，不能写 256）。
        LDI r10 8
        LDI r11 255
        SHR r2 r0 r10   // r2 = thread_x_id
        AND r3 r0 r11   // r3 = thread_y_id
        SHR r4 r1 r10   // r4 = warp_x_id
        AND r5 r1 r11   // r5 = warp_y_id

        // gpu_thread_x = warp_x * warp_thread_x_line + thread_x
        // gpu_thread_y = warp_y * warp_thread_y_line + thread_y
        LDI r6 _wrap_thread_x_line_
        LDI r7 _wrap_thread_y_line_
        MUL r4 r4 r6
        MUL r5 r5 r7
        ADD r2 r4 r2    // r2 = gpu_thread_x_id
        ADD r3 r5 r3    // r3 = gpu_thread_y_id

        // 行优先线性索引 = gpu_thread_y * 每行线程数 + gpu_thread_x
        // 每行线程数 = _wrap_x_line_ * _wrap_thread_x_line_
        LDI r10 _wrap_x_line_
        LDI r11 _wrap_thread_x_line_
        MUL r10 r10 r11 // r10 = 每行线程数
        MUL r11 r3 r10  // r11 = gpu_thread_y * 每行线程数
        ADD r2 r11 r2   // r2 = gpu_thread_index（0..thread_num-1）

        _init_mem_stack_SET_STACK_BASIC_:
        LDI r3 \(num)
        MUL r0 r2 r3    // r0 = index * num
        LDI r10 param   // 栈区基址（kernel 局部静态区）
        ADD r15 r0 r10  // r15 = 栈基址 + index*num
    //压栈 
    // rs : 源寄存器
    .macro _mem_push_ (rs):
        PUSH \(rs)
    //出栈
    // rs : 目的寄存器
    .macro _mem_pop_ (rd):
        POP \(rd)

    //初始扩展宏参数
    //num : 参数数量
    .macro _mem_macro_parameter_ (num):
        _param_ : .space (\(num)) * _gpu_thread_num_ + 1
        // 参数区第 0 个字存参数个数（head），其余 num*thread_num 个字为各线程参数。
        LDI r0 _param_
        LDI r1 \(num)
        LDI r2 0
        STR r1 r0 r2    // _param_[0] = num
        
    //传入参数
    // index : 参数列表索引
    // rs r0-r9
    .macro _mem_macro_write_ (index, rs):
        _mem_macro_write_SAVE_:
        MOV r13 \(rs)   // 先保存待写值（r13 为宏临时区，_index 计算不碰它）
        _mem_push_ (r0)
        _mem_push_ (r1)
        _mem_push_ (r2)
        _mem_push_ (r3)
        _mem_push_ (r4)
        _mem_push_ (r5)
        _mem_push_ (r6)
        _mem_push_ (r7)
        _mem_macro_write_INIT_:
        MOV r0 _get_wrap_thread_id_
        MOV r1 _get_wrap_id_

        LDI r10 8
        LDI r11 255
        SHR r2 r0 r10   // r2 = thread_x_id
        AND r3 r0 r11   // r3 = thread_y_id
        SHR r4 r1 r10   // r4 = warp_x_id
        AND r5 r1 r11   // r5 = warp_y_id

        LDI r6 _wrap_thread_x_line_
        LDI r7 _wrap_thread_y_line_
        MUL r4 r4 r6
        MUL r5 r5 r7
        ADD r2 r4 r2    // r2 = gpu_thread_x_id
        ADD r3 r5 r3    // r3 = gpu_thread_y_id

        LDI r10 _wrap_x_line_
        LDI r11 _wrap_thread_x_line_
        MUL r10 r10 r11 // r10 = 每行线程数
        MUL r11 r3 r10
        ADD r2 r11 r2   // r2 = gpu_thread_index

        _mem_macro_write_W_:
        LDI r0 _param_      // 参数区基址
        LDI r1 0
        LDR r14 r0 r1       // r14 = 参数个数（head）
        MUL r14 r2 r14      // r14 = index * 参数个数
        LDI r1 \(index)
        ADD r14 r14 r1      // + 参数下标
        LDI r1 1
        ADD r14 r14 r1      // + 跳过 head 字
        ADD r14 r14 r0      // + 参数区基址
        LDI r1 0
        STR r13 r14 r1      // parameter[index] = rs
        _mem_macro_write_recover_:
        _mem_pop_(r7)
        _mem_pop_(r6)
        _mem_pop_(r5)
        _mem_pop_(r4)
        _mem_pop_(r3)
        _mem_pop_(r2)
        _mem_pop_(r1)
        _mem_pop_(r0)
        
    //读取参数
    // index : 参数列表索引
    // rd r0-r9 
    .macro _mem_macro_read_ (index, rd):
        _mem_macro_read_SAVE_:
        _mem_push_ (r0)
        _mem_push_ (r1)
        _mem_push_ (r2)
        _mem_push_ (r3)
        _mem_push_ (r4)
        _mem_push_ (r5)
        _mem_push_ (r6)
        _mem_push_ (r7)
        _mem_macro_read_INIT_:
        MOV r0 _get_wrap_thread_id_
        MOV r1 _get_wrap_id_

        LDI r10 8
        LDI r11 255
        SHR r2 r0 r10   // r2 = thread_x_id
        AND r3 r0 r11   // r3 = thread_y_id
        SHR r4 r1 r10   // r4 = warp_x_id
        AND r5 r1 r11   // r5 = warp_y_id

        LDI r6 _wrap_thread_x_line_
        LDI r7 _wrap_thread_y_line_
        MUL r4 r4 r6
        MUL r5 r5 r7
        ADD r2 r4 r2    // r2 = gpu_thread_x_id
        ADD r3 r5 r3    // r3 = gpu_thread_y_id

        LDI r10 _wrap_x_line_
        LDI r11 _wrap_thread_x_line_
        MUL r10 r10 r11 // r10 = 每行线程数
        MUL r11 r3 r10
        ADD r2 r11 r2   // r2 = gpu_thread_index

        _mem_macro_read_R_:
        LDI r0 _param_      // 参数区基址
        LDI r1 0
        LDR r14 r0 r1       // r14 = 参数个数（head）
        MUL r14 r2 r14      // r14 = index * 参数个数
        LDI r1 \(index)
        ADD r14 r14 r1      // + 参数下标
        LDI r1 1
        ADD r14 r14 r1      // + 跳过 head 字
        ADD r14 r14 r0      // + 参数区基址
        LDI r1 0
        LDR r13 r14 r1      // r13 = parameter[index]
        _mem_macro_read_recover_:
        _mem_pop_(r7)
        _mem_pop_(r6)
        _mem_pop_(r5)
        _mem_pop_(r4)
        _mem_pop_(r3)
        _mem_pop_(r2)
        _mem_pop_(r1)
        _mem_pop_(r0)
        MOV \(rd) r13
////=========================================================////

    //取字节 
    // rd_h r0-r9 : 高字节 
    // rd_l r0-r9 : 低字节
    // rs r0-r9 : 源寄存器
    .macro _Get_byte_ (rd_h,rd_l,rs):
        // 用 r13/r14 作临时，避免覆盖 r10/r11 传入的操作数。
        LDI r13 8
        LDI r14 255
        SHR \(rd_h) \(rs) r13   // rd_h = 高字节 (rs >> 8)
        AND \(rd_l) \(rs) r14   // rd_l = 低字节 (rs & 0xFF)

    //计算线程网格坐标
    // rx r0-r9 : grid_thread_x_id
    // ry r0-r9 : grid_thread_y_id
    .macro _CALC_grid_thread_id_ (rx,ry):
        _CALC_grid_INIT_:
        MOV r10 _get_wrap_thread_id_
        MOV r11 _get_wrap_id_
        MOV r12 _get_block_x_id_
        MOV r14 _get_block_y_id_

        LDI r2 8
        LDI r3 255
        SHR r4 r10 r2   // r4 = thread_x_id
        AND r5 r10 r3   // r5 = thread_y_id
        SHR r6 r11 r2   // r6 = warp_x_id
        AND r7 r11 r3   // r7 = warp_y_id

        // 每个 block 的跨度 = wrap_line * thread_line
        LDI r10 _wrap_x_line_
        LDI r11 _wrap_thread_x_line_
        MUL r10 r10 r11 // r10 = block_x 跨度
        LDI r11 _wrap_y_line_
        LDI r0 _wrap_thread_y_line_
        MUL r11 r11 r0  // r11 = block_y 跨度
        MUL r10 r12 r10 // block_x * 跨度
        MUL r11 r14 r11 // block_y * 跨度

        // warp 偏移 = warp * thread_line
        LDI r1 _wrap_thread_x_line_
        MUL r6 r6 r1    // warp_x * thread_x_line
        LDI r1 _wrap_thread_y_line_
        MUL r7 r7 r1    // warp_y * thread_y_line
        ADD r4 r6 r4    // warp_x*line + thread_x
        ADD r5 r7 r5    // warp_y*line + thread_y

        ADD r10 r10 r4  // grid_thread_x_id
        ADD r11 r11 r5  // grid_thread_y_id
        MOV \(rx) r10
        MOV \(ry) r11

    //计算线程物理坐标
    // rx r0-r9 : gpu_thread_x_id
    // ry r0-r9 : gpu_thread_y_id
    .macro _CALC_gpu_thread_id_ (rx,ry):
        _CALC_gpu_thread_id_SAVE_:
        _mem_push_ (r0)
        _mem_push_ (r1)
        _mem_push_ (r2)
        _mem_push_ (r3)
        _mem_push_ (r4)
        _mem_push_ (r5)
        _mem_push_ (r6)
        _mem_push_ (r7)

        _CALC_gpu_thread_id_INIT_:
        MOV r0 _get_wrap_thread_id_
        MOV r1 _get_wrap_id_

        LDI r10 8
        LDI r11 255
        SHR r2 r0 r10   // r2 = thread_x_id
        AND r3 r0 r11   // r3 = thread_y_id
        SHR r4 r1 r10   // r4 = warp_x_id
        AND r5 r1 r11   // r5 = warp_y_id

        LDI r6 _wrap_thread_x_line_
        LDI r7 _wrap_thread_y_line_
        MUL r4 r4 r6
        MUL r5 r5 r7
        ADD r10 r4 r2   // r10 = gpu_thread_x_id
        ADD r11 r5 r3   // r11 = gpu_thread_y_id

        _CALC_gpu_thread_id_RECOVER_:
        _mem_pop_(r7)
        _mem_pop_(r6)
        _mem_pop_(r5)
        _mem_pop_(r4)
        _mem_pop_(r3)
        _mem_pop_(r2)
        _mem_pop_(r1)
        _mem_pop_(r0)
        MOV \(rx) r10   // rx = gpu_thread_x_id
        MOV \(ry) r11   // ry = gpu_thread_y_id

    //元素地址计算 
    // rd r0-r9 
    // r_basic r0-r9 
    .macro _CALC_addr_ (rd,r_basic) :
        _CALC_addr_SAVE_:
        _mem_push_(r0)
        _mem_push_(r1)

        _CALC_grid_thread_id_ (r0,r1)

        MOV r10 _get_grid_x_line_
        MUL r10 r1 r10 
        ADD r10 r10 r0

        _CALC_addr_RECOVER_:
        _mem_pop_(r1)
        _mem_pop_(r0)
        ADD \(rd) r10 \(r_basic)

    //通用寄存器初始化
    // data : 初始数据 
    .macro _REGFILE_init_ (data):
        LDI r0 \(data)
        MOV r1 r0
        MOV r2 r0
        MOV r3 r0
        MOV r4 r0
        MOV r5 r0
        MOV r6 r0
        MOV r7 r0
        MOV r8 r0
        MOV r9 r0
        MOV r10 r0
        MOV r11 r0
        MOV r12 r0
        MOV r13 r0
        MOV r14 r0 

////======================= GPU启动内核 =======================////
.macro _THREAD_start_ : 
    _THREAD_start_KERNEL_MEM_INIT_:
    _mem_macro_parameter_ (8)
    _init_mem_stack_ (16)

    _THREAD_start_INIT_:
    _CALC_grid_thread_id_ (r0,r1)
    //边界检验：0 <= grid_x < grid_x_line 且 0 <= grid_y < grid_y_line 才启用
        LDI r2 2
        LDI r3 1
        LDI r4 0
        MOV r8 _get_grid_x_line_        // r8 = x 方向上界
        MOV r9 _get_grid_y_line_        // r9 = y 方向上界
        // (grid_x < grid_x_line) ? 2 : 0
        SUB r8 r0 r8
        SEL r10 r2 r4 _ULT_
        // (grid_y < grid_y_line) ? 1 : 0
        SUB r9 r1 r9
        SEL r11 r3 r4 _ULT_
        OR r10 r10 r11                  // 两位都置位 = 3 才在界内
        LDI r0 3
        SUB r0 r10 r0                   // r0 = 3 - mask（全在界内则为 0）
    //启用线程 (r0!=0)? 不启用 : 启用
        HLTF _NE_
        _REGFILE_init_ (0) // r0-r14 <= 0
