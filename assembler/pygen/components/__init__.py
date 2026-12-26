"""pygen 渲染管线部件库。

- fb     : 帧缓冲 / 显示控制原语（clear、rearm、refresh）
- raster : 光栅化（flat_triangle、gouraud_triangle）
- lut    : 旋转查找表自动生成（COSTAB / SINTAB）
- frame  : 帧循环（frame_tick、frame_read、global_tid）
"""

from . import fb, frame, lut, raster

__all__ = ["fb", "raster", "lut", "frame"]
