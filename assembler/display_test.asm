// 显示屏外设冒烟测试：把 0x8000（x=0,y=0）写成 0xF800（纯红），0x80FF 写成 0x07E0（纯绿）
.kernel display_test :
.CONFIG
grid_x = 1
grid_y = 1
warp_thread_x = 1
warp_thread_y = 1
LDI r0 0xF800
LDI r1 0x8000
STR r0 r1 0
LDI r2 0x07E0
LDI r3 0x80FF
STR r2 r3 0
DONE
