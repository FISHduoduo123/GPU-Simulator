//! GPU 模拟器命令行入口：加载程序镜像，运行到 HLT/DONE 或上限，默认安静运行（仅结束时打印摘要行）；--trace 恢复逐周期三表打印。
//!
//! 用法：
//!   gpu run <程序文件> [最大周期] [--cfg-base HEX] [--trace] [--fps N] [--max-cycles N]
//!   --trace：run 模式逐周期打印整机状态（默认安静，仅结束时打印摘要行）
//!   gpu step <程序文件> [周期数] [--cfg-base HEX] —— 逐周期推进（整机单步）
//!
//! 程序文件支持两类：
//!   - **.hex 内存镜像**：`ADDR: w0 w1 …`（地址/字均为 16 进制半字）
//!   - 汇编/24bit 十六进制程序：每行一条指令，`#` 后为注释，如 `0xA210` 或助记符（见 [`asm`]）

use std::io::{self, IsTerminal, Write};
use std::process::ExitCode;

use gpu_core::{Framebuffer, Gpu, GpuOut, Memory, enc, enc_ldi, op};

// ---------------------------------------------------------------------------
// 显存显示屏窗口（Win32 FFI，零依赖，见 docs/display_spec.md）
// ---------------------------------------------------------------------------
mod win32_display {
    use std::cell::RefCell;

    use crate::Framebuffer;

    const WS_OVERLAPPEDWINDOW: u32 = 0x00CF_0000;
    const WM_CLOSE: u32 = 0x0010;
    const WM_DESTROY: u32 = 0x0002;
    const WM_ERASEBKGND: u32 = 0x0014;
    const WM_PAINT: u32 = 0x000F;
    const WM_QUIT: u32 = 0x0012;
    const PM_REMOVE: u32 = 0x0001;
    const CS_HREDRAW: u32 = 0x0002;
    const CS_VREDRAW: u32 = 0x0001;
    const SW_SHOW: i32 = 5;
    const SRCCOPY: u32 = 0x00CC_0020;
    const BI_RGB: u32 = 0;
    const DIB_RGB_COLORS: u32 = 0;
    const BLACK_BRUSH: i32 = 4;

    thread_local! {
        /// 最新一帧 BGRX（0x00BBGGRR）像素，wndproc 的 WM_PAINT 用它重绘。
        static PIXELS: RefCell<Vec<u32>> = const { RefCell::new(Vec::new()) };
    }

    #[repr(C)]
    struct WndClassW {
        style: u32,
        lpfn_wnd_proc: Option<unsafe extern "system" fn(isize, u32, usize, isize) -> isize>,
        cb_cls_extra: i32,
        cb_wnd_extra: i32,
        h_instance: isize,
        h_icon: isize,
        h_cursor: isize,
        hbr_background: isize,
        lpsz_menu_name: *const u16,
        lpsz_class_name: *const u16,
    }

    #[repr(C)]
    #[derive(Default)]
    struct Point {
        x: i32,
        y: i32,
    }

    #[repr(C)]
    struct Msg {
        hwnd: isize,
        message: u32,
        w_param: usize,
        l_param: isize,
        time: u32,
        pt: Point,
    }

    #[repr(C)]
    struct BitmapInfoHeader {
        bi_size: u32,
        bi_width: i32,
        bi_height: i32,
        bi_planes: u16,
        bi_bit_count: u16,
        bi_compression: u32,
        bi_size_image: u32,
        bi_x_pels: i32,
        bi_y_pels: i32,
        bi_clr_used: u32,
        bi_clr_important: u32,
    }

    #[repr(C)]
    struct BitmapInfo {
        bmi_header: BitmapInfoHeader,
    }

    #[repr(C)]
    #[derive(Default, Clone, Copy)]
    struct Rect {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }

    #[repr(C)]
    struct PaintStruct {
        hdc: isize,
        f_erase: i32,
        rc_paint: Rect,
        f_restore: i32,
        f_inc_update: i32,
        rgb_reserved: [u8; 32],
    }

    #[link(name = "user32")]
    extern "system" {
        fn RegisterClassW(lp_wnd_class: *const WndClassW) -> u16;
        fn CreateWindowExW(
            dw_ex_style: u32,
            lp_class_name: *const u16,
            lp_window_name: *const u16,
            dw_style: u32,
            x: i32,
            y: i32,
            n_width: i32,
            n_height: i32,
            h_wnd_parent: isize,
            h_menu: isize,
            h_instance: isize,
            lp_param: isize,
        ) -> isize;
        fn ShowWindow(h_wnd: isize, n_cmd_show: i32) -> i32;
        fn PeekMessageW(lp_msg: *mut Msg, h_wnd: isize, min: u32, max: u32, remove: u32) -> i32;
        fn TranslateMessage(lp_msg: *const Msg) -> i32;
        fn DispatchMessageW(lp_msg: *const Msg) -> isize;
        fn DefWindowProcW(h_wnd: isize, msg: u32, w_param: usize, l_param: isize) -> isize;
        fn PostQuitMessage(n_exit_code: i32);
        fn DestroyWindow(h_wnd: isize) -> i32;
        fn GetDC(h_wnd: isize) -> isize;
        fn ReleaseDC(h_wnd: isize, h_dc: isize) -> i32;
        fn GetClientRect(h_wnd: isize, lp_rect: *mut Rect) -> i32;
        fn AdjustWindowRect(lp_rect: *mut Rect, dw_style: u32, b_menu: i32) -> i32;
        fn BeginPaint(h_wnd: isize, lp_paint: *mut PaintStruct) -> isize;
        fn EndPaint(h_wnd: isize, lp_paint: *const PaintStruct) -> i32;
        fn GetStockObject(i: i32) -> isize;
    }

