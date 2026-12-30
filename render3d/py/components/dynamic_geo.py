"""动态几何内核变体：几何数据从命令区读取（CPU 每帧写入），而非 .DATA 静态表。

与 solid（静态 VT/FACETAB）方向相反：CPU（打包脚本/运行时）每帧把几何写入命令区
（0x1000 起），GPU 内核在每个帧从命令区装载几何 → 画家排序 → 逐面 Gouraud 填充。

命令区布局（小端半字，CPU 按此写入）：
  0x1000   CMD_HDR（16 半字）
    +0  magic    = 0x444F（"Do"）
    +1  version  = 1
    +2  n_verts  = 实际顶点数（0..MAX_VERTS）
    +3  n_faces  = 实际面数（0..MAX_FACES）
    +4..+15 reserved（0）
  0x1010   CMD_VTX（6*MAX_VERTS 半字，紧凑对齐前 6n）
    每个顶点 6 半字：sx, sy, z, color, u, v
    （CPU 侧已完成投影；color=RGB565；u,v=fp16 纹理坐标，0 = 无纹理）
  0x1010+6n  CMD_FACE（5*MAX_FACES 半字，紧凑对齐前 5m）
    每个面 5 半字：i0, i1, i2, flags, tex_id
    （tex_id = 0 → 顶点色 Gouraud；tex_id ∈ [1, N] → 采样 k.data("TEX_<tex_id>") 的 RGB565 表，64×64）

内核（本模块 load_geometry + painter_sort/paint_faces）：
  1. 读 CMD_HDR → n/m
  2. 拷贝 CMD_VTX 前 6n 半字 → VSCR（6*n，sx,sy,z,color,u,v）
  3. 转写 CMD_FACE 前 5m 半字 → FACETAB[3f+j] = 6*FACE[5f+j]（j=0..2 索引）+ FACE_TEX[f] = FACE[5f+4]
  4. painter_sort(k, face_count=m) → SCR[0..m-1]=SZ，SCR[16..15+m]=SRC
  5. paint_faces(k, cull=False, face_count=m, all_vertex_color=True, textures=...)   # tex_id != 0 走纹理分支

内核不旋转、不透视、不读帧号做几何（投影全在 CPU 侧完成）；FRAME 仍自增（保留管线结构）。
"""
from pygen.errors import BuildError
from pygen.ir import U16, VReg

from . import fb, solid
from .frame import frame_tick as _frame_tick

CMD_BASE = 0x1000
MAGIC = 0x444F            # "Do"
VERSION = 2
MAX_VERTS = 64
MAX_FACES = 40             # SCR 布局约束：SRC[16..15+40) < SCR[60]（面循环 k 占 SCR[60]）
CMD_HDR_OFF = CMD_BASE
CMD_VTX_OFF = CMD_BASE + 16

CMD_HDR_WORDS = 16
VTX_WORDS = 6 * MAX_VERTS      # 384
FACE_WORDS = 5 * MAX_FACES     # 200

# 动态几何的 .DATA 布局（单 kernel，启动列表 6 半字 @0x0001，保留区 1 字）：
#   0x0007 → .space(0xFF9) 垫片 → 0x1000 CMD_HDR → 0x1010 CMD_VTX → 0x1010+6n CMD_FACE
#   → VSCR(6*MAX_VERTS) → FACETAB(3*MAX_FACES) → FACE_TEX(MAX_FACES) → SCR → FRAME
_DATA_START = 1 + 6
_PAD = CMD_BASE - _DATA_START          # 0xFF9 = 4089
assert _DATA_START == 0x0007 and _PAD > 0


