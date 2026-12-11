//! 显存显示屏外设——规格见 `docs/display_spec.md`（2026-12-09 v2 控制端口方案）。
//!
//! 纯逻辑模型（无窗口、无平台依赖，可单测）：
//! - 256×128 画面，每像素 16bit RGB565，映射到统一内存 `0x8000–0xFFFF`；
//! - 地址 → 像素：`addr = 0x8000 | (x<<7) | y`，x=`addr[14:7]`（列，0–255）、y=`addr[6:0]`（行，0–127）；
//! - **写显存不改变屏幕**；屏幕只由半字 `0x0000` 控制端口的上升沿事件改变：
//!   - bit0 (REFRESH) 上升沿 → 按地址映射转置拷贝内存 `0x8000–0xFFFF` → 帧缓冲（置 dirty）；
//!   - bit1 (CLEAR)   上升沿 → 帧缓冲直接置黑（内存内容不动）；
//!   - 两位同时 0→1：先 CLEAR 再 REFRESH（最终 = 内存内容）；
//! - 上电/重置为黑屏（`new()` 置 dirty，开窗后首次提交一次）。
//!
//! 窗口/绘制（Win32 FFI 零依赖）在命令行入口 `src/main.rs`，不在本模块。

/// 显存段基址（16bit 半字地址）。
pub const FB_BASE: u16 = 0x8000;
/// 画面宽度（x 方向，像素）。
pub const FB_W: usize = 256;
/// 画面高度（y 方向，像素）。
pub const FB_H: usize = 128;
/// 总像素数 = 256 × 128 = 32768。
pub const FB_PIXELS: usize = FB_W * FB_H;

/// 把某个 16bit 半字地址换算成画面坐标 `(x, y)`；不在显存段则返回 `None`。
///
/// `addr` 按内存的「低 16bit 取模」语义处理（与 `Memory` 读写一致）。
pub fn addr_xy(addr: u32) -> Option<(usize, usize)> {
    let a = (addr & 0xFFFF) as u16;
    if a < FB_BASE {
        return None;
    }
    let off = (a - FB_BASE) as u32; // 15bit：高 8 位 = x，低 7 位 = y
    let x = ((off >> 7) & 0xFF) as usize;
    let y = (off & 0x7F) as usize;
    Some((x, y))
}

/// 把画面坐标 `(x, y)` 还原为显存半字地址（`addr_xy` 的逆）。
pub fn xy_addr(x: usize, y: usize) -> u16 {
    FB_BASE | (((x & 0xFF) as u16) << 7) | ((y & 0x7F) as u16)
}

/// RGB565 → 8bit 每通道 `(r, g, b)`（`[15:11]=R`、`[10:5]=G`、`[4:0]=B`）。
pub fn rgb565_to_rgb888(v: u16) -> (u8, u8, u8) {
    let r5 = (v >> 11) & 0x1F;
    let g6 = (v >> 5) & 0x3F;
    let b5 = v & 0x1F;
    let r = ((r5 << 3) | (r5 >> 2)) as u8;
    let g = ((g6 << 2) | (g6 >> 4)) as u8;
    let b = ((b5 << 3) | (b5 >> 2)) as u8;
    (r, g, b)
}

/// 16bit RGB565 → 32bit 0x00BBGGRR（Windows GDI DIB / StretchDIBits 需要的字节序）。
pub fn rgb565_to_bgra32(v: u16) -> u32 {
    let (r, g, b) = rgb565_to_rgb888(v);
    (b as u32) | ((g as u32) << 8) | ((r as u32) << 16)
}

/// 显存帧缓冲（256×128）。像素副本只在控制端口事件（REFRESH/CLEAR）时更新。
#[derive(Debug, Clone)]
pub struct Framebuffer {
    /// 行主序 `px[y * FB_W + x]`，初值 0（RGB565 0 = 黑色）。
    px: Vec<u16>,
    /// 自上次 `take_dirty` 后是否有新帧需要上屏（REFRESH / CLEAR / 初始化）。
    dirty: bool,
    /// 上一次写入半字 `0x0000` 控制端口的值（用于上升沿检测；上电初值 0）。
    ctrl_prev: u16,
}

impl Framebuffer {
    /// 空帧缓冲：全黑；dirty=true 以便开窗后首次提交一次黑屏帧。
    pub fn new() -> Self {
        Self {
            px: vec![0u16; FB_PIXELS],
            dirty: true,
            ctrl_prev: 0,
        }
    }

