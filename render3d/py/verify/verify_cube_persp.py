"""cube_persp 内核整帧验证：透视投影 cube_persp.asm（模拟器） vs Python fp16 参考模型。

透视投影公式（与内核 _rot_persp_ 宏逐条对应）：
    X = f16(x1 + tx)、Y = f16(y2 + ty)、Z = f16(z2 + tz)   （旋转后世界坐标，fp16）
    sx = OX + f2i(f16(f16(X·d) · hrecip(Z)))、sy = OY − f2i(f16(f16(Y·d) · hrecip(Z)))
    d = 128.0（焦距），画家排序深度 = f2i(Z) + 64

内核在渲染前执行 FRAME++，实际渲染帧 = (frame0+1) & 0xFFFF（与 verify_cubes 一致）。
每次运行现场汇编 cube_persp.asm 并从标签表解析 FRAME 地址（避免 .hex 过期导致的假差异）。

usage: python verify_cube_persp.py [frame0 ...]  （frame0 = 写入 FRAME 的初值，实际帧号 = frame0+1）
"""
import os
import re
import subprocess
import sys

import numpy as np

from _verify_lib import f16, f2i, fma, hrec, run_frame, collect_sim_fb, diff_fbs

VERIFY_DIR = os.path.dirname(os.path.abspath(__file__))
PY_DIR = os.path.abspath(os.path.join(VERIFY_DIR, ".."))
RENDER3D = os.path.abspath(os.path.join(PY_DIR, ".."))
REPO = os.path.abspath(os.path.join(RENDER3D, ".."))
ASM = os.path.join(RENDER3D, "asm", "kernels", "cube_persp.asm")
ASSEMBLER_PY = os.path.join(REPO, "assembler", "compiler", "py", "assembler.py")
ASSEMBLER_CWD = os.path.join(REPO, "assembler")
WORK = os.path.join(REPO, "work", "cube_persp_verify")

# 立方体单元顶点（与 cube_persp.asm VTAB 一致）
VTAB = [(-11.0, -11.0, -11.0), ( 11.0, -11.0, -11.0),
        ( 11.0,  11.0, -11.0), (-11.0,  11.0, -11.0),
        (-11.0, -11.0,  11.0), ( 11.0, -11.0,  11.0),
        ( 11.0,  11.0,  11.0), (-11.0,  11.0,  11.0)]
# 12 个面（与 FACETAB 顺序一致）
FACES = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 3, 7), (0, 7, 4),
         (1, 2, 6), (1, 6, 5), (0, 1, 5), (0, 5, 4), (3, 2, 6), (3, 6, 7)]
# 16 个方块（行 = 纵深排，远→近与 OFFTAB 一致；行内 x 从左到右）
_XS = [-40.0, -14.0, 14.0, 40.0]
_ROWS = [(24.0, 288.0), (8.0, 224.0), (-8.0, 160.0), (-24.0, 96.0)]  # (ty, tz)
CUBES = [(f16(x), f16(ty), f16(tz)) for ty, tz in _ROWS for x in _XS]
# 12 个面的基色（FACETAB 面序：-Z×2、+Z×2、-X×2、+X×2、-Y×2、+Y×2）
FACECOL = [0x07FF, 0x07FF, 0xF800, 0xF800, 0x07E0, 0x07E0,
           0xF81F, 0xF81F, 0x001F, 0x001F, 0xFFE0, 0xFFE0]
# 顶点亮度档：下标 = (vidx>>1)&1；0 = 底点暗 0.625，1 = 顶点亮 1.0
LUM = [0.625, 1.0]
FOCAL = f16(128.0)


def cos_lut(i):
    return f16(np.cos(2.0 * np.pi * i / 64.0))


def sin_lut(i):
    return f16(np.sin(2.0 * np.pi * i / 64.0))


