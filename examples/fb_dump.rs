//! 临时验证工具：加载 .hex 镜像，无窗口运行到停机，把显存 RGB565 转储为 PPM。
//! 用法: cargo run --release --example fb_dump -- <img.hex> <cfg-base-hex> <out.ppm> [max_cycles]

use gpu_core::gpu::Gpu;
use gpu_core::memory::Memory;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let path = &args[1];
    let cfg_base = u16::from_str_radix(args[2].trim_start_matches("0x"), 16).expect("cfg-base");
    let out_path = &args[3];
    let max_cycles: u64 = args.get(4).and_then(|s| s.parse().ok()).unwrap_or(5_000_000);

    let body = std::fs::read_to_string(path).expect("read hex");
    let mut mem = Memory::new(65536);
    for line in body.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') { continue; }
        let (addr, rest) = line.split_once(':').expect("hex line needs ':'");
        let base = u16::from_str_radix(addr.trim(), 16).expect("addr");
        for (i, w) in rest.split_whitespace().enumerate() {
            let v = u16::from_str_radix(w, 16).expect("word");
            mem.write(base as u32 + i as u32, v);
        }
    }

    let mut gpu = Gpu::with_memory(mem, cfg_base);
    let _ = gpu.step(true); // start 上升沿
    let mut cycles = 1u64;
    let mut done = false;
    while !done && cycles < max_cycles {
        let out = gpu.step(false);
        done = out.done;
        cycles += 1;
    }
    eprintln!("cycles={} done={}", cycles, done);

    let mut bytes = Vec::with_capacity(256 * 128 * 3 + 32);
    bytes.extend_from_slice(b"P6\n256 128\n255\n");
    for y in 0..128 {
        for x in 0..256 {
            let v = gpu.display.get(x, y);
            let r5 = (v >> 11) & 0x1F;
            let g6 = (v >> 5) & 0x3F;
            let b5 = v & 0x1F;
            let r = ((r5 << 3) | (r5 >> 2)) as u8;
            let g = ((g6 << 2) | (g6 >> 4)) as u8;
            let b = ((b5 << 3) | (b5 >> 2)) as u8;
            bytes.extend_from_slice(&[r, g, b]);
        }
    }
    std::fs::write(out_path, &bytes).expect("write ppm");
    let mut nz = 0usize;
    for a in 0x8000u32..0x10000 { if gpu.mem.peek(a as usize) != 0 { nz += 1; } }
    eprintln!("nonzero FB words: {}", nz);
    let mut hist = [0u32; 16];
    for a in 0u32..0x10000 {
        if gpu.mem.peek(a as usize) != 0 { hist[(a >> 12) as usize] += 1; }
    }
    for (i, n) in hist.iter().enumerate() {
        eprintln!("region {:#06x}-{:#06x}: nonzero={}", i << 12, (i << 12) | 0xFFF, n);
    }
    for (k, w) in gpu.warps.iter().enumerate() {
        eprintln!("warp{} pc=0x{:04x} state={:?} en={:?}", k, w.pc, w.wcu.state, w.en);
        for c in 0..4 {
            let r = w.cores[c].rf.snapshot();
            eprintln!("  core{} status={:?}", c, w.cores[c].status);
            for i in 0..16 { eprint!("r{}={:04x} ", i, r[i]); }
            eprintln!();
        }
    }
}