    #[link(name = "gdi32")]
    extern "system" {
        fn StretchDIBits(
            hdc: isize,
            x_dest: i32,
            y_dest: i32,
            w_dest: i32,
            h_dest: i32,
            x_src: i32,
            y_src: i32,
            w_src: i32,
            h_src: i32,
            lp_bits: *const u32,
            lp_bmi: *const BitmapInfo,
            i_usage: u32,
            rop: u32,
        ) -> i32;
    }

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    const W: u32 = 256;
    const H: u32 = 128;
    const SCALE: i32 = 4;

    unsafe extern "system" fn wnd_proc(hwnd: isize, msg: u32, w_param: usize, l_param: isize) -> isize {
        match msg {
            WM_CLOSE => {
                DestroyWindow(hwnd);
                0
            }
            WM_DESTROY => {
                PostQuitMessage(0);
                0
            }
            WM_ERASEBKGND => 1, // 自己画，不让系统擦底色闪烁
            WM_PAINT => {
                let mut ps = PaintStruct {
                    hdc: 0,
                    f_erase: 0,
                    rc_paint: Rect::default(),
                    f_restore: 0,
                    f_inc_update: 0,
                    rgb_reserved: [0; 32],
                };
                let hdc = BeginPaint(hwnd, &mut ps);
                draw_client(hwnd, hdc);
                EndPaint(hwnd, &ps);
                0
            }
            _ => DefWindowProcW(hwnd, msg, w_param, l_param),
        }
    }

    /// 把 framebuffer 拉伸铺满客户区（处理窗口缩放）。
    unsafe fn draw_client(hwnd: isize, hdc: isize) {
        let pixels = PIXELS.with(|p| p.borrow().clone());
        if pixels.len() != (W * H) as usize {
            return;
        }
        let mut rc = Rect::default();
        if GetClientRect(hwnd, &mut rc) == 0 {
            return;
        }
        let cw = (rc.right - rc.left).max(1);
        let ch = (rc.bottom - rc.top).max(1);
        // 负 bi_height = 自上而下 DIB（第 0 行即顶端）
        let bmi = BitmapInfo {
            bmi_header: BitmapInfoHeader {
                bi_size: std::mem::size_of::<BitmapInfoHeader>() as u32,
                bi_width: W as i32,
                bi_height: -(H as i32),
                bi_planes: 1,
                bi_bit_count: 32,
                bi_compression: BI_RGB,
                bi_size_image: 0,
                bi_x_pels: 0,
                bi_y_pels: 0,
                bi_clr_used: 0,
                bi_clr_important: 0,
            },
        };
        StretchDIBits(
            hdc,
            0,
            0,
            cw,
            ch,
            0,
            0,
            W as i32,
            H as i32,
            pixels.as_ptr(),
            &bmi,
            DIB_RGB_COLORS,
            SRCCOPY,
        );
    }

    /// 显存窗口：256×128 画布、4 倍放大（客户区 1024×512），标题 `gpu-display`。
    pub struct DisplayWindow {
        hwnd: isize,
        open: bool,
    }

    impl DisplayWindow {
        /// 打开窗口；失败返回 `None`（不影响模拟，静默降级为无窗模式）。
        pub fn open() -> Option<Self> {
            unsafe {
                let class_name = wide("GpuDisplayWindowClass");
                let title = wide("gpu-display");
                let wc = WndClassW {
                    style: CS_HREDRAW | CS_VREDRAW,
                    lpfn_wnd_proc: Some(wnd_proc),
                    cb_cls_extra: 0,
                    cb_wnd_extra: 0,
                    h_instance: 0,
                    h_icon: 0,
                    h_cursor: 0,
                    hbr_background: GetStockObject(BLACK_BRUSH),
                    lpsz_menu_name: std::ptr::null(),
                    lpsz_class_name: class_name.as_ptr(),
                };
                let atom = RegisterClassW(&wc);
                if atom == 0 {
                    eprintln!("[display] RegisterClassW 失败，显示窗口不可用");
                    return None;
                }
                let mut rc = Rect {
                    left: 0,
                    top: 0,
                    right: W as i32 * SCALE,
                    bottom: H as i32 * SCALE,
                };
                AdjustWindowRect(&mut rc, WS_OVERLAPPEDWINDOW, 0);
                let hwnd = CreateWindowExW(
                    0,
                    class_name.as_ptr(),
                    title.as_ptr(),
                    WS_OVERLAPPEDWINDOW,
                    100,
                    100,
                    rc.right - rc.left,
                    rc.bottom - rc.top,
                    0,
                    0,
                    0,
                    0,
                );
                if hwnd == 0 {
                    eprintln!("[display] CreateWindowExW 失败，显示窗口不可用");
                    return None;
                }
                ShowWindow(hwnd, SW_SHOW);
                Some(Self { hwnd, open: true })
            }
        }

        /// 窗口是否还开着。
        pub fn is_open(&self) -> bool {
            self.open
        }

