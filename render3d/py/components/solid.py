"""实体渲染部件：八棱锥双轴旋转 + 画家算法 Gouraud 填充（对齐 render3d/kernels/spin.asm）。

数据布局（全部落在 `.DATA`，与手写 spin.asm 同构）：

- ``VT``   ：9 顶点 × 4 半字（x, y, z 为 fp16；color 为 RGB565 原样）。顶点 i 在偏移 4i。
- ``FACETAB``：14 面 × 3 半字，存顶点在 VT 内的偏移（4·vi），前 8 面侧面、后 6 面底面。
- ``VSCR`` ：投影后每顶点 4 半字（sx, sy, z(+64 偏置), color）。
- ``SCR``  ：512 半字工作区，布局与手写一致：
  112..151 每面 z 之和 SZ（SZ_BASE=112，避开 SRC）；16..55 面序 SRC（动态面数最大 40）；
  60 面循环计数 k；
  64 XFAB / 65 XBCBASE / 66 XFAC / 67 STEPAB / 68 STEPBC / 69 STEPAC；
  70 INVDYAB / 71 INVDYAC / 72 INVDYBC；73 addrEnd；76..78 cR 暂存；
  80..88 CCOL（排序后 A.R..C.B，fp16）；90 yA；91 yC；92 换边标志；93 底面标志。

``COSTAB`` / ``SINTAB``（64 项 fp16）由 :mod:`render3d.components.lut` 生成。
"""

from pygen.errors import BuildError
from pygen.ir import F16, U16, VReg

# 顶点（fp16，y 向上）：底面正八边形 y=-40、R=44，v8=(0,48,0)；颜色环 红/黄/绿/青/蓝/品红/灰/橙 + 白
_OCT = 31.1094  # ≈ 44·cos45°
VERTICES = [
    (44.0, -40.0, 0.0, 0xF800),
    (_OCT, -40.0, _OCT, 0xFFE0),
    (0.0, -40.0, 44.0, 0x07E0),
    (-_OCT, -40.0, _OCT, 0x07FF),
    (-44.0, -40.0, 0.0, 0x001F),
    (-_OCT, -40.0, -_OCT, 0xF81F),
    (0.0, -40.0, -44.0, 0x7BEF),
    (_OCT, -40.0, -_OCT, 0xFD20),
    (0.0, 48.0, 0.0, 0xFFFF),
]

# 14 面：前 8 侧面（Gouraud 顶点色），后 6 底面（平绿）。存顶点在 VT 内的偏移 4·vi。
_FACES = [
    (0, 1, 8), (1, 2, 8), (2, 3, 8), (3, 4, 8),
    (4, 5, 8), (5, 6, 8), (6, 7, 8), (7, 0, 8),
    (0, 2, 1), (0, 3, 2), (0, 4, 3), (0, 5, 4), (0, 6, 5), (0, 7, 6),
]

OX, OY = 128, 64
N_FACES = 14
ZERO_F = 0.0
TEX_W = 64
TEX_H = 64
TEX_PIXELS = TEX_W * TEX_H


def _limit(k, face_count):
    """面数上限（vreg 或 int）；None = 默认 N_FACES。"""
    if face_count is None:
        return k.const(N_FACES)
    if isinstance(face_count, VReg):
        return face_count
    return k.const(face_count)


# ---------------------------------------------------------------------- 表/SCR 助手
def _tab(k, name):
    """全局表基址（LDI d <symbol>），每次现取（短生命周期，不占活跃寄存器）。"""
    return k.address(name)


def _ld(k, table, off):
    """LDR：从全局表 table 读半字（off 为 int 或 U16 vreg）。"""
    return k.ldr(_tab(k, table), off)


def _st(k, value, table, off):
    """STR：把 value 写入全局表 table 的 off 处。"""
    k.str(value, _tab(k, table), off)


def _scr_ld(k, off):
    return _ld(k, "SCR", off)


def _scr_ld_f16(k, off):
    """读 SCR 中存放 fp16 位模式的半字（位重解释为 F16）。"""
    return k.as_f16(_scr_ld(k, off))


def _scr_st(k, value, off):
    _st(k, value, "SCR", off)


def emit_tables(k):
    """声明 VT / FACETAB / VSCR / SCR / FRAME 数据表（幂等：已存在则跳过）。"""
    existing = {d.name for d in k.data_items}
    if "VT" not in existing:
        flat = []
        for (x, y, z, c) in VERTICES:
            flat.extend([x, y, z, c])
        k.data("VT", flat)
    if "FACETAB" not in existing:
        k.data("FACETAB", [4 * vi for (a, b, c) in _FACES for vi in (a, b, c)])
    if "VSCR" not in existing:
        k.space("VSCR", 36)
    if "SCR" not in existing:
        k.space("SCR", 512)
    if "FRAME" not in existing:
        k.space("FRAME", 1)


