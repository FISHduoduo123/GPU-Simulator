"""动态几何内核（dynamic_geo）参考模型：命令区几何 → 画家算法 + 顶点色 Gouraud。

内核走的是 solid.painter_sort/paint_faces（all_vertex_color=True：所有面用顶点色，
无 f>=8 平绿分支），故参考模型与 solid.render_ref 唯一差异是不覆盖底面颜色——
所有面 cA/cB/cC 均从顶点色 unpack。几何来自命令区数据（CPU 投影后的屏幕空间坐标）。
"""
import os
import re
import struct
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

from _verify_lib import f16, f2i, fma, hrec  # noqa: E402
import components.dynamic_geo as dg  # noqa: E402

ASSEMBLER_PY = os.path.join(ASSEMBLER, "compiler", "py", "assembler.py")
ASSEMBLER_CWD = ASSEMBLER
DEFAULT_EXE = os.path.join(REPO, "target", "x86_64-pc-windows-gnu", "release", "gpu.exe")


def _fill_gouraud(fb, verts, f):
    """顶点色 Gouraud 填充（与 solid.draw_face 同构）。"""
    pts = [verts[i] for i in f[:3]]
    idx = sorted(range(3), key=lambda i: pts[i][1])
    A, B, C = (pts[idx[0]], pts[idx[1]], pts[idx[2]])
    xA, yA = A[0], A[1]
    xB, yB = B[0], B[1]
    xC, yC = C[0], C[1]

    def unpack(c):
        return [f16((c >> 11) & 31), f16((c >> 5) & 63), f16(c & 31)]

    cA, cB, cC = unpack(A[3]), unpack(B[3]), unpack(C[3])
    dyAB = yB - yA; dyAC = yC - yA; dyBC = yC - yB
    invAB = hrec(f16(dyAB)); invAC = hrec(f16(dyAC)); invBC = hrec(f16(dyBC))
    stepAB = f16(f16(xB - xA) * invAB)
    stepAC = f16(f16(xC - xA) * invAC)
    stepBC = f16(f16(xC - xB) * invBC)
    for row in range(yA, yC):
        tA = f16(row - yA)
        tR = fma(tA, invAC, f16(0))
        cR = [fma(f16(cC[i] - cA[i]), tR, cA[i]) for i in range(3)]
        if row < yB:
            tL = fma(tA, invAB, f16(0))
            cL = [fma(f16(cB[i] - cA[i]), tL, cA[i]) for i in range(3)]
            xfL = fma(tA, stepAB, f16(xA))
        else:
            tL = fma(f16(row - yB), invBC, f16(0))
            cL = [fma(f16(cC[i] - cB[i]), tL, cB[i]) for i in range(3)]
            xfL = fma(f16(row - yB), stepBC, f16(xB))
        xiL = f2i(xfL)
        xiR = f2i(fma(tA, stepAC, f16(xA)))
        if xiL > xiR:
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


