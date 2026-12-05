//! GPU 模拟器命令行入口：加载程序镜像，运行到 HLT/DONE 或上限，逐周期打印整机状态。
//!
//! 用法：
//!   gpu run <程序文件> [最大周期] [--cfg-base HEX]
//!   gpu step <程序文件> [周期数] [--cfg-base HEX] —— 逐周期推进（整机单步）
//!
//! 程序文件支持两类：
//!   - **.hex 内存镜像**：`ADDR: w0 w1 …`（地址/字均为 16 进制半字）
//!   - 汇编/24bit 十六进制程序：每行一条指令，`#` 后为注释，如 `0xA210` 或助记符（见 [`asm`]）

use std::io::{self, IsTerminal, Write};
use std::process::ExitCode;

use gpu_core::{Gpu, GpuOut, Memory, enc, enc_ldi, op};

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
         用法：\n  gpu run <程序文件> [最大周期] [--cfg-base HEX]\n  gpu step <程序文件> [周期数] [--cfg-base HEX]\n\n\
         非交互环境（stdin 非 TTY / 管道 / 重定向）下不再阻塞：读一行有则用之，否则默认 0；\n\
         也可用 --cfg-base <HEX>（或 --cfg-base=<HEX>）直接指定，完全跳过询问。\n\
         run/step 都是整机运行（调度器 + 4 warp + 全局内存 + SYNC）。启动时先载入程序镜像，\n\
         再询问 kernel 表基址（16 进制，空=0，范围 0..65535），回车即产生一次 start 上升沿。\n\
         step 模式下每走一周期会提示：s/空行=下一周期，m=以 .hex 镜像格式打印当前内存，q/EOF=退出；\n\
         停机（HLT/DONE）后自动结束。[周期数] 为单步上限（缺省不限）；run 的[最大周期]缺省 1000000。\n\n\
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

/// 运行整机（run / step 共用）：载入镜像 → 询问 kernel 表基址 → 逐周期打印整机状态。
fn run_device(args: &[String], step_mode: bool) -> ExitCode {
    // 提取 --cfg-base <HEX>（可选；给了就不再询问 kernel 表基址）
    let mut cfg_base_arg: Option<String> = None;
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
        } else {
            pos.push(a);
            i += 1;
        }
    }
    let Some(path) = pos.first() else {
        eprintln!("缺少程序文件（用法见 gpu --help）");
        return ExitCode::FAILURE;
    };
    let body = match std::fs::read_to_string(path) {
        Ok(b) => b,
        Err(e) => { eprintln!("读取 {} 失败：{e}", path); return ExitCode::FAILURE; }
    };
    let maxcycles = pos.get(1).and_then(|s| s.parse::<u64>().ok())
        .unwrap_or(if step_mode { u64::MAX } else { 1_000_000 });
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
    println!("== GPU 设备：{}，kernel 表基址=0x{:04X}，最大 {} 周期 ==", desc, cfg_base, maxcycles);

    let mut out = g.step(true); // 回车 → 一次 start 上升沿
    print_gpu(&g, &out);
    loop {
        if out.done {
            println!("[done] 已在周期 {} 完成", out.cycle);
            break;
        }
        if out.cycle >= maxcycles {
            println!("[达到最大周期 {}，停止]", maxcycles);
            break;
        }
        if step_mode {
            if !wait_next_step(&g.mem) {
                println!("[用户退出] 已运行 {} 周期", out.cycle);
                break;
            }
        }
        out = g.step(false);
        print_gpu(&g, &out);
    }
    ExitCode::SUCCESS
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

/// 解析地址输入：空=0；一律按 16 进制（`0x…` 前缀可有可无）；超 0..65535 拒绝。
fn parse_addr(t: &str, what: &str) -> Result<u16, String> {
    if t.is_empty() {
        return Ok(0);
    }
    let h = t.strip_prefix("0x").or_else(|| t.strip_prefix("0X")).unwrap_or(t);
    let v = u32::from_str_radix(h, 16).map_err(|_| format!("无效的 {what}（需为 16 进制）：{t}"))?;
    if v > 0xFFFF {
        return Err(format!("{what} 超出范围 0..65535：{t}"));
    }
    Ok(v as u16)
}

/// 读取 kernel 表基址（16 进制、空=0、范围 0..65535）。
/// TTY：交互式询问；非 TTY（管道/重定向/无控制台）：读一行有则用之，否则默认 0，绝不阻塞。
fn prompt_kernel_base() -> Result<u16, String> {
    if io::stdin().is_terminal() {
        print!("Enter kernel 表基址 (16 进制, default 0): ");
        io::stdout().flush().map_err(|e| e.to_string())?;
    }
    let mut line = String::new();
    match io::stdin().read_line(&mut line) {
        Ok(_) => parse_addr(line.trim(), "kernel 表基址"),
        Err(_) => Ok(0), // 非交互环境读 stdin 失败：按默认 0 继续，不卡死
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
    for k in 0..4 {
        let w = &g.warps[k];
        let en = (0..4).map(|i| if w.en[i] { "ON" } else { "--" }).collect::<Vec<_>>().join(" ");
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
    for wi in 0..4 {
        let warp = &g.warps[wi];
        for c in 0..4 {
            let p = &warp.cores[c];
            let regs = p.rf.snapshot();
            let mut row: Vec<String> = vec![
                format!("{wi}"),
                format!("{c}"),
                format!("{}", status_name(p.status)),
                format!("{:X}", p.mask_port() as u8),
                format!("0x{:04X}", p.flags_port() & 0xFFFF),
                format!("0x{:04X}", p.stack_ctr),
            ];
            row.extend(regs.iter().map(|v| format!("{v:04X}")));
            r_rows.push(row);
        }
    }
    let r_right: Vec<bool> = std::iter::repeat(false).take(6)
        .chain(std::iter::repeat(true).take(16)).collect();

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