        /// 处理窗口消息；仅当 `frame` 有新帧（初始化/REFRESH/CLEAR）时才重绘。
        /// 返回是否有新帧被上屏（dirty 为 true）。
        pub fn pump_and_present(&mut self, frame: &mut Framebuffer) -> bool {
            if !self.open {
                return false;
            }
            let dirty = frame.take_dirty();
            unsafe {
                let mut msg = Msg {
                    hwnd: 0,
                    message: 0,
                    w_param: 0,
                    l_param: 0,
                    time: 0,
                    pt: Point::default(),
                };
                while PeekMessageW(&mut msg, 0, 0, 0, PM_REMOVE) != 0 {
                    if msg.message == WM_QUIT {
                        self.open = false;
                        return false;
                    }
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
                if !dirty {
                    return false; // 无新帧：不重绘（画面内容不变）
                }
                let mut pixels = Vec::with_capacity(256 * 128);
                frame.fill_bgra32(&mut pixels);
                PIXELS.with(|p| *p.borrow_mut() = pixels);
                let hdc = GetDC(self.hwnd);
                if hdc != 0 {
                    draw_client(self.hwnd, hdc);
                    ReleaseDC(self.hwnd, hdc);
                }
            }
            true
        }

        /// 只处理消息（模拟已结束、画面不再变化时用）；`false` = 用户已关窗。
        pub fn pump(&mut self) -> bool {
            if !self.open {
                return false;
            }
            unsafe {
                let mut msg = Msg {
                    hwnd: 0,
                    message: 0,
                    w_param: 0,
                    l_param: 0,
                    time: 0,
                    pt: Point::default(),
                };
                while PeekMessageW(&mut msg, 0, 0, 0, PM_REMOVE) != 0 {
                    if msg.message == WM_QUIT {
                        self.open = false;
                        return false;
                    }
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
            }
            self.open
        }
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(|s| s.as_str()) {
        None | Some("-h") | Some("--help") => { print_help(); ExitCode::SUCCESS }
        Some("run") => run_device(&args[1..], false),
        Some("step") => run_device(&args[1..], true),
        Some(other) => {
            eprintln!("未知命令：{other}（试试 `gpu --help`）");
            ExitCode::FAILURE
        }
    }
}

fn print_help() {
    println!(
        "GPU 模拟器命令行\n\n\
         用法：\n  gpu run <程序文件> [最大周期] [--cfg-base HEX] [--trace] [--fps N] [--max-cycles N] [--dump-fb 文件|-]\n  gpu step <程序文件> [周期数] [--cfg-base HEX]\n\n         --trace：run 模式逐周期打印整机三表；默认安静，run 结束时仅打印摘要行。\n         --fps N：窗口按 N 帧/秒播放（0 = 不限速，默认 15）。每次 REFRESH 上屏后休眠 1000/N 毫秒。\n         --max-cycles N：最大周期数（0 = 无限；缺省无限运行，直到 done / 关窗退出）；位置参数 [最大周期] 与本选项二选一。\n         --dump-fb <文件|->：无头模式（不开显示窗），运行到 done / 首次 REFRESH / 最大周期，把帧缓冲按显存地址序写成 .hex 镜像（- 表示 stdout）。\n\n\
         非交互环境（stdin 非 TTY / 管道 / 重定向）下不再阻塞：读一行有则用之，否则默认 1；\n\
         也可用 --cfg-base <HEX>（或 --cfg-base=<HEX>）直接指定，完全跳过询问。\n\
         run/step 都是整机运行（调度器 + 4 warp + 全局内存 + SYNC）。启动时先载入程序镜像，\n\
         再询问 kernel 表基址（16 进制，空=1（地址 0 保留给控制端口），范围 0..65535），回车即产生一次 start 上升沿。启动列表固定从 0x0001 起，含 .DATA 的镜像也恒成立（默认即可）。\n\
         step 模式下每走一周期会提示：s/空行=下一周期，m=以 .hex 镜像格式打印当前内存，q/EOF=退出；\n\
         停机（HLT/DONE）后自动结束。[周期数] 为单步上限（缺省不限）；run 的[最大周期]缺省为无限（0 = 无限）。\n\n\
         程序文件：\n\
         - .hex 内存镜像：每行 `地址: 字0 字1 …`（地址/字均为 16 进制半字）\n\
         - 汇编/24bit 十六进制：每行一条指令，`#` 注释；支持助记符（见下）\n\n\
         助记符：LDI rX imm | MOV rX rY | MOV.M rX | ADD/SUB/MUL/XOR/AND/OR/NOT/SHL/SHR rD rA [rB]\n\
         HADD/HSUB/HMUL/HRECIP/HMAX/HMIN rD rA [rB] | STR rData rBase | LDR rDst rBase\n\
         PUSH rData | POP rDst | BRA addr | BRAF addr cond | BRAP addr | REA | CALL addr | RET\n\
         HLT | HLTF cond | DONE | DONEF cond | NOP | SYNC"
    );
}

/// 载入程序镜像到统一内存（65536 个半字），返回 (Memory, 描述)。
fn load_memory(body: &str) -> Result<(Memory, String), String> {
    let mut mem = Memory::new(65536);
    let first = body.trim().lines().find(|l| !l.trim().is_empty()).unwrap_or("");
    if first.contains(':') {
        let pairs = parse_hex_image(body)?;
        let max_addr = pairs.iter().map(|&(a, _)| a).max().unwrap_or(0);
        for (a, w) in &pairs {
            mem.write(*a as u32, *w);
        }
        Ok((mem, format!(".hex 镜像 {} 个字（0x0000–0x{:04X}）", pairs.len(), max_addr)))
    } else {
        let prog = assemble(body).map_err(|l| format!("第 {l} 行无法解析"))?;
        let mut addr: u16 = 0;
        for i in &prog {
            mem.write(addr as u32, (i >> 8) as u16);
            mem.write(addr.wrapping_add(1) as u32, ((i & 0xFF) as u16) << 8);
            addr = addr.wrapping_add(2);
        }
        Ok((mem, format!("汇编 {} 条指令（装入 0x0000–0x{:04X}）", prog.len(), addr.wrapping_sub(2))))
    }
}

/// 运行整机（run / step 共用）：载入镜像 → 询问 kernel 表基址 → 默认安静运行（仅结束时打印摘要行）；--trace 恢复逐周期三表打印。
fn run_device(args: &[String], step_mode: bool) -> ExitCode {
    // 提取 --cfg-base <HEX>（可选；给了就不再询问 kernel 表基址）
    let mut cfg_base_arg: Option<String> = None;
    let mut trace = false;
    let mut fps: u32 = 15; // 默认 15 FPS；0 = 不节流
    let mut max_cycles_arg: Option<u64> = None;
    let mut dump_fb_arg: Option<String> = None;
    let mut pos: Vec<&String> = Vec::with_capacity(args.len());
    let mut i = 0;
    while i < args.len() {
        let a = &args[i];
        if a == "--cfg-base" {
            let Some(v) = args.get(i + 1) else {
                eprintln!("--cfg-base 需要一个 16 进制参数");
                return ExitCode::FAILURE;
            };
            cfg_base_arg = Some(v.clone());
            i += 2;
        } else if let Some(v) = a.strip_prefix("--cfg-base=") {
            cfg_base_arg = Some(v.to_string());
            i += 1;
        } else if a == "--fps" {
            let Some(v) = args.get(i + 1) else {
                eprintln!("--fps 需要一个帧率参数（0 = 不节流，默认 15）");
                return ExitCode::FAILURE;
            };
            match v.parse::<u32>() {
                Ok(n) => fps = n,
                Err(_) => { eprintln!("--fps 需要非负整数，得到：{v}"); return ExitCode::FAILURE; }
            }
            i += 2;
        } else if let Some(v) = a.strip_prefix("--fps=") {
            match v.parse::<u32>() {
                Ok(n) => fps = n,
                Err(_) => { eprintln!("--fps 需要非负整数，得到：{v}"); return ExitCode::FAILURE; }
            }
            i += 1;
        } else if a == "--max-cycles" {
            let Some(v) = args.get(i + 1) else {
                eprintln!("--max-cycles 需要一个整数参数（0 = 无限）");
                return ExitCode::FAILURE;
            };
            match v.parse::<u64>() {
                Ok(0) => max_cycles_arg = Some(u64::MAX),
                Ok(n) => max_cycles_arg = Some(n),
                Err(_) => { eprintln!("--max-cycles 需要非负整数，得到：{v}"); return ExitCode::FAILURE; }
            }
            i += 2;
        } else if let Some(v) = a.strip_prefix("--max-cycles=") {
            match v.parse::<u64>() {
                Ok(0) => max_cycles_arg = Some(u64::MAX),
                Ok(n) => max_cycles_arg = Some(n),
                Err(_) => { eprintln!("--max-cycles 需要非负整数，得到：{v}"); return ExitCode::FAILURE; }
            }
            i += 1;
        } else if a == "--trace" {
            trace = true;
            i += 1;
        } else if a == "--dump-fb" {
            let Some(v) = args.get(i + 1) else {
                eprintln!("--dump-fb 需要一个输出文件参数（- 表示 stdout）");
                return ExitCode::FAILURE;
            };
            dump_fb_arg = Some(v.clone());
            i += 2;
        } else if let Some(v) = a.strip_prefix("--dump-fb=") {
            dump_fb_arg = Some(v.to_string());
            i += 1;
        } else {
            pos.push(a);
            i += 1;
        }
    }
    let frame_delay: Option<std::time::Duration> = if fps == 0 {
        None
    } else {
        Some(std::time::Duration::from_micros(1_000_000 / fps as u64))
    };
    let Some(path) = pos.first() else {
        eprintln!("缺少程序文件（用法见 gpu --help）");
        return ExitCode::FAILURE;
    };
    let body = match std::fs::read_to_string(path) {
        Ok(b) => b,
        Err(e) => { eprintln!("读取 {} 失败：{e}", path); return ExitCode::FAILURE; }
    };
    let maxcycles = match (pos.get(1), max_cycles_arg) {
        (Some(_), Some(_)) => {
            eprintln!("最大周期不能同时用位置参数和 --max-cycles 指定");
            return ExitCode::FAILURE;
        }
        (Some(s), None) => match s.parse::<u64>() {
            Ok(v) => v,
            Err(_) => { eprintln!("最大周期需要非负整数，得到：{s}"); return ExitCode::FAILURE; }
        },
        (None, Some(v)) => v,
        (None, None) => u64::MAX, // 缺省 = 无限运行
    };
    let (mem, desc) = match load_memory(&body) {
        Ok(v) => v,
        Err(e) => { eprintln!("{e}"); return ExitCode::FAILURE; }
    };
    let cfg_base = match &cfg_base_arg {
        Some(s) => match parse_addr(s, "--cfg-base") {
            Ok(v) => v,
            Err(e) => { eprintln!("{e}"); return ExitCode::FAILURE; }
        },
        None => match prompt_kernel_base() {
            Ok(b) => b,
            Err(e) => { eprintln!("{e}"); return ExitCode::FAILURE; }
        },
    };
    let mut g = Gpu::with_memory(mem, cfg_base);
    let cycle_limit = if maxcycles == u64::MAX { "不限".to_string() } else { maxcycles.to_string() };
    let headless = dump_fb_arg.is_some();
    if headless {
        // 无头导出：状态行走 stderr，stdout 留给 --dump-fb -
        eprintln!("== GPU 设备：{}，kernel 表基址=0x{:04X}，最大 {} 周期 ==", desc, cfg_base, cycle_limit);
    } else {
        println!("== GPU 设备：{}，kernel 表基址=0x{:04X}，最大 {} 周期 ==", desc, cfg_base, cycle_limit);
    }

    // 显存显示屏：仅 run 模式开窗（step 保持终端单步体验）；关窗 = 退出进程
    let mut display = if step_mode || headless {
        None
    } else {
        win32_display::DisplayWindow::open()
    };
    if let Some(d) = display.as_mut() {
        let _ = d.pump_and_present(&mut g.display); // 初始帧（黑屏）
    }
    if headless {
        let _ = g.display.take_dirty(); // 取走 Framebuffer::new() 的初始 dirty（上电黑屏）
    }

    let mut window_closed = false;
    let mut out = g.step(true); // 回车 → 一次 start 上升沿
    if trace || step_mode {
        print_gpu(&g, &out);
    }
    // 批量步进：run 默认路径（无头直通到 done/首次 REFRESH/上限；窗口模式 256 拍一批）；trace/step 仍逐拍。
    let batch = !trace && !step_mode;
    let mut advanced: u64 = 1; // 上一轮实际推进的周期数（窗口泵按周期节流）
    let mut pump_tick: u64 = 0;
    loop {
        // 窗口每 256 周期才泵一次消息（PeekMessageW 为系统调用，逐周期调用浪费）；
        // 未到点只查 dirty 决定是否重绘（此时不碰消息队列）
        if let Some(d) = display.as_mut() {
            pump_tick += advanced;
            let due = pump_tick >= 256 || g.display.is_dirty();
            if due {
                pump_tick = 0;
                let shown = d.pump_and_present(&mut g.display);
                if shown {
                    if let Some(delay) = frame_delay {
                        std::thread::sleep(delay);
                    }
                }
                if !d.is_open() {
                    println!("[窗口已关闭] 退出（已运行 {} 周期）", out.cycle);
                    window_closed = true;
                    break;
                }
            }
        }
        if headless && g.display.is_dirty() {
            break; // 首次 REFRESH（帧缓冲被刷新）→ 停，捕获第一帧
        }
        if out.done {
            if headless { eprintln!("[done] 已在周期 {} 完成", out.cycle); }
            else { println!("[done] 已在周期 {} 完成", out.cycle); }
            break;
        }
        if out.cycle >= maxcycles {
            if headless { eprintln!("[达到最大周期 {}，停止]", maxcycles); }
            else { println!("[达到最大周期 {}，停止]", maxcycles); }
            break;
        }
        if step_mode && !wait_next_step(&g.mem) {
            println!("[用户退出] 已运行 {} 周期", out.cycle);
            break;
        }
        let before = out.cycle;
        if batch {
            // 无头：预算 = 距 maxcycles 的剩余拍数（0 = 不限，与 CLI 约定一致）；
            // 窗口：256 拍一批（保持 256 周期泵消息的响应节奏）。
            let budget: u64 = if headless {
                if maxcycles == u64::MAX { 0 } else { maxcycles.saturating_sub(out.cycle) }
            } else if maxcycles == u64::MAX {
                256
            } else {
                256u64.min(maxcycles.saturating_sub(out.cycle))
            };
            out = g.step_until(budget);
        } else {
            out = g.step(false);
        }
        advanced = out.cycle.saturating_sub(before).max(1);
        if trace || step_mode {
            print_gpu(&g, &out);
        }
    }
    // 无头导出：把帧缓冲按显存 addr 序写成 .hex 镜像（- 表示 stdout）
    if let Some(dst) = dump_fb_arg.as_deref() {
        let text = dump_framebuffer_hex(&g.display);
        if dst == "-" {
            print!("{}", text);
        } else {
            match std::fs::write(dst, text) {
                Ok(_) => eprintln!("[dump-fb] 已写出 {}", dst),
                Err(e) => { eprintln!("写出 {} 失败：{e}", dst); return ExitCode::FAILURE; }
            }
        }
    }
    // 模拟结束但窗口还开着：保留最后画面，终端按回车退出（关窗同样退出）
    if !window_closed {
        if let Some(d) = display.as_mut() {
            println!("[完成] 屏幕保留最后画面；在终端按回车退出（也可关闭窗口）。");
            let (tx, rx) = std::sync::mpsc::channel::<()>();
            std::thread::spawn(move || {
                let mut line = String::new();
                let _ = std::io::stdin().read_line(&mut line);
                let _ = tx.send(());
            });
            loop {
                if !d.pump() {
                    break; // 关窗退出
                }
                if rx.try_recv().is_ok() {
                    break; // 终端回车退出
                }
                std::thread::sleep(std::time::Duration::from_millis(30));
            }
        }
    }
    ExitCode::SUCCESS
}

/// 把帧缓冲按显存 addr 序导出为 `.hex` 镜像格式（addr 0x8000..=0xFFFF，每行 8 个半字）。
///
/// 显存地址是列优先的（`addr = 0x8000 | (x<<7) | y`，x=addr[14:7]、y=addr[6:0]），
/// 帧缓冲 `px` 是行主序 `y*FB_W + x`，这里按 addr 序逐点取 `get(x,y)`，与 `sim3d`
/// 收集的 `M[0x8000:0x10000]` 逐半字可比（REFRESH 的转置是双射）。
fn dump_framebuffer_hex(fb: &Framebuffer) -> String {
    let mut s = String::new();
    let mut addr: u32 = 0x8000;
    while addr < 0x10000 {
        s.push_str(&format!("{:04X}:", addr));
        for _ in 0..8 {
            let x = ((addr >> 7) & 0xFF) as usize;
            let y = (addr & 0x7F) as usize;
            s.push_str(&format!(" {:04X}", fb.get(x, y)));
            addr += 1;
        }
        s.push('\n');
    }
    s
}

/// 解析 `.hex` 内存镜像：每行 `ADDR: w0 w1 …`（地址与字均为十六进制半字）。
fn parse_hex_image(src: &str) -> Result<Vec<(u16, u16)>, String> {
    let mut out: Vec<(u16, u16)> = Vec::new();
    for (n, raw) in src.lines().enumerate() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let (add, rest) = line.split_once(':').ok_or_else(|| format!("第 {} 行缺少冒号", n + 1))?;
        let base = u16::from_str_radix(add.trim(), 16)
            .map_err(|_| format!("第 {} 行地址不是十六进制", n + 1))?;
        for (i, w) in rest.split_whitespace().enumerate() {
            let w = u16::from_str_radix(w, 16)
                .map_err(|_| format!("第 {} 行第 {} 个字不是十六进制", n + 1, i + 1))?;
            out.push((base.wrapping_add(i as u16), w));
        }
    }
    if out.is_empty() {
        Err("空 .hex 镜像".to_string())
    } else {
        Ok(out)
    }
}

/// 解析地址输入：一律按 16 进制（`0x…` 前缀可有可无）；超 0..65535 拒绝。
/// 调用方需自行处理空输入（kernel 表基址的空输入 = 默认 1，地址 0 保留给控制端口）。
fn parse_addr(t: &str, what: &str) -> Result<u16, String> {
    if t.is_empty() {
        return Err(format!("空的 {what}（需为 16 进制）"));
    }
    let h = t.strip_prefix("0x").or_else(|| t.strip_prefix("0X")).unwrap_or(t);
    let v = u32::from_str_radix(h, 16).map_err(|_| format!("无效的 {what}（需为 16 进制）：{t}"))?;
    if v > 0xFFFF {
        return Err(format!("{what} 超出范围 0..65535：{t}"));
    }
    Ok(v as u16)
}

/// 读取 kernel 表基址（16 进制、空=默认 1、范围 0..65535）。
/// 默认 1：地址 0 保留给控制端口（屏幕等设备控制映射）；启动列表固定从 0x0001 起（裁决 (b)，2026-12-10），含 .DATA 的镜像也恒成立。
/// TTY：交互式询问；非 TTY（管道/重定向/无控制台）：读一行有则用之，否则默认 1，绝不阻塞。
/// 显式输入 0 仍被接受（兼容旧镜像）。
fn prompt_kernel_base() -> Result<u16, String> {
    if io::stdin().is_terminal() {
        print!("Enter kernel 表基址 (16 进制; default 1): ");
        io::stdout().flush().map_err(|e| e.to_string())?;
    }
    let mut line = String::new();
    match io::stdin().read_line(&mut line) {
        Ok(_) => {
            let t = line.trim();
            if t.is_empty() { Ok(1) } else { parse_addr(t, "kernel 表基址") }
        }
        Err(_) => Ok(1), // 非交互环境读 stdin 失败：按默认 1 继续，不卡死
    }
}

/// 打印 GPU 顶层内部状态（与单 warp 演示一致的 ASCII 表格）：
/// ① 调度器 ② 每 warp 汇总（WCU/PC/使能/BRU） ③ 每 warp×核心 寄存器组。
fn print_gpu(g: &Gpu, o: &GpuOut) {
    let sd = &g.sched;

    // ① 调度器 + 全局状态
    let g_header: Vec<String> = ["cycle", "running", "done", "cfg.code", "cfg.next", "block", "grid", "光标", "载入", "派完"]
        .iter().map(|s| s.to_string()).collect();
    let g_rows: Vec<Vec<String>> = vec![vec![
        format!("{}", o.cycle),
        format!("{}", o.running),
        format!("{}", o.done),
        format!("0x{:04X}", sd.cfg[0]),
        format!("0x{:04X}", sd.cfg[1]),
        format!("{}x{}", sd.cfg[2], sd.cfg[3]),
        format!("{}x{}", sd.cfg[4], sd.cfg[5]),
        format!("({},{})", sd.nxt_x, sd.nxt_y),
        format!("{}", sd.cfg_loaded),
        format!("{}", sd.all_dispatched),
    ]];
    let g_right: Vec<bool> = vec![true, true, true, true, true, false, false, false, true, true];

    // ② 每 warp 汇总
    let w_header: Vec<String> = ["warp", "WCU", "task_addr", "coord", "mem_en", "pc", "en", "freeze", "sync", "BRU", "conv", "call"]
        .iter().map(|s| s.to_string()).collect();
    let mut w_rows: Vec<Vec<String>> = Vec::with_capacity(4);
    for (k, w) in g.warps.iter().enumerate() {
        let en = w.en.iter().map(|&e| if e { "ON" } else { "--" }).collect::<Vec<_>>().join(" ");
        let conv = w.bru.conv_stack.iter()
            .map(|e| format!("p{} m{:X}@{:04X}", e.path, e.mask4, e.ret_addr))
            .collect::<Vec<_>>().join(", ");
        let call = w.bru.call_stack.iter().map(|a| format!("0x{:04X}", a)).collect::<Vec<_>>().join(", ");
        w_rows.push(vec![
            format!("{k}"),
            format!("{:?}", w.wcu.state),
            format!("0x{:04X}", w.wcu.task_addr),
            format!("({},{})({},{})", w.wcu.block_x, w.wcu.block_y, w.wcu.grid_x, w.wcu.grid_y),
            format!("{}", w.wcu.mem_en),
            format!("0x{:04X}", w.pc),
            en,
            format!("{}", w.freeze),
            format!("{}", w.sync_req),
            format!("{}({})", bru_state_name(w.bru.state), w.bru.state),
            if conv.is_empty() { "-".to_string() } else { conv },
            if call.is_empty() { "-".to_string() } else { call },
        ]);
    }
    let w_right: Vec<bool> = vec![true, true, true, false, true, true, false, true, true, false, false, false];

    // ③ 每 warp×核心：stt/mask/flags/ctr + r0..r15
    let mut r_header: Vec<String> =
        ["w", "c", "stt", "mask", "flags", "ctr"].iter().map(|s| s.to_string()).collect();
    r_header.extend((0..16).map(|i| format!("r{i}")));
    let mut r_rows: Vec<Vec<String>> = Vec::with_capacity(16);
    for (wi, warp) in g.warps.iter().enumerate() {
        for (c, p) in warp.cores.iter().enumerate() {
            let regs = p.rf.snapshot();
            let mut row: Vec<String> = vec![
                format!("{wi}"),
                format!("{c}"),
                status_name(p.status).to_string(),
                format!("{:X}", p.mask_port() as u8),
                format!("0x{:04X}", p.flags_port()),
                format!("0x{:04X}", p.stack_ctr),
            ];
            row.extend(regs.iter().map(|v| format!("{v:04X}")));
            r_rows.push(row);
        }
    }
    let r_right: Vec<bool> = std::iter::repeat_n(false, 6)
        .chain(std::iter::repeat_n(true, 16)).collect();

    let target = table_total(&g_header, &g_rows)
        .max(table_total(&w_header, &w_rows))
        .max(table_total(&r_header, &r_rows));
    table_print(&g_header, &g_rows, &g_right, target);
    table_print(&w_header, &w_rows, &w_right, target);
    table_print(&r_header, &r_rows, &r_right, target);
    println!();
}

/// 交互单步：`s`/空行=走下一周期；`m`=以 .hex 镜像格式打印当前内存（不推进周期）；`q`/EOF=退出。
/// 返回 `true` 表示继续下一周期。
fn wait_next_step(mem: &Memory) -> bool {
    loop {
        print!(">>> s=下一周期，m=打印内存(hex)，q=退出: ");
        let _ = io::stdout().flush();
        let mut line = String::new();
        match io::stdin().read_line(&mut line) {
            Ok(0) => return false, // EOF
            Ok(_) => {}
            Err(_) => return false,
        }
        match line.trim().to_ascii_lowercase().as_str() {
            "" | "s" => return true,
            "q" => return false,
            "m" => {
                println!("== 内存（hex 镜像格式，共 {} 字）==", mem.len());
                print!("{}", mem.dump_hex());
            }
            _ => println!("无效输入：请输入 s / m / q"),
        }
    }
}

/// BRU 三状态编号的可读名称（0 普通 / 1 收敛路径1 / 2 收敛路径2）。
fn bru_state_name(state: u8) -> &'static str {
    match state {
        0 => "普通",
        1 => "收敛·路径1",
        2 => "收敛·路径2",
        _ => "未知",
    }
}

/// 核心系统状态寄存器（2bit）的可读名称：00 正常 / 01 HLT / 11 DONE。
fn status_name(status: u8) -> &'static str {
    match status & 0x3 {
        0b00 => "RUN",
        0b01 => "HLT",
        0b10 => "RSV",
        0b11 => "DONE",
        _ => "?",
    }
}