# ---------------------------------------------------------------------- 投影
def _rot_pt(k, vi, cosT, sinT, cosP, sinP, ox, oy):
    """双轴旋转 + 正交投影顶点 vi → VSCR[4vi..4vi+3]（对齐手写 ``_rot_pt_`` 宏）。

    cosT/sinT：Y 轴 cosθ/sinθ；cosP/sinP：X 轴 cosφ/sinφ（均 fp16 vreg）；
    ox/oy：屏幕中心（U16 vreg 或 int）。
    """
    base = 4 * vi
    x = k.as_f16(_ld(k, "VT", base))
    z = k.as_f16(_ld(k, "VT", base + 2))
    xct = k.hfma(x, cosT, k.fconst(ZERO_F))          # x·cosθ
    x1 = k.hfma(z, sinT, xct)                         # x1 = x·cosθ + z·sinθ
    zct = k.hfma(z, cosT, k.fconst(ZERO_F))           # z·cosθ
    xst = k.hfma(x, sinT, k.fconst(ZERO_F))           # x·sinθ
    z1 = zct - xst                                    # z1 = z·cosθ − x·sinθ
    x1i = k.f2i(x1)
    sx = ox + x1i                                     # sx = OX + x1i
    y = k.as_f16(_ld(k, "VT", base + 1))
    yst = k.hfma(y, sinP, k.fconst(ZERO_F))           # y·sinφ
    z2 = k.hfma(z1, cosP, yst)                        # z2 = y·sinφ + z1·cosφ
    y2p = k.hfma(y, cosP, k.fconst(ZERO_F))           # y·cosφ
    z1st = k.hfma(z1, sinP, k.fconst(ZERO_F))         # z1·sinφ
    y2 = y2p - z1st                                   # y2 = y·cosφ − z1·sinφ
    y2i = k.f2i(y2)
    sy = oy - y2i                                     # sy = OY − y2i
    z2i = k.f2i(z2)
    z = z2i + k.const(64)                             # z = z2i + 64（无符号偏置）
    _st(k, sx, "VSCR", base)
    _st(k, sy, "VSCR", base + 1)
    _st(k, z, "VSCR", base + 2)
    _st(k, _ld(k, "VT", base + 3), "VSCR", base + 3)  # color 原样复制


def project_all(k, frame):
    """读取 frame → 查 COSTAB/SINTAB → 对 9 个顶点做双轴旋转投影（各 warp 冗余）。"""
    idx1 = (frame >> 1) & k.const(63)                 # Y 轴，每 2 帧一步
    idx2 = (frame >> 2) & k.const(63)                 # X 轴，每 4 帧一步
    cosT = k.as_f16(_ld(k, "COSTAB", idx1))
    sinT = k.as_f16(_ld(k, "SINTAB", idx1))
    cosP = k.as_f16(_ld(k, "COSTAB", idx2))
    sinP = k.as_f16(_ld(k, "SINTAB", idx2))
    ox = k.const(OX)
    oy = k.const(OY)
    for vi in range(9):
        _rot_pt(k, vi, cosT, sinT, cosP, sinP, ox, oy)


# ---------------------------------------------------------------------- 画家排序
def _face_zsum(k, i):
    """第 i 面三顶点 z 之和（VSCR[(f−VT) + 2]，f 为 FACETAB 偏移）。"""
    p = _ld(k, "FACETAB", 3 * i)          # f0（VT 偏移）
    p1 = _ld(k, "FACETAB", 3 * i + 1)
    p2 = _ld(k, "FACETAB", 3 * i + 2)
    vscr = _tab(k, "VSCR")
    z0 = k.ldr(vscr, p + 2)
    z1 = k.ldr(vscr, p1 + 2)
    z2 = k.ldr(vscr, p2 + 2)
    return z0 + z1 + z2


# SZ（每面 z 和）在 SCR 中的基址：避开 SRC[16..15+n]（n 最大 40 ⇒ 16..55）与其它工作区
# （0..13 / 60..105）。40 面时 SZ 占 112..151，互不重叠。
SZ_BASE = 112