    /// 直接读某像素原始 RGB565 值（`(x, y)`）。
    pub fn get(&self, x: usize, y: usize) -> u16 {
        let x = x & (FB_W - 1);
        let y = y & (FB_H - 1);
        self.px[y * FB_W + x]
    }

    /// 是否已有待上屏的新内容（读取后清零）。
    /// 只读窥视 dirty 位（不取走）。
    pub fn is_dirty(&self) -> bool {
        self.dirty
    }

    pub fn take_dirty(&mut self) -> bool {
        let d = self.dirty;
        self.dirty = false;
        d
    }

    /// 填充 32bit 0x00BBGGRR 像素（`StretchDIBits` 直接可用），复用调用方缓冲。
    pub fn fill_bgra32(&self, out: &mut Vec<u32>) {
        out.clear();
        out.reserve(FB_PIXELS);
        out.extend(self.px.iter().map(|&v| rgb565_to_bgra32(v)));
    }

    /// 全量从内存刷新：按显存地址映射把 0x8000–0xFFFF 拷入帧缓冲（REFRESH 用），置 dirty。
    ///
    /// 显存地址是**列优先**的（`addr = 0x8000 | (x<<7) | y`，x=addr[14:7]、y=addr[6:0]），
    /// 而 `px` 是行主序 `y*FB_W + x`、`fill_bgra32` 按线性顺序铺位图；这里必须逐点转置，
    /// 否则横线（x 变 y 定，地址步长 128）会被摊成跨行的斜虚线。
    pub fn refresh_from_memory(&mut self, read: impl Fn(u32) -> u16) {
        let base = FB_BASE as u32;
        for off in 0..FB_PIXELS {
            let x = (off >> 7) & 0xFF;
            let y = off & 0x7F;
            self.px[y * FB_W + x] = read(base + off as u32);
        }
        self.dirty = true;
    }

    /// 帧缓冲直接置黑（内存内容不动），置 dirty（CLEAR 用）。
    pub fn clear_black(&mut self) {
        self.px.fill(0);
        self.dirty = true;
    }

    /// 半字 `0x0000` 控制端口写：边沿检测（上升沿）触发 CLEAR / REFRESH。
    ///
    /// - bit0 (REFRESH) 0→1：全量刷新（先执行 bit1 的清屏，见下）。
    /// - bit1 (CLEAR)   0→1：帧缓冲置黑（内存不动）。
    /// - 两位同时 0→1：先 CLEAR 再 REFRESH（最终 = 内存内容）。
    /// - 其余位忽略；`prev` 状态只在本函数被调用（即 0x0000 发生写）时更新。
    pub fn control_write(&mut self, value: u16, read: impl Fn(u32) -> u16) {
        let prev = self.ctrl_prev;
        let rise0 = (value & 0b001) != 0 && (prev & 0b001) == 0;
        let rise1 = (value & 0b010) != 0 && (prev & 0b010) == 0;
        if rise1 {
            self.clear_black();
        }
        if rise0 {
            self.refresh_from_memory(read);
        }
        self.ctrl_prev = value;
    }
}

impl Default for Framebuffer {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::{addr_xy, rgb565_to_rgb888, xy_addr, Framebuffer, FB_BASE};

    #[test]
    fn addr_roundtrip_corners() {
        // 原点、四角、最大
        assert_eq!(addr_xy(0x8000), Some((0, 0)));
        assert_eq!(addr_xy(0x8000 | (0xFF << 7) | 0x7F), Some((255, 127))); // 最大 = 0xFFFF
        assert_eq!(addr_xy(0x8000 | (255 << 7) | 0), Some((255, 0)));
        assert_eq!(addr_xy(0x8000 | 0x7F), Some((0, 127)));
        assert_eq!(xy_addr(255, 127), 0xFFFF);
        assert_eq!(xy_addr(0, 0), 0x8000);
        assert_eq!(xy_addr(255, 0), 0x8000 | (255 << 7));
    }

    #[test]
    fn out_of_range_ignored() {
        assert_eq!(addr_xy(0x7FFF), None); // 段外
        assert_eq!(addr_xy(0x10000), None); // 越 16bit（内存取模到 0）
    }

