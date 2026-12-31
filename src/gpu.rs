//! GPU 顶层（设备级）—— 规格见 `docs/gpu/gpu_spec.md`、`docs/gpu/scheduler_spec.md`、`docs/warp/wcu_spec.md`、`docs/warp/sync_spec.md`。
//!
//! 内部组成：全局调度器（Scheduler）+ 4 个 warp 槽位（各含 4 线程核心 + BRU + PC + WCU）+
//! 一块统一内存（[]`Memory`）+ 全局内存控制器（同地址普通写按 warp 优先级仲裁、读按地址路由/广播）+ 跨 warp SYNC 栅栏。
//!
//! 行为按「组合 + 上升沿」逐周期推进。原子指令（ATADD/ATSWAP/ATCAS）本期约定**不实现**，
//! 这类请求在此被忽略（编译器不应生成）。

use crate::bru::{BRU, BruCoreIn};
use crate::display::Framebuffer;
use crate::memory::{Memory, RdPort, RwPort, BE_CORE, BE_FETCH, N_RD_PORTS, N_RW_PORTS};
use crate::thread_core::{op, warp_thread_id, CycleOut, ThreadCore, STATUS_NORMAL};

/// 本设备内 warp 槽位数（规格：4）。
pub const NWARP: usize = 4;
const NCORE: usize = 4;

// ---------------------------------------------------------------------------
// WCU：工作 / 待机状态机 + 任务起始地址 + 坐标寄存器
// ---------------------------------------------------------------------------
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WcuState {
    /// 待机：等待调度器派发新 block。
    Standby,
    /// 工作：正在执行一个 block。
    Work,
}

#[derive(Debug, Clone)]
pub struct Wcu {
    pub state: WcuState,
    pub block_x: u16,
    pub block_y: u16,
    pub grid_x: u16,
    pub grid_y: u16,
    /// 本 block 的代码起始地址（任务包 task_addr）。
    pub task_addr: u16,
    /// warp 内存接口使能（`0` 关闭取指/访存、`1` 开启）。
    pub mem_en: bool,
    /// 上周期 task 电平（用于上升沿检测）。
    task_d: bool,
    /// 强制关核锁存：bit i = 1 表示核 i 已停机（status≠00），置 1 后保持到下一个 block（task 上升沿 / init）清零。
    pub off_mask: u8,
}

impl Default for Wcu {
    fn default() -> Self {
        Self::new()
    }
}

impl Wcu {
    pub fn new() -> Self {
        Self {
            state: WcuState::Standby,
            block_x: 0,
            block_y: 0,
            grid_x: 0,
            grid_y: 0,
            task_addr: 0,
            mem_en: false,
            task_d: false,
            off_mask: 0,
        }
    }
    pub fn reset(&mut self) {
        *self = Self::new();
    }
    /// 逐周期推进。
    ///
    /// - `task`：本周期是否收到调度器派发脉冲。
    /// - `coords`：派发随附的 `(block_x_id, block_y_id, grid_x, grid_y)`（供 MOV type 0011–0110）。
    /// - `task_addr`：派发随附的代码起始地址。
    /// - `all_cores_finished`：4 核是否都已进入结束状态（`status≠00`）。
    /// - `core_halt`：每核停机位（bit i = 1 表示核 i `status≠00`），用于锁存 `core_off`。
    ///
    /// 返回本周期的 `init` 脉冲（task 上升沿置 1 一拍，用于复位核心与 BRU、跳 PC）。
    pub fn step(
        &mut self,
        task: bool,
        coords: Option<(u16, u16, u16, u16)>,
        task_addr: u16,
        all_cores_finished: bool,
        core_halt: u8,
    ) -> bool {
        let rising = task && !self.task_d;
        self.task_d = task;
        if rising {
            // 新 block：清空强制关核锁存（核心将被复位）
            self.off_mask = 0;
        } else {
            self.off_mask |= core_halt & 0x0F;
        }
        let mut init_pulse = false;
        if rising {
            self.state = WcuState::Work;
            self.mem_en = true;
            self.task_addr = task_addr;
            if let Some((bx, by, gx, gy)) = coords {
                self.block_x = bx;
                self.block_y = by;
                self.grid_x = gx;
                self.grid_y = gy;
            }
            init_pulse = true;
        } else if self.state == WcuState::Work && all_cores_finished {
            self.state = WcuState::Standby;
            self.mem_en = false;
        }
        init_pulse
    }
}