def painter_sort(k, face_count=None):
    """按 z 之和降序插入排序，结果写入 SCR[16..15+n]（SRC），z 和写 SCR[SZ_BASE..SZ_BASE+n-1]。

    ``face_count``：面数上限（vreg 或 int，缺省 = N_FACES）。SCR 布局限制：SRC 区必须落在
    SA 前 60 半字（面循环 k 占 SCR[60]），故面数上限受限（见 dynamic_geo.MAX_FACES）。
    SZ 单独放 SCR[SZ_BASE..] 避免与 SRC 重叠（40 面时 112..151）。
    """
    limit = _limit(k, face_count)
    # 1) 每面 z 和 + 初始化 SRC[i]=i
    i = k.new_reg(U16, "i")
    k.set(i, 0)
    with k.while_(i != limit):
        _scr_st(k, k.const(0), SZ_BASE + i)       # SZ[i] = 0
        _scr_st(k, i, 16 + i)                     # SRC[i] = i（off = 16 + i，vreg）
        s = _face_zsum(k, i)
        _scr_st(k, s, SZ_BASE + i)                # SZ[i] = sum
        i += k.const(1)
    # 2) 插入排序（降序）
    i = k.new_reg(U16, "i")
    k.set(i, 1)
    with k.while_(i != limit):
        keyV = _scr_ld(k, SZ_BASE + i)
        keyI = _scr_ld(k, 16 + i)
        j = k.new_reg(U16, "j")
        k.set(j, i)
        with k.while_(j != k.const(0)):
            with k.if_(_scr_ld(k, SZ_BASE + j - k.const(1)) < keyV):
                _scr_st(k, _scr_ld(k, SZ_BASE + j - k.const(1)), SZ_BASE + j)        # SZ[j] = SZ[j-1]
                _scr_st(k, _scr_ld(k, 16 + j - k.const(1)), 16 + j)  # SRC[j] = SRC[j-1]
                j -= k.const(1)
            with k.else_():
                k.brk()
        _scr_st(k, keyV, SZ_BASE + j)
        _scr_st(k, keyI, 16 + j)
        i += k.const(1)


# ---------------------------------------------------------------------- 背面剔除
def _face_signed_area(k, f):
    """第 f 面三顶点（FACETAB 顺序）屏幕有符号面积 2A = (x1−x0)(y2−y0) − (x2−x0)(y1−y0)。

    屏幕坐标：x 向右、y 向下。正/负号对应绕序，用于背面剔除。顶点屏幕坐标取自
    投影结果 VSCR（FACETAB 存的即是 4·vi 的 VSCR 偏移）。
    """
    p = _ld(k, "FACETAB", 3 * f)
    p1 = _ld(k, "FACETAB", 3 * f + 1)
    p2 = _ld(k, "FACETAB", 3 * f + 2)
    vscr = _tab(k, "VSCR")
    x0 = k.ldr(vscr, p)
    y0 = k.ldr(vscr, p + 1)
    x1 = k.ldr(vscr, p1)
    y1 = k.ldr(vscr, p1 + 1)
    x2 = k.ldr(vscr, p2)
    y2 = k.ldr(vscr, p2 + 1)
    return (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)


# ---------------------------------------------------------------------- 每面绘制
def _unpack_color(k, packed):
    """RGB565 半字 → (R, G, B) 三个 fp16 vreg（对齐手写解包：>>11&31、>>5&63、&31 → I2F）。"""
    r = k.i2f((packed >> k.const(11)) & k.const(31))
    g = k.i2f((packed >> k.const(5)) & k.const(63))
    b = k.i2f(packed & k.const(31))
    return r, g, b


