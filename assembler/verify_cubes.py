"""
立方体场景整帧验证：cube.asm（16 个立方体，逐个串行画） vs Python 参考模型。

usage: python verify_cubes.py [frame0 ...]  （frame0 = 写入 FRAME 的初值，实际帧号 = frame0+1）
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
    "sim3d", r"D:\\Codes\\GPU\\assembler\\sim3d.py")

FRAME = 0x031D  # label address of FRAME in current cube.asm (update after kernel edits; see assembler label table)

# 立方体单元顶点（与 cube.asm VTAB 一致）
VTAB = [(-11.0, -11.0, -11.0), ( 11.0, -11.0, -11.0),
        ( 11.0,  11.0, -11.0), (-11.0,  11.0, -11.0),
        (-11.0, -11.0,  11.0), ( 11.0, -11.0,  11.0),
        ( 11.0,  11.0,  11.0), (-11.0,  11.0,  11.0)]
# 12 个面（与 FACETAB 顺序一致）
FACES = [(0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,3,7),(0,7,4),
         (1,2,6),(1,6,5),(0,1,5),(0,5,4),(3,2,6),(3,6,7)]
# 16 个方块：行主序 y=45..-45，行内 x=-54,-18,18,54（现每面不同基色，与 cube.asm FACETCOL 一致）
_XS = [-54.0, -18.0, 18.0, 54.0]
_YS = [45.0, 15.0, -15.0, -45.0]
CUBES = [(f16(x), f16(_y), 0) for _y in _YS for x in _XS]
# 12 个面的基色（FACETAB 面序：-Z×2、+Z×2、-X×2、+X×2、-Y×2、+Y×2）
FACECOL = [0x07FF, 0x07FF, 0xF800, 0xF800, 0x07E0, 0x07E0,
           0xF81F, 0xF81F, 0x001F, 0x001F, 0xFFE0, 0xFFE0]
# 顶点亮度档：下标 = (vidx>>1)&1；0 = 底点暗 0.625，1 = 顶点亮 1.0
LUM = [0.625, 1.0]

def cos_lut(i):
    return f16(np.cos(2.0 * np.pi * i / 64.0))
def sin_lut(i):
    return f16(np.sin(2.0 * np.pi * i / 64.0))

def run_frame(frame0):
    sim = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(sim)
    sim.load_hex(r"D:\Codes\GPU\render3d\cube.hex")
    sim.M[FRAME] = frame0 & 0xFFFF
    sim.PC = sim.M[1]
    n = 0
    while sim.step():
        n += 1
        if n > 20_000_000:
            return None, "TIMEOUT/LOOP"
    return sim, n

def rotate_project(v, tx, ty, ct, st, cp, sp):
    """与 kernel 的 _rot_pt_ 完全一致的 fp16 流程"""
    x, y, z = f16(v[0]), f16(v[1]), f16(v[2])
    x1 = fma(z, st, fma(x, ct, f16(0)))   # x*cosθ + z*sinθ
    x1 = f16(x1 + tx)                      # fp16 域加平移
    z1 = f16(fma(z, ct, f16(0)) - fma(x, st, f16(0)))
    sx = 128 + f2i(x1)
    ys = fma(y, sp, f16(0))                # y*sinφ
    z2 = fma(z1, cp, ys)                   # z1*cosφ + y*sinφ
    y2 = fma(y, cp, f16(0))                # y*cosφ
    y2 = f16(y2 - fma(z1, sp, f16(0)))     # y2 − z1*sinφ
    y2 = f16(y2 + ty)
    sy = 64 - f2i(y2)
    z2i = f2i(z2) + 64
    return sx, sy, z2i

def render_ref(frame0):
    """参考模型：逐立方体串行（与内核顺序一致），每立方体内 12 面画家排序，单色填充"""
    ct = cos_lut(frame0 & 63); st = sin_lut(frame0 & 63)
    cp = cos_lut((frame0 >> 1) & 63); sp = sin_lut((frame0 >> 1) & 63)
    fb = {}

    def unpack(c):
        return [f16((c >> 11) & 31), f16((c >> 5) & 63), f16(c & 31)]

    def scale_color(c, vidx):
        # 与内核 _FCOL_ 一致：通道 × LUM[(vidx>>1)&1]（fp16），F2I(RNE)
        f = f16(LUM[(vidx >> 1) & 1])
        return [f16(f2i(f16(f16(ch) * f))) for ch in unpack(c)]

    for ci, (tx, ty, _color) in enumerate(CUBES):
        verts = [rotate_project(v, tx, ty, ct, st, cp, sp) for v in VTAB]
        zsum = [sum(verts[i][2] for i in f) for f in FACES]
        order = sorted(range(len(FACES)), key=lambda i: -zsum[i])  # 稳定
        # 各面 3 顶点颜色：面基色 × 顶点亮度档
        face_vcol = [[scale_color(FACECOL[fi], vi) for vi in FACES[fi]] for fi in range(12)]
        for fi in order:
            f = FACES[fi]
            pts = [verts[i] for i in f]
            cols = [face_vcol[fi][j] for j in range(3)]
            idx = sorted(range(3), key=lambda i: pts[i][1])
            A, B, C = (pts[idx[0]], pts[idx[1]], pts[idx[2]])
            cA, cB, cC = (cols[idx[0]], cols[idx[1]], cols[idx[2]])
            yA, yB, yC = A[1], B[1], C[1]
            xA, xB, xC = A[0], B[0], C[0]
            dyAB = yB - yA; dyAC = yC - yA; dyBC = yC - yB
            invAB = hrec(f16(dyAB)); invAC = hrec(f16(dyAC)); invBC = hrec(f16(dyBC))
            stepAB = f16(f16(xB - xA) * invAB)
            stepAC = f16(f16(xC - xA) * invAC)
            stepBC = f16(f16(xC - xB) * invBC)

            def lerp(c0, c1, t):
                # 与内核一致：HSUB 后 HFMA（单次舍入）
                return [fma(f16(c1[i] - c0[i]), t, c0[i]) for i in range(3)]

            for row in range(yA, yC):
                tA = f16(row - yA)
                if row < yB:
                    xfL = fma(tA, stepAB, f16(xA))
                    cL = lerp(cA, cB, fma(tA, invAB, f16(0)))
                else:
                    tB = f16(row - yB)
                    xfL = fma(tB, stepBC, f16(xB))
                    cL = lerp(cB, cC, fma(tB, invBC, f16(0)))
                xfR = fma(tA, stepAC, f16(xA))
                cR = lerp(cA, cC, fma(tA, invAC, f16(0)))
                xiL, xiR = f2i(xfL), f2i(xfR)
                if xiL > xiR:
                    xiL, xiR = xiR, xiL
                    cL, cR = cR, cL
                dc = [f16(cR[i] - cL[i]) for i in range(3)]
                invSpan = hrec(f16(xiR - xiL)) if xiR != xiL else f16(0)
                t = f16(0)
                for xi in range(xiL, xiR + 1):
                    col = [fma(dc[i], t, cL[i]) for i in range(3)]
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
    sim_fb = {a: M[a] for a in range(0x8000, 0x10000) if M[a] != 0}
    ref_fb = render_ref(frame0)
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
