"""
整帧验证：spin Gouraud 内核（符号执行模拟器） vs 独立 Python 参考模型。
对给定 FRAME 初值，跑模拟器到 DONE，
再按 FACETAB+投影结果（从模拟器内存读 VSCR）用参考模型重画一帧，
逐像素对比 0x8000..0xFFFF 显存。

usage: python verify_full.py [frame0 ...]  （frame0 = 写入 FRAME 的初值，实际帧号 = frame0+1）
"""
import importlib.util
import sys
import numpy as np

f16 = np.float16
def f2i(x):
    return int(np.rint(np.float32(np.float16(x))))
def fma(a, b, c):
    return f16(f16(a) * f16(b) + f16(c))
def hrec(x):
    return f16(1.0) / x if x != 0 else f16(np.inf)

SPEC = importlib.util.spec_from_file_location(
    "sim3d", r"D:\Codes\GPU\assembler\sim3d.py")

VSCR = 0x00D5
FRAME = 0x02F9
FACETAB = 0x002B
V0 = 0x0007

# FACETAB → 顶点索引（按源码顺序）
FACES = [(0,1,8),(1,2,8),(2,3,8),(3,4,8),(4,5,8),(5,6,8),(6,7,8),(7,0,8),
         (0,2,1),(0,3,2),(0,4,3),(0,5,4),(0,6,5),(0,7,6)]

def run_frame(frame0):
    sim = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(sim)
    sim.load_hex(r"D:\Codes\GPU\render3d\spin.hex")
    sim.M[FRAME] = frame0 & 0xFFFF
    sim.PC = sim.M[1]
    n = 0
    while sim.step():
        n += 1
        if n > 20_000_000:
            return None, "TIMEOUT/LOOP"
    return sim, n

def vscr_vertex(M, i):
    b = VSCR + 4 * i
    sx = sim_s16(M[b]); sy = sim_s16(M[b + 1]); z = sim_s16(M[b + 2])
    col = M[b + 3]
    return sx, sy, z, col

def sim_s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v

def render_ref(verts):
    """参考模型：画家算法 + 每边 Gouraud + 行内插值，逐像素返回 dict[addr]=rgb565"""
    fb = {}
    # 面 z 和（与内核一致：F2I(y... no, z 本身就是 int+64），降序、稳定
    zsum = [sum(verts[i][2] for i in f) for f in FACES]
    order = sorted(range(len(FACES)), key=lambda i: -zsum[i])  # 稳定排序
    for fi in order:
        f = FACES[fi]
        pts = [verts[i] for i in f]
        # 按 y 升序（稳定）排序（与内核 FS01/FS12/FS01B 等价）
        idx = sorted(range(3), key=lambda i: pts[i][1])
        A, B, C = (pts[idx[0]], pts[idx[1]], pts[idx[2]])
        # 颜色：打包 RGB565 → fp16 通道
        def unpack(c):
            return [f16((c >> 11) & 31), f16((c >> 5) & 63), f16(c & 31)]
        if fi >= 8:                      # FACETAB 前 8 面为侧面，后 6 面为底面 → 平绿
            cA = [f16(0), f16(63), f16(0)]
            cB = [f16(0), f16(63), f16(0)]
            cC = [f16(0), f16(63), f16(0)]
        else:
            cA, cB, cC = unpack(A[3]), unpack(B[3]), unpack(C[3])
        yA, yB, yC = A[1], B[1], C[1]
        xA, xB, xC = A[0], B[0], C[0]
        dyAB = yB - yA; dyAC = yC - yA; dyBC = yC - yB
        invAB = hrec(f16(dyAB)); invAC = hrec(f16(dyAC)); invBC = hrec(f16(dyBC))
        stepAB = f16(f16(xB - xA) * invAB); stepAC = f16(f16(xC - xA) * invAC)
        stepBC = f16(f16(xC - xB) * invBC)
        for row in range(yA, yC):
            tA = f16(row - yA)
            tR = fma(tA, invAC, f16(0))
            cR = [fma(f16(cC[i] - cA[i]), tR, cA[i]) for i in range(3)]
            if row < yB:
                tL = fma(tA, invAB, f16(0))
                cL = [fma(f16(cB[i] - cA[i]), tL, cA[i]) for i in range(3)]
            else:
                tL = fma(f16(row - yB), invBC, f16(0))
                cL = [fma(f16(cC[i] - cB[i]), tL, cB[i]) for i in range(3)]
            if row < yB:
                xfL = fma(tA, stepAB, f16(xA))   # 与汇编一致：每行直接算，不累加
            else:
                xfL = fma(f16(row - yB), stepBC, f16(xB))
            xiL = f2i(xfL)
            xiR = f2i(fma(tA, stepAC, f16(xA)))
            swapped = xiL > xiR
            if swapped:
                xiL, xiR = xiR, xiL
                cLp, cRp = cR, cL
            else:
                cLp, cRp = cL, cR
            span = xiR - xiL
            invSpan = f16(1) / f16(span) if span else f16(0)
            d = [f16(cRp[i] - cLp[i]) for i in range(3)]
            t = f16(0)
            for xi in range(xiL, xiR + 1):
                col = [fma(d[i], t, cLp[i]) for i in range(3)]
                fb[(0x8000 | (xi << 7) | (row & 0x7F)) & 0xFFFF] = \
                    (f2i(col[0]) << 11) | (f2i(col[1]) << 5) | f2i(col[2])
                t = f16(t + invSpan)
    return fb

def check(frame0):
    res = run_frame(frame0)
    if res[0] is None:
        print("frame0=%d: %s" % (frame0, res[1]))
        return False
    sim, n = res
    M = sim.M
    verts = [vscr_vertex(M, i) for i in range(9)]
    # 屏幕范围检查（越界则跳过）
    ok = all(0 <= v[1] < 128 and 0 <= v[0] < 256 for v in verts)
    sim_fb = {a: M[a] for a in range(0x8000, 0x10000) if M[a] != 0}
    ref_fb = render_ref(verts)
    # 对称差
    keys = set(sim_fb) | set(ref_fb)
    diff = 0
    first = []
    for a in keys:
        if sim_fb.get(a, 0) != ref_fb.get(a, 0):
            diff += 1
            if len(first) < 6:
                first.append((a, sim_fb.get(a, 0), ref_fb.get(a, 0)))
    print("frame0=%d  帧号=%d  指令=%d  参考像素=%d  模拟器非零=%d  差异=%d%s" % (
        frame0, (frame0 + 1) & 0xFFFF, n, len(ref_fb), len(sim_fb), diff,
        ("  例: " + ", ".join("@%04x sim=%04x ref=%04x" % (a, s, r) for a, s, r in first)) if first else ""))
    return diff == 0

if __name__ == "__main__":
    frames = [int(a) for a in sys.argv[1:]] or [0]
    ok = all(check(f) for f in frames)
    print("PASS" if ok else "FAIL")