def _fill_tex(fb, verts, f, tex, tex_w=64, tex_h=64, color_key=False):
    """纹理面填充（与 solid.draw_face_tex 同构）：UV 沿边插值 + 行内插值 + 逐像素采样。

    UV 取模平铺（&63）；color_key=True 时采样值 == 0 的像素跳过写入（精灵透出后面已画内容）。
    """
    pts = [verts[i] for i in f[:3]]
    idx = sorted(range(3), key=lambda i: pts[i][1])
    A, B, C = (pts[idx[0]], pts[idx[1]], pts[idx[2]])
    xA, yA = A[0], A[1]
    xB, yB = B[0], B[1]
    xC, yC = C[0], C[1]
    uA, uB, uC = f16(A[4]), f16(B[4]), f16(C[4])
    vA, vB, vC = f16(A[5]), f16(B[5]), f16(C[5])
    invAB = hrec(f16(yB - yA)); invAC = hrec(f16(yC - yA)); invBC = hrec(f16(yC - yB))
    stepAB = f16(f16(xB - xA) * invAB)
    stepAC = f16(f16(xC - xA) * invAC)
    stepBC = f16(f16(xC - xB) * invBC)
    for row in range(yA, yC):
        tA = f16(row - yA)
        xfR = fma(tA, stepAC, f16(xA))
        if row < yB:
            xfL = fma(tA, stepAB, f16(xA))
        else:
            xfL = fma(f16(row - yB), stepBC, f16(xB))
        xiL, xiR = f2i(xfL), f2i(xfR)
        swapped = xiL > xiR
        if swapped:
            xiL, xiR = xiR, xiL
        tR = fma(tA, invAC, f16(0))
        uR = fma(f16(uC - uA), tR, uA)
        vR = fma(f16(vC - vA), tR, vA)
        if row < yB:
            tL = fma(tA, invAB, f16(0))
            uL = fma(f16(uB - uA), tL, uA)
            vL = fma(f16(vB - vA), tL, vA)
        else:
            tL = fma(f16(row - yB), invBC, f16(0))
            uL = fma(f16(uC - uB), tL, uB)
            vL = fma(f16(vC - vB), tL, vB)
        if swapped:
            uL, uR = uR, uL
            vL, vR = vR, vL
        du = f16(uR - uL); dv = f16(vR - vL)
        span = xiR - xiL
        invSpan = hrec(f16(span)) if span else f16(0)
        t = f16(0)
        for xi in range(xiL, xiR + 1):
            u = fma(du, t, uL)
            v = fma(dv, t, vL)
            ui = f2i(max(u, f16(0.0))) & (tex_w - 1)
            vi = f2i(max(v, f16(0.0))) & (tex_h - 1)
            val = tex[vi * tex_w + ui]
            if not (color_key and val == 0):
                fb[(0x8000 | (xi << 7) | (row & 0x7F)) & 0xFFFF] = val
            t = f16(t + invSpan)


def render_ref(verts, faces, textures=None):
    """命令区几何 → 参考模型帧缓冲（dict[addr]=rgb565）。

    verts: [(sx, sy, z, color, u, v), ...]（屏幕空间，与内核 VSCR 布局一致）
    faces: [(i0, i1, i2, flags, tex_id), ...]
    textures: {tex_id: [rgb565 字，64*64]}；tex_id != 0 且表存在 → 纹理分支，否则 Gouraud。
    """
    fb = {}
    zsum = [sum(verts[i][2] for i in f[:3]) for f in faces]
    order = sorted(range(len(faces)), key=lambda i: -zsum[i])  # 稳定降序
    for fi in order:
        f = faces[fi]
        tex_id = f[4] if len(f) > 4 else 0
        color_key = bool(f[3] & 4) if len(f) > 3 else False
        if tex_id and textures and tex_id in textures:
            _fill_tex(fb, verts, f, textures[tex_id], color_key=color_key)
        else:
            _fill_gouraud(fb, verts, f)
    return fb