// ---------------------------------------------------------------------------
// Warp 槽位：4 线程核心 + BRU + PC + WCU + SYNC 栅栏状态
// ---------------------------------------------------------------------------
#[derive(Debug, Clone)]
pub struct Warp {
    pub cores: [ThreadCore; NCORE],
    pub bru: BRU,
    pub pc: u16,
    pub wcu: Wcu,
    /// 本周期 4 核使能（将广播给核心）。
    pub en: [bool; NCORE],
    /// 是否冻结在 SYNC 栅栏等待所有 warp 到齐。
    pub freeze: bool,
    /// 已到达当前 SYNC 栅栏（输出给栅栏）。
    pub sync_req: bool,
}

impl Warp {
    pub fn new(warp_id: u16) -> Self {
        let mut cores = [(); NCORE].map(|_| ThreadCore::default());
        for (k, t) in cores.iter_mut().enumerate() {
            t.ctx.thread_id = warp_thread_id(k);
            t.ctx.warp_id = warp_id;
        }
        Self {
            cores,
            bru: BRU::new(),
            pc: 0,
            wcu: Wcu::new(),
            en: [true; NCORE],
            freeze: false,
            sync_req: false,
        }
    }
    pub fn reset(&mut self) {
        for c in self.cores.iter_mut() {
            c.reset();
        }
        self.bru.reset();
        self.pc = 0;
        self.wcu.reset();
        self.en = [true; NCORE];
        self.freeze = false;
        self.sync_req = false;
    }
    /// 把 WCU 坐标寄存器值写给 4 核的线程上下文（MOV type 0011–0110 数据源）。
    pub fn set_coords(&mut self, block_x: u16, block_y: u16, grid_x: u16, grid_y: u16) {
        for c in self.cores.iter_mut() {
            c.ctx.block_x_id = block_x;
            c.ctx.block_y_id = block_y;
            c.ctx.grid_x_line = grid_x;
            c.ctx.grid_y_line = grid_y;
        }
    }
}

// ---------------------------------------------------------------------------
// 全局调度器：读配置项 → 6 寄存器 → 二维 block 堆按行派发到待机 warp
// ---------------------------------------------------------------------------
#[derive(Debug, Clone)]
pub struct Scheduler {
    /// 配置项：cfg0=代码起始地址 / cfg1=下一个 kernel 列表基址(0=结束) / cfg2,3=grid_x,grid_y / cfg4,5=block_x,block_y（与汇编器启动列表区顺序一致）。
    pub cfg: [u16; 6],
    pub cfg_loaded: bool,
    /// 派发光标（0 基）。
    pub nxt_x: u16,
    pub nxt_y: u16,
    /// 当前正在读的 kernel 列表基址。
    pub list_base: u16,
    pub need_cfg: bool,
    /// 本 kernel 的 block 是否已全部派完。
    pub all_dispatched: bool,
}

impl Default for Scheduler {
    fn default() -> Self {
        Self::new()
    }
}

