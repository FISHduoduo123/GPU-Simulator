"""render3d 验证脚本的共享逻辑。

verify_full / verify_cubes / edge_check 三支 verify 脚本的公共部分：
- fp16 辅助函数（f2i/fma/hrec/s16）
- 模拟器加载与单帧运行
- 帧缓冲收集与逐像素比对

各 verify 脚本的入口与输出格式保持不变；行为完全对齐旧版。
"""
import importlib.util
import os
import numpy as np

f16 = np.float16


def f2i(x):
    return int(np.rint(np.float32(np.float16(x))))


def fma(a, b, c):
    # 规范 §3.2：f32 中间量单次舍入（与 Rust 逐位一致）
    return f16(np.float32(f16(a)) * np.float32(f16(b)) + np.float32(f16(c)))


def hrec(x):
    return f16(1.0) / x if x != 0 else f16(np.inf)


def s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def load_sim3d():
    """加载本目录下的 sim3d.py，返回模块对象。"""
    sim3d_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sim3d.py")
    spec = importlib.util.spec_from_file_location("sim3d", sim3d_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_frame(frame0, hex_path, frame_addr, max_instr=20_000_000):
    """加载 hex、写 FRAME 初值、跑到 DONE。

    返回 (sim, n, error)：成功时 sim 为模块、n 为执行指令数、error 为 None；
    超时/循环时 error 为 'TIMEOUT/LOOP'，sim 仍为模块（可能未跑完）。
    """
    sim = load_sim3d()
    sim.load_hex(hex_path)
    sim.M[frame_addr] = frame0 & 0xFFFF
    sim.PC = sim.M[1]
    n = 0
    while sim.step():
        n += 1
        if n > max_instr:
            return sim, n, "TIMEOUT/LOOP"
    return sim, n, None


def collect_sim_fb(sim):
    """收集模拟器帧缓冲中所有非零像素 {addr: value}。"""
    return {a: sim.M[a] for a in range(0x8000, 0x10000) if sim.M[a] != 0}


def diff_fbs(sim_fb, ref_fb, max_first=6):
    """逐像素比对 sim_fb 与 ref_fb；返回 (差异数, 前 max_first 个例 ((addr, sim, ref), ...))。"""
    keys = set(sim_fb) | set(ref_fb)
    diff = 0
    first = []
    for a in keys:
        if sim_fb.get(a, 0) != ref_fb.get(a, 0):
            diff += 1
            if len(first) < max_first:
                first.append((a, sim_fb.get(a, 0), ref_fb.get(a, 0)))
    return diff, first