def emit_tables(k, verts, faces):
    """向 .DATA 声明命令区（垫片 + CMD_HDR + CMD_VTX + CMD_FACE 含真实几何）+ VSCR/FACETAB/SCR/FRAME。

    verts / faces：当前帧的实际几何（CPU 投影后的屏幕空间坐标 + 面索引），烤进 .DATA，
    使 gpu run 单镜像即出真实画面。运行时 CPU 改写命令区（write_cmd_region）可逐帧换几何。
    """
    n_verts = len(verts)
    n_faces = len(faces)
    if n_verts > MAX_VERTS or n_faces > MAX_FACES:
        raise BuildError("几何超出容量：verts %d (max %d), faces %d (max %d)" % (
            n_verts, MAX_VERTS, n_faces, MAX_FACES))
    hdr, vtx, face = pack_cmd_payload(verts, faces)

    # 紧凑布局：CMD_VTX 恰好 6n 半字，CMD_FACE 紧随其后（= CMD_VTX + 6n，与内核定位一致）
    k.space("CMD_PAD", _PAD)
    k.data("CMD_HDR", hdr)
    k.data("CMD_VTX", vtx)
    k.data("CMD_FACE", face)
    k.space("VSCR", 6 * MAX_VERTS)
    k.space("FACETAB", 3 * MAX_FACES)
    k.space("FACE_TEX", MAX_FACES)
    k.space("SCR", 512)
    k.space("FRAME", 1)


def load_geometry(k):
    """几何装载阶段（IR）：读 CMD_HDR → n/m → 拷贝顶点 → 转写面表。返回 (n, m) vreg。

    副作用：VSCR 写满 4n 顶点（sx,sy,z,color），FACETAB 写满 3m 面索引（4*索引）。
    面表位置 = CMD_VTX + 4*n（紧接顶点表后，符合 spec 紧凑布局）。
    """
    hdr_base = k.address("CMD_HDR")
    vtx_base = k.address("CMD_VTX")
    hdr_base_v = k.mov(hdr_base)
    vtx_base_v = k.mov(vtx_base)

    n = k.ldr(hdr_base_v, 2)         # n_verts
    m = k.ldr(hdr_base_v, 3)         # n_faces

    # 拷贝顶点：i in 0..n-1，VSCR[6i+j] = CMD_VTX[6i+j]，j = 0..5（sx,sy,z,color,u,v）
    i = k.new_reg(U16, "gi")
    k.set(i, 0)
    with k.while_(i != n):
        off = i * k.const(6)
        for j in range(6):
            val = k.ldr(vtx_base_v, off + j)
            k.str(val, k.address("VSCR"), off + j)
        i += k.const(1)

    # 面表位置 = CMD_VTX + 6*n；FACETAB[3f+j] = 6 * FACE[5f+j]，j = 0..2；FACE_TEX[f] = FACE[5f+4]
    face_base = vtx_base_v + n * k.const(6)
    j = k.new_reg(U16, "fj")
    k.set(j, 0)
    with k.while_(j != m):
        for t in range(3):
            fv = k.ldr(face_base, (j * k.const(5)) + t)
            k.str(fv * k.const(6), k.address("FACETAB"), (j * k.const(3)) + t)
        tid = k.ldr(face_base, (j * k.const(5)) + 4)
        k.str(tid, k.address("FACE_TEX"), j)
        j += k.const(1)

    return n, m


def frame(k, tid, *, clear=True, rearm=True, tick=True, refresh=True,
           n_tex=0):
    """动态几何一帧组装：clear → rearm → tick → load_geometry → sort → raster → refresh。

    不做 project 阶段（投影由 CPU 侧完成，几何是 CPU 投影好的屏幕空间坐标）；
    排序/填充按命令区实际面数 m 动态执行。k.done() 仍由调用方负责。
    """
    if not isinstance(tid, VReg) or tid._k is not k or tid.vtype != U16:
        raise BuildError("动态几何：tid 必须是本 Kernel 的 U16 VReg（k.tid()）")

    if clear:
        fb.clear(k, tid)
    if rearm:
        fb.rearm(k)

    # 帧号：保留 FRAME++ 结构（内核不读帧号做几何）
    if tick:
        _frame_tick(k, tid)

    _n, m = load_geometry(k)
    solid.painter_sort(k, face_count=m)
    if n_tex > 0:
        # 有纹理表：tex_id == 0 走顶点色 Gouraud，否则走纹理采样（TEX_1..TEX_n_tex）
        solid.paint_faces(k, cull=False, face_count=m, all_vertex_color=True,
                          tex_table="FACE_TEX", n_tex=n_tex)
    else:
        # 无纹理表：只发射 Gouraud 路径（不引用 TEX_* 符号）
        solid.paint_faces(k, cull=False, face_count=m, all_vertex_color=True)

    if refresh:
        fb.refresh(k)


