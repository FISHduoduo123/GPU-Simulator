"""平直着色（flat）三角形光栅化部件。

算法对齐 render3d/kernels/tri_flat.asm 的手写实现：
  1. 顶点按 y 升序重排（三次条件交换）
  2. fp16 边插值：step = (x1-x0) * HRECIP(y1-y0) 等
  3. 行循环 row = y0 .. y2-1：左边界（row<y1 用 AB 边，否则 BC 边）、右边界恒为 AC 边；
     每行直接由插值出整数端点（f2i RNE），xl > xr 时交换
  4. addr = 0x8000 | (x<<7) | row；span 内逐像素写 color（地址每像素 +128），
     行末三条边 fp16 累加 step
  5. 结束 SYNC
"""

from pygen.errors import BuildError
from pygen.ir import U16, VReg

from . import zbuffer as _zbuffer


def _coord(k, value):
    """坐标/颜色输入 → 该 Kernel 的 U16 VReg（字面量物化为常量；VReg 先复制）。"""
    if isinstance(value, VReg):
        if value._k is not k or value.vtype != U16:
            raise BuildError("raster: 坐标/颜色必须是本 Kernel 的 U16 VReg 或 int")
        return k.mov(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise BuildError("raster: 坐标/颜色必须是 int 或 U16 VReg: %r" % (value,))
    return k.const(value & 0xFFFF)


# 屏幕边界（256×128，addr = 0x8000 | (x<<7) | y）。像素地址要求 x∈[0,255]、y∈[0,127]，
# 越界会环绕写到错误地址。裁剪 = 行钳到 [0,127]、span 与 [0,255] 相交才填充并钳 x。
SCREEN_X_MAX = 255
SCREEN_Y_MAX = 127


def _clip_span_x(k, xl, xr):
    """把 span 端点钳到 [0, 255]（原地更新 xl/xr；调用前须已确认 span 与屏幕相交）。"""
    with k.if_(xl < k.const(0)):
        k.set(xl, k.const(0))
    with k.if_(xl > k.const(SCREEN_X_MAX)):
        k.set(xl, k.const(SCREEN_X_MAX))
    with k.if_(xr < k.const(0)):
        k.set(xr, k.const(0))
    with k.if_(xr > k.const(SCREEN_X_MAX)):
        k.set(xr, k.const(SCREEN_X_MAX))


def flat_triangle(k, v0, v1, v2, color, depth=None, zbuf="ZBUF"):
    """在 kernel ``k`` 中发射一个平直着色三角形的光栅化代码。

    v0/v1/v2 : (x, y) 顶点坐标，int 字面量或 U16 VReg
    color    : RGB565 半字（int 或 U16 VReg）
    depth    : 可选。int（0..15）或 U16 vreg 常量；给出时逐像素走 Z 缓冲 4bit 深度测试
               （``zbuffer.write``，新深度 > 已存深度才写），Z 表须先 ``zbuffer.alloc/clear``
    zbuf     : Z 缓冲数据表名（仅 depth 给出时使用，默认 "ZBUF"）

    几何/颜色在组件入口被复制到内部可变 vreg，调用方的 vreg 不会被修改。
    结束时发射 SYNC（对齐手写 tri_flat 在 ROW_DONE 后的栅栏）。
    """
    x0, y0 = _coord(k, v0[0]), _coord(k, v0[1])
    x1, y1 = _coord(k, v1[0]), _coord(k, v1[1])
    x2, y2 = _coord(k, v2[0]), _coord(k, v2[1])
    col = _coord(k, color)

    # ---- 1) 顶点按 y 升序重排 ----
    tmp_sort = k.new_reg(U16, "swap")

    def cswap(xa, ya, xb, yb):
        with k.if_(ya > yb):
            k.set(tmp_sort, xa)
            k.set(xa, xb)
            k.set(xb, tmp_sort)
            k.set(tmp_sort, ya)
            k.set(ya, yb)
            k.set(yb, tmp_sort)

    cswap(x0, y0, x1, y1)
    cswap(x1, y1, x2, y2)
    cswap(x0, y0, x1, y1)

    # ---- 2) 边斜率（fp16） ----
    step_ab = k.i2f(x1 - x0) * k.hrecip(k.i2f(y1 - y0))
    step_ac = k.i2f(x2 - x0) * k.hrecip(k.i2f(y2 - y0))
    step_bc = k.i2f(x2 - x1) * k.hrecip(k.i2f(y2 - y1))
    x0f = k.i2f(x0)
    x1f = k.i2f(x1)
    left_ab = k.mov(x0f)       # AB 边当前 x（fp16，逐行累加 step_ab）
    right_ac = k.mov(x0f)      # AC 边当前 x（fp16，逐行累加 step_ac）
    left_bc = k.mov(x1f)       # BC 边当前 x（fp16，逐行累加 step_bc）

    row = k.mov(y0)

    # ---- 3) 行循环 ----
    with k.while_(row != y2):
        xl = k.new_reg(U16, "xl")
        with k.if_(row < y1):
            k.set(xl, k.f2i(left_ab))
        with k.else_():
            k.set(xl, k.f2i(left_bc))
        xr = k.f2i(right_ac)
        tmp_px = k.new_reg(U16, "swap2")
        with k.if_(xl >= xr):
            k.set(tmp_px, xl)
            k.set(xl, xr)
            k.set(xr, tmp_px)

        base = k.const(0x8000)
        # 屏幕裁剪：行须在 [0,127] 且 span 与 [0,255] 相交，才钳 x 并填充；否则整行跳过。
        with k.if_(row >= k.const(0)):
            with k.if_(row <= k.const(SCREEN_Y_MAX)):
                with k.if_(xl <= k.const(SCREEN_X_MAX)):
                    with k.if_(xr >= k.const(0)):
                        _clip_span_x(k, xl, xr)
                        addr_l = ((xl << 7) | base) | row
                        addr_r = ((xr << 7) | base) | row
                        with k.while_(addr_r >= addr_l):
                            if depth is None:
                                k.str(col, addr_l, k.const(0))
                            else:
                                _zbuffer.write(k, addr_l, depth, col, name=zbuf)
                            addr_l += k.const(128)
        left_ab += step_ab
        right_ac += step_ac
        left_bc += step_bc
        row += k.const(1)
    k.sync()


# ============================================================================
# Gouraud 着色三角形（对齐 render3d/kernels/tri.asm）
# ============================================================================
from pygen.ir import F16  # noqa: E402


def _ld(k, table, off=0):
    """LDR：从全局数据表 table 读半字（off 为 int 或 U16 vreg），返回 U16 vreg。"""
    return k.ldr(k.address(table), off)


def _st(k, value, table, off=0):
    """STR：把 value（U16/F16 vreg）写入全局数据表 table 的 off 处。"""
    k.str(value, k.address(table), off)


def _ldf(k, table, off=0):
    """读半字并位重解释为 F16。"""
    return k.as_f16(_ld(k, table, off))


def _hfma0(k, a, b):
    """a*b + 0（HFMA 形式，与手写 tri.asm 的舍入路径一致）。"""
    return k.hfma(a, b, k.fconst(0.0))


def gouraud_triangle(k, v0, v1, v2, colors, prefix=""):
    """Gouraud 着色三角形：顶点颜色沿边线性插值、行内再沿 span 插值，RGB565 写显存。

    v0/v1/v2 : (x, y) 顶点坐标（int 字面量或 U16 VReg）
    colors   : 三个顶点的 ``(r, g, b)`` fp16 数值（如 (31.0, 0.0, 0.0)），与顶点顺序一一对应
    prefix   : 数据表名/标签前缀（同一 kernel 多次调用时避免符号冲突；单次调用留空）
    生成的数据表（`.DATA`）：VCOL（顶点色 fp16，3×3 半字）、SCX(6)/SYA/SYB/SYC/SIDX(3)/
    SDY(3)/SCL(3)/SCE(1) 为对齐手写实现的临时表。共 22 个半字。
    结束时 SYNC；REFRESH 由调用方 ``fb.refresh(k)`` 发射（与手写 tri.asm 尾部一致）。
    """
    if not isinstance(prefix, str):
        raise BuildError("gouraud_triangle: prefix 必须是字符串")
    if len(colors) != 3:
        raise BuildError("gouraud_triangle: colors 需要 3 个顶点的 (r,g,b)")
    flat = []
    for c in colors:
        if len(c) != 3:
            raise BuildError("gouraud_triangle: 每个顶点颜色需要 (r,g,b)")
        for ch in c:
            if isinstance(ch, bool) or not isinstance(ch, (int, float)):
                raise BuildError("gouraud_triangle: 颜色通道必须是数值: %r" % (ch,))
            flat.append(float(ch))

    VCOL = prefix + "VCOL"
    SCX = prefix + "SCX"
    SYA = prefix + "SYA"
    SYB = prefix + "SYB"
    SYC = prefix + "SYC"
    SIDX = prefix + "SIDX"
    SDY = prefix + "SDY"
    SCL = prefix + "SCL"
    SCE = prefix + "SCE"
    if any(d.name == VCOL for d in k.data_items):
        raise BuildError("gouraud_triangle: 数据表 %r 已存在（同一 kernel 只调用一次，或换 prefix）" % VCOL)
    k.data(VCOL, flat)
    k.space(SCX, 6)
    k.space(SYA, 1)
    k.space(SYB, 1)
    k.space(SYC, 1)
    k.space(SIDX, 3)
    k.space(SDY, 3)
    k.space(SCL, 3)
    k.space(SCE, 1)

    xA, yA = _coord(k, v0[0]), _coord(k, v0[1])
    xB, yB = _coord(k, v1[0]), _coord(k, v1[1])
    xC, yC = _coord(k, v2[0]), _coord(k, v2[1])
    ciA = k.const(0)
    ciB = k.const(1)
    ciC = k.const(2)
    tmp_sort = k.new_reg(U16, "swap")

    # ---- 1) 顶点按 y 升序重排（x、y、颜色索引一起交换） ----
    def cswap(xa, ya, ca, xb, yb, cb):
        with k.if_(ya > yb):
            k.set(tmp_sort, xa)
            k.set(xa, xb)
            k.set(xb, tmp_sort)
            k.set(tmp_sort, ya)
            k.set(ya, yb)
            k.set(yb, tmp_sort)
            k.set(tmp_sort, ca)
            k.set(ca, cb)
            k.set(cb, tmp_sort)

    cswap(xA, yA, ciA, xB, yB, ciB)
    cswap(xB, yB, ciB, xC, yC, ciC)
    cswap(xA, yA, ciA, xB, yB, ciB)

    _st(k, yA, SYA)
    _st(k, yC, SYC)
    _st(k, yB, SYB)

    three = k.const(3)
    ciA *= three
    ciB *= three
    ciC *= three
    _st(k, ciA, SIDX, 0)
    _st(k, ciB, SIDX, 1)
    _st(k, ciC, SIDX, 2)

    # ---- 2) 三条边的斜率与端点 x（fp16），写入 SDY / SCX ----
    invAB = k.hrecip(k.i2f(yB - yA))
    _st(k, invAB, SDY, 0)
    stepAB = _hfma0(k, k.i2f(xB - xA), invAB)
    xfAB = k.i2f(xA)
    _st(k, xfAB, SCX, 0)
    _st(k, stepAB, SCX, 3)

    invBC = k.hrecip(k.i2f(yC - yB))
    _st(k, invBC, SDY, 2)
    stepBC = _hfma0(k, k.i2f(xC - xB), invBC)
    xfBC = k.i2f(xB)
    _st(k, stepBC, SCX, 4)
    _st(k, xfBC, SCX, 1)

    invAC = k.hrecip(k.i2f(yC - yA))
    _st(k, invAC, SDY, 1)
    stepAC = _hfma0(k, k.i2f(xC - xA), invAC)
    xfAC = k.i2f(xA)
    _st(k, xfAC, SCX, 2)
    _st(k, stepAC, SCX, 5)

    # ---- 3) 行循环 ----
    row = k.mov(yA)
    lrow = prefix + "ROW"
    lrow_done = prefix + "ROW_DONE"
    lpx = prefix + "PX"
    lpx_done = prefix + "PX_DONE"

    k.label(lrow)
    yc = _ld(k, SYC)
    k.braf(lrow_done, row == yc)

    xf_ab = _ldf(k, SCX, 0)
    xf_bc = _ldf(k, SCX, 1)
    xf_ac = _ldf(k, SCX, 2)
    yb = _ld(k, SYB)

    xl = k.new_reg(U16, "xl")
    with k.if_(row < yb):
        k.set(xl, k.f2i(xf_ab))
    with k.else_():
        k.set(xl, k.f2i(xf_bc))
    xr = k.f2i(xf_ac)
    tmp_px = k.new_reg(U16, "swap_px")
    with k.if_(xl > xr):
        k.set(tmp_px, xl)
        k.set(xl, xr)
        k.set(xr, tmp_px)

    # 屏幕裁剪：span 端点钳到 [0,255]（行有效守卫在像素循环处）。
    _clip_span_x(k, xl, xr)

    span = xr - xl
    inv_span = k.new_reg(F16, "inv_span")
    with k.if_(span == 0):
        k.set(inv_span, 0.0)
    with k.else_():
        k.set(inv_span, k.hrecip(k.i2f(span)))

    addr_l = ((xl << 7) | k.const(0x8000)) | row
    addr_r = ((xr << 7) | k.const(0x8000)) | row
    _st(k, addr_r, SCE)
    t = k.new_reg(F16, "t")
    k.set(t, 0.0)

    # ---- 4) 右端颜色 cR：沿 AC 边按 tR = (row-yA)*invDyAC 插值 ----
    tA = k.i2f(row - _ld(k, SYA))
    inv_ac = _ldf(k, SDY, 1)
    tR = _hfma0(k, tA, inv_ac)
    pA = k.address(VCOL) + _ld(k, SIDX, 0)
    pC = k.address(VCOL) + _ld(k, SIDX, 2)

    aR = k.as_f16(k.ldr(pA, 0))
    bR = k.as_f16(k.ldr(pC, 0))
    cR_R = k.hfma(bR - aR, tR, aR)
    aG = k.as_f16(k.ldr(pA, 1))
    bG = k.as_f16(k.ldr(pC, 1))
    cR_G = k.hfma(bG - aG, tR, aG)
    aB = k.as_f16(k.ldr(pA, 2))
    bB = k.as_f16(k.ldr(pC, 2))
    cR_B = k.hfma(bB - aB, tR, aB)
    _st(k, cR_R, SCL, 0)
    _st(k, cR_G, SCL, 1)
    _st(k, cR_B, SCL, 2)

    # ---- 5) 左端颜色 cL：row<yB 用 AB 边，否则用 BC 边 ----
    cL_R = k.new_reg(F16, "clr")
    cL_G = k.new_reg(F16, "clg")
    cL_B = k.new_reg(F16, "clb")
    with k.if_(row < yb):
        tAB = _hfma0(k, k.i2f(row - _ld(k, SYA)), _ldf(k, SDY, 0))
        pa = k.address(VCOL) + _ld(k, SIDX, 0)
        pb = k.address(VCOL) + _ld(k, SIDX, 1)
        ar = k.as_f16(k.ldr(pa, 0))
        br = k.as_f16(k.ldr(pb, 0))
        k.set(cL_R, k.hfma(br - ar, tAB, ar))
        ag = k.as_f16(k.ldr(pa, 1))
        bg = k.as_f16(k.ldr(pb, 1))
        k.set(cL_G, k.hfma(bg - ag, tAB, ag))
        ab = k.as_f16(k.ldr(pa, 2))
        bb = k.as_f16(k.ldr(pb, 2))
        k.set(cL_B, k.hfma(bb - ab, tAB, ab))
    with k.else_():
        tBC = _hfma0(k, k.i2f(row - yb), _ldf(k, SDY, 2))
        pb2 = k.address(VCOL) + _ld(k, SIDX, 1)
        pc2 = k.address(VCOL) + _ld(k, SIDX, 2)
        br2 = k.as_f16(k.ldr(pb2, 0))
        cr2 = k.as_f16(k.ldr(pc2, 0))
        k.set(cL_R, k.hfma(cr2 - br2, tBC, br2))
        bg2 = k.as_f16(k.ldr(pb2, 1))
        cg2 = k.as_f16(k.ldr(pc2, 1))
        k.set(cL_G, k.hfma(cg2 - bg2, tBC, bg2))
        bb2 = k.as_f16(k.ldr(pb2, 2))
        cb2 = k.as_f16(k.ldr(pc2, 2))
        k.set(cL_B, k.hfma(cb2 - bb2, tBC, bb2))

    # ---- 6) 颜色差：dc = cR - cL；恢复 addrEnd ----
    rr = k.as_f16(k.ldr(k.address(SCL), 0))
    dcR = rr - cL_R
    rg = k.as_f16(k.ldr(k.address(SCL), 1))
    dcG = rg - cL_G
    rb = k.as_f16(k.ldr(k.address(SCL), 2))
    dcB = rb - cL_B
    addr_end = _ld(k, SCE)

    # ---- 7) 行内像素循环：c = cL + dc*t，t 每像素 += invSpan ----
    k.label(lpx)
    k.braf(lpx_done, addr_end < addr_l)
    # 屏幕裁剪：仅当行在 [0,127] 内才写像素；越界行跳过写入（循环照常推进）。
    with k.if_(row >= k.const(0)):
        with k.if_(row <= k.const(SCREEN_Y_MAX)):
            rv = k.f2i(k.hfma(dcR, t, cL_R)) << 11
            gv = k.f2i(k.hfma(dcG, t, cL_G)) << 5
            packed = rv | gv
            packed = packed | k.f2i(k.hfma(dcB, t, cL_B))
            k.str(packed, addr_l, 0)
    addr_l += k.const(128)
    t += inv_span
    k.bra(lpx)
    k.label(lpx_done)

    # ---- 8) 边端点 x 累加 step，写回 SCX；row++ ----
    bx = k.address(SCX)
    a0 = k.as_f16(k.ldr(bx, 0))
    a0 += k.as_f16(k.ldr(bx, 3))
    k.str(a0, bx, 0)
    a1 = k.as_f16(k.ldr(bx, 1))
    a1 += k.as_f16(k.ldr(bx, 4))
    k.str(a1, bx, 1)
    a2 = k.as_f16(k.ldr(bx, 2))
    a2 += k.as_f16(k.ldr(bx, 5))
    k.str(a2, bx, 2)
    row += k.const(1)
    k.bra(lrow)
    k.label(lrow_done)
    k.sync()


# ============================================================================
# 纹理映射三角形：Gouraud 光栅化骨架 + 逐像素纹理采样（RGB565）
# ============================================================================
def textured_triangle(k, v0, v1, v2, uvs, texture, tex_w, tex_h, prefix="", depth=None, zbuf="ZBUF"):
    """纹理映射三角形：顶点 (x,y) 沿边插值 (u,v)，行内再插值，逐像素采样 RGB565 纹理。

    v0/v1/v2 : (x, y) 屏幕坐标（int 字面量或 U16 VReg）
    uvs      : 三个顶点的 (u, v) 纹理坐标（fp16 数值），与顶点顺序一一对应
    texture  : 纹理数据表名（由调用方 ``k.data(name, values)`` 声明，RGB565 半字数组）
    tex_w/h  : 纹理尺寸（正整数）；u/v 会被钳到 [0, tex_w-1] / [0, tex_h-1]
    prefix   : 数据表名/标签前缀（同一 kernel 多次调用时避免符号冲突）
    depth    : 可选。int（0..15）或 U16 vreg 常量；给出时逐像素走 Z 缓冲 4bit 深度测试
               （``zbuffer.write``，新深度 > 已存深度才写），Z 表须先 ``zbuffer.alloc/clear``
    zbuf     : Z 缓冲数据表名（仅 depth 给出时使用，默认 "ZBUF"）

    生成的数据表：VTX（顶点 uv fp16，3×2）、SCX(6)/SYA/SYB/SYC/SIDX(3)/SDY(3)/SCL(2)/SCE(1)。
    结束时 SYNC；REFRESH 由调用方 ``fb.refresh(k)`` 发射。
    """
    if not isinstance(prefix, str):
        raise BuildError("textured_triangle: prefix 必须是字符串")
    if len(uvs) != 3:
        raise BuildError("textured_triangle: uvs 需要 3 个顶点的 (u,v)")
    flat = []
    for uv in uvs:
        if len(uv) != 2:
            raise BuildError("textured_triangle: 每个顶点需要 (u,v)")
        for ch in uv:
            if isinstance(ch, bool) or not isinstance(ch, (int, float)):
                raise BuildError("textured_triangle: 纹理坐标必须是数值: %r" % (ch,))
            flat.append(float(ch))
    if isinstance(tex_w, bool) or not isinstance(tex_w, int) or tex_w <= 0:
        raise BuildError("textured_triangle: tex_w 必须是正整数")
    if isinstance(tex_h, bool) or not isinstance(tex_h, int) or tex_h <= 0:
        raise BuildError("textured_triangle: tex_h 必须是正整数")
    if not isinstance(texture, str) or not texture:
        raise BuildError("textured_triangle: texture 必须是数据表名")

    VTX = prefix + "VTX"
    SCX = prefix + "SCX"
    SYA = prefix + "SYA"
    SYB = prefix + "SYB"
    SYC = prefix + "SYC"
    SIDX = prefix + "SIDX"
    SDY = prefix + "SDY"
    SCL = prefix + "SCL"
    SCE = prefix + "SCE"
    if any(d.name == VTX for d in k.data_items):
        raise BuildError("textured_triangle: 数据表 %r 已存在（同一 kernel 只调用一次，或换 prefix）" % VTX)
    k.data(VTX, flat)
    k.space(SCX, 6)
    k.space(SYA, 1)
    k.space(SYB, 1)
    k.space(SYC, 1)
    k.space(SIDX, 3)
    k.space(SDY, 3)
    k.space(SCL, 2)
    k.space(SCE, 1)

    xA, yA = _coord(k, v0[0]), _coord(k, v0[1])
    xB, yB = _coord(k, v1[0]), _coord(k, v1[1])
    xC, yC = _coord(k, v2[0]), _coord(k, v2[1])
    ciA = k.const(0)
    ciB = k.const(1)
    ciC = k.const(2)
    tmp_sort = k.new_reg(U16, "swap")

    # ---- 1) 顶点按 y 升序重排（x、y、uv 索引一起交换） ----
    def cswap(xa, ya, ca, xb, yb, cb):
        with k.if_(ya > yb):
            k.set(tmp_sort, xa)
            k.set(xa, xb)
            k.set(xb, tmp_sort)
            k.set(tmp_sort, ya)
            k.set(ya, yb)
            k.set(yb, tmp_sort)
            k.set(tmp_sort, ca)
            k.set(ca, cb)
            k.set(cb, tmp_sort)

    cswap(xA, yA, ciA, xB, yB, ciB)
    cswap(xB, yB, ciB, xC, yC, ciC)
    cswap(xA, yA, ciA, xB, yB, ciB)

    _st(k, yA, SYA)
    _st(k, yC, SYC)
    _st(k, yB, SYB)

    two = k.const(2)
    ciA *= two
    ciB *= two
    ciC *= two
    _st(k, ciA, SIDX, 0)
    _st(k, ciB, SIDX, 1)
    _st(k, ciC, SIDX, 2)

    # ---- 2) 三条边的斜率与端点 x（fp16），写入 SDY / SCX ----
    invAB = k.hrecip(k.i2f(yB - yA))
    _st(k, invAB, SDY, 0)
    stepAB = _hfma0(k, k.i2f(xB - xA), invAB)
    xfAB = k.i2f(xA)
    _st(k, xfAB, SCX, 0)
    _st(k, stepAB, SCX, 3)

    invBC = k.hrecip(k.i2f(yC - yB))
    _st(k, invBC, SDY, 2)
    stepBC = _hfma0(k, k.i2f(xC - xB), invBC)
    xfBC = k.i2f(xB)
    _st(k, stepBC, SCX, 4)
    _st(k, xfBC, SCX, 1)

    invAC = k.hrecip(k.i2f(yC - yA))
    _st(k, invAC, SDY, 1)
    stepAC = _hfma0(k, k.i2f(xC - xA), invAC)
    xfAC = k.i2f(xA)
    _st(k, xfAC, SCX, 2)
    _st(k, stepAC, SCX, 5)

    # ---- 3) 行循环 ----
    row = k.mov(yA)
    lrow = prefix + "ROW"
    lrow_done = prefix + "ROW_DONE"
    lpx = prefix + "PX"
    lpx_done = prefix + "PX_DONE"

    k.label(lrow)
    yc = _ld(k, SYC)
    k.braf(lrow_done, row == yc)

    xf_ab = _ldf(k, SCX, 0)
    xf_bc = _ldf(k, SCX, 1)
    xf_ac = _ldf(k, SCX, 2)
    yb = _ld(k, SYB)

    xl = k.new_reg(U16, "xl")
    with k.if_(row < yb):
        k.set(xl, k.f2i(xf_ab))
    with k.else_():
        k.set(xl, k.f2i(xf_bc))
    xr = k.f2i(xf_ac)
    tmp_px = k.new_reg(U16, "swap_px")
    with k.if_(xl > xr):
        k.set(tmp_px, xl)
        k.set(xl, xr)
        k.set(xr, tmp_px)

    _clip_span_x(k, xl, xr)

    span = xr - xl
    inv_span = k.new_reg(F16, "inv_span")
    with k.if_(span == 0):
        k.set(inv_span, 0.0)
    with k.else_():
        k.set(inv_span, k.hrecip(k.i2f(span)))

    addr_l = ((xl << 7) | k.const(0x8000)) | row
    addr_r = ((xr << 7) | k.const(0x8000)) | row
    _st(k, addr_r, SCE)
    t = k.new_reg(F16, "t")
    k.set(t, 0.0)

    # ---- 4) 右端 uv：沿 AC 边按 tR = (row-yA)*invDyAC 插值 ----
    tA = k.i2f(row - _ld(k, SYA))
    inv_ac = _ldf(k, SDY, 1)
    tR = _hfma0(k, tA, inv_ac)
    pA = k.address(VTX) + _ld(k, SIDX, 0)
    pC = k.address(VTX) + _ld(k, SIDX, 2)
    uA = k.as_f16(k.ldr(pA, 0))
    uC = k.as_f16(k.ldr(pC, 0))
    uR = k.hfma(uC - uA, tR, uA)
    vA = k.as_f16(k.ldr(pA, 1))
    vC = k.as_f16(k.ldr(pC, 1))
    vR = k.hfma(vC - vA, tR, vA)
    _st(k, uR, SCL, 0)
    _st(k, vR, SCL, 1)

    # ---- 5) 左端 uv：row<yB 用 AB 边，否则用 BC 边 ----
    uL = k.new_reg(F16, "ul")
    vL = k.new_reg(F16, "vl")
    with k.if_(row < yb):
        tAB = _hfma0(k, k.i2f(row - _ld(k, SYA)), _ldf(k, SDY, 0))
        pa = k.address(VTX) + _ld(k, SIDX, 0)
        pb = k.address(VTX) + _ld(k, SIDX, 1)
        ua = k.as_f16(k.ldr(pa, 0))
        ub = k.as_f16(k.ldr(pb, 0))
        k.set(uL, k.hfma(ub - ua, tAB, ua))
        va = k.as_f16(k.ldr(pa, 1))
        vb = k.as_f16(k.ldr(pb, 1))
        k.set(vL, k.hfma(vb - va, tAB, va))
    with k.else_():
        tBC = _hfma0(k, k.i2f(row - yb), _ldf(k, SDY, 2))
        pb2 = k.address(VTX) + _ld(k, SIDX, 1)
        pc2 = k.address(VTX) + _ld(k, SIDX, 2)
        ub2 = k.as_f16(k.ldr(pb2, 0))
        uc2 = k.as_f16(k.ldr(pc2, 0))
        k.set(uL, k.hfma(uc2 - ub2, tBC, ub2))
        vb2 = k.as_f16(k.ldr(pb2, 1))
        vc2 = k.as_f16(k.ldr(pc2, 1))
        k.set(vL, k.hfma(vc2 - vb2, tBC, vb2))

    # ---- 6) uv 差：du = uR - uL, dv = vR - vL；恢复 addrEnd ----
    uR2 = k.as_f16(k.ldr(k.address(SCL), 0))
    vR2 = k.as_f16(k.ldr(k.address(SCL), 1))
    du = uR2 - uL
    dv = vR2 - vL
    addr_end = _ld(k, SCE)

    # ---- 7) 行内像素循环：u = uL + du*t, v = vL + dv*t，采样纹理 ----
    k.label(lpx)
    k.braf(lpx_done, addr_end < addr_l)
    with k.if_(row >= k.const(0)):
        with k.if_(row <= k.const(SCREEN_Y_MAX)):
            u = k.hfma(du, t, uL)
            v = k.hfma(dv, t, vL)
            ui = k.f2i(k.hmin(k.hmax(u, k.fconst(0.0)), k.fconst(float(tex_w - 1))))
            vi = k.f2i(k.hmin(k.hmax(v, k.fconst(0.0)), k.fconst(float(tex_h - 1))))
            off = vi * k.const(tex_w) + ui
            pix = k.ldr(k.address(texture), off)
            if depth is None:
                k.str(pix, addr_l, 0)
            else:
                _zbuffer.write(k, addr_l, depth, pix, name=zbuf)
    addr_l += k.const(128)
    t += inv_span
    k.bra(lpx)
    k.label(lpx_done)

    # ---- 8) 边端点 x 累加 step，写回 SCX；row++ ----
    bx = k.address(SCX)
    a0 = k.as_f16(k.ldr(bx, 0))
    a0 += k.as_f16(k.ldr(bx, 3))
    k.str(a0, bx, 0)
    a1 = k.as_f16(k.ldr(bx, 1))
    a1 += k.as_f16(k.ldr(bx, 4))
    k.str(a1, bx, 1)
    a2 = k.as_f16(k.ldr(bx, 2))
    a2 += k.as_f16(k.ldr(bx, 5))
    k.str(a2, bx, 2)
    row += k.const(1)
    k.bra(lrow)
    k.label(lrow_done)
    k.sync()
