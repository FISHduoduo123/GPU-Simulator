"""render3d 渲染管线部件库：基于 pygen 生成器的渲染管线原语。

- fb     : 帧缓冲 / 显示控制原语（clear、rearm、refresh）
- raster : 光栅化（flat_triangle、gouraud_triangle）
- lut    : 旋转查找表自动生成（COSTAB / SINTAB）
- frame  : 帧循环（frame_tick、frame_read、global_tid）
- proj   : 正交投影（ortho）
- draw   : Bresenham 直线（line）
- solid  : 八棱锥双轴旋转 + Gouraud 画家填充
- zbuffer: Z 缓冲（4bit 深度 alloc/clear/write）
- dynamic_geo: 动态几何（命令区几何，CPU 每帧写入，内核装载+排序+填充）
- pipeline: 阶段可选的整帧组装（clear/rearm/tick/project/sort/cull/raster/refresh 开关）
"""
import os as _os
import sys as _sys

# pygen 是仓库内的独立生成器包（位于 assembler/pygen/），把它所在目录加入 path
_ASSEMBLER = _os.path.abspath(_os.path.join(_os.path.dirname(__file__), "..", "..", "..", "assembler"))
if _ASSEMBLER not in _sys.path:
    _sys.path.insert(0, _ASSEMBLER)

from . import draw, dynamic_geo, fb, frame, lut, pipeline, proj, raster, solid, zbuffer

__all__ = ["fb", "raster", "lut", "frame", "pipeline", "proj", "draw", "solid", "zbuffer", "dynamic_geo"]