# ------------------------------------------------------------------ CPU 写侧

def _fp16_bits(x):
    """float → fp16 半字 bit 模式（RNE）。"""
    import struct
    return struct.unpack(">H", struct.pack(">e", float(x)))[0]


def pack_cmd_payload(verts, faces):
    """把 Python 几何打包成命令区字（不写内存，由 write_cmd_region 使用）。

    verts: [(sx, sy, z, color, u, v), ...]  sx/sy/z/color = int（屏幕空间，已投影）；
           u/v = float（fp16 纹理坐标）
    faces: [(i0, i1, i2, flags, tex_id), ...]  int（顶点索引 ∈ [0,n)；flags bit0 = 双面）
           tex_id = int（0 = 无纹理；>=1 = 采样 TEX_<tex_id>）
    返回 (hdr[16], vtx[6*n], face[5*m])，未填字段为 0。
    """
    n = len(verts)
    m = len(faces)
    if n > MAX_VERTS or m > MAX_FACES:
        raise BuildError("几何超出容量：verts %d (max %d), faces %d (max %d)" % (
            n, MAX_VERTS, m, MAX_FACES))
    hdr = [MAGIC, VERSION, n, m] + [0] * (CMD_HDR_WORDS - 4)
    vtx = []
    for (x, y, z, c, u, v) in verts:
        vtx.extend([x & 0xFFFF, y & 0xFFFF, z & 0xFFFF, c & 0xFFFF,
                    _fp16_bits(u), _fp16_bits(v)])
    face = []
    for (i0, i1, i2, flags, tex_id) in faces:
        for v in (i0, i1, i2):
            if not (0 <= v < n):
                raise BuildError("面引用顶点越界：v=%d (n=%d)" % (v, n))
        face.extend([i0, i1, i2, flags & 0xFFFF, tex_id & 0xFFFF])
    return hdr, vtx, face


def write_cmd_region(mem, verts, faces):
    """CPU 写命令区（mem 逐半字可写，如 sim3d.M 或列表）。返回 (n, m)。

    顶点表写 CMD_VTX_OFF 起；面表写 CMD_VTX_OFF + 4n（紧凑布局）。
    """
    hdr, vtx, face = pack_cmd_payload(verts, faces)
    n, m = len(verts), len(faces)
    for i, w in enumerate(hdr):
        mem[CMD_HDR_OFF + i] = w
    for i, w in enumerate(vtx):
        mem[CMD_VTX_OFF + i] = w
    face_off = CMD_VTX_OFF + 6 * n
    for i, w in enumerate(face):
        mem[face_off + i] = w
    return n, m


def build_kernel(name, verts, faces, out_asm=None, textures=None):
    """组装动态几何内核（烤入 verts/faces 几何。textures: [("TEX_1", [rgb565 words]), ...]）→ 可选写 .asm。

    纹理表追加在命令区/VSCR/SCR/FRAME 之后，保证 CMD_PAD 垫片不受影响；TEX_1..TEX_N 连续声明。
    汇编成 .hex 由调用方（verify/package/test）用汇编器完成。
    """
    from pygen import Kernel

    k = Kernel(name, grid=(4, 4), warp=(2, 2), next_kernel=name)  # 自链动画
    emit_tables(k, verts, faces)
    n_tex = len(textures) if textures else 0
    for tname, words in (textures or []):
        k.data(tname, words)
    tid = k.tid()
    fb.clear(k, tid)
    _frame_tick(k, tid)
    frame(k, tid, n_tex=n_tex)
    fb.refresh(k)
    k.done()

    text = k.emit()
    if out_asm is not None:
        with open(out_asm, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    return text, name
