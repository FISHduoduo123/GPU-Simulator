"""
边缘越界测量：对每个面、每一行，比较 fp16 内核实际跨度 vs float64 理想跨度。
protrusion = 理想左端 - 实际左端（>0 表示画到了理想三角形外面 = 凸出）
protrusion = 实际右端 - 理想右端（>0 同样凸出）

usage: python edge_check.py [frame0 ...]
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
FACES = [(0,1,8),(1,2,8),(2,3,8),(3,4,8),(4,5,8),(5,6,8),(6,7,8),(7,0,8),
         (0,2,1),(0,3,2),(0,4,3),(0,5,4),(0,6,5),(0,7,6)]

def s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v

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
            return None
    return sim

def verts_of(M):
    out = []
    for i in range(9):
        b = VSCR + 4 * i
        out.append((s16(M[b]), s16(M[b + 1])))
    return out

def face_spans(verts, fi):
    """复刻内核算法（fp16），返回每行的 (row, xiL, xiR, 理想lo, 理想hi)"""
    f = FACES[fi]
    pts = [verts[i] for i in f]
    idx = sorted(range(3), key=lambda i: pts[i][1])
    A, B, C = (pts[idx[0]], pts[idx[1]], pts[idx[2]])
    yA, yB, yC = A[1], B[1], C[1]
    xA, xB, xC = A[0], B[0], C[0]
    invAB = hrec(f16(yB - yA)); invAC = hrec(f16(yC - yA)); invBC = hrec(f16(yC - yB))
    stepAB = f16(f16(xB - xA) * invAB); stepAC = f16(f16(xC - xA) * invAC)
    stepBC = f16(f16(xC - xB) * invBC)
    xfAB, xfAC = f16(xA), f16(xA)
    xfBC = f16(f16(xB) - f16(f16(yB - yA) * stepBC))
    out = []
    for row in range(yA, yC):
        xiL = f2i(xfAB) if row < yB else f2i(xfBC)
        xiR = f2i(xfAC)
        # 换边（与内核 ORDERED/DO_SWAP 一致）
        if xiL > xiR:
            xiL, xiR = xiR, xiL
        # 理想 float64 端点（min/max 化，避免绕方向）
        if row < yB:
            el = xA + (row - yA) * (xB - xA) / (yB - yA)
        else:
            el = xB + (row - yB) * (xC - xB) / (yC - yB)
        er = xA + (row - yA) * (xC - xA) / (yC - yA)
        lo = min(el, er); hi = max(el, er)
        lo_px = int(np.floor(lo))
        hi_px = int(np.ceil(hi)) - 1
        out.append((row, xiL, xiR, lo_px, hi_px))
        xfAB = f16(xfAB + stepAB); xfAC = f16(xfAC + stepAC); xfBC = f16(xfBC + stepBC)
    return out

def check(frame0):
    sim = run_frame(frame0)
    verts = verts_of(sim.M)
    worst = 0
    worst_desc = ""
    total_bad_rows = 0
    n_rows = 0
    for fi in range(len(FACES)):
        for row, xiL, xiR, lo, hi in face_spans(verts, fi):
            n_rows += 1
            left_out = lo - xiL       # >0 左侧越界
            right_out = xiR - hi      # >0 右侧越界
            m = max(left_out, right_out)
            if m > 0:
                total_bad_rows += 1
                if m > worst:
                    worst = m
                    worst_desc = "face %d row %d: sim[%d..%d] ideal[%d..%d] 越界%dpx" % (
                        fi, row, xiL, xiR, lo, hi, m)
    print("frame0=%d  行数=%d  越界行=%d  最大越界=%dpx  %s" % (
        frame0, n_rows, total_bad_rows, worst, worst_desc or "-"))
    return worst

if __name__ == "__main__":
    frames = [int(a) for a in sys.argv[1:]] or [0]
    w = max(check(f) for f in frames)
    print("最大越界 = %dpx" % w)
