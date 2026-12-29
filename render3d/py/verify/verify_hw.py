"""真机等价性验证：pygen 生成内核（sim3d） vs Rust 真机模拟器（gpu run --dump-fb）逐半字对拍。

每个验证向量：
  1. 用 pygen 组装内核（components + pipeline.frame）→ emit .asm → 汇编器 → .hex
  2. sim3d 跑到 done，收集 M[0x8000:0x10000]
  3. Rust `gpu run <hex> --cfg-base 0x0001 --dump-fb <out>`（无头），解析导出的帧缓冲
  4. 逐半字比对，差异必须为 0

向量（与 spec 一致）：
  - default         : pipeline.frame 缺省（八棱锥，等价手写 spin）
  - cull_true       : cull=True（凸体剔除不改变可见画面）
  - raster_false    : raster=False（clear+refresh，画面全黑）
  - refresh_false   : refresh=False（不上屏 → Rust 帧缓冲全黑；此向量单独断言，不与 sim3d 比较）

Rust 二进制缺失时脚本报错退出（测试侧 skipTest）。

用法: python verify_hw.py [--exe PATH]
"""
import os
import re
import subprocess
import sys

VERIFY_DIR = os.path.dirname(os.path.abspath(__file__))
PY_DIR = os.path.abspath(os.path.join(VERIFY_DIR, ".."))
RENDER3D = os.path.abspath(os.path.join(PY_DIR, ".."))
REPO = os.path.abspath(os.path.join(RENDER3D, ".."))
ASSEMBLER = os.path.join(REPO, "assembler")
sys.path.insert(0, ASSEMBLER)
sys.path.insert(0, PY_DIR)
sys.path.insert(0, RENDER3D)

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")
DEFAULT_EXE = os.path.join(REPO, "target", "x86_64-pc-windows-gnu", "release", "gpu.exe")
WORK = os.path.join(REPO, "work", "hw_verify")

# refresh=False 无 REFRESH 信号，自链内核永不停止 → 用 max-cycles 兜底（一帧约几十万周期）
REFRESH_FALSE_MAX_CYCLES = 2_000_000


def find_exe(explicit=None):
    """定位 gpu.exe：显式参数 > 环境变量 GPU_EXE > 默认 cargo 目标路径。"""
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env = os.environ.get("GPU_EXE")
    if env:
        return env if os.path.isfile(env) else None
    return DEFAULT_EXE if os.path.isfile(DEFAULT_EXE) else None


def build_kernel(name, **opts):
    """用 pygen 组装一帧内核 → 汇编 → 返回 (hex 路径, FRAME 地址)。"""
    from components import fb, frame, lut, pipeline, solid
    from pygen import Kernel

    k = Kernel(name, grid=(4, 4), warp=(2, 2), next_kernel=name)
    solid.emit_tables(k)
    lut.add_rotation_tables(k)
    pipeline.frame(k, k.tid(), **opts)
    k.done()

    os.makedirs(WORK, exist_ok=True)
    asm = os.path.join(WORK, name + ".asm")
    hexf = os.path.join(WORK, name + ".hex")
    with open(asm, "w", encoding="utf-8", newline="\n") as f:
        f.write(k.emit())
    r = subprocess.run(
        [sys.executable, ASSEMBLER_PY, asm, hexf],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    m = re.search(r"\|\s*FRAME\s*\|\s*([0-9A-Fa-f]{4})\s*\|", r.stdout)
    assert m, "FRAME 标签地址未在汇编器输出中找到"
    return hexf, int(m.group(1), 16)


def run_sim3d(hexf, frame_addr):
    """sim3d 跑到 done，返回帧缓冲 {addr: value}。"""
    from _verify_lib import run_frame, collect_sim_fb
    sim, n, err = run_frame(0, hexf, frame_addr)
    assert err is None, err
    return collect_sim_fb(sim), n


def run_rust(exe, hexf, tag, extra=()):
    """Rust gpu run --dump-fb，返回帧缓冲 {addr: value}。"""
    out = os.path.join(WORK, tag + ".fb")
    subprocess.run(
        [exe, "run", hexf, "--cfg-base", "0x0001", "--dump-fb", out, *extra],
        check=True, capture_output=True)
    rust = {}
    with open(out, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            a, rest = line.split(":", 1)
            base = int(a, 16)
            for i, w in enumerate(rest.split()):
                rust[base + i] = int(w, 16)
    return rust


def check_vector(exe, name, opts, expect_black=False, extra=()):
    """返回 (ok, 描述)。"""
    hexf, frame_addr = build_kernel(name, **opts)
    sim_fb, n = run_sim3d(hexf, frame_addr)
    rust = run_rust(exe, hexf, name, extra)
    rz = sum(1 for v in rust.values() if v)
    if expect_black:
        ok = rz == 0
        return ok, "rust_nonzero=%d (expect 0) sim_nonzero=%d" % (rz, len(sim_fb))
    diff = sum(1 for k in set(sim_fb) | set(rust) if sim_fb.get(k, 0) != rust.get(k, 0))
    ok = diff == 0
    return ok, "sim=%d rust=%d diff=%d" % (len(sim_fb), rz, diff)


VECTORS = [
    ("default", {}, False, ()),
    ("cull_true", {"cull": True}, False, ()),
    ("raster_false", {"raster": False}, False, ()),
    ("refresh_false", {"refresh": False}, True, ("--max-cycles", str(REFRESH_FALSE_MAX_CYCLES))),
]


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    exe = None
    if "--exe" in argv:
        i = argv.index("--exe")
        exe = argv[i + 1] if i + 1 < len(argv) else None
        del argv[i:i + 2]
    exe = find_exe(exe)
    if exe is None:
        print("未找到 gpu.exe（先 cargo build --release，或设 GPU_EXE / --exe）")
        return 2
    print("exe:", exe)
    allok = True
    for name, opts, expect_black, extra in VECTORS:
        ok, desc = check_vector(exe, name, opts, expect_black, extra)
        allok = allok and ok
        print("%-14s %s  %s" % (name, "PASS" if ok else "FAIL", desc))
    print("PASS" if allok else "FAIL")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