impl Scheduler {
    pub fn new() -> Self {
        Self {
            cfg: [0; 6],
            cfg_loaded: false,
            nxt_x: 0,
            nxt_y: 0,
            list_base: 0,
            need_cfg: false,
            all_dispatched: false,
        }
    }
    /// 启动 / 链式换核：准备从 `base` 读配置项。
    pub fn start(&mut self, base: u16) {
        self.list_base = base;
        self.need_cfg = true;
        self.cfg_loaded = false;
        self.nxt_x = 0;
        self.nxt_y = 0;
        self.all_dispatched = false;
    }
    /// 单周期组合读配置项（调度器 3 个读口并行读 `base, base+2, base+4`，各 32bit → 6 个 16bit 寄存器）。
    pub fn load_cfg(&mut self, mem: &Memory) {
        if !self.need_cfg {
            return;
        }
        let a = self.list_base as u32;
        // 调度器 3 个读口（rd_4..rd_6）：数据小端、be=11
        let mut rdp = [RdPort::default(); N_RD_PORTS];
        for j in 0..3 {
            rdp[4 + j] = RdPort {
                addr: a + (j as u32) * 2,
                ren: true,
                be: BE_FETCH,
                big_endian: false,
            };
        }
        let (_rw, rd) = mem.read_ports(&[RwPort::default(); N_RW_PORTS], &rdp);
        let r0 = rd[4]; // 低=代码起始, 高=下一个 kernel 列表
        let r1 = rd[5]; // grid_x, grid_y
        let r2 = rd[6]; // block_x, block_y
        self.cfg[0] = r0 as u16;
        self.cfg[1] = (r0 >> 16) as u16;
        self.cfg[2] = r1 as u16;
        self.cfg[3] = (r1 >> 16) as u16;
        self.cfg[4] = r2 as u16;
        self.cfg[5] = (r2 >> 16) as u16;
        self.need_cfg = false;
        self.cfg_loaded = true;
    }
    /// 本周期派发到各槽位：只对「待机槽位」派发下一个 block（返回每个 warp 是否派发、随附任务包）。
    pub fn dispatch(
        &self,
        warps_standby: [bool; NWARP],
    ) -> [Option<Dispatch>; NWARP] {
        let mut out = [None, None, None, None];
        if !self.cfg_loaded || self.all_dispatched {
            return out;
        }
        let mut nx = self.nxt_x;
        let mut ny = self.nxt_y;
        for k in 0..NWARP {
            if !warps_standby[k] {
                continue;
            }
            if ny > self.cfg[5] {
                break; // block 派完
            }
            out[k] = Some(Dispatch {
                addr: self.cfg[0],
                block_x_id: nx,
                block_y_id: ny,
                grid_x: self.cfg[2],
                grid_y: self.cfg[3],
            });
            nx = nx.wrapping_add(1);
            if nx > self.cfg[4] {
                nx = 0;
                ny = ny.wrapping_add(1);
            }
        }
        out
    }
    /// 派发结束后的游标推进（本周期派发量已知）。返回是否全部派完。
    pub fn commit_dispatch(&mut self, dispatched: usize, block_x: u16, block_y: u16, base_nx: u16, base_ny: u16) {
        // 以「实际派发数量」推进游标，与 dispatch 内部一致：每位派发 nxt_x+1，超行换行。
        let mut nx = base_nx;
        let mut ny = base_ny;
        for _ in 0..dispatched {
            nx = nx.wrapping_add(1);
            if nx > block_x {
                nx = 0;
                ny = ny.wrapping_add(1);
            }
        }
        self.nxt_x = nx;
        self.nxt_y = ny;
        self.all_dispatched = ny > block_y;
    }
}

/// 调度器派发给一个 warp 的任务包。
#[derive(Debug, Clone, Copy)]
pub struct Dispatch {
    pub addr: u16,
    pub block_x_id: u16,
    pub block_y_id: u16,
    pub grid_x: u16,
    pub grid_y: u16,
}

// ---------------------------------------------------------------------------
// GPU 顶层
// ---------------------------------------------------------------------------
/// 单周期输出（供命令行打印）。
#[derive(Debug, Clone)]
pub struct GpuOut {
    pub cycle: u64,
    pub running: bool,
    pub done: bool,
    /// 每 warp：pc / 状态机 / 使能 / 是否停在栅栏。
    pub warps: [(u16, WcuState, [bool; NCORE], bool); NWARP],
    /// 调度器游标与配置。
    pub sched: (u16, u16, bool),
}

/// 顶层 GPU 设备。
#[derive(Debug, Clone)]
pub struct Gpu {
    /// 启动时读取的 kernel 列表基地址（block 配置列表）。
    pub cfg_base: u16,
    /// 统一内存（指令 + 数据同源）。
    pub mem: Memory,
    /// 显存显示屏（spec: docs/display_spec.md，v2 控制端口方案）：帧缓冲只在控制端口事件（REFRESH/CLEAR）时更新。
    pub display: Framebuffer,
    pub sched: Scheduler,
    pub warps: [Warp; NWARP],
    pub running: bool,
    pub done: bool,
    start_d: bool,
    cycle: u64,
}