    #[test]
    fn rgb565_conversion_known() {
        // 白 0xFFFF → 255,255,255；黑 0x0000 → 0,0,0
        assert_eq!(rgb565_to_rgb888(0xFFFF), (255, 255, 255));
        assert_eq!(rgb565_to_rgb888(0x0000), (0, 0, 0));
        // 纯红 R=0x1F、G=0、B=0 → 255,0,0
        assert_eq!(rgb565_to_rgb888(0xF800), (255, 0, 0));
        // 纯绿 G=0x3F → 0,255,0
        assert_eq!(rgb565_to_rgb888(0x07E0), (0, 255, 0));
        // 纯蓝 B=0x1F → 0,0,255
        assert_eq!(rgb565_to_rgb888(0x001F), (0, 0, 255));
    }

    #[test]
    fn new_starts_black_and_dirty() {
        let mut fb = Framebuffer::new();
        assert!(fb.take_dirty()); // 上电黑屏，首个 present 画一次黑
        assert_eq!(fb.get(0, 0), 0);
        assert!(!fb.take_dirty()); // 取走后不再 dirty
    }

    #[test]
    fn refresh_copies_memory_and_dirties() {
        // 模拟内存：地址 = 像素值（低 16 位）
        let mem = |a: u32| (a & 0xFFFF) as u16;
        let mut fb = Framebuffer::new();
        let _ = fb.take_dirty(); // 初始 dirty 取走
        fb.refresh_from_memory(mem);
        // 地址是列优先：off=1 → x=0,y=1；地址 0x8080 → x=1,y=0
        assert_eq!(fb.get(0, 1), FB_BASE + 1);
        assert_eq!(fb.get(1, 0), FB_BASE + 0x80);
        assert_eq!(fb.get(255, 127), 0xFFFF);
        assert!(fb.take_dirty());
    }

    #[test]
    fn clear_black_fills_zero_but_memory_untouched() {
        let mem = |a: u32| (a & 0xFFFF) as u16;
        let mut fb = Framebuffer::new();
        let _ = fb.take_dirty();
        fb.refresh_from_memory(mem);
        let _ = fb.take_dirty();
        fb.clear_black();
        assert_eq!(fb.get(1, 0), 0);
        assert_eq!(fb.get(255, 127), 0);
        assert!(fb.take_dirty());
    }

    #[test]
    fn control_refresh_rising_edge_only() {
        let mem = |_a: u32| 0x07E0u16; // 全绿
        let mut fb = Framebuffer::new();
        let _ = fb.take_dirty();
        // bit0 0→1：触发 REFRESH
        fb.control_write(0b001, mem);
        assert!(fb.take_dirty());
        assert_eq!(fb.get(10, 10), 0x07E0);
        // bit0 保持 1 再写：不应再触发（无上升沿）
        fb.control_write(0b001, mem);
        assert!(!fb.take_dirty());
        // 回到 0 再写 1：再次触发
        fb.control_write(0b000, mem);
        fb.control_write(0b001, mem);
        assert!(fb.take_dirty());
    }

    #[test]
    fn control_clear_rising_edge_blacks_screen() {
        let mem = |_a: u32| 0xFFFF; // 全白
        let mut fb = Framebuffer::new();
        let _ = fb.take_dirty();
        fb.control_write(0b001, mem); // REFRESH → 全白
        let _ = fb.take_dirty();
        assert_eq!(fb.get(5, 5), 0xFFFF);
        // bit1 上升沿 → 黑屏（内存不动）
        fb.control_write(0b010, mem);
        assert_eq!(fb.get(5, 5), 0);
        assert!(fb.take_dirty());
        // 再 REFRESH 可恢复内存内容
        fb.control_write(0b000, mem);
        fb.control_write(0b001, mem);
        assert_eq!(fb.get(5, 5), 0xFFFF);
    }

    #[test]
    fn control_both_bits_clear_then_refresh() {
        let mem = |_a: u32| 0x1234u16;
        let mut fb = Framebuffer::new();
        let _ = fb.take_dirty();
        // 两位同时 0→1：先 CLEAR（黑）再 REFRESH（= 内存）→ 最终等于内存
        fb.control_write(0b011, mem);
        assert_eq!(fb.get(7, 7), 0x1234);
        assert!(fb.take_dirty());
    }

    #[test]
    fn control_unrelated_bits_ignored() {
        let mem = |_a: u32| 0x1234u16;
        let mut fb = Framebuffer::new();
        let _ = fb.take_dirty();
        // bit2/bit5 非 0，但 bit0/bit1 无边沿 → 不触发、不置 dirty
        fb.control_write(0b100100, mem);
        assert!(!fb.take_dirty());
        assert_eq!(fb.get(0, 0), 0);
    }
}