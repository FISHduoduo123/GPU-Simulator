//! 一次性检查：跑 spin.hex 后统计显存段非零字（直接从内存取，绕开帧缓冲），
//! 验证 16 线程清屏→画线是否真的把像素写进 0x8000–0xFFFF。

use gpu_core::memory::Memory;
use gpu_core::Gpu;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let path = &args[0];
    let max: usize = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(120_000);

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

    let mut g = Gpu::with_memory(mem, 1);
    let _ = g.step(true);
    let mut last = 0usize;
    for t in 0..max {
        if t % 8192 == 0 {
            let nz = (0x8000u32..=0xFFFF)
                .filter(|&a| g.mem.peek(a as usize) != 0)
                .count();
            last = nz;
            if t % 32768 == 0 {
                println!(
                    "cy={:<6} dirty={:<2} mem_nz={:<5} row64=[{:04X} {:04X} {:04X} {:04X} {:04X}]",
                    t,
                    g.display.is_dirty() as u8,
                    nz,
                    g.mem.peek(0x8000 + 64),
                    g.mem.peek(0x8000 + 64 + 64 * 128),
                    g.mem.peek(0x8000 + 128 + 64 * 128),
                    g.mem.peek(0x8000 + 192 + 64 * 128),
                    g.mem.peek(0x8000 + 255 + 64 * 128)
                );
            }
        }
        let out = g.step(false);
        if out.done {
            println!("done @ {t}");
            break;
        }
    }
    println!("最终显存非零字={last}");
}