def draw_face(k, f, base):
    """绘制一个面（画家顺序中第 f 面），对齐手写 ``FACE_BODY``。

    f / base：U16 vreg（面序号、是否底面 0/1）。顶点色 c0/c1/c2 从 VSCR[4f+3] 取。
    """
    # ---- 三个顶点索引 → 顶点数据（x, y, color） ----
    f0 = _ld(k, "FACETAB", 3 * f)
    f1 = _ld(k, "FACETAB", 3 * f + 1)
    f2 = _ld(k, "FACETAB", 3 * f + 2)
    x0 = _ld(k, "VSCR", f0)
    y0 = _ld(k, "VSCR", f0 + 1)
    c0 = _ld(k, "VSCR", f0 + 3)
    x1 = _ld(k, "VSCR", f1)
    y1 = _ld(k, "VSCR", f1 + 1)
    c1 = _ld(k, "VSCR", f1 + 3)
    x2 = _ld(k, "VSCR", f2)
    y2 = _ld(k, "VSCR", f2 + 1)
    c2 = _ld(k, "VSCR", f2 + 3)

    # ---- 顶点按 y 升序（x、y、color 一起交换） ----
    tmp = k.new_reg(U16, "swap")

    def cswap(xa, ya, ca, xb, yb, cb):
        with k.if_(ya > yb):
            k.set(tmp, xa)
            k.set(xa, xb)
            k.set(xb, tmp)
            k.set(tmp, ya)
            k.set(ya, yb)
            k.set(yb, tmp)
            k.set(tmp, ca)
            k.set(ca, cb)
            k.set(cb, tmp)

    cswap(x0, y0, c0, x1, y1, c1)
    cswap(x1, y1, c1, x2, y2, c2)
    cswap(x0, y0, c0, x1, y1, c1)

    # 排序后：A=(x0,y0,c0) B=(x1,y1,c1) C=(x2,y2,c2)
    yA = y0
    yB = y1
    yC = y2
    _scr_st(k, yA, 90)
    _scr_st(k, yC, 91)

    # ---- 颜色：底面平绿，否则解包顶点色 → CCOL[80..88]（fp16） ----
    with k.if_(base != k.const(0)):
        # 平绿：R=0, G=63, B=0（fp16）
        zero = k.const(0)
        g63 = k.i2f(k.const(63))
        for off, val in ((80, zero), (83, zero), (86, zero),
                         (81, g63), (84, g63), (87, g63),
                         (82, zero), (85, zero), (88, zero)):
            _scr_st(k, val, off)
    with k.else_():
        aR, aG, aB = _unpack_color(k, c0)
        _scr_st(k, aR, 80)
        _scr_st(k, aG, 81)
        _scr_st(k, aB, 82)
        bR, bG, bB = _unpack_color(k, c1)
        _scr_st(k, bR, 83)
        _scr_st(k, bG, 84)
        _scr_st(k, bB, 85)
        cR, cG, cB = _unpack_color(k, c2)
        _scr_st(k, cR, 86)
        _scr_st(k, cG, 87)
        _scr_st(k, cB, 88)

    # ---- 边参数（xf seed / invDy / step），存 SCR 供 ROW 使用 ----
    yA = _scr_ld(k, 90)
    yC = _scr_ld(k, 91)
    dyAB = yB - yA
    invAB = k.hrecip(k.i2f(dyAB))
    _scr_st(k, invAB, 70)
    dxAB = x1 - x0
    stepAB = k.hfma(k.i2f(dxAB), invAB, k.fconst(ZERO_F))
    _scr_st(k, stepAB, 67)
    _scr_st(k, k.i2f(x0), 64)               # XFAB = I2F(xA)

    dyAC = yC - yA
    invAC = k.hrecip(k.i2f(dyAC))
    _scr_st(k, invAC, 71)
    dxAC = x2 - x0
    stepAC = k.hfma(k.i2f(dxAC), invAC, k.fconst(ZERO_F))
    _scr_st(k, stepAC, 69)
    _scr_st(k, k.i2f(x0), 66)               # XFAC = I2F(xA)

    dyBC = yC - yB
    invBC = k.hrecip(k.i2f(dyBC))
    _scr_st(k, invBC, 72)
    dxBC = x2 - x1
    stepBC = k.hfma(k.i2f(dxBC), invBC, k.fconst(ZERO_F))
    _scr_st(k, stepBC, 68)
    _scr_st(k, k.i2f(x1), 65)               # XBCBASE = I2F(xB)

    # ---- 行循环 ----
    row = k.mov(yA)
    with k.while_(row != yC):
        # ---- 左右端点 x（fp16，行内直接由公式算，不跨行累计） ----
        tA = k.i2f(row - _scr_ld(k, 90))
        xfR = k.hfma(tA, _scr_ld_f16(k, 69), _scr_ld_f16(k, 66))
        # xfL 必须是共享可变 vreg：两个分支用 k.set 写入同一 vreg，
        # 否则 if/else 后只能引用到 else 分支的临时 vreg（then 分支值被丢弃，
        # 且该临时 vreg 会反向泄漏过整个循环抬高寄存器压力）。
        xfL = k.new_reg(F16, "xfL")
        with k.if_(row < yB):
            k.set(xfL, k.hfma(tA, _scr_ld_f16(k, 67), _scr_ld_f16(k, 64)))
        with k.else_():
            tB = k.i2f(row - yB)
            k.set(xfL, k.hfma(tB, _scr_ld_f16(k, 68), _scr_ld_f16(k, 65)))
        xiL = k.f2i(xfL)
        xiR = k.f2i(xfR)
        _scr_st(k, k.const(0), 92)          # 默认不换边
        with k.if_(xiL > xiR):
            t2 = k.new_reg(U16, "swap2")
            k.set(t2, xiL)
            k.set(xiL, xiR)
            k.set(xiR, t2)
            _scr_st(k, k.const(1), 92)

        span = xiR - xiL
        # invSpan 必须共享可变 vreg：两个分支用 k.set 写入同一 vreg。
        invSpan = k.new_reg(F16, "invSpan")
        with k.if_(span == k.const(0)):
            k.set(invSpan, k.fconst(ZERO_F))
        with k.else_():
            k.set(invSpan, k.hrecip(k.i2f(span)))

        addrL = ((xiL << k.const(7)) | k.const(0x8000)) | row
        addrR = ((xiR << k.const(7)) | k.const(0x8000)) | row
        _scr_st(k, addrR, 73)

        # ---- 右端色 cR = cA + (cC−cA)·tR；tR = (row−yA)·invDyAC（逐通道，压活跃集） ----
        tR = k.i2f(row - _scr_ld(k, 90)) * _scr_ld_f16(k, 71)
        cAR = _scr_ld_f16(k, 80)
        cCR = _scr_ld_f16(k, 86)
        _scr_st(k, k.hfma(cCR - cAR, tR, cAR), 76)
        cAG = _scr_ld_f16(k, 81)
        cCG = _scr_ld_f16(k, 87)
        _scr_st(k, k.hfma(cCG - cAG, tR, cAG), 77)
        cAB = _scr_ld_f16(k, 82)
        cCB = _scr_ld_f16(k, 88)
        _scr_st(k, k.hfma(cCB - cAB, tR, cAB), 78)

        # ---- 左端色 cL：row<yB ? AB(cA..cB) : BC(cB..cC)（逐通道） ----
        cLR = k.new_reg(F16, "clr")
        cLG = k.new_reg(F16, "clg")
        cLB = k.new_reg(F16, "clb")
        with k.if_(row < yB):
            tL = k.i2f(row - _scr_ld(k, 90)) * _scr_ld_f16(k, 70)
            cA_R = _scr_ld_f16(k, 80)
            cB_R = _scr_ld_f16(k, 83)
            k.set(cLR, k.hfma(cB_R - cA_R, tL, cA_R))
            cA_G = _scr_ld_f16(k, 81)
            cB_G = _scr_ld_f16(k, 84)
            k.set(cLG, k.hfma(cB_G - cA_G, tL, cA_G))
            cA_B = _scr_ld_f16(k, 82)
            cB_B = _scr_ld_f16(k, 85)
            k.set(cLB, k.hfma(cB_B - cA_B, tL, cA_B))
        with k.else_():
            tL = k.i2f(row - yB) * _scr_ld_f16(k, 72)
            cB_R = _scr_ld_f16(k, 83)
            cC_R = _scr_ld_f16(k, 86)
            k.set(cLR, k.hfma(cC_R - cB_R, tL, cB_R))
            cB_G = _scr_ld_f16(k, 84)
            cC_G = _scr_ld_f16(k, 87)
            k.set(cLG, k.hfma(cC_G - cB_G, tL, cB_G))
            cB_B = _scr_ld_f16(k, 85)
            cC_B = _scr_ld_f16(k, 88)
            k.set(cLB, k.hfma(cC_B - cB_B, tL, cB_B))

        # ---- 若本行换边：交换 cL 与 cR（SCR[76..78] 与 SCR[94..96] 交换） ----
        with k.if_(_scr_ld(k, 92) != k.const(0)):
            _scr_st(k, cLR, 94)
            _scr_st(k, cLG, 95)
            _scr_st(k, cLB, 96)
            k.set(cLR, _scr_ld_f16(k, 76))
            k.set(cLG, _scr_ld_f16(k, 77))
            k.set(cLB, _scr_ld_f16(k, 78))
            tmpH = k.new_reg(U16, "tmpH")
            k.set(tmpH, _scr_ld(k, 94))
            _scr_st(k, tmpH, 76)
            k.set(tmpH, _scr_ld(k, 95))
            _scr_st(k, tmpH, 77)
            k.set(tmpH, _scr_ld(k, 96))
            _scr_st(k, tmpH, 78)

        # ---- dc = cR − cL；恢复 addrEnd ----
        dcR = _scr_ld_f16(k, 76) - cLR
        dcG = _scr_ld_f16(k, 77) - cLG
        dcB = _scr_ld_f16(k, 78) - cLB
        addrEnd = _scr_ld(k, 73)

        # ---- 行内像素循环：c = cL + dc·t，t 每像素 += invSpan（addrEnd < addrL 即结束） ----
        t = k.fconst(ZERO_F)
        px = k._fresh_label("px")
        pxd = k._fresh_label("pxd")
        k.label(px)
        k.braf(pxd, addrEnd < addrL)
        rr = k.f2i(k.hfma(dcR, t, cLR)) << k.const(11)
        gg = k.f2i(k.hfma(dcG, t, cLG)) << k.const(5)
        bb = k.f2i(k.hfma(dcB, t, cLB))
        packed = rr | gg | bb
        k.str(packed, addrL, k.const(0))
        addrL += k.const(128)
        t += invSpan
        k.bra(px)
        k.label(pxd)

        row += k.const(1)