def rotate_project_persp(v, tx, ty, tz, ct, st, cp, sp):
    """与内核 _rot_persp_ 完全一致的 fp16 流程（透视投影）。"""
    x, y, z = f16(v[0]), f16(v[1]), f16(v[2])
    x1 = fma(z, st, fma(x, ct, f16(0)))     # x*cosθ + z*sinθ
    x1 = f16(x1 + tx)
    z1 = f16(fma(z, ct, f16(0)) - fma(x, st, f16(0)))
    ys = fma(y, sp, f16(0))                 # y*sinφ
    z2 = fma(z1, cp, ys)                    # z2 = z1*cosφ + y*sinφ
    y2 = fma(y, cp, f16(0))                 # y*cosφ
    y2 = f16(y2 - fma(z1, sp, f16(0)))      # y2 − z1*sinφ
    y2 = f16(y2 + ty)
    zc = fma(z2, f16(1.0), tz)              # Z = z2 + tz（HADD，fp16 单舍入）
    inv = hrec(zc)                          # hrecip(Z)
    px = fma(x1, FOCAL, f16(0))             # hfma(X, d, 0)
    pxc = fma(px, inv, f16(0))              # HMUL(px, inv)
    py = fma(y2, FOCAL, f16(0))             # hfma(Y, d, 0)
    pyc = fma(py, inv, f16(0))              # HMUL(py, inv)
    sx = 128 + f2i(pxc)
    sy = 64 - f2i(pyc)
    return sx, sy, f2i(zc) + 64             # 画家深度 = f2i(Z) + 64


def build():
    """现场汇编 cube_persp.asm → (hex 路径, FRAME 标签地址)。"""
    os.makedirs(WORK, exist_ok=True)
    hex_path = os.path.join(WORK, "cube_persp.hex")
    proc = subprocess.run(
        [sys.executable, ASSEMBLER_PY, ASM, hex_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=ASSEMBLER_CWD)
    assert proc.returncode == 0, proc.stderr
    m = re.search(r"\|\s*FRAME\s*\|\s*([0-9A-Fa-f]{4})\s*\|", proc.stdout)
    assert m, "FRAME 标签地址未在汇编器输出中找到"
    return hex_path, int(m.group(1), 16)


def render_ref(frame0):
    """参考模型：逐立方体串行（远→近，与内核 OFFTAB 顺序一致），每立方体 12 面画家排序，Gouraud 填充。"""
    frame = (frame0 + 1) & 0xFFFF            # 内核渲染前 FRAME++
    ct = cos_lut(frame & 63); st = sin_lut(frame & 63)
    cp = cos_lut((frame >> 1) & 63); sp = sin_lut((frame >> 1) & 63)
    fb = {}

    def unpack(c):
        return [f16((c >> 11) & 31), f16((c >> 5) & 63), f16(c & 31)]

    def scale_color(c, vidx):
        # 与内核 _FCOL_ 一致：通道 × LUM[(vidx>>1)&1]（fp16），F2I(RNE)
        f = f16(LUM[(vidx >> 1) & 1])
        return [f16(f2i(f16(f16(ch) * f))) for ch in unpack(c)]

    for ci, (tx, ty, tz) in enumerate(CUBES):
        verts = [rotate_project_persp(v, tx, ty, tz, ct, st, cp, sp) for v in VTAB]
        zsum = [sum(verts[i][2] for i in f) for f in FACES]
        order = sorted(range(len(FACES)), key=lambda i: -zsum[i])  # 稳定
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


def check(frame0, hex_path=None, frame_addr=None):
    if hex_path is None:
        hex_path, frame_addr = build()
    sim, n, err = run_frame(frame0, hex_path, frame_addr)
    if err is not None:
        print("frame0=%d: %s" % (frame0, err))
        return False
    sim_fb = collect_sim_fb(sim)
    ref_fb = render_ref(frame0)
    diff, first = diff_fbs(sim_fb, ref_fb)
    print("frame0=%d  帧号=%d  指令=%d  参考像素=%d  模拟器非零=%d  差异=%d%s" % (
        frame0, (frame0 + 1) & 0xFFFF, n, len(ref_fb), len(sim_fb), diff,
        ("  例: " + ", ".join("@%04x sim=%04x ref=%04x" % (a, s, r) for a, s, r in first)) if first else ""))
    return diff == 0


if __name__ == "__main__":
    frames = [int(a) for a in sys.argv[1:]] or [0]
    hex_path, frame_addr = build()
    ok = all(check(f, hex_path, frame_addr) for f in frames)
    print("PASS" if ok else "FAIL")