impl Gpu {
    /// 构造 GPU：内存长度（半字数）+ 启动地址。
    pub fn new(mem_words: usize, cfg_base: u16) -> Self {
        let mut warps: [Warp; NWARP] = [(); NWARP]
            .map(|_| Warp::new(0));
        for (k, w) in warps.iter_mut().enumerate() {
            *w = Warp::new(k as u16);
            // 预设 warp_id（二维打包：x=槽位 >> 1、y=槽位 & 1，与 thread_id 一致）。
            for c in w.cores.iter_mut() {
                c.ctx.warp_id = warp_thread_id(k);
            }
        }
        Self {
            cfg_base,
            mem: Memory::new(mem_words),
            display: Framebuffer::new(),
            sched: Scheduler::new(),
            warps,
            running: false,
            done: false,
            start_d: false,
            cycle: 0,
        }
    }

    /// 用已装载好的内存构造 GPU（用于从 .hex/汇编程序镜像启动）。
    pub fn with_memory(mem: Memory, cfg_base: u16) -> Self {
        let mut g = Self::new(0, cfg_base);
        // 不做内存→帧缓冲同步：上电黑屏，只有控制端口 REFRESH 才会把内存显存搬上屏（spec §4/§5）
        g.mem = mem;
        g
    }

    /// 把 24bit 指令按大端 2 半字写入 `addr`（`unit[addr]=I[23:8]`、`unit[addr+1]=I[7:0]<<8`）。
    pub fn load_instr(&mut self, addr: u16, i: u32) {
        self.mem.write(addr as u32, (i >> 8) as u16);
        self.mem.write((addr as u32).wrapping_add(1), ((i & 0xFF) as u16) << 8);
    }

    /// 写一个 16bit 数据单元（配置列表/数据区用）。
    pub fn store_unit(&mut self, addr: u16, v: u16) {
        self.mem.write(addr as u32, v);
    }

    /// 推进一个周期。`start` 上升沿启动。
    pub fn step(&mut self, start: bool) -> GpuOut {
        self.tick(start);
        self.out()
    }

