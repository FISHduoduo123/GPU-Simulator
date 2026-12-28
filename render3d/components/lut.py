"""旋转查找表自动生成：fp16 的 COSTAB / SINTAB（n 项，θ_i = i·2π/n）。

默认 n=64，与 render3d/kernels/spin.asm 的 COSTAB/SINTAB 逐位一致（已验证）。
"""

import math
import struct

from pygen.errors import BuildError


def f16_round(value):
    """Python float → 最接近的 IEEE half（RNE）数值。"""
    try:
        return struct.unpack(">e", struct.pack(">e", float(value)))[0]
    except (OverflowError, struct.error):
        raise BuildError("F16 越界: %r" % (value,))


def sin_cos_tables(n=64):
    """返回 ``(cos_vals, sin_vals)``：长度 n 的 fp16 数值列表，θ_i = i·2π/n。"""
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise BuildError("LUT 表长必须是正整数")
    cos_vals = [f16_round(math.cos(2.0 * math.pi * i / n)) for i in range(n)]
    sin_vals = [f16_round(math.sin(2.0 * math.pi * i / n)) for i in range(n)]
    return cos_vals, sin_vals


def add_rotation_tables(k, n=64, cos_name="COSTAB", sin_name="SINTAB"):
    """向 kernel ``k`` 的 `.DATA` 追加 COSTAB（fp16 cos）与 SINTAB（fp16 sin）。"""
    cos_vals, sin_vals = sin_cos_tables(n)
    existing = {d.name for d in k.data_items}
    if cos_name in existing or sin_name in existing:
        raise BuildError("LUT 数据表已存在: %s / %s" % (cos_name, sin_name))
    k.data(cos_name, cos_vals)
    k.data(sin_name, sin_vals)
    return cos_name, sin_name