/// 计算出各列显示宽度后的表格总宽度（含左右边框）。
fn table_total(header: &[String], rows: &[Vec<String>]) -> usize {
    let mut w: Vec<usize> = header.iter().map(|h| cell_width(h)).collect();
    for r in rows {
        for (i, c) in r.iter().enumerate() {
            w[i] = w[i].max(cell_width(c));
        }
    }
    w.iter().sum::<usize>() + 3 * w.len() + 1
}

/// 打印一个 ASCII 表格：表头、分隔线、若干数据行。
/// `right[i]=true` 时第 i 列右对齐（数值），否则左对齐（文本）。
/// 列宽按「终端显示宽度」计算（中日韩全角字符记 2 列），保证含中文的表格对齐。
/// 指定 `min_total` 时，把内容列统一加宽到该总宽度，使多张表的左右框对齐。
fn table_print(header: &[String], rows: &[Vec<String>], right: &[bool], min_total: usize) {
    let mut w: Vec<usize> = header.iter().map(|h| cell_width(h)).collect();
    for r in rows {
        for (i, c) in r.iter().enumerate() {
            w[i] = w[i].max(cell_width(c));
        }
    }
    // 加宽：轮流给每列 +1，直到总宽度达到 min_total
    let mut total: usize = w.iter().sum::<usize>() + 3 * w.len() + 1;
    while total < min_total {
        for x in w.iter_mut() {
            if total >= min_total {
                break;
            }
            *x += 1;
            total += 1;
        }
    }
    let border = format!(
        "+{}+",
        w.iter().map(|&x| "-".repeat(x + 2)).collect::<Vec<_>>().join("+")
    );
    let fmt = |cells: &[String], header_row: bool| -> String {
        let mut out = String::from("|");
        for (i, &x) in w.iter().enumerate() {
            let s = &cells[i];
            let pad = x - cell_width(s);
            out.push(' ');
            if !header_row && right[i] {
                for _ in 0..pad { out.push(' '); }
                out.push_str(s);
            } else {
                out.push_str(s);
                for _ in 0..pad { out.push(' '); }
            }
            out.push_str(" |");
        }
        out
    };
    println!("{border}");
    println!("{}", fmt(header, true));
    println!("{border}");
    for r in rows {
        println!("{}", fmt(r, false));
    }
    println!("{border}");
}