# ---------------------------------------------------------------------- 完整画家循环

def draw_face_tex(k, f, tex_id, n_tex=1, color_key=False):
    """纹理面填充：UV 沿边插值 + 行内插值，逐像素采样 TEX_<tex_id>（RGB565，64×64）。

    VSCR 6 半字/顶点（sx, sy, z, color, u, v）；FACETAB 存 6*vi 的 VSCR 偏移。
    tex_id：U16 vreg，1..n_tex 选择纹理表；TEX_1..TEX_<n_tex> 连续声明（每个 4096 半字）。
    UV **取模平铺**（全局）：u/v 允许 >63，逐像素 ``& 63`` 回绕——u/v ∈ [0,63] 时与旧钳位
    逐半字等价（负值仍钳 0），墙面/flat 按世界坐标传 u/v 即自动平铺。
    color_key（**编译期**变体）：True 时采样值 == 0x0000 的像素跳过写入（精灵透出
    后面已画内容）；由 paint_faces 按面 flags bit2 分流，墙纹理（flags=0）走无跳色路径，
    热循环零额外开销。
    """
    f0 = _ld(k, "FACETAB", 3 * f)
    f1 = _ld(k, "FACETAB", 3 * f + 1)
    f2 = _ld(k, "FACETAB", 3 * f + 2)

    x0 = _ld(k, "VSCR", f0)
    y0 = _ld(k, "VSCR", f0 + 1)
    ub0 = _ld(k, "VSCR", f0 + 4)
    vb0 = _ld(k, "VSCR", f0 + 5)
    x1 = _ld(k, "VSCR", f1)
    y1 = _ld(k, "VSCR", f1 + 1)
    ub1 = _ld(k, "VSCR", f1 + 4)
    vb1 = _ld(k, "VSCR", f1 + 5)
    x2 = _ld(k, "VSCR", f2)
    y2 = _ld(k, "VSCR", f2 + 1)
    ub2 = _ld(k, "VSCR", f2 + 4)
    vb2 = _ld(k, "VSCR", f2 + 5)

    # ---- 顶点按 y 升序（x, y, u, v 一起交换；u/v 存 fp16 位模式 U16）----
    tmp = k.new_reg(U16, "swapT")

    def cswap(xa, ya, ua, va, xb, yb, ub, vb):
        with k.if_(ya > yb):
            k.set(tmp, xa); k.set(xa, xb); k.set(xb, tmp)
            k.set(tmp, ya); k.set(ya, yb); k.set(yb, tmp)
            k.set(tmp, ua); k.set(ua, ub); k.set(ub, tmp)
            k.set(tmp, va); k.set(va, vb); k.set(vb, tmp)

    cswap(x0, y0, ub0, vb0, x1, y1, ub1, vb1)
    cswap(x1, y1, ub1, vb1, x2, y2, ub2, vb2)
    cswap(x0, y0, ub0, vb0, x1, y1, ub1, vb1)

    yA = y0
    yB = y1
    yC = y2
    _scr_st(k, yA, 90)
    _scr_st(k, yC, 91)
    _scr_st(k, ub0, 100)
    _scr_st(k, vb0, 101)
    _scr_st(k, ub1, 102)
    _scr_st(k, vb1, 103)
    _scr_st(k, ub2, 104)
    _scr_st(k, vb2, 105)

    # ---- 边参数（与 Gouraud 路径同构：invDy / step / xf seed）----
    dyAB = yB - yA
    invAB = k.hrecip(k.i2f(dyAB))
    _scr_st(k, invAB, 70)
    stepAB = k.hfma(k.i2f(x1 - x0), invAB, k.fconst(ZERO_F))
    _scr_st(k, stepAB, 67)
    _scr_st(k, k.i2f(x0), 64)

    dyAC = yC - yA
    invAC = k.hrecip(k.i2f(dyAC))
    _scr_st(k, invAC, 71)
    stepAC = k.hfma(k.i2f(x2 - x0), invAC, k.fconst(ZERO_F))
    _scr_st(k, stepAC, 69)
    _scr_st(k, k.i2f(x0), 66)

    dyBC = yC - yB
    invBC = k.hrecip(k.i2f(dyBC))
    _scr_st(k, invBC, 72)
    stepBC = k.hfma(k.i2f(x2 - x1), invBC, k.fconst(ZERO_F))
    _scr_st(k, stepBC, 68)
    _scr_st(k, k.i2f(x1), 65)

    # ---- 纹理基址：TEX_1 + (tex_id - 1) * 4096 ----
    tid = k.new_reg(U16, "tid")
    k.set(tid, tex_id)
    with k.if_(tid > k.const(n_tex)):
        k.set(tid, k.const(n_tex))
    tex_base = k.address("TEX_1") + (tid - k.const(1)) * k.const(TEX_PIXELS)

    # ---- 行循环 ----
    row = k.mov(yA)
    with k.while_(row != yC):
        tA = k.i2f(row - _scr_ld(k, 90))
        xfR = k.hfma(tA, _scr_ld_f16(k, 69), _scr_ld_f16(k, 66))
        xfL = k.new_reg(F16, "xfLT")
        with k.if_(row < yB):
            k.set(xfL, k.hfma(tA, _scr_ld_f16(k, 67), _scr_ld_f16(k, 64)))
        with k.else_():
            tB = k.i2f(row - yB)
            k.set(xfL, k.hfma(tB, _scr_ld_f16(k, 68), _scr_ld_f16(k, 65)))
        xiL = k.f2i(xfL)
        xiR = k.f2i(xfR)
        _scr_st(k, k.const(0), 92)
        with k.if_(xiL > xiR):
            t2 = k.new_reg(U16, "swap2T")
            k.set(t2, xiL); k.set(xiL, xiR); k.set(xiR, t2)
            _scr_st(k, k.const(1), 92)

        span = xiR - xiL
        invSpan = k.new_reg(F16, "invSpanT")
        with k.if_(span == k.const(0)):
            k.set(invSpan, k.fconst(ZERO_F))
        with k.else_():
            k.set(invSpan, k.hrecip(k.i2f(span)))

        addrL = ((xiL << k.const(7)) | k.const(0x8000)) | row
        addrR = ((xiR << k.const(7)) | k.const(0x8000)) | row
        _scr_st(k, addrR, 73)

        # ---- 右端 uv（AC 边）----
        tR = k.hfma(tA, _scr_ld_f16(k, 71), k.fconst(ZERO_F))
        uA = _scr_ld_f16(k, 100)
        uC = _scr_ld_f16(k, 104)
        uR = k.hfma(uC - uA, tR, uA)
        vA = _scr_ld_f16(k, 101)
        vC = _scr_ld_f16(k, 105)
        vR = k.hfma(vC - vA, tR, vA)
        _scr_st(k, uR, 76)
        _scr_st(k, vR, 77)

        # ---- 左端 uv（row<yB ? AB : BC）----
        uL = k.new_reg(F16, "uL")
        vL = k.new_reg(F16, "vL")
        with k.if_(row < yB):
            tL = k.hfma(tA, _scr_ld_f16(k, 70), k.fconst(ZERO_F))
            uA2 = _scr_ld_f16(k, 100)
            uB2 = _scr_ld_f16(k, 102)
            k.set(uL, k.hfma(uB2 - uA2, tL, uA2))
            vA2 = _scr_ld_f16(k, 101)
            vB2 = _scr_ld_f16(k, 103)
            k.set(vL, k.hfma(vB2 - vA2, tL, vA2))
        with k.else_():
            tL = k.hfma(k.i2f(row - yB), _scr_ld_f16(k, 72), k.fconst(ZERO_F))
            uB3 = _scr_ld_f16(k, 102)
            uC3 = _scr_ld_f16(k, 104)
            k.set(uL, k.hfma(uC3 - uB3, tL, uB3))
            vB3 = _scr_ld_f16(k, 103)
            vC3 = _scr_ld_f16(k, 105)
            k.set(vL, k.hfma(vC3 - vB3, tL, vB3))

        # ---- 换边 → 交换 uv 端点 ----
        with k.if_(_scr_ld(k, 92) != k.const(0)):
            _scr_st(k, uL, 78)
            _scr_st(k, vL, 79)
            k.set(uL, _scr_ld_f16(k, 76))
            k.set(vL, _scr_ld_f16(k, 77))
            tmpH = k.new_reg(U16, "tmpH")
            k.set(tmpH, _scr_ld(k, 78))
            _scr_st(k, tmpH, 76)
            k.set(tmpH, _scr_ld(k, 79))
            _scr_st(k, tmpH, 77)

        du = _scr_ld_f16(k, 76) - uL
        dv = _scr_ld_f16(k, 77) - vL
        addrEnd = _scr_ld(k, 73)

        # ---- 行内像素循环：u = uL + du·t, v = vL + dv·t，采样 TEX ----
        t = k.fconst(ZERO_F)
        px = k._fresh_label("tpx")
        pxd = k._fresh_label("tpxd")
        k.label(px)
        k.braf(pxd, addrEnd < addrL)
        u = k.hfma(du, t, uL)
        v = k.hfma(dv, t, vL)
        # UV 取模平铺：&63 回绕（负值仍钳 0；u/v ∈ [0,63] 与旧钳位等价）
        ui = k.f2i(k.hmax(u, k.fconst(0.0))) & k.const(TEX_W - 1)
        vi = k.f2i(k.hmax(v, k.fconst(0.0))) & k.const(TEX_H - 1)
        off = vi * k.const(TEX_W) + ui
        pix = k.ldr(tex_base, off)
        if color_key:
            with k.if_(pix != k.const(0)):
                k.str(pix, addrL, 0)
        else:
            k.str(pix, addrL, 0)
        addrL += k.const(128)
        t += invSpan
        k.bra(px)
        k.label(pxd)

        row += k.const(1)


