//! 显存显示屏外设——规格见 `docs/display_spec.md`。
//!
//! 纯逻辑模型（无窗口、无平台依赖，可单测）：
//! - 256×128 画面，每像素 16bit RGB565，映射到统一内存 `0x8000–0xFFFF`；
//! - 地址 → 像素：`addr = 0x8000 | (x<<7) | y`，x=`addr[14:7]`（列，0–255）、y=`addr[6:0]`（行，0–127）；
//! - 内存**原样存储**，本模块在写路径上做**监听**（`apply_write` 复刻 `memory_spec.md` §3.2 的字节使能语义）；
//! - 逐写即刷新：任何 VRAM 写置 `dirty`，上位（GUI）据此把最新帧上屏。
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

/// 显存帧缓冲（256×128）。内存原样存储，本对象监听写并维护像素副本。
#[derive(Debug, Clone)]
pub struct Framebuffer {
    /// 行主序 `px[y * FB_W + x]`，初值 0（RGB565 0 = 黑色）。
    px: Vec<u16>,
    /// 自上次 `take_dirty` 后是否有 VRAM 写发生。
    dirty: bool,
}

impl Framebuffer {
    /// 空帧缓冲：全黑。
    pub fn new() -> Self {
        Self {
            px: vec![0u16; FB_PIXELS],
            dirty: false,
        }
    }

    /// 直接读某像素原始 RGB565 值（`(x, y)`）。
    pub fn get(&self, x: usize, y: usize) -> u16 {
        let x = x & (FB_W - 1);
        let y = y & (FB_H - 1);
        self.px[y * FB_W + x]
    }

    /// 是否已有待上屏的新内容（读取后清零）。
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

    /// 把内存 0x8000–0xFFFF 的内容整段同步进帧缓冲（镜像预装/重置用），并置 dirty。
    pub fn sync_from_memory(&mut self, read: impl Fn(u32) -> u16) {
        let base = FB_BASE as u32;
        for off in 0..FB_PIXELS {
            self.px[off] = read(base + off as u32);
        }
        self.dirty = true;
    }

    /// 写路径监听：复刻 `Memory::write32` 的字节使能语义（`be[0]`→addr 低 16 位、`be[1]`→addr+1 高 16 位），
    /// 仅落入显存段的字节更新对应像素；有更新则置 dirty。
    pub fn apply_write(&mut self, addr: u32, be: u8, wdata: u32) {
        if be & 0b01 != 0 {
            self.write_unit(addr, (wdata & 0xFFFF) as u16);
        }
        if be & 0b10 != 0 {
            self.write_unit(addr.wrapping_add(1), ((wdata >> 16) & 0xFFFF) as u16);
        }
    }

    fn write_unit(&mut self, addr: u32, v: u16) {
        if let Some((x, y)) = addr_xy(addr) {
            self.px[y * FB_W + x] = v;
            self.dirty = true;
        }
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
    fn apply_write_stores_and_dirties() {
        let mut fb = Framebuffer::new();
        assert!(!fb.take_dirty());
        // 写 (x=0,y=0): addr=FB_BASE，be=01（低 16 位）
        fb.apply_write(FB_BASE as u32, 0b01, 0x0000_F800); // 当前单元低16位=0xF800（红）
        assert_eq!(fb.get(0, 0), 0xF800);
        assert!(fb.take_dirty());
        // 不在显存段 → 不置 dirty
        fb.apply_write(0x1234, 0b01, 0xFFFF);
        assert!(!fb.take_dirty());
    }

    #[test]
    fn sync_from_memory_fills() {
        let mut fb = Framebuffer::new();
        // 模拟内存：地址 = 像素
        fb.sync_from_memory(|a| (a & 0xFFFF) as u16);
        assert_eq!(fb.get(1, 0), FB_BASE + 1);
        assert!(fb.take_dirty());
    }
}