/// 字符串占用的终端显示宽度（中日韩全角字符记 2 列，其余 1 列）。
fn cell_width(s: &str) -> usize {
    s.chars().map(|c| if is_wide(c) { 2 } else { 1 }).sum()
}

/// 是否为全角（East Asian Wide）字符。
fn is_wide(c: char) -> bool {
    let u = c as u32;
    (0x1100..=0x115F).contains(&u)      // 谚文 Jamo
        || (0x2E80..=0xA4CF).contains(&u) // CJK 部首/汉字/假名等
        || (0xAC00..=0xD7A3).contains(&u) // 谚文音节
        || (0xF900..=0xFAFF).contains(&u) // CJK 兼容
        || (0xFE30..=0xFE4F).contains(&u) // 竖排标点
        || (0xFF00..=0xFF60).contains(&u) // 全角形式
        || (0xFFE0..=0xFFE6).contains(&u) // 全角符号
}

// ---------------------------------------------------------------------------
// 迷你汇编：助记符 → 24bit 指令（本会话足够演示用；完整编译器另会话开发）。
// ---------------------------------------------------------------------------

/// 把程序文本解析为 24bit 指令向量；出错返回所在行号（1 起）。
fn assemble(src: &str) -> Result<Vec<u32>, usize> {
    let mut out = Vec::new();
    for (i, raw) in src.lines().enumerate() {
        let line = raw.split('#').next().unwrap_or("").trim();
        if line.is_empty() {
            continue;
        }
        match asm(line).or_else(|| parse_hex(line)) {
            Some(instr) => out.push(instr),
            None => return Err(i + 1),
        }
    }
    Ok(out)
}