def paint_faces(k, cull=False, face_count=None, all_vertex_color=False,
                tex_table=None, n_tex=1):
    """按 SRC 顺序逐面填充（画家顺序远→近），每面结束一次 SYNC。

    ``face_count``：面数上限（vreg 或 int，缺省 = N_FACES）。
    ``all_vertex_color=True``：所有面走顶点色 Gouraud（base 恒 0），不做 f>=8 底面平绿判定。
    ``tex_table``：每面 tex_id 所在表名（如 "FACE_TEX"）；给出时 tex_id != 0 走纹理分支，
    tex_id == 0 仍走顶点色 Gouraud；``n_tex`` = 纹理页数（TEX_1..TEX_<n_tex> 连续声明）。

    ``cull=True`` 时开启背面剔除：逐面先算屏幕有符号面积，背面（朝向背离观察者）的面
    跳过填充与其 SYNC。凸体上剔除背面不改变可见画面（背面本就被正面遮挡），但能显著
    减少填充指令。朝向判断依赖投影后的屏幕坐标，所有 warp 冗余计算结果一致，故剔除
    决策在 warp 间统一，SYNC 仍按相同程序序被全体 warp 经过。
    """
    # 面计数放在 SCR[60]（对齐手写 spin.asm FACE_LOOP）：避免循环携带 k / 14 两个 vreg，
    # 把寄存器压力压进 r0-r15 的 16 个名额。
    _scr_st(k, k.const(0), 60)
    loop_top = k._fresh_label("face")
    loop_end = k._fresh_label("face_end")
    k.label(loop_top)
    kk = _scr_ld(k, 60)
    k.braf(loop_end, kk >= _limit(k, face_count))
    f = _scr_ld(k, 16 + kk)
    if all_vertex_color:
        base = k.const(0)
    else:
        base = k.sel(k.const(1), k.const(0), f >= k.const(8))
    _scr_st(k, base, 93)
    if tex_table is not None:
        # 运行时按面选择：tex_id == 0 → 顶点色 Gouraud；否则 → 纹理采样
        tex_id = _ld(k, tex_table, f)
        # FACE_ATTR[f]：面 flags（bit2 = color-key；由 load_geometry 从 CMD_FACE[5f+3] 转存）
        flags = _ld(k, "FACE_ATTR", f)
        if cull:
            area = _face_signed_area(k, f)
            with k.if_(area <= k.const(0)):
                with k.if_(tex_id == k.const(0)):
                    draw_face(k, f, base)
                with k.else_():
                    with k.if_((flags & k.const(4)) != k.const(0)):
                        draw_face_tex(k, f, tex_id, n_tex, color_key=True)
                    with k.else_():
                        draw_face_tex(k, f, tex_id, n_tex)
                k.sync()
        else:
            with k.if_(tex_id == k.const(0)):
                draw_face(k, f, base)
            with k.else_():
                with k.if_((flags & k.const(4)) != k.const(0)):
                    draw_face_tex(k, f, tex_id, n_tex, color_key=True)
                with k.else_():
                    draw_face_tex(k, f, tex_id, n_tex)
            k.sync()
    elif cull:
        # 背面剔除：有符号面积 > 0 判为背面，跳过填充与 SYNC（全体 warp 决策一致）。
        area = _face_signed_area(k, f)
        with k.if_(area <= k.const(0)):
            draw_face(k, f, base)
            k.sync()
    else:
        draw_face(k, f, base)
        k.sync()
    kk2 = _scr_ld(k, 60)
    _scr_st(k, kk2 + k.const(1), 60)
    k.bra(loop_top)
    k.label(loop_end)


def painter_loop(k, frame, cull=False):
    """清屏后：帧自增 → 投影 → 排序 → 逐面填充（画家顺序远→近）→ SYNC → REFRESH → DONE。

    等价于 project_all + painter_sort + paint_faces 的顺序调用（保持向后兼容）。
    """
    project_all(k, frame)
    painter_sort(k)
    paint_faces(k, cull)