    /// 推进一个周期（不构造 [`GpuOut`]，供批量 API/内部复用）。
    fn tick(&mut self, start: bool) {
        self.cycle = self.cycle.wrapping_add(1);

        let start_rising = start && !self.start_d;
        self.start_d = start;
        if start_rising && !self.running {
            self.running = true;
            self.done = false;
            for w in self.warps.iter_mut() {
                w.reset();
            }
            self.sched = Scheduler::new();
            self.sched.start(self.cfg_base);
        }

        if !self.running || self.done {
            return;
        }

        // 1) 读配置项（组合，单周期）
        self.sched.load_cfg(&self.mem);

        // 2) 判断各槽位是否可派发（先判断）
        let mut standby = [false; NWARP];
        for (k, w) in self.warps.iter().enumerate() {
            standby[k] = w.wcu.state == WcuState::Standby;
        }
        let base_nx = self.sched.nxt_x;
        let base_ny = self.sched.nxt_y;
        let disp = self.sched.dispatch(standby);
        let dispatched = disp.iter().filter(|d| d.is_some()).count();
        self.sched.commit_dispatch(dispatched, self.sched.cfg[4], self.sched.cfg[5], base_nx, base_ny);

        // 3) WCU 推进 + init 脉冲（task 上升沿）
        let mut init_pulse = [false; NWARP];
        for k in 0..NWARP {
            let mut core_halt = 0u8;
            let all_finished = {
                let mut all = true;
                for (ci, c) in self.warps[k].cores.iter().enumerate() {
                    if c.status != STATUS_NORMAL {
                        core_halt |= 1 << ci;
                    } else {
                        all = false;
                    }
                }
                all
            };
            let d = disp[k];
            init_pulse[k] = self.warps[k].wcu.step(
                d.is_some(),
                d.map(|x| (x.block_x_id, x.block_y_id, x.grid_x, x.grid_y)),
                d.map(|x| x.addr).unwrap_or(0),
                all_finished,
                core_halt,
            );
            // 强制关核：被锁存的核立即按未使能处理（可见于 GpuOut / 后续阶段）
            let off = self.warps[k].wcu.off_mask;
            for (c, flag) in self.warps[k].en.iter_mut().enumerate() {
                if (off >> c) & 1 == 1 {
                    *flag = false;
                }
            }
            self.warps[k].set_coords(
                self.warps[k].wcu.block_x,
                self.warps[k].wcu.block_y,
                self.warps[k].wcu.grid_x,
                self.warps[k].wcu.grid_y,
            );
            if init_pulse[k] {
                // G9：init 1 拍 → 复位 BRU（清栈+全使能）与核心，PC 跳任务地址
                self.warps[k].bru.reset();
                for c in self.warps[k].cores.iter_mut() {
                    c.reset();
                }
                self.warps[k].pc = self.warps[k].wcu.task_addr;
                self.warps[k].en = [true; NCORE];
                self.warps[k].freeze = false;
                self.warps[k].sync_req = false;
                self.warps[k].set_coords(
                    self.warps[k].wcu.block_x,
                    self.warps[k].wcu.block_y,
                    self.warps[k].wcu.grid_x,
                    self.warps[k].wcu.grid_y,
                );
            }
        }

        // 4) 取指（走 7 个读端口中的 rd_0..rd_3，单周期组合读）+ 执行
        let mut instrs = [0u32; NWARP];
        let mut outs: [[CycleOut; NCORE]; NWARP] = [[CycleOut::default(); NCORE]; NWARP];
        let mut active_flags = [false; NWARP];
        for (k, w) in self.warps.iter().enumerate() {
            active_flags[k] = w.wcu.state == WcuState::Work && !w.freeze && w.wcu.mem_en;
        }
        let mut fetch_ports = [RdPort::default(); N_RD_PORTS];
        for k in 0..NWARP {
            if active_flags[k] {
                fetch_ports[k] = RdPort {
                    addr: self.warps[k].pc as u32,
                    ren: true,
                    be: BE_FETCH,
                    big_endian: true,
                };
            }
        }
        let (_rw_f, rd_f) = self.mem.read_ports(&[RwPort::default(); N_RW_PORTS], &fetch_ports);
        for k in 0..NWARP {
            instrs[k] = if active_flags[k] { rd_f[k] >> 8 } else { 0 };
            if active_flags[k] {
                let w = &mut self.warps[k];
                let off = w.wcu.off_mask;
                let en_arr = w.en;
                for (c, core) in w.cores.iter_mut().enumerate() {
                    let en = en_arr[c] && (off >> c) & 1 == 0;
                    outs[k][c] = core.cycle(en, instrs[k]);
                }
            }
        }

        // 5) 构造 16 个读写端口请求：port_n = warp w × 4 + core c
        let mut rwp = [RwPort::default(); N_RW_PORTS];
        for k in 0..NWARP {
            if self.warps[k].wcu.state != WcuState::Work || self.warps[k].freeze {
                continue;
            }
            for c in 0..NCORE {
                let m = outs[k][c].mem;
                if m.valid && (m.is_write || m.is_read) {
                    rwp[k * NCORE + c] = RwPort {
                        addr: m.addr,
                        wdata: m.wdata as u32,
                        be: BE_CORE,
                        wen: m.is_write,
                        valid: true,
                    };
                }
            }
        }

        // 6) 多端口内存单周期：先读（旧值，同址端口广播），后写（同址写按端口号低者优先）
        let (rwdata, _rd) = self.mem.read_ports(&rwp, &[RdPort::default(); N_RD_PORTS]);
        let won = self.mem.write_ports(&rwp);
        // 6b) 屏幕控制端口：半字 0x0000 实际发生写 → 边沿检测（spec: 显示屏 v2 §4）
        //     低半字命中 0x0000 → 取 wdata[15:0]；高半字在 0xFFFF 回绕到 0x0000 → 取 wdata[31:16]。
        for (i, p) in rwp.iter().enumerate() {
            if !won[i] {
                continue;
            }
            let a = (p.addr & 0xFFFF) as usize;
            if p.be & 0b01 != 0 && a == 0x0000 {
                let v = (p.wdata & 0xFFFF) as u16;
                let mem = &self.mem;
                self.display.control_write(v, |addr| mem.peek((addr as usize) & 0x1FFFF));
            }
            if p.be & 0b10 != 0 && a == 0xFFFF {
                let v = ((p.wdata >> 16) & 0xFFFF) as u16;
                let mem = &self.mem;
                self.display.control_write(v, |addr| mem.peek((addr as usize) & 0x1FFFF));
            }
        }
        for k in 0..NWARP {
            if self.warps[k].wcu.state != WcuState::Work || self.warps[k].freeze {
                continue;
            }
            for c in 0..NCORE {
                let m = outs[k][c].mem;
                if m.valid && m.is_read {
                    let d = (rwdata[k * NCORE + c] & 0xFFFF) as u16;
                    self.warps[k].cores[c].apply_load(m.dst, d);
                }
            }
        }

        // 7) 每 warp 收尾：SYNC 检测、BRU、PC 更新
        for k in 0..NWARP {
            let w = &mut self.warps[k];
            let active = w.wcu.state == WcuState::Work && !w.freeze && w.wcu.mem_en;
            let hit_sync = active && (((instrs[k] >> 20) & 0xF) as u8) == op::SYNC;

            if hit_sync {
                // 进入等待：本拍已执行 SYNC（空操作），PC 前进到下一条并冻结（其余 warp 到齐后从这里继续）
                w.pc = w.pc.wrapping_add(2);
                w.freeze = true;
                w.sync_req = true;
                w.en = [false; NCORE];
            } else if active {
                let off = w.wcu.off_mask;
                let inv: [BruCoreIn; NCORE] = std::array::from_fn(|c| {
                    let en = w.en[c] && (off >> c) & 1 == 0;
                    BruCoreIn::from_out(&outs[k][c], w.cores[c].mask_port(), en)
                });
                let bo = w.bru.step(&inv, w.pc);
                let mut new_en = bo.en;
                for (c, flag) in new_en.iter_mut().enumerate() {
                    if (off >> c) & 1 == 1 {
                        *flag = false;
                    }
                }
                w.en = new_en;
                if bo.jump_req {
                    w.pc = bo.jump_addr;
                } else {
                    w.pc = w.pc.wrapping_add(2);
                }
            }
            // init_pulse / freeze / standby 时 PC 已在本周期初处理（init）或保持不变（freeze/standby）
        }

        // 8) SYNC 栅栏：所有工作槽位均到达 → 释放
        let work_synced = self
            .warps
            .iter()
            .filter(|w| w.wcu.state == WcuState::Work)
            .all(|w| w.sync_req);
        if work_synced {
            for w in self.warps.iter_mut() {
                if w.sync_req {
                    w.freeze = false;
                    w.sync_req = false;
                    w.en = [true; NCORE];
                }
            }
        }

        // 9) 结束判定：全部派发完且全部待机 → cfg1==0 ⇒ done；否则链式读下一 kernel
        let all_standby = self.warps.iter().all(|w| w.wcu.state == WcuState::Standby);
        if self.sched.all_dispatched && all_standby {
            if self.sched.cfg[1] == 0 {
                self.done = true;
            } else {
                // 链式：读下一个 kernel 列表继续
                let next = self.sched.cfg[1];
                self.sched.start(next);
                for w in self.warps.iter_mut() {
                    w.reset();
                }
            }
        }
    }

