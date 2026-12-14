//! 一次性检查：跑 spin.hex，等到 warp0 离开清屏循环后逐步打印，盯 SYNC/绘制/REFRESH。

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
    let max: usize = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(60_000);
    let mut g = Gpu::with_memory(load(&args[0]), 1);
    let _ = g.step(true);
    let mut printed = 0usize;
    for t in 0..max {
        let out = g.step(false);
        let w = &out.warps[0];
        let left = w.0 != 0x00D0 && w.0 != 0x00C8; // 离开 CLEAR_LOOP 区域
        if (left && printed < 400) || t % 8192 == 0 {
            printed += 1;
            println!(
                "cy={:<6} w0 pc={:04X} st={:?} frz={} r7={:04X} r8={:04X} r13={:04X} r14={:04X} f={:04X}",
                t, w.0, w.1, w.3,
                g.warps[0].cores[0].rf.read(7),
                g.warps[0].cores[0].rf.read(8),
                g.warps[0].cores[0].rf.read(13),
                g.warps[0].cores[0].rf.read(14),
                g.warps[0].cores[0].flags_port(),
            );
        }
        if out.done {
            println!("done @ {t}");
            break;
        }
    }
    let nz = (0x8000u32..=0xFFFF).filter(|&a| g.mem.peek(a as usize) != 0).count();
    println!("mem 非零={nz} dirty={}", g.display.is_dirty() as u8);
}