fn parse_hex(s: &str) -> Option<u32> {
    let t = s.trim();
    let n = u32::from_str_radix(t.trim_start_matches("0x"), 16).ok()?;
    Some(n & 0xFF_FFFF)
}

fn reg(t: &str) -> Option<u8> {
    let t = t.trim();
    let d = t.strip_prefix('r').or_else(|| t.strip_prefix('R'))?;
    d.parse::<u8>().ok().filter(|&r| r < 16)
}

fn num(t: &str) -> Option<u32> {
    let t = t.trim();
    if let Some(h) = t.strip_prefix("0x") {
        u32::from_str_radix(h, 16).ok()
    } else {
        t.parse::<u32>().ok()
    }
}

/// 16bit 跳转地址（f1..f4）与 attr/cond（f5）编码。
fn branch(op: u32, addr: u16, f5: u8) -> u32 {
    (op << 20) | (((addr as u32) & 0xFFFF) << 4) | ((f5 & 0xF) as u32)
}

fn alu_func(m: &str) -> Option<u8> {
    Some(match m {
        "ADD" => 0x0, "SUB" => 0x1, "MUL" => 0x2, "XOR" => 0x4, "XNOR" => 0x5,
        "AND" => 0x6, "NAND" => 0x7, "OR" => 0x8, "NOR" => 0x9, "NOT" => 0xA,
        "SHL" => 0xB, "SHR" => 0xC, _ => return None,
    })
}