    /// 批量推进（性能优化，2026-12-30）：连续跑，直到 **done / 帧缓冲首次 REFRESH（`display.is_dirty()`）/ 达到 `max_cycles` 拍**
    /// 三者最先发生者——与 `gpu run --dump-fb` 的停止条件一致（无头逐帧路径 A 用它替代每拍 `step()` 的外部循环）。
    ///
    /// 语义：
    /// - `max_cycles == 0` 视为**不限**（与 CLI `--max-cycles 0` 一致）；返回时 `GpuOut.cycle` 为已推进到的周期。
    /// - 若调用时帧缓冲已 dirty（未消费的 REFRESH / 上电初始黑屏），**不推进任何拍**直接返回；
    ///   调用方应在构造后先 `display.take_dirty()`，并在每帧导出后再次消费（与 CLI `--dump-fb` 一致）。
    /// - 首拍自动置 `start` 上升沿：GPU 未启动（刚构造）时生效；已启动/已完成时该边沿无副作用（与 CLI 先 `step(true)` 再循环等价）。
    /// - 内部走 [`Gpu::tick`]，不逐拍构造 [`GpuOut`]，因此比外部循环调 `step()` 省掉每拍的输出装配开销。
    pub fn step_until(&mut self, max_cycles: u64) -> GpuOut {
        if self.done || self.display.is_dirty() {
            return self.out();
        }
        let limit = if max_cycles == 0 { u64::MAX } else { max_cycles };
        self.tick(true);
        let mut ran: u64 = 1;
        while ran < limit && !self.done && !self.display.is_dirty() {
            self.tick(false);
            ran += 1;
        }
        self.out()
    }

