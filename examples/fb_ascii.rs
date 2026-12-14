//! 把某一帧的显存内容渲染成 ASCII 字符画，直接打印到终端（验证填充/旋转用）。
//! 用法：cargo run --release --example fb_ascii -- render3d/spin.hex [最大周期数]

use gpu_core::memory::Memory;
use gpu_core::Gpu;

fn load(path: &str) -> Memory {
    let text = std::fs::read_to_string(path).expect("读不到 hex");
    let mut mem = Memory::new(65536);
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with("//") {
            continue;
        }
        let (addr, rest) = line.split_once(':').expect("hex 行需要 ADDR:");
        let a = usize::from_str_radix(addr.trim(), 16).expect("地址");
        for (i, w) in rest.split_whitespace().enumerate() {
            if let Ok(v) = u16::from_str_radix(w, 16) {
                mem.write((a + i) as u32, v);
            }
        }
    }
    mem
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let path = &args[0];
    let max: usize = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(150_000);

    let mut g = Gpu::with_memory(load(path), 1);
    let _ = g.step(true);
    for _ in 0..max {
        let out = g.step(false);
        if out.done {
            break;
        }
    }

    // 灰度字符表（从暗到亮）
    const RAMP: &[u8] = b" .:-=+*#%@";
    // 直方图：统计最常见的 16 个值
    let mut hist = std::collections::HashMap::<u16, u32>::new();
    for a in 0x8000usize..0x10000 {
        *hist.entry(g.mem.peek(a)).or_insert(0) += 1;
    }
    let mut v: Vec<_> = hist.into_iter().collect();
    v.sort_by_key(|&(_, c)| std::cmp::Reverse(c));
    // 非零像素的包围盒 + 前 60 个样本坐标
    let mut minx = u32::MAX;
    let mut maxx = 0u32;
    let mut miny = u32::MAX;
    let mut maxy = 0u32;
    let mut n = 0u32;
    let mut samples: Vec<(u32, u32, u16)> = Vec::new();
    for a in 0x8000usize..0x10000 {
        let v = g.mem.peek(a);
        if v != 0 {
            let off = (a - 0x8000) as u32;
            let x = (off >> 7) & 0xFF;
            let y = off & 0x7F;
            minx = minx.min(x); maxx = maxx.max(x);
            miny = miny.min(y); maxy = maxy.max(y);
            n += 1;
            if samples.len() < 60 {
                samples.push((x, y, v));
            }
        }
    }
    println!("非零像素 {} 个，x∈[{},{}]，y∈[{},{}]", n, minx, maxx, miny, maxy);
    print!("样本: ");
    for (x, y, v) in &samples {
        print!("({},{})={:04X} ", x, y, v);
    }
    println!();
    println!("低地址 dump：");
    for row in (0u32..0x200).step_by(8) {
        let mut line = format!("{:04X}:", row);
        for i in 0..8 {
            line.push_str(&format!(" {:04X}", g.mem.peek((row + i) as usize)));
        }
        println!("{}", line);
    }
    println!("每行统计（count/minx/maxx，仅列非零行）：");
    for y in 0..128u32 {
        let mut cnt = 0u32;
        let mut mn = 256u32;
        let mut mx = 0u32;
        for x in 0..256u32 {
            let v = g.mem.peek(0x8000 + (((x << 7) | y) as usize));
            if v != 0 {
                cnt += 1;
                if x < mn { mn = x; }
                if x > mx { mx = x; }
            }
        }
        if cnt > 0 {
            println!("  y={:3} cnt={:4} x[{}..{}]", y, cnt, mn, mx);
        }
    }
    println!("显存直方图（前 16）：");
    for (k, c) in v.into_iter().take(16) {
        println!("  0x{:04X} x {}", k, c);
    }
    println!("显存 0x8000..0xFFFF 预览（{} 周期后）：", max);
    for y in 0..128u32 {
        let mut line = String::new();
        for x in (0..256u32).step_by(2) {
            // addr = 0x8000 | (x<<7) | y
            let a0 = (0x8000u32 | (x << 7) | y) as usize;
            let a1 = (0x8000u32 | ((x + 1) << 7) | y) as usize;
            let v0 = g.mem.peek(a0) as u32;
            let v1 = g.mem.peek(a1) as u32;
            let lum = |v: u32| -> u32 {
                let r = (v >> 11) & 0x1F;
                let gg = (v >> 5) & 0x3F;
                let b = v & 0x1F;
                // 粗略亮度
                r * 2 + gg + b * 2
            };
            let m = (lum(v0) + lum(v1)) / 2; // 0..126
            let idx = ((m * (RAMP.len() as u32 - 1)) / 126) as usize;
            line.push(RAMP[idx.min(RAMP.len() - 1)] as char);
        }
        if y % 4 == 0 {
            // 每 4 行打印一行（压缩纵向）
            println!("{:3}|{}", y, line);
        }
    }
    println!("最下方一行为 y=124（顶部 y=0）");

    // 导出 BMP（256x128，24bpp，无压缩）
    let w = 256usize;
    let h = 128usize;
    let row_bytes = w * 3;
    let img_size = row_bytes * h;
    let mut bmp: Vec<u8> = Vec::with_capacity(54 + img_size);
    // BMP header
    bmp.extend_from_slice(b"BM");
    bmp.extend_from_slice(&((54 + img_size) as u32).to_le_bytes());
    bmp.extend_from_slice(&0u32.to_le_bytes());
    bmp.extend_from_slice(&54u32.to_le_bytes());
    // DIB header
    bmp.extend_from_slice(&40u32.to_le_bytes());
    bmp.extend_from_slice(&(w as i32).to_le_bytes());
    bmp.extend_from_slice(&(h as i32).to_le_bytes());
    bmp.extend_from_slice(&1u16.to_le_bytes());
    bmp.extend_from_slice(&24u16.to_le_bytes());
    bmp.extend_from_slice(&0u32.to_le_bytes());
    bmp.extend_from_slice(&(img_size as u32).to_le_bytes());
    bmp.extend_from_slice(&2835u32.to_le_bytes());
    bmp.extend_from_slice(&2835u32.to_le_bytes());
    bmp.extend_from_slice(&0u32.to_le_bytes());
    bmp.extend_from_slice(&0u32.to_le_bytes());
    for y in (0..h).rev() {
        for x in 0..w {
            let p = g.mem.peek(0x8000 + ((x << 7) | y) as usize) as u32;
            let r = ((p >> 11) & 0x1F) as u8;
            let gg = ((p >> 5) & 0x3F) as u8;
            let b = (p & 0x1F) as u8;
            bmp.push((b << 3) | (b >> 2));
            bmp.push((gg << 2) | (gg >> 4));
            bmp.push((r << 3) | (r >> 2));
        }
    }
    std::fs::write("fb_dump.bmp", &bmp).expect("写 fb_dump.bmp 失败");
    println!("已写出 fb_dump.bmp");
}