fn fpu_func(m: &str) -> Option<u8> {
    Some(match m {
        "HADD" => 0x0, "HSUB" => 0x1, "HMUL" => 0x2, "HRECIP" => 0x3,
        "HFMA" => 0x4, "HMAX" => 0x5, "HMIN" => 0x6, _ => return None,
    })
}

/// 单条助记符 → 24bit 指令编码。
pub fn asm(line: &str) -> Option<u32> {
    let toks: Vec<&str> = line.split_whitespace().collect();
    let m = toks.first()?.to_uppercase();
    let t = &toks.as_slice()[1..];
    match m.as_str() {
        "LDI" => { let d = reg(t[0])?; let imm = num(t[1])? as u16; Some(enc_ldi(d, imm)) }
        "MOV" => { let d = reg(t[0])?; let s = reg(t[1])?; Some(enc(op::MOV, &[d, s, 0, 0, 0])) }
        "MOV.M" => { let s = reg(t[0])?; Some(enc(op::MOV, &[0, s, 0, 0, 0x7])) }
        "NOP" => Some(0),
        // ALU
        _ if alu_func(&m).is_some() => {
            let f = alu_func(&m).unwrap();
            let d = reg(t[0])?;
            let a = reg(t[1])?;
            let b = if f == 0xA { 0 } else { reg(t.get(2).copied().unwrap_or("r0"))? };
            Some(enc(op::ALU, &[d, a, b, 0, f]))
        }
        // FPU
        _ if fpu_func(&m).is_some() => {
            let f = fpu_func(&m).unwrap();
            let d = reg(t[0])?;
            let a = reg(t[1])?;
            match m.as_str() {
                "HRECIP" => Some(enc(op::FPU, &[d, a, 0, 0, f])),
                "HFMA" => { let c = reg(t[3])?; let b = reg(t[2])?; Some(enc(op::FPU, &[d, a, b, c, f])) }
                _ => { let b = reg(t[2])?; Some(enc(op::FPU, &[d, a, b, 0, f])) }
            }
        }
        // 访存
        "STR" => { let data = reg(t[0])?; let base = reg(t[1])?; Some(enc(op::MEM, &[0, data, base, 0, 0])) }
        "LDR" => { let dst = reg(t[0])?; let base = reg(t[1])?; Some(enc(op::MEM, &[dst, 0, base, 0, 1])) }
        "PUSH" => { let data = reg(t[0])?; Some(enc(op::MEM, &[0, data, 0, 0, 2])) }
        "POP" => { let dst = reg(t[0])?; Some(enc(op::MEM, &[dst, 0, 0, 0, 3])) }
        // 流控
        "BRA" => { let a = num(t[0])? as u16; Some(branch(op::BRA as u32, a, 0)) }
        "BRAV" => { let a = num(t[0])? as u16; Some(branch(op::BRA as u32, a, 1)) }
        "BRAF" => { let a = num(t[0])? as u16; let c = num(t[1])? as u8; Some(branch(op::BRAF as u32, a, c)) }
        "BRAP" => { let a = num(t[0])? as u16; Some(branch(op::BRAP_REA as u32, a, 0)) }
        "REA" => Some((op::BRAP_REA as u32) << 20 | 0x1),
        "CALL" => { let a = num(t[0])? as u16; Some(branch(op::RET as u32, a, 0)) }
        "RET" => Some((op::RET as u32) << 20 | 0x1),
        // 系统
        "HLT" => Some(0xCu32 << 20),
        "HLTF" => { let c = num(t[0])? as u8; Some((0xDu32 << 20) | (c as u32 & 0xF)) }
        "DONE" => Some(0xEu32 << 20),
        "DONEF" => { let c = num(t[0])? as u8; Some((0xFu32 << 20) | (c as u32 & 0xF)) }
        "SYNC" => Some(0xBu32 << 20),
        _ => None,
    }
}