    fn out(&self) -> GpuOut {
        let sd = (self.sched.nxt_x, self.sched.nxt_y, self.sched.cfg_loaded);
        let mut warps = [(0u16, WcuState::Standby, [false; NCORE], false); NWARP];
        for (k, w) in self.warps.iter().enumerate() {
            warps[k] = (w.pc, w.wcu.state, w.en, w.sync_req);
        }
        GpuOut {
            cycle: self.cycle,
            running: self.running,
            done: self.done,
            warps,
            sched: sd,
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;

    fn mem_with_hlt(op: u32) -> Memory {
        // 统一内存：启动列表 @0x0000（halfword 地址），代码 @0x0010：一条 HLT/DONE
        // 启动列表布局（与汇编器 .CONFIG 产物一致）：h0=code, h1=next, h2=grid_x, h3=grid_y, h4=block_x, h5=block_y
        // 派发边界用 cfg[4]/cfg[5]（=block_x/block_y），grid_x/grid_y（cfg[2]/cfg[3]）透传给 warp。
        // 此处两份值都填 1（grid 1×1、block 0..=1 → 2×2 = 4 个 block → 4 个 warp 各领一个）。
        let mut mem = Memory::new(64);
        mem.write(0x0000, 0x0010); // h0 = code_start = 0x0010
        mem.write(0x0001, 0x0000); // h1 = next = 0
        mem.write(0x0002, 0x0001); // h2 = grid_x（透传给 warp）
        mem.write(0x0003, 0x0001); // h3 = grid_y（透传给 warp）
        mem.write(0x0004, 0x0001); // h4 = block_x
        mem.write(0x0005, 0x0001); // h5 = block_y
        mem.write(0x0010, (op >> 8) as u16);
        mem.write(0x0011, ((op & 0xFF) as u16) << 8);
        mem
    }

    fn run_until_done(gpu: &mut Gpu, limit: usize) -> Option<usize> {
        for t in 0..limit {
            let out = gpu.step(t == 0);
            if out.done {
                return Some(t);
            }
        }
        None
    }

    #[test]
    fn hlt_powers_off_cores_and_completes() {
        let mut gpu = Gpu::with_memory(mem_with_hlt(0x00C0_0000), 0); // HLT
        let done_at = run_until_done(&mut gpu, 500);
        assert!(done_at.is_some(), "GPU 未在 500 周期内完成");
        for w in &gpu.warps {
            assert_eq!(w.en, [false; NCORE], "停机后核应被强制关核");
            assert_eq!(w.wcu.state, WcuState::Standby);
            assert!(w.cores.iter().all(|c| c.status != STATUS_NORMAL));
        }
    }

    fn mem_with_refresh_then_halt() -> Memory {
        // 与汇编器产出的镜像一致：地址 0 保留（0）→ cfg 列表 @1..6（code=7, next=0, grid=4×4, block=1×1）
        // → 代码 @7：LDI r1 1；STR r1 r0 r0（写 0x0000 控制端口 bit0=1 → REFRESH）；DONE @0x0B
        let mut mem = Memory::new(64);
        mem.write(0x0000, 0x0000); // 地址 0 保留
        mem.write(0x0001, 0x0007); // h0 = code_start = 0x0007
        mem.write(0x0002, 0x0000); // h1 = next = 0
        mem.write(0x0003, 0x0004); // h2 = grid_x
        mem.write(0x0004, 0x0004); // h3 = grid_y
        mem.write(0x0005, 0x0001); // h4 = block_x
        mem.write(0x0006, 0x0001); // h5 = block_y
        mem.write(0x0007, 0x2100); // LDI r1, 1（高 16 位 I[23:8]=0x2100、低 8 位 I[7:0]=0x01 放在高字节 → 0x0100）
        mem.write(0x0008, 0x0100);
        mem.write(0x0009, 0xA010); // STR r1 r0 r0（f2=1 数据、f3=0 基址、f4=0 偏移）
        mem.write(0x000A, 0x0000);
        mem.write(0x000B, 0x00E0); // DONE
        mem.write(0x000C, 0x0000);
        mem
    }

    #[test]
    fn step_until_runs_to_done() {
        let mut gpu = Gpu::with_memory(mem_with_hlt(0x00C0_0000), 0);
        gpu.display.take_dirty(); // 消费上电初始 dirty（与 CLI 一致）
        let out = gpu.step_until(0); // 0 = 不限
        assert!(out.done, "应跑到 done");
        assert!(out.cycle < 500, "不应超过 500 周期");
        // done 后再次调用不应再推进周期
        let c = out.cycle;
        let out2 = gpu.step_until(0);
        assert!(out2.done);
        assert_eq!(out2.cycle, c, "done 后 step_until 不应再推进");
    }

    #[test]
    fn step_until_respects_max_cycles() {
        let mut gpu = Gpu::with_memory(mem_with_hlt(0x00C0_0000), 0);
        gpu.display.take_dirty();
        let out = gpu.step_until(1);
        assert_eq!(out.cycle, 1, "应恰好推进 1 拍（HLT kernel 在第 2 拍即 done）");
        assert!(!out.done, "1 拍不足以完成 HLT kernel");
    }

    #[test]
    fn step_until_stops_on_first_refresh() {
        let mut gpu = Gpu::with_memory(mem_with_refresh_then_halt(), 1);
        assert!(gpu.display.take_dirty(), "上电初始 dirty=true（首帧黑屏需重绘）");
        // 第 0 拍给 start 上升沿；逐拍跑直到 REFRESH（上限 500 拍防挂死）
        let mut out = gpu.step(true);
        let mut hit = gpu.display.is_dirty();
        for _ in 0..500 {
            if hit {
                break;
            }
            out = gpu.step(false);
            hit = gpu.display.is_dirty();
        }
        assert!(hit, "500 拍内应触发首次 REFRESH（帧缓冲 dirty）");
        assert!(!out.done, "停在 REFRESH 时尚未 DONE");
        // dirty 未消费时再次调用不应推进
        let c = out.cycle;
        let out2 = gpu.step_until(0);
        assert_eq!(out2.cycle, c, "dirty 未消费前不应推进");
    }

    #[test]
    fn step_until_matches_repeated_step() {
        let mut a = Gpu::with_memory(mem_with_hlt(0x00E0_0000), 0);
        let mut b = Gpu::with_memory(mem_with_hlt(0x00E0_0000), 0);
        a.display.take_dirty();
        b.display.take_dirty();
        let out_b = b.step_until(0);
        let mut out_a = a.step(true);
        while !out_a.done {
            out_a = a.step(false);
        }
        assert_eq!(out_a.cycle, out_b.cycle, "两种步进方式周期数应一致");
        assert_eq!(out_a.done, out_b.done);
        assert_eq!(out_a.warps, out_b.warps, "每 warp 状态应一致");
        assert_eq!(out_a.sched, out_b.sched);
    }

    #[test]
    fn done_opcode_also_completes() {
        let mut gpu = Gpu::with_memory(mem_with_hlt(0x00E0_0000), 0); // DONE
        let done_at = run_until_done(&mut gpu, 500);
        assert!(done_at.is_some(), "GPU 未在 500 周期内完成");
        for w in &gpu.warps {
            assert_eq!(w.en, [false; NCORE]);
        }
    }
}