def project_spin(frame_idx, vertices, uvs=None):
    """CPU 侧投影（对齐 solid._rot_pt 的 fp16 链）：八棱锥顶点 → 屏幕空间。

    frame_idx：帧号（每帧 θ=frame/2、φ=frame/4 步进，与 solid.project_all 一致）。
    返回 [(sx, sy, z, color), ...]，颜色取 solid.VERTICES 的 packed RGB565。
    """
    from components import solid as _solid
    n = 64
    cts = [f16(1.0 if (i % n) == 0 else None) for i in range(n)]
    sts = [f16(0.0 if i == 0 else struct.unpack(">e", struct.pack(">e", 0.0))[0]) for i in range(n)]
    # 用精确 fp16 的 cos/sin（与 lut.py 一致）
    import math
    cts = [f16(struct.unpack(">e", struct.pack(">e", math.cos(2.0 * math.pi * i / n)))[0]) for i in range(n)]
    sts = [f16(struct.unpack(">e", struct.pack(">e", math.sin(2.0 * math.pi * i / n)))[0]) for i in range(n)]
    idx1 = (frame_idx >> 1) & 63
    idx2 = (frame_idx >> 2) & 63
    ct, st = cts[idx1], sts[idx1]
    cp, sp = cts[idx2], sts[idx2]
    out = []
    for vi, (x, y, z, c) in enumerate(vertices):
        x, y, z = f16(x), f16(y), f16(z)
        xct = fma(x, ct, f16(0))
        x1 = fma(z, st, xct)
        zct = fma(z, ct, f16(0))
        xst = fma(x, st, f16(0))
        z1 = f16(zct - xst)
        x1i = f2i(x1)
        sx = 128 + x1i
        yst = fma(y, sp, f16(0))
        z2 = fma(z1, cp, yst)
        y2p = fma(y, cp, f16(0))
        z1st = fma(z1, sp, f16(0))
        y2 = f16(y2p - z1st)
        y2i = f2i(y2)
        sy = 64 - y2i
        z2i = f2i(z2)
        zz = z2i + 64
        u, v = (0.0, 0.0) if uvs is None else uvs[vi]
        out.append((sx, sy, zz, c, float(u), float(v)))
    return out


def spin_faces(tex_id=0):
    """spin 八棱锥的 14 面（FACETAB 面序 → (i0,i1,i2,flags=0,tex_id)）。"""
    from components import solid as _solid
    return [(a, b, c, 0, tex_id) for (a, b, c) in _solid._FACES]


def parse_asm_symbols(stdout):
    """解析汇编器 stdout 的标签表 → {符号名: 地址(int)}（表行形如 `| CMD_FACE | 1190|`）。"""
    out = {}
    for ln in stdout.splitlines():
        parts = ln.split("|")
        if len(parts) >= 3:
            name = parts[1].strip()
            addr = parts[2].strip()
            if name and re.fullmatch(r"[0-9A-Fa-f]{4}", addr):
                out[name] = int(addr, 16)
    return out


def build_and_assemble(name, verts, faces, out_dir, textures=None, return_symbols=False):
    """组装动态几何内核 → 汇编 → (hex_path, FRAME 地址[, 符号表])。out_dir 相对路径会按仓库根解析。

    return_symbols=True 时第三项为 {符号名: 地址}（用于 manifest 记录数据表地址金标）。
    """
    from components import dynamic_geo
    if not os.path.isabs(out_dir):
        out_dir = os.path.join(REPO, out_dir)
    os.makedirs(out_dir, exist_ok=True)
    asm_path = os.path.join(out_dir, name + ".asm")
    hex_path = os.path.join(out_dir, name + ".hex")
    dynamic_geo.build_kernel(name, verts, faces, out_asm=asm_path, textures=textures)
    r = subprocess.run([sys.executable, ASSEMBLER_PY, asm_path, hex_path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=ASSEMBLER_CWD)
    assert r.returncode == 0, r.stderr
    m = re.search(r"\|\s*FRAME\s*\|\s*([0-9A-Fa-f]{4})\s*\|", r.stdout)
    assert m, "FRAME 地址未在汇编器输出中找到"
    frame_addr = int(m.group(1), 16)
    if return_symbols:
        return hex_path, frame_addr, parse_asm_symbols(r.stdout)
    return hex_path, frame_addr


def run_rust_dump(exe, hex_path, out_path, extra=()):
    """gpu run --dump-fb → {addr: value}。"""
    r = subprocess.run(
        [exe, "run", hex_path, "--cfg-base", "0x0001", "--dump-fb", out_path, *extra],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    rust = {}
    with open(out_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            a, rest = line.split(":", 1)
            base = int(a, 16)
            for i, w in enumerate(rest.split()):
                rust[base + i] = int(w, 16)
    return rust


def find_exe(explicit=None):
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env = os.environ.get("GPU_EXE")
    if env:
        return env if os.path.isfile(env) else None
    return DEFAULT_EXE if os.path.isfile(DEFAULT_EXE) else None
